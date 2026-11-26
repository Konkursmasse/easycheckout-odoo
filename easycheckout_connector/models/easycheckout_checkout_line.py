import base64
import binascii
import itertools
import json

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_round
from odoo.tools.mimetypes import guess_mimetype

from odoo.addons.easycheckout_connector import const


# Fields of a line whose change is sent with the product itself.
PRODUCT_FIELDS = {
    'name', 'description', 'price', 'vat_rate', 'product_type', 'sequence', 'is_active',
    'category_id', 'track_inventory', 'inventory_count', 'max_per_customer', 'max_total',
    'pickup_price', 'delivery_price', 'delivery_fee', 'recurring_interval', 'github_repo',
}
# Fields whose change is sent through the options endpoint, which replaces all of them.
OPTION_FIELDS = {'option_group_ids', 'variant_ids', 'custom_field_ids'}


class EasyCheckoutCheckoutLine(models.Model):
    _name = 'easycheckout.checkout.line'
    _description = "easyCheckout Checkout Product"
    _order = 'sequence, id'
    _check_company_auto = True

    checkout_id = fields.Many2one(
        comodel_name='easycheckout.checkout', required=True, ondelete='cascade', index=True,
        check_company=True,
    )
    company_id = fields.Many2one(related='checkout_id.company_id', store=True)
    currency_id = fields.Many2one(related='checkout_id.currency_id')
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one(
        comodel_name='product.product', string="Odoo Product",
        domain="[('sale_ok', '=', True)]",
        help="Optional. Price, tax and income account come from this product.",
    )
    name = fields.Char(required=True)
    description = fields.Text()
    image = fields.Image(max_width=1024, max_height=1024)
    is_active = fields.Boolean(string="Available", default=True)
    category_id = fields.Many2one(
        comodel_name='easycheckout.checkout.category',
        domain="[('checkout_id', '=', checkout_id)]",
    )
    price = fields.Monetary(
        string="Price", required=True,
        help="VAT included or not as the checkout says (Prices Include VAT).",
    )
    vat_rate = fields.Float(string="VAT %", digits=(5, 2))
    product_type = fields.Selection(selection=const.PRODUCT_TYPES, required=True, default='digital')
    recurring_interval = fields.Selection(
        selection=const.RECURRING_INTERVALS, string="Subscription",
        help="Charge the customer again every month or year. Empty for a one-time purchase.",
    )

    # Stock and limits.
    track_inventory = fields.Boolean(string="Track Stock")
    inventory_count = fields.Integer(string="In Stock")
    max_per_customer = fields.Integer(
        string="Limit per Customer", help="How often one customer (by email) may buy it. 0: no limit."
    )
    max_total = fields.Integer(string="Total Quota", help="How many can be sold in total. 0: no limit.")

    # Pickup and delivery.
    pickup_price = fields.Monetary(help="Other price for pickup. 0: the normal price.")
    delivery_price = fields.Monetary(help="Other price for delivery. 0: the normal price.")
    delivery_fee = fields.Monetary(help="Delivery fee per piece.")

    # Digital delivery.
    github_repo = fields.Char(
        string="GitHub Repository",
        help="Buyers get access to this repository (owner/name). Connect GitHub in easyCheckout "
             "first.",
    )
    license_available = fields.Integer(string="Free License Keys", readonly=True)
    license_assigned = fields.Integer(string="Assigned License Keys", readonly=True)

    option_group_ids = fields.One2many(
        comodel_name='easycheckout.checkout.option.group', inverse_name='line_id',
        string="Options", copy=True,
    )
    variant_ids = fields.One2many(
        comodel_name='easycheckout.checkout.variant', inverse_name='line_id', string="Variants",
        copy=True,
    )
    custom_field_ids = fields.One2many(
        comodel_name='easycheckout.checkout.custom.field', inverse_name='line_id',
        string="Info Fields", copy=True,
    )
    easycheckout_id = fields.Integer(string="easyCheckout ID", copy=False, readonly=True)

    @api.onchange('product_id')
    def _onchange_product_id(self):
        if self.product_id:
            self.update(self._values_from_product(
                self.product_id, self.checkout_id.company_id,
                vat_inclusive=not self.checkout_id or self.checkout_id.vat_inclusive,
            ))

    @api.model
    def _values_from_product(self, product, company, vat_inclusive=True):
        """ Return name, price, VAT rate, type and image of a checkout product.

        :param bool vat_inclusive: Whether the checkout prices include VAT (else net prices).
        """
        taxes = product.taxes_id.filtered(
            lambda t: t.company_id == company and t.amount_type == 'percent'
        )[:1]
        price = product.lst_price
        if taxes and taxes.price_include != vat_inclusive:
            price = price * (1 + taxes.amount / 100) if vat_inclusive \
                else price / (1 + taxes.amount / 100)
        values = {
            'name': product.display_name,
            'price': float_round(price, precision_digits=2),
            'vat_rate': taxes.amount if taxes else 0.0,
            'product_type': 'digital' if product.type == 'service' else 'physical',
        }
        if product.image_1024:
            values['image'] = product.image_1024
        return values

    # === CRUD === #

    @api.model_create_multi
    def create(self, vals_list):
        # A line created with only a product (e.g. through the API) takes the product's values.
        for vals in vals_list:
            if vals.get('product_id') and not vals.get('name'):
                product = self.env['product.product'].browse(vals['product_id'])
                checkout = self.env['easycheckout.checkout'].browse(vals.get('checkout_id'))
                company = checkout.company_id or self.env.company
                vals.update({
                    key: value for key, value in self._values_from_product(
                        product, company, vat_inclusive=not checkout or checkout.vat_inclusive,
                    ).items()
                    if key not in vals or key == 'name'
                })
        lines = super().create(vals_list)
        if not self.env.context.get('easycheckout_no_sync'):
            linked = lines.filtered('checkout_id.easycheckout_id')
            linked._easycheckout_push()
            # The checkout carries the VAT switch: a product with VAT turns it on.
            linked.filtered('vat_rate').checkout_id._easycheckout_push()
        return lines

    def write(self, vals):
        res = super().write(vals)
        if self.env.context.get('easycheckout_no_sync'):
            return res
        linked = self.filtered('checkout_id.easycheckout_id')
        new = linked.filtered(lambda line: not line.easycheckout_id)
        new._easycheckout_push()
        existing = linked - new
        if PRODUCT_FIELDS & vals.keys():
            existing._easycheckout_push_product(github='github_repo' in vals)
        if 'image' in vals:
            existing._easycheckout_push_image()
        if OPTION_FIELDS & vals.keys():
            existing._easycheckout_push_options()
        if 'vat_rate' in vals:
            # The checkout carries the VAT switch and rate the checkout page calculates with.
            existing.checkout_id._easycheckout_push()
        return res

    def unlink(self):
        # Check the rights before anything is deleted on easyCheckout.
        self.check_access('unlink')
        if self.env.context.get('easycheckout_no_sync'):
            return super().unlink()
        for line in self.filtered('easycheckout_id'):
            line.company_id._easycheckout_request(
                'DELETE', f'/api/v1/products/{line.easycheckout_id}'
            )
        # Removing the last product with VAT turns the VAT of the checkout off.
        checkouts = self.filtered('vat_rate').checkout_id.filtered('easycheckout_id')
        res = super().unlink()
        checkouts.exists()._easycheckout_push()
        return res

    # === ACTIONS === #

    def action_generate_variants(self):
        """ Add a variant for every combination of options that has none yet. """
        for line in self:
            groups = line.option_group_ids.filtered('option_ids')
            if not groups:
                raise UserError(self.env._("Add options first, e.g. a group Size with S, M and L."))
            existing = {frozenset(variant.option_ids.ids) for variant in line.variant_ids}
            combinations = [
                options for options in itertools.product(*(group.option_ids for group in groups))
                if frozenset(option.id for option in options) not in existing
            ]
            if combinations:
                line.write({'variant_ids': [fields.Command.create({
                    'option_ids': [fields.Command.set([option.id for option in options])],
                }) for options in combinations]})
        return True

    def action_add_license_keys(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Add License Keys"),
            'res_model': 'easycheckout.license.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_line_id': self.id},
        }

    def action_refresh_license_keys(self):
        for line in self.filtered('easycheckout_id'):
            data = line.company_id._easycheckout_request(
                'GET', f'/api/products/{line.easycheckout_id}/lizenzen'
            )
            super(EasyCheckoutCheckoutLine, line).write({
                'license_available': data.get('frei') or 0,
                'license_assigned': data.get('vergeben') or 0,
            })
        return True

    # === PUSH TO EASYCHECKOUT === #

    def _easycheckout_product_payload(self):
        self.ensure_one()
        return {
            'name': self.name,
            'description': self.description or '',
            'price': self.price,
            'isActive': self.is_active,
            'sortOrder': self.sequence,
            'vatRate': self.vat_rate,
            'productType': self.product_type,
            'categoryId': self.category_id.easycheckout_id or None,
            'recurringInterval': self.recurring_interval or None,
            'trackInventory': self.track_inventory,
            'inventoryCount': self.inventory_count if self.track_inventory else None,
            'maxPerCustomer': self.max_per_customer or None,
            'maxTotal': self.max_total or None,
            'pickupPrice': self.pickup_price or None,
            'deliveryPrice': self.delivery_price or None,
            'deliveryFee': self.delivery_fee or None,
        }

    def _easycheckout_push(self):
        """ Create the lines on easyCheckout with their image and options. """
        for line in self:
            if line.easycheckout_id:
                line._easycheckout_push_product(github=True)
                continue
            # Its category must exist on easyCheckout before the product can point to it.
            line.category_id.filtered(lambda c: not c.easycheckout_id)._easycheckout_push()
            response = line.company_id._easycheckout_request(
                'POST', f'/api/checkouts/{line.checkout_id.easycheckout_id}/products',
                json=line._easycheckout_product_payload(),
            )
            super(EasyCheckoutCheckoutLine, line).write({
                'easycheckout_id': response['product']['id'],
            })
            # Stock, inventory and the repository are only taken on an update.
            line._easycheckout_push_product(github=bool(line.github_repo))
            if line.image:
                line._easycheckout_push_image()
            if line.option_group_ids or line.custom_field_ids:
                line._easycheckout_push_options()

    def _easycheckout_push_product(self, github=False):
        for line in self:
            payload = line._easycheckout_product_payload()
            if github:
                # easyCheckout checks the repository against GitHub; only send it when it changed.
                payload['githubRepo'] = line.github_repo or ''
            line.category_id.filtered(lambda c: not c.easycheckout_id)._easycheckout_push()
            payload['categoryId'] = line.category_id.easycheckout_id or None
            line.company_id._easycheckout_request(
                'PUT', f'/api/products/{line.easycheckout_id}', json=payload
            )

    def _easycheckout_push_image(self):
        for line in self:
            endpoint = f'/api/products/{line.easycheckout_id}/image'
            if not line.image:
                line.company_id._easycheckout_request('DELETE', endpoint)
                continue
            # Odoo 20 keeps binary values as BinaryValue, older versions as base64.
            image = line.image
            content = image.content if hasattr(image, 'content') else base64.b64decode(image)
            mimetype = guess_mimetype(content)
            if mimetype not in ('image/jpeg', 'image/png', 'image/gif', 'image/webp'):
                raise UserError(self.env._("easyCheckout takes JPG, PNG, GIF or WebP images."))
            extension = mimetype.split('/')[1]
            line.company_id._easycheckout_request('POST', endpoint, files={
                'image': (f'product.{extension}', content, mimetype),
            })

    def _easycheckout_options_payload(self):
        self.ensure_one()
        groups = self.option_group_ids.filtered('option_ids')
        variants = []
        for variant in self.variant_ids:
            key = variant._easycheckout_key(groups)
            if key is None:
                raise UserError(self.env._(
                    "The variant %(variant)s of %(product)s needs exactly one option of every group.",
                    variant=variant.display_name, product=self.name,
                ))
            variants.append({
                'key': key,
                'sku': variant.sku or None,
                'inventoryCount': variant.inventory_count if variant.track_inventory else None,
                'isActive': variant.is_active,
            })
        return {
            'groups': [{
                'name': group.name,
                'options': [
                    {'label': option.name, 'priceModifier': option.price_modifier}
                    for option in group.option_ids
                ],
            } for group in groups],
            'variants': variants,
            'customFields': [{
                'label': field.name,
                'fieldType': field.field_type,
                'required': field.required,
                'options': field._easycheckout_choices(),
            } for field in self.custom_field_ids],
        }

    def _easycheckout_push_options(self):
        """ Replace options, variants and info fields of the products on easyCheckout. """
        for line in self:
            line.company_id._easycheckout_request(
                'PUT', f'/api/products/{line.easycheckout_id}/options',
                json=line._easycheckout_options_payload(),
            )

    # === PULL FROM EASYCHECKOUT === #

    @api.model
    def _easycheckout_values_from_remote(self, data, categories):
        """ Return the line values of a product of the easyCheckout dashboard API.

        :param dict data: The product.
        :param dict categories: The categories of the checkout, by their easyCheckout id.
        """
        values = {
            'name': data.get('name') or '-',
            'description': data.get('description') or False,
            'price': data.get('price') or 0.0,
            'vat_rate': data.get('vatRate') or 0.0,
            'product_type': data.get('productType') if data.get('productType')
            in dict(const.PRODUCT_TYPES) else 'physical',
            'sequence': data.get('sortOrder') or 0,
            'is_active': data.get('isActive', True) is not False,
            'category_id': categories[data['categoryId']].id
            if data.get('categoryId') in categories else False,
            'recurring_interval': data.get('recurringInterval') if data.get('recurringInterval')
            in dict(const.RECURRING_INTERVALS) else False,
            'track_inventory': bool(data.get('trackInventory')),
            'inventory_count': data.get('inventoryCount') or 0,
            'max_per_customer': data.get('maxPerCustomer') or 0,
            'max_total': data.get('maxTotal') or 0,
            'pickup_price': data.get('pickupPrice') or 0.0,
            'delivery_price': data.get('deliveryPrice') or 0.0,
            'delivery_fee': data.get('deliveryFee') or 0.0,
            'github_repo': data.get('githubRepo') or False,
        }
        image = data.get('imageUrl') or ''
        if image.startswith('data:') and ';base64,' in image:
            try:
                # Decoded once to drop invalid data; written as base64 text like the web client.
                values['image'] = base64.b64encode(
                    base64.b64decode(image.split(';base64,', 1)[1])
                ).decode()
            except (binascii.Error, ValueError):
                pass
        elif not image:
            values['image'] = False
        return values

    def _easycheckout_set_options_from_remote(self, data):
        """ Replace the options, variants and info fields with those of easyCheckout. """
        self.ensure_one()
        no_sync = self.with_context(easycheckout_no_sync=True)
        no_sync.option_group_ids.unlink()
        no_sync.custom_field_ids.unlink()
        no_sync.variant_ids.unlink()
        options_by_remote_id = {}
        for sequence, group in enumerate(data.get('optionGroups') or []):
            created = self.env['easycheckout.checkout.option.group'].create({
                'line_id': self.id,
                'name': group.get('name') or '-',
                'sequence': sequence,
                'option_ids': [fields.Command.create({
                    'name': option.get('label') or '-',
                    'price_modifier': option.get('priceModifier') or 0.0,
                    'sequence': index,
                }) for index, option in enumerate(group.get('options') or [])],
            })
            for option, remote in zip(created.option_ids, group.get('options') or []):
                options_by_remote_id[remote.get('id')] = option
        variants = []
        for variant in data.get('variants') or []:
            ids = [int(part) for part in str(variant.get('optionKey') or '').split('-') if part.isdigit()]
            options = [options_by_remote_id[i] for i in ids if i in options_by_remote_id]
            if not options or len(options) != len(ids):
                continue
            variants.append({
                'line_id': self.id,
                'option_ids': [fields.Command.set([option.id for option in options])],
                'sku': variant.get('sku') or False,
                'track_inventory': variant.get('inventoryCount') is not None,
                'inventory_count': variant.get('inventoryCount') or 0,
                'is_active': variant.get('isActive', True) is not False,
            })
        self.env['easycheckout.checkout.variant'].create(variants)
        custom_fields = []
        for sequence, field in enumerate(data.get('customFields') or []):
            choices = field.get('options') or []
            if isinstance(choices, str):
                try:
                    choices = json.loads(choices or '[]')
                except ValueError:
                    choices = []
            custom_fields.append({
                'line_id': self.id,
                'name': field.get('label') or '-',
                'field_type': 'checkbox' if field.get('fieldType') == 'checkbox' else 'text',
                'required': bool(field.get('required')),
                'choices': '\n'.join(str(choice) for choice in choices),
                'sequence': sequence,
            })
        self.env['easycheckout.checkout.custom.field'].create(custom_fields)


class EasyCheckoutCheckoutOptionGroup(models.Model):
    _name = 'easycheckout.checkout.option.group'
    _description = "easyCheckout Product Option Group"
    _order = 'sequence, id'

    line_id = fields.Many2one(
        comodel_name='easycheckout.checkout.line', required=True, ondelete='cascade', index=True
    )
    company_id = fields.Many2one(related='line_id.company_id', store=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True, help="e.g. Size")
    option_ids = fields.One2many(
        comodel_name='easycheckout.checkout.option', inverse_name='group_id', string="Choices",
        copy=True,
    )


class EasyCheckoutCheckoutOption(models.Model):
    _name = 'easycheckout.checkout.option'
    _description = "easyCheckout Product Option"
    _order = 'sequence, id'

    group_id = fields.Many2one(
        comodel_name='easycheckout.checkout.option.group', required=True, ondelete='cascade',
        index=True,
    )
    line_id = fields.Many2one(related='group_id.line_id', store=True)
    company_id = fields.Many2one(related='group_id.company_id', store=True)
    currency_id = fields.Many2one(related='line_id.currency_id')
    sequence = fields.Integer(default=10)
    name = fields.Char(string="Choice", required=True, help="e.g. M")
    price_modifier = fields.Monetary(string="Extra Charge")

    @api.depends('group_id.name', 'name')
    def _compute_display_name(self):
        for option in self:
            option.display_name = f"{option.group_id.name}: {option.name}"


class EasyCheckoutCheckoutVariant(models.Model):
    _name = 'easycheckout.checkout.variant'
    _description = "easyCheckout Product Variant"
    _order = 'id'

    line_id = fields.Many2one(
        comodel_name='easycheckout.checkout.line', required=True, ondelete='cascade', index=True
    )
    company_id = fields.Many2one(related='line_id.company_id', store=True)
    option_ids = fields.Many2many(
        comodel_name='easycheckout.checkout.option', string="Combination",
        domain="[('line_id', '=', line_id)]",
    )
    sku = fields.Char(string="SKU")
    track_inventory = fields.Boolean(string="Track Stock")
    inventory_count = fields.Integer(string="In Stock")
    is_active = fields.Boolean(string="Available", default=True)

    @api.depends('option_ids')
    def _compute_display_name(self):
        for variant in self:
            variant.display_name = " / ".join(variant.option_ids.mapped('name')) or "-"

    def _easycheckout_key(self, groups):
        """ Return the index of the chosen option in each group, or None if it is incomplete. """
        self.ensure_one()
        key = []
        for group in groups:
            chosen = self.option_ids & group.option_ids
            if len(chosen) != 1:
                return None
            key.append(list(group.option_ids).index(chosen))
        return key


class EasyCheckoutCheckoutCustomField(models.Model):
    _name = 'easycheckout.checkout.custom.field'
    _description = "easyCheckout Product Info Field"
    _order = 'sequence, id'

    line_id = fields.Many2one(
        comodel_name='easycheckout.checkout.line', required=True, ondelete='cascade', index=True
    )
    company_id = fields.Many2one(related='line_id.company_id', store=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string="Question", required=True, help="e.g. Allergies")
    field_type = fields.Selection(
        selection=const.CUSTOM_FIELD_TYPES, string="Type", required=True, default='text'
    )
    required = fields.Boolean()
    choices = fields.Text(help="One choice per line, for checkboxes.")

    @api.constrains('field_type', 'choices')
    def _check_choices(self):
        for field in self:
            if field.field_type == 'checkbox' and not field._easycheckout_choices():
                raise UserError(self.env._(
                    "The checkbox field %s needs at least one choice.", field.name
                ))

    def _easycheckout_choices(self):
        self.ensure_one()
        if self.field_type != 'checkbox':
            return []
        return [choice.strip() for choice in (self.choices or '').splitlines() if choice.strip()]

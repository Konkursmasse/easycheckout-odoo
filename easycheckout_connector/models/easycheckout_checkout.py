import json
import secrets
from urllib.parse import quote

from odoo.tools import urls

from odoo import api, fields, models
from odoo.exceptions import UserError

from odoo.addons.easycheckout_connector import const

# One2many fields whose records push themselves to easyCheckout.
SELF_SYNCED_FIELDS = {'line_ids', 'category_ids', 'ticket_ids'}


def _slugify(text):
    slug = ''.join(c if c.isalnum() else '-' for c in (text or '').lower())
    slug = '-'.join(part for part in slug.split('-') if part)
    return (slug or 'checkout')[:40]


class EasyCheckoutCheckout(models.Model):
    _name = 'easycheckout.checkout'
    _description = "easyCheckout Checkout"
    _order = 'name'
    _check_company_auto = True

    name = fields.Char(required=True)
    description = fields.Text()
    products_title = fields.Char(
        string="Products Heading", help="Heading above the products on the checkout page."
    )
    company_id = fields.Many2one(
        comodel_name='res.company', required=True, default=lambda self: self.env.company
    )
    # The currency of the easyCheckout account (CHF in Switzerland, EUR in DE/AT/FR/IT).
    currency_id = fields.Many2one(
        comodel_name='res.currency', required=True,
        default=lambda self: self.env.company._easycheckout_currency(),
        domain="[('name', 'in', ('CHF', 'EUR'))]",
    )
    currency_name = fields.Char(string="Currency Code", related='currency_id.name')
    currency_rate_missing = fields.Boolean(compute='_compute_currency_rate_missing')
    active = fields.Boolean(default=True)
    is_published = fields.Boolean(
        string="Online", default=True, help="Customers can open and pay the checkout page."
    )

    # Payment methods.
    pay_card = fields.Boolean(string="Card", default=True)
    pay_twint = fields.Boolean(
        string="TWINT", help="Only in Swiss francs.",
        default=lambda self: self.env.company._easycheckout_currency().name == 'CHF',
    )
    pay_apple_pay = fields.Boolean(string="Apple Pay")
    pay_google_pay = fields.Boolean(string="Google Pay")
    pay_klarna = fields.Boolean(string="Klarna")
    pay_sepa_debit = fields.Boolean(string="SEPA Direct Debit")
    pay_bancontact = fields.Boolean(string="Bancontact")
    pay_eps = fields.Boolean(string="EPS")
    pay_giropay = fields.Boolean(string="Giropay")
    pay_ideal = fields.Boolean(string="iDEAL")
    bank_transfer_enabled = fields.Boolean(
        string="Bank Transfer (Prepayment)",
        help="Customers order and pay to your bank account afterwards. Confirm the payment on "
             "the order.",
    )
    qr_payment_enabled = fields.Boolean(
        string="QR Bill", help="Customers get a Swiss QR bill. Confirm the payment on the order."
    )
    qr_payment_available = fields.Boolean(related='company_id.easycheckout_qr_available')

    vat_inclusive = fields.Boolean(
        string="Prices Include VAT", default=True,
        help="On: the product prices are what the customer pays. Off: the VAT is added on top "
             "of the prices at checkout.",
    )

    # Fulfillment.
    product_type = fields.Selection(
        selection=const.PRODUCT_TYPES, string="Kind of Checkout", required=True,
        default='digital',
    )
    pickup_enabled = fields.Boolean(string="Pickup", default=True)
    delivery_enabled = fields.Boolean(string="Delivery")
    category_selection = fields.Selection(
        selection=const.CATEGORY_SELECTION, string="Products per Category", required=True,
        default='multiple',
    )

    success_url = fields.Char(string="Thank-You Page", help="Where customers land after paying.")
    cancel_url = fields.Char(string="Cancel Page", help="Where customers land when they cancel.")

    # Design of the checkout page.
    # Defaults as easyCheckout gives them; a checkout created through the API has none.
    design_primary_color = fields.Char(
        string="Accent Color", default=const.DESIGN_DEFAULTS['primaryColor']
    )
    design_text_color = fields.Char(
        string="Text Color", default=const.DESIGN_DEFAULTS['textColor']
    )
    design_background_color = fields.Char(
        string="Background Color", default=const.DESIGN_DEFAULTS['backgroundColor']
    )
    design_button_color = fields.Char(
        string="Button Color", default=const.DESIGN_DEFAULTS['buttonColor']
    )
    design_button_text_color = fields.Char(
        string="Button Text Color", default=const.DESIGN_DEFAULTS['buttonTextColor']
    )
    design_border_radius = fields.Integer(
        string="Corner Radius (px)", default=const.DESIGN_DEFAULTS['borderRadius']
    )
    design_logo_url = fields.Char(string="Logo URL")
    # Design settings Odoo has no field for; kept so that saving in Odoo does not drop them.
    design_extra = fields.Json(copy=False)

    category_ids = fields.One2many(
        comodel_name='easycheckout.checkout.category', inverse_name='checkout_id',
        string="Categories", copy=True,
    )
    line_ids = fields.One2many(
        comodel_name='easycheckout.checkout.line', inverse_name='checkout_id', string="Products",
        copy=True,
    )
    ticket_ids = fields.One2many(
        comodel_name='easycheckout.ticket', inverse_name='checkout_id', string="Tickets"
    )
    ticket_count = fields.Integer(compute='_compute_ticket_count')
    easycheckout_id = fields.Integer(string="easyCheckout ID", copy=False, readonly=True)
    slug = fields.Char(copy=False, readonly=True)
    url = fields.Char(string="Checkout Link", compute='_compute_url')
    qr_url = fields.Char(string="QR Code", compute='_compute_url')
    order_ids = fields.One2many(
        comodel_name='easycheckout.order', inverse_name='checkout_id', string="Orders"
    )
    order_count = fields.Integer(compute='_compute_order_count')
    amount_sold = fields.Monetary(string="Sold", compute='_compute_order_count')

    _easycheckout_id_unique = models.Constraint(
        'unique(company_id, easycheckout_id)',
        "This easyCheckout checkout is already linked.",
    )

    @api.depends('slug', 'company_id')
    def _compute_url(self):
        for checkout in self:
            if not checkout.slug:
                checkout.url = checkout.qr_url = False
                continue
            base_url = (
                checkout.company_id.sudo().easycheckout_api_url or const.DEFAULT_API_URL
            ).rstrip('/') + '/'
            checkout.url = urls.urljoin(base_url, f'c/{checkout.slug}')
            checkout.qr_url = '/report/barcode/QR/%s?width=300&height=300' % quote(
                checkout.url, safe=''
            )

    @api.depends('order_ids.state', 'order_ids.amount_total')
    def _compute_order_count(self):
        for checkout in self:
            orders = checkout.order_ids.filtered(lambda o: o.state not in ('error', 'waiting'))
            checkout.order_count = len(checkout.order_ids)
            checkout.amount_sold = sum(orders.mapped('amount_total'))

    @api.depends('ticket_ids')
    def _compute_ticket_count(self):
        for checkout in self:
            checkout.ticket_count = len(checkout.ticket_ids)

    @api.depends('currency_id', 'company_id')
    def _compute_currency_rate_missing(self):
        Rate = self.env['res.currency.rate'].sudo()
        for checkout in self:
            company = checkout.company_id
            checkout.currency_rate_missing = bool(
                checkout.currency_id and checkout.currency_id != company.currency_id
                and not Rate.search_count([
                    ('currency_id', '=', checkout.currency_id.id),
                    ('company_id', 'in', [False, *company.parent_ids.ids]),
                ], limit=1)
            )

    @api.onchange('currency_id')
    def _onchange_currency_id(self):
        if self.currency_id and self.currency_id.name != 'CHF':
            self.pay_twint = False

    # === CRUD === #

    @api.model_create_multi
    def create(self, vals_list):
        checkouts = super().create(vals_list)
        checkouts._easycheckout_activate_currency()
        if not self.env.context.get('easycheckout_no_sync'):
            checkouts._easycheckout_push()
        return checkouts

    def write(self, vals):
        # Products of the old kind follow a new kind of checkout: easyCheckout decides per product
        # (e.g. tickets are only issued for products of the kind "tickets"), so a checkout switched
        # to tickets with products left on "digital" sold without issuing a ticket. Products set
        # to another kind on purpose keep it. Not when loading from easyCheckout: it is the truth.
        old_kinds = {}
        if 'product_type' in vals and not self.env.context.get('easycheckout_no_sync'):
            old_kinds = {
                checkout: checkout.product_type for checkout in self
                if checkout.product_type != vals['product_type']
            }
        res = super().write(vals)
        if 'currency_id' in vals:
            self._easycheckout_activate_currency()
        # Products and categories send their own changes (and the checkout too when its VAT
        # follows them): saving only those must not send the whole checkout once more. Each
        # request to easyCheckout takes seconds, so this is felt on every save.
        if not self.env.context.get('easycheckout_no_sync') and vals.keys() - SELF_SYNCED_FIELDS:
            self._easycheckout_push()
        for checkout, old_kind in old_kinds.items():
            # After the write: a line changed in the same save keeps its new kind. Writing the
            # lines sends each changed product to easyCheckout.
            checkout.line_ids.filtered(lambda line: line.product_type == old_kind).write({
                'product_type': checkout.product_type,
            })
        return res

    def unlink(self):
        # Check the rights before anything is deleted on easyCheckout.
        self.check_access('unlink')
        if not self.env.context.get('easycheckout_no_sync'):
            for checkout in self.filtered('easycheckout_id'):
                checkout.company_id._easycheckout_request(
                    'DELETE', f'/api/v1/checkouts/{checkout.easycheckout_id}'
                )
        return super().unlink()

    # === ACTIONS === #

    def action_open_checkout(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': self.url, 'target': 'new'}

    def action_view_orders(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'easycheckout_connector.action_easycheckout_order'
        )
        action['domain'] = [('checkout_id', '=', self.id)]
        return action

    def action_view_tickets(self):
        self.ensure_one()
        self._easycheckout_pull_tickets()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'easycheckout_connector.action_easycheckout_ticket'
        )
        action['domain'] = [('checkout_id', '=', self.id)]
        return action

    def action_reload_from_easycheckout(self):
        """ Replace the Odoo values with the ones of easyCheckout, e.g. after editing there. """
        for checkout in self.filtered('easycheckout_id'):
            checkout._easycheckout_pull()

    @api.model
    def action_import_from_easycheckout(self):
        """ Link the checkouts that already exist on easyCheckout. """
        company = self.env.company
        response = company._easycheckout_request('GET', '/api/v1/checkouts', params={'limit': 100})
        Checkout = self.with_context(easycheckout_no_sync=True)
        for data in response.get('data') or []:
            if self.search_count([
                ('company_id', '=', company.id), ('easycheckout_id', '=', data['id']),
                ('active', 'in', (True, False)),
            ]):
                continue
            checkout = Checkout.create({
                'name': data['name'],
                'company_id': company.id,
                'easycheckout_id': data['id'],
                'slug': data['slug'],
            })
            checkout._easycheckout_pull()
        return self.env['ir.actions.act_window']._for_xml_id(
            'easycheckout_connector.action_easycheckout_checkout'
        )

    # === PUSH TO EASYCHECKOUT === #

    def _easycheckout_activate_currency(self):
        """ Activate the currency of the checkouts: Odoo keeps foreign currencies inactive. """
        self.currency_id.filtered(lambda c: not c.active).sudo().active = True

    def _easycheckout_payment_methods(self):
        self.ensure_one()
        return [
            code for code, field in const.PAYMENT_METHOD_FIELDS.items()
            if self[field] and (
                self.currency_id.name == 'CHF' or code not in const.CHF_ONLY_PAYMENT_METHODS
            )
        ]

    def _easycheckout_main_vat_rate(self):
        """ Return the VAT rate of the checkout: the most common rate above 0 of its products,
        the highest one on a tie.

        easyCheckout applies it to amounts without a product of their own (e.g. a free amount at
        the till) and names it on the invoice, so a product without VAT listed first must not
        make it 0 while the checkout charges VAT.
        """
        self.ensure_one()
        rates = [rate for rate in self.line_ids.mapped('vat_rate') if rate]
        if not rates:
            return 0.0
        return max(set(rates), key=lambda rate: (rates.count(rate), rate))

    def _easycheckout_payload(self):
        """ Return the checkout in the format of the easyCheckout dashboard API. """
        self.ensure_one()
        methods = self._easycheckout_payment_methods()
        if not methods and not (self.bank_transfer_enabled or self.qr_payment_enabled):
            raise UserError(self.env._("Choose at least one payment method."))
        if self.qr_payment_enabled and not self.company_id.easycheckout_qr_available:
            raise UserError(self.env._(
                "The QR bill needs a Swiss or Liechtenstein IBAN. Enter it in the easyCheckout "
                "dashboard or turn the QR bill off."
            ))
        rates = self.line_ids.mapped('vat_rate')
        design = dict(self.design_extra or {})
        for key, field in const.DESIGN_FIELDS.items():
            if self[field]:
                design[key] = self[field]
            elif key in const.DESIGN_DEFAULTS and key != 'borderRadius':
                # An emptied color must not leave the checkout page without one (white on white).
                design[key] = const.DESIGN_DEFAULTS[key]
            else:
                design.pop(key, None)
        return {
            'name': self.name,
            'description': self.description or None,
            'productsTitle': self.products_title or None,
            'isActive': self.is_published and self.active,
            'currency': self.currency_id.name,
            'paymentMethods': methods,
            'bankTransferEnabled': self.bank_transfer_enabled,
            'qrPaymentEnabled': self.qr_payment_enabled,
            'vatEnabled': any(rates),
            'vatRate': self._easycheckout_main_vat_rate(),
            'vatInclusive': self.vat_inclusive,
            'productType': self.product_type,
            'pickupEnabled': self.pickup_enabled,
            'deliveryEnabled': self.delivery_enabled,
            'categorySelection': self.category_selection,
            'successUrl': self.success_url or None,
            'cancelUrl': self.cancel_url or None,
            'design': design,
        }

    def _easycheckout_push(self):
        """ Create or update the checkouts, their categories and products on easyCheckout. """
        for checkout in self:
            company = checkout.company_id
            if not company._easycheckout_is_connected():
                raise UserError(self.env._("Connect Odoo with easyCheckout first."))
            payload = checkout._easycheckout_payload()
            if not checkout.easycheckout_id:
                data = checkout._easycheckout_create_remote(payload)
                super(EasyCheckoutCheckout, checkout).write({
                    'easycheckout_id': data['id'], 'slug': data['slug'],
                })
            company._easycheckout_request(
                'PUT', f'/api/checkouts/{checkout.easycheckout_id}', json=payload
            )
            # Linked records push their own changes; only new ones are left to create.
            checkout.category_ids.filtered(lambda c: not c.easycheckout_id)._easycheckout_push()
            checkout.line_ids.filtered(lambda line: not line.easycheckout_id)._easycheckout_push()

    def _easycheckout_create_remote(self, payload):
        """ Create the checkout on easyCheckout under a free slug. """
        self.ensure_one()
        base = _slugify(self.name)
        create_payload = {
            'name': payload['name'],
            'currency': payload['currency'],
            'payment_methods': payload['paymentMethods'] or ['card'],
        }
        for _attempt in range(3):
            slug = f'{base}-{secrets.token_hex(2)}'
            try:
                response = self.company_id._easycheckout_request(
                    'POST', '/api/v1/checkouts', json={**create_payload, 'slug': slug}
                )
            except UserError as error:
                if 'slug' in str(error).lower():
                    continue  # Taken by another merchant: try another suffix.
                raise
            return response['data']
        raise UserError(self.env._("easyCheckout found no free address for this checkout."))

    # === PULL FROM EASYCHECKOUT === #

    def _easycheckout_pull(self):
        """ Load the checkout with its categories, products and options from easyCheckout. """
        self.ensure_one()
        company = self.company_id
        data = company._easycheckout_request(
            'GET', f'/api/checkouts/{self.easycheckout_id}'
        ).get('checkout') or {}
        no_sync = self.with_context(easycheckout_no_sync=True)
        no_sync.write(self._easycheckout_values_from_remote(data))

        Category = self.env['easycheckout.checkout.category'].with_context(easycheckout_no_sync=True)
        categories = {}
        for sequence, remote in enumerate(data.get('categories') or []):
            category = self.category_ids.filtered(lambda c: c.easycheckout_id == remote['id'])
            values = {
                'name': remote.get('name') or '-',
                'description': remote.get('description'),
                'single_product': bool(remote.get('singleProduct')),
                'allow_quantity': remote.get('allowQuantity') is not False,
                'sequence': remote.get('sortOrder', sequence),
            }
            if category:
                category.write(values)
            else:
                category = Category.create({
                    **values, 'checkout_id': self.id, 'easycheckout_id': remote['id'],
                })
            categories[remote['id']] = category
        (self.category_ids - Category.browse([c.id for c in categories.values()])).with_context(
            easycheckout_no_sync=True
        ).unlink()

        Line = self.env['easycheckout.checkout.line'].with_context(easycheckout_no_sync=True)
        kept = Line
        for remote in data.get('products') or []:
            line = self.line_ids.filtered(lambda l: l.easycheckout_id == remote['id'])
            values = Line._easycheckout_values_from_remote(remote, categories)
            if line:
                line.write(values)
            else:
                line = Line.create({**values, 'checkout_id': self.id, 'easycheckout_id': remote['id']})
            line._easycheckout_set_options_from_remote(remote)
            kept |= line
        (self.line_ids - kept).with_context(easycheckout_no_sync=True).unlink()

    @api.model
    def _easycheckout_values_from_remote(self, data):
        company = self.company_id[:1] or self.env.company
        currency = company._easycheckout_find_currency(data.get('currency'))
        methods = data.get('paymentMethods') or []
        if isinstance(methods, str):
            methods = json.loads(methods)
        design = data.get('design') or {}
        if isinstance(design, str):
            design = json.loads(design or '{}')
        values = {
            'name': data.get('name') or self.name,
            'description': data.get('description'),
            'products_title': data.get('productsTitle'),
            'is_published': data.get('isActive', True),
            'bank_transfer_enabled': bool(data.get('bankTransferEnabled')),
            'qr_payment_enabled': bool(data.get('qrPaymentEnabled')),
            'vat_inclusive': data.get('vatInclusive') is not False,
            'product_type': data.get('productType') if data.get('productType')
            in dict(const.PRODUCT_TYPES) else 'physical',
            'pickup_enabled': data.get('pickupEnabled', True) is not False,
            'delivery_enabled': bool(data.get('deliveryEnabled')),
            'category_selection': data.get('categorySelection') if data.get('categorySelection')
            in dict(const.CATEGORY_SELECTION) else 'multiple',
            'success_url': data.get('successUrl'),
            'cancel_url': data.get('cancelUrl'),
            'design_extra': {k: v for k, v in design.items() if k not in const.DESIGN_FIELDS},
        }
        if currency:
            values['currency_id'] = currency.id
        if data.get('slug'):
            values['slug'] = data['slug']
        for code, field in const.PAYMENT_METHOD_FIELDS.items():
            values[field] = code in methods
        for key, field in const.DESIGN_FIELDS.items():
            value = design.get(key)
            if field == 'design_border_radius':
                try:
                    value = int(value) if value not in (None, '') else None
                except (TypeError, ValueError):
                    value = None
                values[field] = const.DESIGN_DEFAULTS[key] if value is None else value
                continue
            values[field] = value or const.DESIGN_DEFAULTS.get(key) or False
        return values

    def _easycheckout_pull_tickets(self):
        """ Replace the tickets of the checkout with the current list of easyCheckout. """
        self.ensure_one()
        if not self.easycheckout_id:
            return
        response = self.company_id._easycheckout_request(
            'GET', f'/api/events/{self.easycheckout_id}/tickets'
        )
        Ticket = self.env['easycheckout.ticket'].sudo()
        Ticket.search([('checkout_id', '=', self.id)]).unlink()
        Ticket.create([{
            'checkout_id': self.id,
            'code': row.get('codeLesbar') or row.get('code'),
            'event_name': row.get('kategorie'),
            'guest_name': row.get('gast'),
            'email': row.get('email'),
            'phone': row.get('telefon'),
            'seats': row.get('plaetze') or 1,
            'admitted': row.get('eingelassen') or 0,
            'is_paid': bool(row.get('bezahlt')),
            'order_number': row.get('bestellnummer'),
        } for row in response.get('gaeste') or []])



class EasyCheckoutCheckoutCategory(models.Model):
    _name = 'easycheckout.checkout.category'
    _description = "easyCheckout Checkout Category"
    _order = 'sequence, id'

    checkout_id = fields.Many2one(
        comodel_name='easycheckout.checkout', required=True, ondelete='cascade', index=True
    )
    company_id = fields.Many2one(related='checkout_id.company_id', store=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True)
    description = fields.Char()
    single_product = fields.Boolean(
        string="Only One Product", help="Customers choose one product of this category."
    )
    allow_quantity = fields.Boolean(
        string="Quantity", default=True, help="Customers may order more than one piece."
    )
    easycheckout_id = fields.Integer(string="easyCheckout ID", copy=False, readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        categories = super().create(vals_list)
        if not self.env.context.get('easycheckout_no_sync'):
            categories.filtered('checkout_id.easycheckout_id')._easycheckout_push()
        return categories

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('easycheckout_no_sync'):
            self.filtered('checkout_id.easycheckout_id')._easycheckout_push()
        return res

    def unlink(self):
        self.check_access('unlink')
        if not self.env.context.get('easycheckout_no_sync'):
            for category in self.filtered('easycheckout_id'):
                category.company_id._easycheckout_request(
                    'DELETE', f'/api/categories/{category.easycheckout_id}'
                )
        return super().unlink()

    def _easycheckout_push(self):
        for category in self:
            company = category.company_id
            payload = {
                'name': category.name,
                'description': category.description or None,
                'singleProduct': category.single_product,
                'allowQuantity': category.allow_quantity,
                'sortOrder': category.sequence,
            }
            if category.easycheckout_id:
                company._easycheckout_request(
                    'PUT', f'/api/categories/{category.easycheckout_id}', json=payload
                )
            else:
                response = company._easycheckout_request(
                    'POST', f'/api/checkouts/{category.checkout_id.easycheckout_id}/categories',
                    json=payload,
                )
                super(EasyCheckoutCheckoutCategory, category).write({
                    'easycheckout_id': response['category']['id'],
                })


class EasyCheckoutTicket(models.Model):
    _name = 'easycheckout.ticket'
    _description = "easyCheckout Ticket"
    _order = 'id'

    checkout_id = fields.Many2one(
        comodel_name='easycheckout.checkout', required=True, ondelete='cascade', index=True
    )
    company_id = fields.Many2one(related='checkout_id.company_id', store=True)
    code = fields.Char(readonly=True)
    event_name = fields.Char(string="Ticket", readonly=True)
    guest_name = fields.Char(string="Guest", readonly=True)
    email = fields.Char(readonly=True)
    phone = fields.Char(readonly=True)
    seats = fields.Integer(readonly=True)
    admitted = fields.Integer(readonly=True)
    is_paid = fields.Boolean(string="Paid", readonly=True)
    order_number = fields.Char(string="Order", readonly=True)

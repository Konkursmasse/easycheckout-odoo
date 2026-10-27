import secrets
from urllib.parse import quote

from odoo.tools import urls

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_round

from odoo.addons.easycheckout_connector import const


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
    company_id = fields.Many2one(
        comodel_name='res.company', required=True, default=lambda self: self.env.company
    )
    currency_id = fields.Many2one(
        comodel_name='res.currency', required=True,
        default=lambda self: self.env.company.currency_id,
        domain="[('name', 'in', ('CHF', 'EUR'))]",
    )
    active = fields.Boolean(default=True)
    is_published = fields.Boolean(
        string="Online", default=True, help="Customers can open and pay the checkout page."
    )
    pay_card = fields.Boolean(string="Card", default=True)
    pay_twint = fields.Boolean(string="TWINT", default=True)
    success_url = fields.Char(string="Thank-You Page", help="Where customers land after paying.")
    line_ids = fields.One2many(
        comodel_name='easycheckout.checkout.line', inverse_name='checkout_id', string="Products",
        copy=True,
    )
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
            orders = checkout.order_ids.filtered(lambda o: o.state != 'error')
            checkout.order_count = len(orders)
            checkout.amount_sold = sum(orders.mapped('amount_total'))

    # === CRUD === #

    @api.model_create_multi
    def create(self, vals_list):
        checkouts = super().create(vals_list)
        if not self.env.context.get('easycheckout_no_sync'):
            checkouts._easycheckout_push()
        return checkouts

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('easycheckout_no_sync'):
            self._easycheckout_push()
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
            currency = self.env['res.currency'].search(
                [('name', '=', data.get('currency') or 'CHF')], limit=1
            )
            methods = data.get('payment_methods') or ['card']
            checkout = Checkout.create({
                'name': data['name'],
                'description': data.get('description'),
                'company_id': company.id,
                'currency_id': (currency or company.currency_id).id,
                'is_published': data.get('is_active', True),
                'pay_card': 'card' in methods,
                'pay_twint': 'twint' in methods,
                'success_url': data.get('success_url'),
                'easycheckout_id': data['id'],
                'slug': data['slug'],
            })
            products = company._easycheckout_request(
                'GET', '/api/v1/products', params={'checkout_id': data['id'], 'limit': 100}
            )
            default_rate = (data.get('vat') or {}).get('rate') or 0.0
            for product in products.get('data') or []:
                self.env['easycheckout.checkout.line'].with_context(
                    easycheckout_no_sync=True
                ).create({
                    'checkout_id': checkout.id,
                    'name': product['name'],
                    'description': product.get('description'),
                    'price': product.get('price') or 0.0,
                    'vat_rate': product.get('vat_rate') if product.get('vat_rate') is not None
                    else default_rate,
                    'product_type': product.get('product_type') if product.get('product_type')
                    in dict(const.PRODUCT_TYPES) else 'physical',
                    'easycheckout_id': product['id'],
                })
        return self.env['ir.actions.act_window']._for_xml_id(
            'easycheckout_connector.action_easycheckout_checkout'
        )

    # === BUSINESS METHODS === #

    def _easycheckout_payload(self):
        self.ensure_one()
        methods = [code for code, field in (('card', 'pay_card'), ('twint', 'pay_twint'))
                   if self[field]]
        if not methods:
            raise UserError(self.env._("Choose at least one payment method."))
        rates = self.line_ids.mapped('vat_rate')
        rate = rates[0] if rates else 0.0
        return {
            'name': self.name,
            'description': self.description or None,
            'is_active': self.is_published and self.active,
            'currency': self.currency_id.name,
            'payment_methods': methods,
            # Prices in Odoo are entered as the price the customer pays.
            'vat': {'enabled': any(rates), 'rate': rate, 'inclusive': True},
            'success_url': self.success_url or None,
        }

    def _easycheckout_push(self):
        """ Create or update the checkouts and their products on easyCheckout. """
        for checkout in self:
            company = checkout.company_id
            if not company._easycheckout_is_connected():
                raise UserError(self.env._("Connect Odoo with easyCheckout first."))
            payload = checkout._easycheckout_payload()
            if checkout.easycheckout_id:
                company._easycheckout_request(
                    'PUT', f'/api/v1/checkouts/{checkout.easycheckout_id}', json=payload
                )
            else:
                data = checkout._easycheckout_create_remote(payload)
                super(EasyCheckoutCheckout, checkout).write({
                    'easycheckout_id': data['id'], 'slug': data['slug'],
                })
            # Linked lines push their own changes; only new ones are left to create.
            checkout.line_ids.filtered(lambda line: not line.easycheckout_id)._easycheckout_push()

    def _easycheckout_create_remote(self, payload):
        """ Create the checkout on easyCheckout under a free slug. """
        self.ensure_one()
        base = _slugify(self.name)
        for _attempt in range(3):
            slug = f'{base}-{secrets.token_hex(2)}'
            try:
                response = self.company_id._easycheckout_request(
                    'POST', '/api/v1/checkouts', json={**payload, 'slug': slug}
                )
            except UserError as error:
                if 'slug' in str(error).lower():
                    continue  # Taken by another merchant: try another suffix.
                raise
            return response['data']
        raise UserError(self.env._("easyCheckout found no free address for this checkout."))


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
    # Not required at database level: the values of a linked product are computed after the row
    # is inserted. The form asks for them; `_check_name` guards the name.
    name = fields.Char(compute='_compute_from_product', store=True, readonly=False)
    description = fields.Text()
    price = fields.Monetary(
        string="Price", compute='_compute_from_product', store=True,
        readonly=False, help="The price the customer pays, VAT included.",
    )
    vat_rate = fields.Float(
        string="VAT %", digits=(5, 2), compute='_compute_from_product', store=True, readonly=False
    )
    product_type = fields.Selection(
        selection=const.PRODUCT_TYPES, default='digital',
        compute='_compute_from_product', store=True, readonly=False,
    )
    easycheckout_id = fields.Integer(string="easyCheckout ID", copy=False, readonly=True)

    @api.constrains('name')
    def _check_name(self):
        for line in self:
            if not line.name:
                raise UserError(self.env._("Every checkout product needs a name."))

    @api.depends('product_id')
    def _compute_from_product(self):
        for line in self:
            product = line.product_id
            if not product:
                line.name = line.name or False
                line.price = line.price or 0.0
                line.vat_rate = line.vat_rate or 0.0
                line.product_type = line.product_type or 'digital'
                continue
            taxes = product.taxes_id.filtered(
                lambda t: t.company_id == line.checkout_id.company_id and t.amount_type == 'percent'
            )[:1]
            price = product.lst_price
            if taxes and not taxes.price_include:
                price = price * (1 + taxes.amount / 100)
            line.name = product.display_name
            line.price = float_round(price, precision_digits=2)
            line.vat_rate = taxes.amount if taxes else 0.0
            line.product_type = 'digital' if product.type == 'service' else 'physical'

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if not self.env.context.get('easycheckout_no_sync'):
            lines.filtered('checkout_id.easycheckout_id')._easycheckout_push()
        return lines

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('easycheckout_no_sync'):
            self.filtered('checkout_id.easycheckout_id')._easycheckout_push()
        return res

    def unlink(self):
        # Check the rights before anything is deleted on easyCheckout.
        self.check_access('unlink')
        if not self.env.context.get('easycheckout_no_sync'):
            for line in self.filtered('easycheckout_id'):
                line.company_id._easycheckout_request(
                    'DELETE', f'/api/v1/products/{line.easycheckout_id}'
                )
        return super().unlink()

    def _easycheckout_push(self):
        for line in self:
            company = line.company_id
            payload = {
                'name': line.name,
                'description': line.description or None,
                'price': line.price,
                'vat_rate': line.vat_rate,
                'product_type': line.product_type,
                'sort_order': line.sequence,
            }
            if line.easycheckout_id:
                company._easycheckout_request(
                    'PUT', f'/api/v1/products/{line.easycheckout_id}', json=payload
                )
            else:
                response = company._easycheckout_request(
                    'POST', '/api/v1/products',
                    json={**payload, 'checkout_id': line.checkout_id.easycheckout_id},
                )
                super(EasyCheckoutCheckoutLine, line).write({
                    'easycheckout_id': response['data']['id'],
                })

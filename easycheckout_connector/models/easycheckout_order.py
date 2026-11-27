import logging

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command
from odoo.tools import email_normalize, float_compare, float_is_zero, float_round

from odoo.addons.easycheckout_connector import const


_logger = logging.getLogger(__name__)


def _parse_datetime(value):
    """ Parse an ISO datetime of the API (`2026-10-27T16:28:54.316Z`) into a naive UTC datetime. """
    if not value:
        return False
    return fields.Datetime.to_datetime(value.replace('T', ' ')[:19])


class EasyCheckoutOrder(models.Model):
    _name = 'easycheckout.order'
    _description = "easyCheckout Order"
    _order = 'ordered_at desc, id desc'

    name = fields.Char(string="Order", required=True, readonly=True)
    easycheckout_id = fields.Integer(string="easyCheckout ID", required=True, readonly=True)
    company_id = fields.Many2one(comodel_name='res.company', required=True, readonly=True)
    checkout_id = fields.Many2one(comodel_name='easycheckout.checkout', readonly=True)
    partner_id = fields.Many2one(
        comodel_name='res.partner', string="Contact", readonly=True,
        help="The Odoo contact of the invoice, found by e-mail address when the order is booked.",
    )
    customer_name = fields.Char(string="Customer", readonly=True)
    customer_email = fields.Char(string="Customer E-mail", readonly=True)
    currency_id = fields.Many2one(comodel_name='res.currency', required=True, readonly=True)
    amount_total = fields.Monetary(string="Total", readonly=True)
    amount_refunded = fields.Monetary(string="Refunded", readonly=True)
    ordered_at = fields.Datetime(string="Ordered On", readonly=True)
    paid_at = fields.Datetime(
        string="Paid On", readonly=True, help="Empty while the order waits for the payment.",
    )
    payment_method = fields.Char(readonly=True)
    vat_basis = fields.Selection(
        selection=[('included', "VAT Included"), ('excluded', "VAT Added")],
        string="Item Prices", readonly=True,
        help="As easyCheckout recorded it with the order. Empty for older orders: the setting "
             "of the checkout applies then.",
    )
    status = fields.Selection(
        selection=[
            ('pending_transfer', "Awaiting Bank Transfer"),
            ('pending_qr', "Awaiting QR Bill Payment"),
            ('paid', "Paid"),
            ('partially_refunded', "Partially Refunded"),
            ('refunded', "Refunded"),
        ], default='paid', readonly=True,
    )
    state = fields.Selection(
        selection=[('waiting', "Waiting for Payment"), ('booked', "Booked"), ('error', "Not Booked")],
        default='booked', readonly=True,
    )
    error_message = fields.Text(readonly=True)
    invoice_id = fields.Many2one(comodel_name='account.move', string="Invoice", readonly=True)
    credit_note_ids = fields.Many2many(
        comodel_name='account.move', relation='easycheckout_order_credit_note_rel',
        string="Credit Notes", readonly=True,
    )
    payout_id = fields.Many2one(comodel_name='easycheckout.payout', string="Payout", readonly=True)

    _sql_constraints = [(
        'easycheckout_id_unique', 'unique(company_id, easycheckout_id)',
        "This easyCheckout order is already imported.",
    )]

    # === ACTIONS === #

    def action_mark_paid(self):
        """ Confirm that the bank transfer or QR bill of the customer has arrived. """
        # Checked before easyCheckout is told: the method can be called by anyone who reads orders.
        self.check_access('write')
        for order in self.filtered(lambda o: o.state == 'waiting'):
            company = order.company_id
            company._easycheckout_request('POST', f'/api/orders/{order.easycheckout_id}/mark-paid')
            order._easycheckout_import(company, order.easycheckout_id)
        return True

    def action_refund(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Refund %s", self.name),
            'res_model': 'easycheckout.refund.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_order_id': self.id},
        }

    def action_retry(self):
        """ Book the orders that failed again, with the current data of easyCheckout. """
        for order in self.filtered(lambda o: o.state == 'error'):
            data = order.company_id._easycheckout_request(
                'GET', f'/api/v1/orders/{order.easycheckout_id}'
            )['data']
            order._easycheckout_book(data)

    # === IMPORT === #

    @api.model
    def _easycheckout_import(self, company, order_id, data=None):
        """ Import an easyCheckout order and book it once it is paid.

        Orders paid by bank transfer or QR bill are kept as waiting until the merchant confirms
        the payment; they are booked when they are paid.

        :param res.company company: The company the order belongs to.
        :param int order_id: The id of the order on easyCheckout.
        :param dict data: The order as returned by the API; fetched when not given.
        :return: The order.
        :rtype: easycheckout.order
        """
        order = self.search([
            ('company_id', '=', company.id), ('easycheckout_id', '=', order_id),
        ], limit=1)
        if order and order.state != 'waiting':
            return order
        if data is None:
            data = company._easycheckout_request('GET', f'/api/v1/orders/{order_id}')['data']
        status = data.get('payment_status')
        if order:
            if status in const.PAID_STATUSES:
                order.write({
                    'status': 'paid',  # Refunds are booked when they are reported.
                    'paid_at': _parse_datetime(data.get('paid_at')) or fields.Datetime.now(),
                })
                order._easycheckout_book(data)
            return order
        if status not in const.PAID_STATUSES + const.WAITING_STATUSES:
            return self  # Not paid and not waiting for a transfer: nothing to book.
        currency = company._easycheckout_find_currency(data.get('currency'))
        checkout = self.env['easycheckout.checkout'].with_context(active_test=False).search([
            ('company_id', '=', company.id), ('easycheckout_id', '=', data.get('checkout_id')),
        ], limit=1) if data.get('checkout_id') else self.env['easycheckout.checkout']
        order = self.create({
            'name': data.get('order_number') or str(order_id),
            'easycheckout_id': order_id,
            'company_id': company.id,
            'checkout_id': checkout.id,
            'currency_id': currency.id,
            'amount_total': data.get('total') or 0.0,
            'ordered_at': _parse_datetime(data.get('created_at') or data.get('paid_at')),
            # A waiting order is not paid yet: its date is set when the payment arrives.
            'paid_at': False if status in const.WAITING_STATUSES
            else _parse_datetime(data.get('paid_at') or data.get('created_at')),
            'payment_method': data.get('payment_method'),
            # Known before a contact exists: a waiting order is booked only once it is paid.
            'customer_name': (data.get('customer') or {}).get('name') or False,
            'customer_email': (data.get('customer') or {}).get('email') or False,
            'status': status if status in const.WAITING_STATUSES else 'paid',
            'state': 'waiting' if status in const.WAITING_STATUSES else 'booked',
        })
        if status in const.PAID_STATUSES:
            order._easycheckout_book(data)
        return order

    def _easycheckout_book(self, data):
        """ Book the invoice and the payment of the order; keep the error on failure. """
        self.ensure_one()
        inclusive = data.get('vat_inclusive', data.get('vatInclusive'))
        if isinstance(inclusive, bool):
            self.vat_basis = 'included' if inclusive else 'excluded'
        try:
            with self.env.cr.savepoint():
                self._easycheckout_book_invoice(data)
            self.write({'state': 'booked', 'error_message': False})
        except (UserError, ValueError) as error:
            _logger.warning("Could not book easyCheckout order %s: %s", self.name, error)
            self.write({'state': 'error', 'error_message': str(error)})

    def _easycheckout_book_invoice(self, data):
        self.ensure_one()
        company = self.company_id
        if not company.easycheckout_journal_id:
            raise UserError(self.env._("The easyCheckout journal is not set up."))
        company._easycheckout_check_currency(self.currency_id)
        partner = self._easycheckout_find_partner(data.get('customer') or {})
        invoice = self.env['account.move'].with_company(company).create({
            'move_type': 'out_invoice',
            'partner_id': partner.id,
            'currency_id': self.currency_id.id,
            'invoice_date': (self.paid_at or fields.Datetime.now()).date(),
            'ref': self.name,
            'invoice_origin': f"easyCheckout {self.name}",
            'invoice_line_ids': self._easycheckout_invoice_lines(data),
        })
        invoice.action_post()
        self._easycheckout_register_payment(invoice)
        self.write({'partner_id': partner.id, 'invoice_id': invoice.id})

    def _easycheckout_invoice_lines(self, data):
        """ Build the invoice lines with the item prices of the order.

        They are gross prices, or net prices if the checkout adds the VAT on top. What the items
        do not explain (vouchers, delivery fees, rounding) is a gross amount shared among the
        VAT rates of the items, as their part of the order: in Switzerland a discount or a fee
        follows the supply it belongs to.
        """
        self.ensure_one()
        company = self.company_id
        currency = self.currency_id
        order_rate = self._easycheckout_order_vat_rate(data)
        inclusive = self._easycheckout_vat_inclusive()
        commands = []
        gross_by_rate = {}
        for item in data.get('items') or []:
            quantity = item.get('quantity') or 1
            price = item.get('price') or 0.0
            line = self.checkout_id.line_ids.filtered(
                lambda l: l.easycheckout_id and l.easycheckout_id == item.get('productId')
            )[:1]
            recorded = item.get('vat_rate', item.get('vatRate'))
            if recorded is not None:
                # The rate easyCheckout charged for this item; the product may have changed since.
                rate = float(recorded)
            elif line:
                rate = line.vat_rate
            else:
                rate = order_rate
            product = line.product_id or company.easycheckout_sale_product_id
            tax = self._easycheckout_tax(rate, inclusive=inclusive)
            commands.append(Command.create({
                'product_id': product.id,
                'name': item.get('name') or product.display_name,
                'quantity': quantity,
                'price_unit': price,
                'tax_ids': [Command.set(tax.ids)],
            }))
            gross = tax.compute_all(price, currency, quantity)['total_included']                 if tax else quantity * price
            gross_by_rate[rate] = gross_by_rate.get(rate, 0.0) + gross
        # The invoice must equal what was paid.
        items_total = sum(gross_by_rate.values())
        difference = float_round(self.amount_total - items_total, precision_rounding=currency.rounding)
        if not commands:
            commands.append(self._easycheckout_adjustment_line(
                difference, order_rate, self.env._("easyCheckout order %s", self.name),
            ))
        elif not float_is_zero(difference, precision_rounding=currency.rounding):
            commands += self._easycheckout_adjustment_lines(difference, gross_by_rate, order_rate)
        return commands

    def _easycheckout_adjustment_lines(self, difference, gross_by_rate, order_rate):
        """ Share a gross adjustment among the VAT rates in proportion to their gross amounts. """
        self.ensure_one()
        currency = self.currency_id
        shares = {rate: gross for rate, gross in gross_by_rate.items()
                  if float_compare(gross, 0.0, precision_rounding=currency.rounding) > 0}
        name = self.env._("Discount / adjustment")
        if len(shares) < 2:
            rate = next(iter(shares), order_rate)
            return [self._easycheckout_adjustment_line(difference, rate, name)]
        total = sum(shares.values())
        # The largest part takes the rounding, so the parts add up to the difference.
        rates = sorted(shares, key=lambda rate: (shares[rate], rate))
        parts = {
            rate: float_round(difference * shares[rate] / total, precision_rounding=currency.rounding)
            for rate in rates[:-1]
        }
        parts[rates[-1]] = float_round(
            difference - sum(parts.values()), precision_rounding=currency.rounding
        )
        return [
            self._easycheckout_adjustment_line(
                parts[rate], rate, self.env._("%(name)s (VAT %(rate)s%%)", name=name, rate=f"{rate:g}"),
            )
            for rate in sorted(parts, reverse=True)
            if not float_is_zero(parts[rate], precision_rounding=currency.rounding)
        ]

    def _easycheckout_adjustment_line(self, amount, rate, name):
        self.ensure_one()
        return Command.create({
            'product_id': self.company_id.easycheckout_sale_product_id.id,
            'name': name,
            'quantity': 1,
            # A gross amount, also for net prices: VAT included.
            'price_unit': amount,
            'tax_ids': [Command.set(self._easycheckout_tax(rate).ids)],
        })

    def _easycheckout_vat_inclusive(self):
        """ Return whether the item prices of the order include VAT.

        The order says so since easyCheckout records it; for older orders the checkout decides,
        and without a checkout (e.g. a payment link) the prices include VAT, as on easyCheckout.
        """
        self.ensure_one()
        if self.vat_basis:
            return self.vat_basis == 'included'
        return not self.checkout_id or self.checkout_id.vat_inclusive

    def _easycheckout_order_vat_rate(self, data):
        """ Return the main VAT rate of an order: the one of its checkout, else derived from its VAT.

        It applies to items without a rate of their own and to adjustments without items.
        """
        self.ensure_one()
        if data.get('vat_rate') is not None:
            # The rate shared by all items, as easyCheckout recorded them (since 27.11.2026).
            return float(data['vat_rate'])
        if self.checkout_id.line_ids:
            # Not the rate of the first product: a voucher without VAT listed first made it 0.
            return self.checkout_id._easycheckout_main_vat_rate()
        vat = data.get('vat_amount') or 0.0
        total = data.get('total') or 0.0
        if not vat or total <= vat:
            return 0.0
        rate = vat / (total - vat) * 100
        return min(self.company_id._easycheckout_vat_rates(), key=lambda known: abs(known - rate))

    def _easycheckout_tax(self, rate, inclusive=True):
        """ Return the sale tax with this rate, price included or not; create it if missing. """
        self.ensure_one()
        if not rate:
            return self.env['account.tax']
        company = self.company_id
        taxes = self.env['account.tax'].with_company(company).search([
            ('company_id', '=', company.id),
            ('type_tax_use', '=', 'sale'),
            ('amount_type', '=', 'percent'),
            ('amount', '=', rate),
        ])
        tax = taxes.filtered(lambda t: t.price_include == inclusive)[:1]
        own_name = self.env._("%s%% incl. (easyCheckout)", rate) if inclusive \
            else self.env._("%s%% excl. (easyCheckout)", rate)
        if not tax:
            group = self._easycheckout_tax_group(rate)
            tax = self.env['account.tax'].with_company(company).create({
                'name': own_name,
                'amount': rate,
                'amount_type': 'percent',
                'type_tax_use': 'sale',
                'price_include_override': 'tax_included' if inclusive else 'tax_excluded',
                'company_id': company.id,
                'country_id': group.country_id.id,
                'tax_group_id': group.id,
            })
        elif tax.name == own_name and tax.tax_group_id.name != self._easycheckout_tax_group_name(rate):
            # Created by an earlier version without a group: Odoo gave it the first group of the
            # company (e.g. "Tax 15%"), which then showed in the invoice totals. Only our own tax.
            tax.tax_group_id = self._easycheckout_tax_group(rate)
        return tax

    def _easycheckout_tax_group_name(self, rate):
        return self.env._("VAT %s%%", f"{rate:g}")

    def _easycheckout_tax_group(self, rate):
        """ Return the tax group named after the rate, so invoice totals show it; create it. """
        self.ensure_one()
        company = self.company_id
        country = company.account_fiscal_country_id or company.country_id
        name = self._easycheckout_tax_group_name(rate)
        Group = self.env['account.tax.group'].with_company(company)
        group = Group.search([
            ('company_id', '=', company.id),
            ('country_id', '=', country.id),
            ('name', '=', name),
        ], limit=1)
        return group or Group.create({
            'name': name, 'company_id': company.id, 'country_id': country.id,
        })

    def _easycheckout_find_partner(self, customer):
        self.ensure_one()
        email = email_normalize(customer.get('email') or '')
        Partner = self.env['res.partner'].with_company(self.company_id)
        if email:
            # Exact match on the normalized address: a pattern match could pick another customer.
            partner = Partner.search([
                ('email_normalized', '=', email),
                ('company_id', 'in', (False, self.company_id.id)),
            ], limit=1)
            if partner:
                return partner
        country = self.env['res.country'].search(
            [('code', '=', (customer.get('country') or '').upper())], limit=1
        ) if customer.get('country') else self.env['res.country']
        return Partner.create({
            'name': customer.get('name') or email or self.env._("easyCheckout Customer"),
            'email': email or False,
            'phone': customer.get('phone') or False,
            'street': customer.get('street') or False,
            'zip': customer.get('postal_code') or False,
            'city': customer.get('city') or False,
            'country_id': country.id,
        })

    def _easycheckout_register_payment(self, move, amount=None):
        """ Pay an invoice or a credit note from the easyCheckout clearing journal. """
        self.ensure_one()
        wizard = self.env['account.payment.register'].with_company(self.company_id).with_context(
            active_model='account.move', active_ids=move.ids
        ).create({
            'journal_id': self.company_id.easycheckout_journal_id.id,
            'payment_date': move.invoice_date,
            'amount': amount if amount is not None else move.amount_residual,
        })
        return wizard._create_payments()

    # === REFUNDS === #

    def _easycheckout_apply_refund(self, total_refunded):
        """ Book the part of `total_refunded` that has no credit note yet.

        :param float total_refunded: The amount refunded in total so far, as easyCheckout reports it.
        """
        self.ensure_one()
        if self.state != 'booked' or not self.invoice_id:
            return
        currency = self.currency_id
        delta = float_round(total_refunded - self.amount_refunded, precision_rounding=currency.rounding)
        if float_compare(delta, 0.0, precision_rounding=currency.rounding) <= 0:
            return
        delta = min(delta, self.amount_total - self.amount_refunded)
        credit_note = self.env['account.move'].with_company(self.company_id).create({
            'move_type': 'out_refund',
            'partner_id': self.partner_id.id,
            'currency_id': currency.id,
            'invoice_date': fields.Date.context_today(self),
            'ref': self.env._("Refund %s", self.name),
            'invoice_origin': f"easyCheckout {self.name}",
            'reversed_entry_id': self.invoice_id.id,
            'invoice_line_ids': self._easycheckout_refund_lines(delta),
        })
        credit_note.action_post()
        self._easycheckout_register_payment(credit_note)
        refunded = self.amount_refunded + delta
        self.write({
            'amount_refunded': refunded,
            'credit_note_ids': [Command.link(credit_note.id)],
            'status': 'refunded' if float_compare(
                refunded, self.amount_total, precision_rounding=currency.rounding
            ) >= 0 else 'partially_refunded',
        })

    def _easycheckout_refund_lines(self, amount):
        """ Build the credit note lines of a refund of `amount`, VAT included.

        easyCheckout refunds an amount, not items. A full refund mirrors the invoice; otherwise
        the amount is shared among the VAT rates of the invoice in proportion to what is not
        refunded yet per rate, so the last refund leaves nothing over on any rate. The largest
        part takes the rounding.
        """
        self.ensure_one()
        currency = self.currency_id
        invoice_lines = self.invoice_id.invoice_line_ids.filtered(lambda l: l.display_type == 'product')
        if not self.credit_note_ids and float_compare(
            amount, self.amount_total, precision_rounding=currency.rounding
        ) >= 0:
            return [Command.create({
                'product_id': line.product_id.id,
                'name': line.name,
                'quantity': line.quantity,
                'price_unit': line.price_unit,
                'tax_ids': [Command.set(line.tax_ids.ids)],
            }) for line in invoice_lines]

        def rate_of(line):
            return line.tax_ids[:1].amount or 0.0

        open_by_rate, product_by_rate = {}, {}
        for line in invoice_lines:
            rate = rate_of(line)
            open_by_rate[rate] = open_by_rate.get(rate, 0.0) + line.price_total
            product_by_rate.setdefault(rate, line.product_id)
        refunded_lines = self.credit_note_ids.invoice_line_ids.filtered(
            lambda l: l.display_type == 'product'
        )
        for line in refunded_lines:
            rate = rate_of(line)
            open_by_rate[rate] = open_by_rate.get(rate, 0.0) - line.price_total
        shares = {rate: value for rate, value in open_by_rate.items()
                  if float_compare(value, 0.0, precision_rounding=currency.rounding) > 0}
        if not shares:
            # Nothing left per rate (e.g. rounding): the main rate of the order takes it.
            shares = {self._easycheckout_order_vat_rate({}): 1.0}
        total = sum(shares.values())
        rates = sorted(shares, key=lambda rate: (shares[rate], rate))
        parts = {
            rate: float_round(amount * shares[rate] / total, precision_rounding=currency.rounding)
            for rate in rates[:-1]
        }
        parts[rates[-1]] = float_round(amount - sum(parts.values()), precision_rounding=currency.rounding)
        name = self.env._("Refund of order %s", self.name)
        return [Command.create({
            'product_id': (product_by_rate.get(rate) or self.company_id.easycheckout_sale_product_id).id,
            'name': name if len(parts) == 1 else self.env._(
                "%(name)s (VAT %(rate)s%%)", name=name, rate=f"{rate:g}",
            ),
            'quantity': 1,
            # The refunded amount is gross: VAT included, whatever the invoice used.
            'price_unit': parts[rate],
            'tax_ids': [Command.set(self._easycheckout_tax(rate).ids)],
        }) for rate in sorted(parts, reverse=True)
            if not float_is_zero(parts[rate], precision_rounding=currency.rounding)]

    # === CRON === #

    @api.model
    def _cron_easycheckout_sync_orders(self):
        """ Catch up on paid orders whose webhook did not arrive. """
        companies = self.env['res.company'].search([]).filtered(
            lambda c: c._easycheckout_is_connected()
        )
        for company in companies:
            if not company.easycheckout_country_id:
                # Connected with an older version: learn the country and currency of the account.
                company._easycheckout_refresh_account()
            orders = []
            try:
                for status in ('paid',) + const.WAITING_STATUSES:
                    orders += company._easycheckout_request('GET', '/api/v1/orders', params={
                        'status': status, 'limit': const.ORDER_POLL_LIMIT,
                    }).get('data') or []
            except UserError as error:
                _logger.warning("easyCheckout order sync of %s failed: %s", company.name, error)
                continue
            for data in orders:
                # Paid orders count from their payment, waiting ones from the day they were placed.
                booked_on = _parse_datetime(data.get('paid_at') or data.get('created_at'))
                if company.easycheckout_import_from and booked_on \
                        and booked_on.date() < company.easycheckout_import_from:
                    continue
                self._easycheckout_import(company, data['id'], data=data)

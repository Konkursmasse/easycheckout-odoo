import logging
from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command
from odoo.tools import float_compare, float_is_zero, float_round

from odoo.addons.easycheckout_connector import const


_logger = logging.getLogger(__name__)


class EasyCheckoutPayout(models.Model):
    """ A transfer of easyCheckout to the bank account of the company.

    Booked as one entry in the easyCheckout journal: the sales it contains leave the clearing
    account, the fees go to the fee account and the paid amount goes to the transfer account,
    where the bank statement line of the real bank picks it up.
    """
    _name = 'easycheckout.payout'
    _description = "easyCheckout Payout"
    _order = 'arrival_date desc, id desc'

    name = fields.Char(string="Payout", required=True, readonly=True)
    company_id = fields.Many2one(comodel_name='res.company', required=True, readonly=True)
    currency_id = fields.Many2one(comodel_name='res.currency', required=True, readonly=True)
    arrival_date = fields.Date(string="Arrival", readonly=True)
    amount = fields.Monetary(string="Paid Out", readonly=True)
    amount_gross = fields.Monetary(string="Sales", readonly=True)
    amount_fee = fields.Monetary(string="Fees", readonly=True)
    line_count = fields.Integer(string="Bookings", readonly=True)
    state = fields.Selection(
        selection=[('booked', "Booked"), ('error', "Not Booked")],
        default='booked', readonly=True,
    )
    error_message = fields.Text(readonly=True)
    move_id = fields.Many2one(comodel_name='account.move', string="Journal Entry", readonly=True)
    order_ids = fields.One2many(
        comodel_name='easycheckout.order', inverse_name='payout_id', string="Orders"
    )

    _sql_constraints = [(
        'name_unique', 'unique(company_id, name)', "This easyCheckout payout is already imported.",
    )]

    def action_retry(self):
        for payout in self.filtered(lambda p: p.state == 'error'):
            payout._easycheckout_book()

    # === IMPORT === #

    @api.model
    def _easycheckout_import(self, company, data):
        """ Import a payout that has arrived on the bank and book it. """
        payout = self.search([('company_id', '=', company.id), ('name', '=', data['id'])], limit=1)
        if payout:
            return payout
        currency = self.env['res.currency'].with_context(active_test=False).search(
            [('name', '=', data.get('currency') or 'CHF')], limit=1
        )
        payout = self.create({
            'name': data['id'],
            'company_id': company.id,
            'currency_id': (currency or company.currency_id).id,
            'arrival_date': data.get('arrival_date'),
            'amount': data.get('amount') or 0.0,
        })
        payout._easycheckout_book()
        return payout

    def _easycheckout_book(self):
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                self._easycheckout_book_entry()
            self.write({'state': 'booked', 'error_message': False})
        except (UserError, ValueError) as error:
            _logger.warning("Could not book easyCheckout payout %s: %s", self.name, error)
            self.write({'state': 'error', 'error_message': str(error)})

    def _easycheckout_book_entry(self):
        self.ensure_one()
        company = self.company_id
        journal = company.easycheckout_journal_id
        if not journal:
            raise UserError(self.env._("The easyCheckout journal is not set up."))
        if not company.easycheckout_fee_account_id:
            raise UserError(self.env._(
                "Choose the fee account in the easyCheckout settings, then book the payout again."
            ))
        if not company.transfer_account_id:
            raise UserError(self.env._("The company has no internal transfer account."))

        detail = company._easycheckout_request('GET', f'/api/v1/payouts/{self.name}')['data']
        if not detail.get('complete', True):
            raise UserError(self.env._("easyCheckout could not list all bookings of this payout."))
        if not detail.get('balanced'):
            raise UserError(self.env._(
                "The bookings of this payout do not add up to the paid amount; "
                "check it in the easyCheckout dashboard."
            ))

        currency = self.currency_id
        lines = detail.get('lines') or []
        gross = float_round(sum(l.get('gross') or 0.0 for l in lines), precision_rounding=currency.rounding)
        fee = float_round(sum(l.get('fee') or 0.0 for l in lines), precision_rounding=currency.rounding)
        amount = float_round(detail.get('amount') or 0.0, precision_rounding=currency.rounding)
        if float_compare(gross - fee, amount, precision_rounding=currency.rounding):
            raise UserError(self.env._("Sales minus fees do not equal the paid amount."))

        self._easycheckout_link_orders(lines)

        label = self.env._("easyCheckout payout %s", self.name)
        move_lines = [
            self._easycheckout_move_line(label, company.transfer_account_id, amount),
            self._easycheckout_move_line(
                self.env._("easyCheckout fees"), company.easycheckout_fee_account_id, fee
            ),
            self._easycheckout_move_line(
                self.env._("Sales paid out"), journal.default_account_id, -gross
            ),
        ]
        move = self.env['account.move'].with_company(company).create({
            'move_type': 'entry',
            'journal_id': journal.id,
            'date': self.arrival_date or fields.Date.context_today(self),
            'ref': label,
            'line_ids': [line for line in move_lines if line],
        })
        move.action_post()
        self.write({
            'move_id': move.id,
            'amount_gross': gross,
            'amount_fee': fee,
            'line_count': len(lines),
        })

    def _easycheckout_move_line(self, label, account, balance):
        """ Return the command of a journal item with a signed amount; None for zero. """
        currency = self.currency_id
        if float_is_zero(balance, precision_rounding=currency.rounding):
            return None
        values = {'name': label, 'account_id': account.id}
        if currency == self.company_id.currency_id:
            values.update(debit=max(balance, 0.0), credit=max(-balance, 0.0))
        else:
            values.update(currency_id=currency.id, amount_currency=balance)
        return Command.create(values)

    def _easycheckout_link_orders(self, lines):
        """ Link the orders of the payout and book the refunds whose webhook went missing. """
        Order = self.env['easycheckout.order']
        refunded = defaultdict(float)
        for line in lines:
            order_id = line.get('order_id')
            if not order_id:
                continue
            if line.get('type') in const.PAYOUT_PAYMENT_TYPES:
                order = Order._easycheckout_import(self.company_id, order_id)
                if order and not order.payout_id:
                    order.payout_id = self
            elif line.get('type') in const.PAYOUT_REFUND_TYPES:
                refunded[order_id] += -(line.get('gross') or 0.0)
        for order_id, amount in refunded.items():
            order = Order.search([
                ('company_id', '=', self.company_id.id), ('easycheckout_id', '=', order_id),
            ], limit=1)
            # A payout only shows the refunds it settles; never lower what is already booked.
            if order and amount > order.amount_refunded:
                order._easycheckout_apply_refund(amount)

    # === CRON === #

    @api.model
    def _cron_easycheckout_sync_payouts(self):
        companies = self.env['res.company'].search([]).filtered(
            lambda c: c._easycheckout_is_connected()
        )
        for company in companies:
            params = {'limit': const.PAYOUT_POLL_LIMIT}
            if company.easycheckout_import_from:
                params['since'] = fields.Date.to_string(company.easycheckout_import_from)
            try:
                response = company._easycheckout_request('GET', '/api/v1/payouts', params=params)
            except UserError as error:
                _logger.warning("easyCheckout payout sync of %s failed: %s", company.name, error)
                continue
            for data in response.get('data') or []:
                if data.get('status') == 'paid':
                    self._easycheckout_import(company, data)

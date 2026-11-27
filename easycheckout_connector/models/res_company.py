import hashlib
import hmac
import logging
import time

import requests
from odoo.tools import urls

from odoo import fields, models, release
from odoo.exceptions import UserError

from odoo.addons.easycheckout_connector import const


_logger = logging.getLogger(__name__)


class ResCompany(models.Model):
    _inherit = 'res.company'

    easycheckout_api_url = fields.Char(
        string="easyCheckout URL", default=const.DEFAULT_API_URL, groups='base.group_system'
    )
    easycheckout_api_key = fields.Char(
        string="easyCheckout API Key", copy=False, groups='base.group_system'
    )
    easycheckout_webhook_secret = fields.Char(
        string="easyCheckout Webhook Secret", copy=False, groups='base.group_system'
    )
    easycheckout_account_email = fields.Char(string="easyCheckout Account", copy=False)
    # Fixed on easyCheckout when the account is opened: the country decides the currency.
    easycheckout_country_id = fields.Many2one(
        string="easyCheckout Account Country", comodel_name='res.country', copy=False,
        readonly=True,
    )
    easycheckout_currency_id = fields.Many2one(
        string="easyCheckout Account Currency", comodel_name='res.currency', copy=False,
        readonly=True,
    )
    # A Swiss QR bill needs a Swiss or Liechtenstein IBAN (as easyCheckout checks it).
    easycheckout_qr_available = fields.Boolean(
        string="easyCheckout QR Bill Available", copy=False, readonly=True, default=True,
    )
    easycheckout_import_from = fields.Date(
        string="Import Sales From", copy=False,
        help="Orders and payouts before this date are not booked in Odoo.",
    )
    easycheckout_journal_id = fields.Many2one(
        string="easyCheckout Journal", comodel_name='account.journal', copy=False,
        domain="[('type', '=', 'bank'), ('company_id', '=', id)]",
        help="Clearing journal: customer payments arrive here, payouts leave it to the bank.",
    )
    easycheckout_fee_account_id = fields.Many2one(
        string="Fee Account", comodel_name='account.account', copy=False,
        domain="[('account_type', 'in', ('expense', 'expense_direct_cost'))]",
        help="Expense account for the payment and platform fees of easyCheckout.",
    )
    easycheckout_sale_product_id = fields.Many2one(
        string="Default Sale Product", comodel_name='product.product', copy=False,
        help="Used on invoice lines of easyCheckout items that are not linked to an Odoo product.",
    )

    # === BUSINESS METHODS === #

    def _easycheckout_is_connected(self):
        self.ensure_one()
        return bool(self.sudo().easycheckout_api_key)

    def _easycheckout_store_account(self, settings):
        """ Keep the country and currency of the easyCheckout account.

        :param dict settings: The settings as returned by `/api/integration/settings`.
        """
        self.ensure_one()
        values = {}
        code = (settings.get('country') or '').upper()
        if code:
            country = self.env['res.country'].search([('code', '=', code)], limit=1)
            if country:
                values['easycheckout_country_id'] = country.id
        name = (settings.get('defaultCurrency') or '').upper()
        if name in const.CURRENCIES:
            currency = self.env['res.currency'].with_context(active_test=False).search(
                [('name', '=', name)], limit=1
            )
            if currency:
                values['easycheckout_currency_id'] = currency.id
        if 'qrPaymentAvailable' in settings:
            values['easycheckout_qr_available'] = bool(settings['qrPaymentAvailable'])
        if values:
            self.sudo().write(values)

    def _easycheckout_refresh_account(self):
        """ Fetch the country and currency of the easyCheckout account; never fails. """
        self.ensure_one()
        try:
            settings = self._easycheckout_request('GET', '/api/integration/settings').get('settings')
        except UserError as error:
            _logger.warning("Could not read the easyCheckout account of %s: %s", self.name, error)
            return
        if isinstance(settings, dict):
            self._easycheckout_store_account(settings)

    def _easycheckout_currency(self):
        """ Return the currency of the easyCheckout account.

        Before it is known (connected with an older version): the company currency if easyCheckout
        has it, else Swiss francs.
        """
        self.ensure_one()
        if self.easycheckout_currency_id:
            return self.easycheckout_currency_id
        if self.currency_id.name in const.CURRENCIES:
            return self.currency_id
        return self.env['res.currency'].with_context(active_test=False).search(
            [('name', '=', const.FALLBACK_CURRENCY)], limit=1
        )

    def _easycheckout_find_currency(self, name):
        """ Return the currency of that name, else the currency of the easyCheckout account. """
        self.ensure_one()
        currency = self.env['res.currency'].with_context(active_test=False).search(
            [('name', '=', name)], limit=1
        ) if name else self.env['res.currency']
        return currency or self._easycheckout_currency()

    def _easycheckout_vat_rates(self):
        """ Return the VAT rates of the country of the easyCheckout account. """
        self.ensure_one()
        code = (self.easycheckout_country_id or self.account_fiscal_country_id or self.country_id).code
        return const.VAT_RATES_BY_COUNTRY.get(
            code, const.VAT_RATES_BY_COUNTRY[const.FALLBACK_VAT_COUNTRY]
        )

    def _easycheckout_check_currency(self, currency):
        """ Make a foreign currency usable for booking: active, with an exchange rate.

        Without any rate Odoo converts at 1.0, which would book a sale of 100 EUR as 100 CHF.

        :raise UserError: If the currency has no exchange rate in this company.
        """
        self.ensure_one()
        if not currency or currency == self.currency_id:
            return
        if not currency.active:
            currency.sudo().active = True
        has_rate = self.env['res.currency.rate'].sudo().search_count([
            ('currency_id', '=', currency.id),
            ('company_id', 'in', [False, *self.parent_ids.ids]),
        ], limit=1)
        if not has_rate:
            raise UserError(self.env._(
                "%(currency)s has no exchange rate in %(company)s. Add one, or turn on the "
                "automatic currency rates in the accounting settings, then book again.",
                currency=currency.name, company=self.name,
            ))

    def _easycheckout_request(self, method, endpoint, json=None, params=None, token=None, public=False,
                              files=None):
        """ Send a request to the easyCheckout API.

        :param str method: The HTTP method.
        :param str endpoint: The path of the endpoint, e.g. `/api/v1/orders`.
        :param dict json: The JSON body, if any.
        :param dict params: The query parameters, if any.
        :param str token: A login token to use instead of the API key of the company.
        :param bool public: Send the request without credentials (to sign in).
        :param dict files: Files to upload as multipart form data, instead of a JSON body.
        :return: The decoded JSON response.
        :rtype: dict
        :raise UserError: If the request fails.
        """
        self.ensure_one()
        company = self.sudo()
        if not public and not token and not company.easycheckout_api_key:
            raise UserError(self.env._("Connect Odoo with easyCheckout first."))
        base_url = (company.easycheckout_api_url or const.DEFAULT_API_URL).rstrip('/') + '/'
        url = urls.urljoin(base_url, endpoint.strip('/'))
        module = self.env.ref('base.module_easycheckout_connector', raise_if_not_found=False)
        headers = {
            'Accept': 'application/json',
            'User-Agent': f'Odoo/{release.version} easyCheckoutConnector/'
                          f'{module.installed_version if module else "?"}',
        }
        if not public:
            headers['Authorization'] = f'Bearer {token or company.easycheckout_api_key}'
        try:
            response = requests.request(
                method, url, json=None if files else json, params=params, files=files,
                headers=headers, timeout=30,
            )
        except requests.exceptions.RequestException:
            _logger.exception("Unable to reach easyCheckout at %s", url)
            raise UserError(self.env._("Could not reach easyCheckout. Please try again later."))
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if not response.ok:
            error = payload.get('error')
            if isinstance(error, dict):
                error = error.get('message')
            _logger.warning("easyCheckout %s %s returned %s: %s", method, endpoint,
                            response.status_code, error)
            raise UserError(self.env._(
                "easyCheckout refused the request: %(error)s",
                error=error or response.reason,
            ))
        return payload

    def _easycheckout_verify_signature(self, payload, signature_header):
        """ Check the `X-EasyCheckout-Signature` header of a webhook against this company.

        :param bytes payload: The raw request body.
        :param str signature_header: The value of the header, `t=<unix time>,v1=<hex>`.
        :return: Whether the signature is valid and recent.
        :rtype: bool
        """
        self.ensure_one()
        secret = self.sudo().easycheckout_webhook_secret
        if not secret or not signature_header:
            return False
        parts = dict(item.split('=', 1) for item in signature_header.split(',') if '=' in item)
        timestamp = parts.get('t', '')
        received = parts.get('v1', '')
        if not timestamp.isdigit() or not received:
            return False
        if abs(time.time() - int(timestamp)) > const.WEBHOOK_TOLERANCE:
            return False
        expected = hmac.new(
            secret.encode(), timestamp.encode() + b'.' + payload, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, received)

    def _easycheckout_setup_accounting(self):
        """ Create the clearing journal and the default sale product if they are missing. """
        self.ensure_one()
        if not self.easycheckout_journal_id:
            journal = self.env['account.journal'].search([
                ('company_id', '=', self.id), ('code', '=', 'ECK'),
            ], limit=1) or self.env['account.journal'].create({
                'name': "easyCheckout",
                'code': 'ECK',
                'type': 'bank',
                'company_id': self.id,
            })
            self.easycheckout_journal_id = journal
        journal = self.easycheckout_journal_id
        # Payments are booked straight on the clearing account: the money is with easyCheckout
        # as soon as the customer has paid, there is no bank statement to wait for.
        (journal.inbound_payment_method_line_ids | journal.outbound_payment_method_line_ids).write({
            'payment_account_id': journal.default_account_id.id,
        })
        if not self.easycheckout_sale_product_id:
            self.easycheckout_sale_product_id = self.env.ref(
                'easycheckout_connector.product_easycheckout_sale'
            )

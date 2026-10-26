import hashlib
import hmac
import time

from odoo import _, fields, models, service
from odoo.exceptions import UserError, ValidationError
from odoo.tools import urls

from odoo.addons.payment.logging import get_payment_logger
from odoo.addons.payment_easycheckout import const


_logger = get_payment_logger(__name__)


class PaymentProvider(models.Model):
    _inherit = 'payment.provider'

    code = fields.Selection(
        selection_add=[('easycheckout', "easyCheckout")], ondelete={'easycheckout': 'set default'}
    )
    easycheckout_api_key = fields.Char(
        string="easyCheckout API Key",
        help="The API key created in the easyCheckout dashboard under Odoo.",
        required_if_provider='easycheckout',
        copy=False,
        groups='base.group_system',
    )
    easycheckout_webhook_secret = fields.Char(
        string="easyCheckout Webhook Secret",
        help="Set automatically when the payment confirmation is set up.",
        copy=False,
        groups='base.group_system',
    )
    easycheckout_api_url = fields.Char(
        string="easyCheckout API URL",
        default=const.DEFAULT_API_URL,
        required_if_provider='easycheckout',
        groups='base.group_system',
    )

    # === COMPUTE METHODS === #

    def _get_supported_currencies(self):
        """ Override of `payment` to return the supported currencies. """
        supported_currencies = super()._get_supported_currencies()
        if self.code == 'easycheckout':
            supported_currencies = supported_currencies.filtered(
                lambda c: c.name in const.SUPPORTED_CURRENCIES
            )
        return supported_currencies

    # === CRUD METHODS === #

    def _get_default_payment_method_codes(self):
        """ Override of `payment` to return the default payment method codes. """
        self.ensure_one()
        if self.code != 'easycheckout':
            return super()._get_default_payment_method_codes()
        return const.DEFAULT_PAYMENT_METHOD_CODES

    # === ACTION METHODS === #

    def action_easycheckout_setup_webhook(self):
        """ Register the webhook of this Odoo database with easyCheckout and store its secret.

        easyCheckout returns the secret only once, at creation. Running the action again creates a
        new endpoint with a new secret.

        :return: A notification action.
        :rtype: dict
        """
        self.ensure_one()
        if not self.easycheckout_api_key:
            raise UserError(_("Please enter the API key first."))

        from odoo.addons.payment_easycheckout.controllers.main import EasyCheckoutController
        webhook_url = urls.urljoin(self.get_base_url(), EasyCheckoutController._webhook_url)
        try:
            response = self._send_api_request(
                'POST', '/api/v1/webhooks/endpoints',
                json={'url': webhook_url, 'events': const.WEBHOOK_EVENTS},
            )
        except ValidationError as error:
            raise UserError(str(error))

        secret = (response.get('data') or {}).get('secret')
        if not secret:
            raise UserError(_("easyCheckout did not return a webhook secret."))
        self.easycheckout_webhook_secret = secret
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'success',
                'message': _("Payment confirmation is set up for %s.", webhook_url),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    # === BUSINESS METHODS === #

    def _easycheckout_verify_signature(self, payload, signature_header):
        """ Check the `X-EasyCheckout-Signature` header of a webhook.

        The header has the form `t=<unix time>,v1=<hex>` where `v1` is the HMAC-SHA256 of
        `<t>.<raw body>` with the webhook secret.

        :param bytes payload: The raw request body.
        :param str signature_header: The value of the signature header.
        :return: Whether the signature is valid and recent.
        :rtype: bool
        """
        self.ensure_one()
        secret = self.sudo().easycheckout_webhook_secret
        if not secret or not signature_header:
            return False

        parts = dict(
            item.split('=', 1) for item in signature_header.split(',') if '=' in item
        )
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

    # === REQUEST HELPERS === #

    def _build_request_url(self, endpoint, **kwargs):
        """ Override of `payment` to build the request URL. """
        if self.code != 'easycheckout':
            return super()._build_request_url(endpoint, **kwargs)
        base_url = (self.sudo().easycheckout_api_url or const.DEFAULT_API_URL).rstrip('/') + '/'
        return urls.urljoin(base_url, endpoint.strip('/'))

    def _build_request_headers(self, *args, **kwargs):
        """ Override of `payment` to build the request headers. """
        if self.code != 'easycheckout':
            return super()._build_request_headers(*args, **kwargs)

        odoo_version = service.common.exp_version()['server_version']
        module_version = self.env.ref('base.module_payment_easycheckout').installed_version
        return {
            'Accept': 'application/json',
            'Authorization': f'Bearer {self.sudo().easycheckout_api_key}',
            'Content-Type': 'application/json',
            'User-Agent': f'Odoo/{odoo_version} easyCheckoutOdoo/{module_version}',
        }

    def _parse_response_error(self, response):
        """ Override of `payment` to parse the error message. """
        if self.code != 'easycheckout':
            return super()._parse_response_error(response)
        error = response.json().get('error') or {}
        return error.get('message') or response.text

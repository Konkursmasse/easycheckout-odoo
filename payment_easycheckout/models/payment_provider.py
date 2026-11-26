import hashlib
import hmac
import logging
import time
from urllib.parse import urljoin

import requests

from odoo import _, fields, models, service
from odoo.exceptions import UserError, ValidationError

from odoo.addons.payment_easycheckout import const


_logger = logging.getLogger(__name__)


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
        webhook_url = urljoin(self.get_base_url(), EasyCheckoutController._webhook_url)
        try:
            response = self._easycheckout_send_api_request(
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

    def _easycheckout_send_api_request(self, method, endpoint, json=None, reference=None):
        """ Make a request to the easyCheckout API.

        Note: self.ensure_one()

        :param str method: The HTTP method of the request.
        :param str endpoint: The endpoint of the API, e.g. `/api/v1/orders/1`.
        :param dict json: The JSON payload of the request.
        :param str reference: The transaction reference, for the logs.
        :return: The JSON content of the response.
        :rtype: dict
        :raise ValidationError: If easyCheckout cannot be reached or answers with an error.
        """
        self.ensure_one()
        url = self._easycheckout_build_request_url(endpoint)
        try:
            response = requests.request(
                method, url, json=json, headers=self._easycheckout_build_request_headers(),
                timeout=60,
            )
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            _logger.exception("Unable to reach easyCheckout at %s (%s)", url, reference)
            raise ValidationError(_("easyCheckout: Could not establish the connection to the API."))
        if not response.ok:
            try:
                message = self._easycheckout_parse_response_error(response)
            except ValueError:
                message = response.text
            # No payload in the log: it holds the customer's data and the cancel token.
            _logger.warning(
                "easyCheckout API error %s at %s %s (%s)", response.status_code, method, endpoint,
                reference,
            )
            raise ValidationError(_(
                "easyCheckout: The communication with the API failed. Details: %s", message
            ))
        return response.json() if response.content else {}

    def _easycheckout_build_request_url(self, endpoint):
        base_url = (self.sudo().easycheckout_api_url or const.DEFAULT_API_URL).rstrip('/') + '/'
        return urljoin(base_url, endpoint.strip('/'))

    def _easycheckout_build_request_headers(self):
        odoo_version = service.common.exp_version()['server_version']
        module_version = self.env.ref('base.module_payment_easycheckout').installed_version
        return {
            'Accept': 'application/json',
            'Authorization': f'Bearer {self.sudo().easycheckout_api_key}',
            'Content-Type': 'application/json',
            'User-Agent': f'Odoo/{odoo_version} easyCheckoutOdoo/{module_version}',
        }

    def _easycheckout_parse_response_error(self, response):
        error = response.json().get('error') or {}
        if isinstance(error, str):
            return error
        return error.get('message') or response.text

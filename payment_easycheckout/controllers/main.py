import json
import logging
import time

from werkzeug.exceptions import Forbidden

from odoo import http
from odoo.exceptions import ValidationError
from odoo.http import request

from odoo.addons.payment import utils as payment_utils
from odoo.addons.payment.controllers.post_processing import PaymentPostProcessing
from odoo.addons.payment_easycheckout import const


_logger = logging.getLogger(__name__)


class EasyCheckoutController(http.Controller):
    _return_url = '/payment/easycheckout/return'
    _webhook_url = '/payment/easycheckout/webhook'

    @http.route(
        _return_url, type='http', auth='public', methods=['GET', 'POST'], csrf=False,
        save_session=False
    )
    def easycheckout_return_from_checkout(self, ref=None, cancel=None, **_kwargs):
        """ Process the return of the customer from the easyCheckout payment page.

        The return URL proves nothing: the status is fetched from easyCheckout with the API key.

        The route is flagged with `save_session=False` to prevent Odoo from assigning a new session
        to the customer if the browser does not send the session cookie on the redirection.

        :param str ref: The transaction reference embedded in the return URL.
        :param str cancel: Set when the customer cancelled on the payment page.
        """
        _logger.info("handling redirection from easyCheckout for reference %s", ref)
        tx_sudo = request.env['payment.transaction'].sudo().search(
            [('reference', '=', ref or False), ('provider_code', '=', 'easycheckout')], limit=1
        )
        if tx_sudo and tx_sudo.provider_reference:
            try:
                payment_data = tx_sudo._easycheckout_fetch_payment_data()
                if not cancel and self._easycheckout_is_own_transaction(tx_sudo):
                    payment_data = self._easycheckout_wait_for_confirmation(tx_sudo, payment_data)
                # Cancel only an unpaid card/TWINT session, and only with the token of the cancel
                # URL: a bank transfer or QR payment may still be on its way.
                if (
                    cancel
                    and payment_data.get('status') == 'pending'
                    and payment_utils.check_access_token(cancel, tx_sudo.reference)
                ):
                    payment_data['status'] = 'canceled'
                tx_sudo._handle_notification_data('easycheckout', payment_data)
            except ValidationError:
                # The webhook or the polling cron will confirm the payment later.
                _logger.warning("Unable to fetch the easyCheckout status of %s", ref)
                if tx_sudo.state == 'draft':
                    tx_sudo._set_pending()
        return request.redirect('/payment/status')

    @http.route(_webhook_url, type='http', auth='public', methods=['POST'], csrf=False)
    def easycheckout_webhook(self):
        """ Process a signed webhook event sent by easyCheckout.

        :return: An empty JSON object to acknowledge the event.
        :rtype: str
        :raise Forbidden: If the signature is missing or invalid.
        """
        raw_body = request.httprequest.get_data()
        try:
            event = json.loads(raw_body)
        except ValueError:
            _logger.warning("Received an easyCheckout webhook with an invalid body.")
            raise Forbidden()
        # Only the event, not its data: it holds the customer's name and e-mail address. The
        # body is not verified yet, hence %r: no line breaks of a stranger in the log.
        _logger.info(
            "notification received from easyCheckout: %r %r", event.get('type'), event.get('id')
        )

        status = const.EVENT_STATUS_MAPPING.get(event.get('type'))
        order = (event.get('data') or {}).get('order') or {}
        if not status or not order:
            return request.make_json_response({})  # Not an event this module handles.

        tx_sudo = self._easycheckout_find_transaction(order)
        if not tx_sudo:
            return request.make_json_response({})  # Not a payment made from this database.

        signature = request.httprequest.headers.get('X-EasyCheckout-Signature')
        if not tx_sudo.provider_id._easycheckout_verify_signature(raw_body, signature):
            _logger.warning("Received an easyCheckout webhook with an invalid signature.")
            raise Forbidden()

        tx_sudo._handle_notification_data('easycheckout', {
            'reference': tx_sudo.reference,
            'status': status,
            'amount': order.get('amount'),
            'currency': order.get('currency'),
        })
        return request.make_json_response({})

    @staticmethod
    def _easycheckout_is_own_transaction(tx_sudo):
        """ Tell whether the visitor started this transaction in their own browser session.

        The return route is public: without this check, anyone knowing the reference of a pending
        payment could keep a worker waiting with every request.

        :param payment.transaction tx_sudo: The transaction of the return.
        :rtype: bool
        """
        return request.session.get(PaymentPostProcessing.MONITORED_TX_ID_KEY) == tx_sudo.id

    @staticmethod
    def _easycheckout_wait_for_confirmation(tx_sudo, payment_data):
        """ Ask easyCheckout again while a card or TWINT payment is still being confirmed.

        Bank transfers and QR bills stay pending for days and are not waited for. Only the visitor
        who started the payment waits, see `_easycheckout_is_own_transaction`.

        :param payment.transaction tx_sudo: The transaction of the customer returning.
        :param dict payment_data: The payment data fetched on return.
        :return: The latest payment data.
        :rtype: dict
        """
        for _attempt in range(const.RETURN_RETRY_COUNT):
            if payment_data.get('status') != 'pending':
                break
            time.sleep(const.RETURN_RETRY_DELAY)
            try:
                payment_data = tx_sudo._easycheckout_fetch_payment_data()
            except ValidationError:
                break  # Keep the last known status; the webhook will confirm it.
        return payment_data

    @staticmethod
    def _easycheckout_find_transaction(order):
        """ Find the transaction of an easyCheckout order.

        :param dict order: The order data of the webhook event.
        :return: The transaction, if any.
        :rtype: payment.transaction
        """
        tx_model = request.env['payment.transaction'].sudo()
        reference = (order.get('metadata') or {}).get('odoo_reference')
        if reference:
            return tx_model.search(
                [('reference', '=', reference), ('provider_code', '=', 'easycheckout')], limit=1
            )
        if order.get('id'):
            return tx_model.search([
                ('provider_code', '=', 'easycheckout'),
                ('provider_reference', '=', str(order['id'])),
            ], limit=1)
        return tx_model

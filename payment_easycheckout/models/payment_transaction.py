from datetime import timedelta

from werkzeug.urls import url_decode, url_parse

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import urls

from odoo.addons.payment import utils as payment_utils
from odoo.addons.payment.const import CURRENCY_MINOR_UNITS
from odoo.addons.payment.logging import get_payment_logger
from odoo.addons.payment_easycheckout import const
from odoo.addons.payment_easycheckout.controllers.main import EasyCheckoutController


_logger = get_payment_logger(__name__)


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _get_specific_rendering_values(self, processing_values):
        """ Override of `payment` to create the easyCheckout payment session.

        Note: self.ensure_one() from `_get_processing_values`

        :param dict processing_values: The generic and specific processing values of the transaction
        :return: The dict of provider-specific rendering values
        :rtype: dict
        """
        if self.provider_code != 'easycheckout':
            return super()._get_specific_rendering_values(processing_values)

        payload = self._easycheckout_prepare_payment_session_payload()
        try:
            response = self._send_api_request('POST', '/api/v1/payment-sessions', json=payload)
        except ValidationError as error:
            self._set_error(str(error))
            return {}

        session = response.get('data') or {}
        # The easyCheckout order id is the only handle to fetch the payment status later.
        self.provider_reference = str(session.get('order_id') or '')

        # Pass the query parameters separately so that the GET form does not strip them off.
        payment_url = session['payment_url']
        parsed_url = url_parse(payment_url)
        return {
            'api_url': parsed_url.replace(query='').to_url(),
            'url_params': url_decode(parsed_url.query),
        }

    def _easycheckout_prepare_payment_session_payload(self):
        """ Create the payload of the payment session request based on the transaction values.

        :return: The request payload.
        :rtype: dict
        """
        base_url = self.provider_id.get_base_url()
        return_url = urls.urljoin(base_url, EasyCheckoutController._return_url)
        minor_units = CURRENCY_MINOR_UNITS.get(
            self.currency_id.name, self.currency_id.decimal_places
        )
        partner = self.partner_id
        payload = {
            # easyCheckout expects the amount in the minor unit (cents).
            'amount': int(round(self.amount * 10 ** minor_units)),
            'currency': self.currency_id.name,
            'description': self.reference,
            # easyCheckout does not send the reference back on return; it is embedded in the URLs.
            'success_url': f'{return_url}?ref={self.reference}',
            # Only the customer who got the cancel URL may cancel; the token proves it.
            'cancel_url': f'{return_url}?ref={self.reference}&cancel='
                          f'{payment_utils.generate_access_token(self.reference, env=self.env)}',
            'metadata': {
                'odoo_reference': self.reference,
                'source': 'odoo',
            },
            'customer': {
                'email': self.partner_email or '',
                'name': self.partner_name or partner.name or '',
                'phone': self.partner_phone or '',
                'company': partner.commercial_company_name or '',
                'street': self.partner_address or '',
                'postal_code': self.partner_zip or '',
                'city': self.partner_city or '',
                'country': self.partner_country_id.code or '',
            },
        }
        return payload

    def _easycheckout_fetch_payment_data(self):
        """ Fetch the current status of the easyCheckout order linked to the transaction.

        :return: The normalized payment data.
        :rtype: dict
        :raise ValidationError: If the order cannot be fetched.
        """
        self.ensure_one()
        response = self.provider_id._send_api_request(
            'GET', f'/api/v1/orders/{self.provider_reference}', reference=self.reference
        )
        order = response.get('data') or {}
        return {
            'reference': self.reference,
            'status': order.get('payment_status'),
            'amount': order.get('total'),
            'currency': order.get('currency'),
        }

    @api.model
    def _extract_reference(self, provider_code, payment_data):
        """ Override of `payment` to extract the reference from the payment data. """
        if provider_code != 'easycheckout':
            return super()._extract_reference(provider_code, payment_data)
        return payment_data.get('reference')

    def _extract_amount_data(self, payment_data):
        """ Override of `payment` to extract the amount and currency from the payment data. """
        if self.provider_code != 'easycheckout':
            return super()._extract_amount_data(payment_data)

        # Only a payment carries the amount to compare; refund events report other amounts.
        if payment_data.get('status') != 'paid':
            return None
        amount = payment_data.get('amount')
        return {
            'amount': float(amount) if amount is not None else None,
            'currency_code': (payment_data.get('currency') or '').upper(),
        }

    def _apply_updates(self, payment_data):
        """ Override of `payment` to update the transaction based on the payment data. """
        if self.provider_code != 'easycheckout':
            return super()._apply_updates(payment_data)

        status = payment_data.get('status')
        if status == 'paid':
            # A customer can still pay after cancelling; the money has arrived, so record it.
            self._set_done(extra_allowed_states=('cancel',))
        elif status in ('refunded', 'partially_refunded'):
            # Refunds are made in the easyCheckout dashboard; Odoo is only informed. A refund never
            # confirms an order: a fully refunded payment that Odoo missed is cancelled instead.
            if self.state != 'done':
                if status == 'refunded':
                    self._set_canceled(_("The payment was refunded in easyCheckout."))
                else:
                    self._set_done()
            self._log_message_on_linked_documents(_(
                "easyCheckout reports that the payment of %(ref)s was refunded (%(status)s).",
                ref=self.reference, status=status,
            ))
        elif status in const.PENDING_STATUSES:
            # A failed attempt can be retried on the easyCheckout payment page.
            self._set_pending()
        elif status == 'canceled':
            self._set_canceled()
        else:
            _logger.info(
                "Received data with invalid payment status (%s) for transaction %s.",
                status, self.reference
            )
            self._set_error(_("Received data with invalid payment status: %s.", status))

    # === CRON METHODS === #

    @api.model
    def _cron_easycheckout_poll_pending(self):
        """ Fetch the status of recent pending transactions.

        Webhooks can be delayed or lost; polling makes sure that paid orders are confirmed anyway.
        """
        limit_date = fields.Datetime.now() - timedelta(days=const.POLL_MAX_AGE_DAYS)
        txs = self.search([
            ('provider_code', '=', 'easycheckout'),
            ('state', 'in', ('draft', 'pending')),
            ('provider_reference', '!=', False),
            ('create_date', '>=', limit_date),
        ])
        for tx in txs:
            try:
                tx._process('easycheckout', tx._easycheckout_fetch_payment_data())
            except ValidationError:
                _logger.warning("Could not fetch the easyCheckout status of %s.", tx.reference)

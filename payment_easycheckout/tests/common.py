import hashlib
import hmac
import json
import time

from odoo.addons.payment.tests.common import PaymentCommon


class EasyCheckoutCommon(PaymentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        cls.easycheckout = cls._prepare_provider('easycheckout', update_values={
            'easycheckout_api_key': 'eck_test_dummy',
            'easycheckout_webhook_secret': 'whsec_dummy',
        })
        cls.provider = cls.easycheckout
        # Odoo 20: payment methods belong to their provider.
        cls.payment_method_id = cls.easycheckout.with_context(
            active_test=False
        ).payment_method_ids.filtered(lambda pm: pm.code == 'card').id
        cls.currency = cls._enable_currency('CHF')

        cls.order_id = 4711

    def _easycheckout_event(self, event_type='order.paid', reference=None, amount=None):
        """ Build the body of a webhook event as sent by easyCheckout. """
        return json.dumps({
            'id': 'evt_0123456789abcdef',
            'type': event_type,
            'created': '2026-10-26T10:00:00.000Z',
            'api_version': 'v1',
            'data': {
                'order': {
                    'id': self.order_id,
                    'orderNumber': 'EC-0001',
                    'amount': self.amount if amount is None else amount,
                    'currency': self.currency.name,
                    'paymentMethod': 'card',
                    'metadata': {'odoo_reference': reference or self.reference, 'source': 'odoo'},
                },
                'customer': {'email': 'buyer@example.com', 'name': 'Buyer'},
                'items': [],
            },
        }).encode()

    def _easycheckout_signature(self, body, secret='whsec_dummy', timestamp=None):
        """ Sign a webhook body like easyCheckout does. """
        timestamp = str(int(time.time()) if timestamp is None else timestamp)
        digest = hmac.new(
            secret.encode(), timestamp.encode() + b'.' + body, hashlib.sha256
        ).hexdigest()
        return f't={timestamp},v1={digest}'

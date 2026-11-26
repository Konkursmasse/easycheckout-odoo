import time

from odoo.tests import HttpCase, tagged
from odoo.tools import mute_logger

from odoo.addons.easycheckout_connector.controllers.main import EasyCheckoutConnectorController
from odoo.addons.easycheckout_connector.tests.common import EasyCheckoutConnectorCommon


@tagged('post_install', '-at_install')
class TestEasyCheckoutWebhook(EasyCheckoutConnectorCommon, HttpCase):

    def post(self, body, signature):
        return self.url_open(
            EasyCheckoutConnectorController._webhook_url, data=body,
            headers={'Content-Type': 'application/json', 'X-EasyCheckout-Signature': signature},
        )

    def test_signed_paid_event_books_the_fetched_order(self):
        body = self.event_body(amount=1.0)  # The body amount is ignored: the order is fetched.
        routes = {('GET', '/api/v1/orders/501'): {'data': self.order_data()}}
        with self.fake_api(routes):
            response = self.post(body, self.signature(body))

        self.assertEqual(response.status_code, 200)
        order = self.env['easycheckout.order'].search([('easycheckout_id', '=', 501)])
        self.assertEqual(order.amount_total, 108.10)
        self.assertEqual(order.state, 'booked', order.error_message)

    @mute_logger('odoo.addons.easycheckout_connector.controllers.main')
    def test_wrong_signature_is_rejected(self):
        body = self.event_body()
        with self.fake_api({}) as calls:
            response = self.post(body, self.signature(body, secret='whsec_other'))

        self.assertEqual(response.status_code, 403)
        self.assertFalse(calls)

    @mute_logger('odoo.addons.easycheckout_connector.controllers.main')
    def test_old_signature_is_rejected(self):
        body = self.event_body()
        with self.fake_api({}):
            response = self.post(body, self.signature(body, timestamp=int(time.time()) - 3600))

        self.assertEqual(response.status_code, 403)

    def test_refund_event_books_credit_note(self):
        routes = {('GET', '/api/v1/orders/501'): {'data': self.order_data()}}
        body = self.event_body('order.partially_refunded', refundedAmount=25.0)
        with self.fake_api(routes):
            response = self.post(body, self.signature(body))

        self.assertEqual(response.status_code, 200)
        order = self.env['easycheckout.order'].search([('easycheckout_id', '=', 501)])
        self.assertEqual(order.amount_refunded, 25.0)
        self.assertEqual(order.status, 'partially_refunded')

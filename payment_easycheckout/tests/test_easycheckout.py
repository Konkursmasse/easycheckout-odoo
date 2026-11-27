import time
from unittest.mock import patch

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.payment import utils as payment_utils
from odoo.addons.payment.controllers.payment_status import PaymentStatus
from odoo.addons.payment.tests.http_common import PaymentHttpCommon
from odoo.addons.payment_easycheckout.controllers.main import EasyCheckoutController
from odoo.addons.payment_easycheckout.tests.common import EasyCheckoutCommon


SEND_API_REQUEST = (
    'odoo.addons.payment.models.payment_provider.PaymentProvider._send_api_request'
)
SLEEP = 'odoo.addons.payment_easycheckout.controllers.main.time.sleep'
OWN_TX = (
    'odoo.addons.payment_easycheckout.controllers.main.EasyCheckoutController'
    '._easycheckout_is_own_transaction'
)


@tagged('post_install', '-at_install')
class EasyCheckoutTest(EasyCheckoutCommon, PaymentHttpCommon):

    def setUp(self):
        super().setUp()
        # Test the real processing of the recorded payment data.
        self._disable_process_patcher()

    def _post_webhook(self, body, signature):
        url = self._build_url(EasyCheckoutController._webhook_url)
        return self.opener.post(
            url, data=body, headers={
                'Content-Type': 'application/json',
                'X-EasyCheckout-Signature': signature,
            },
        )

    # === PAYMENT METHODS === #

    def test_payment_methods_follow_the_currency(self):
        """ TWINT only in CHF; the European methods only in EUR (Klarna in both). """
        methods = {
            method.code: method for method in self.easycheckout.with_context(
                active_test=False
            ).payment_method_ids
        }
        chf, eur = self.env.ref('base.CHF'), self.env.ref('base.EUR')
        for code in ('card', 'twint', 'sepa_direct_debit', 'klarna', 'eps', 'bancontact', 'ideal'):
            self.assertIn(code, methods)
        self.assertEqual(methods['twint'].supported_currency_ids, chf)
        for code in ('sepa_direct_debit', 'eps', 'bancontact', 'ideal'):
            self.assertEqual(methods[code].supported_currency_ids, eur, code)
        self.assertEqual(methods['klarna'].supported_currency_ids, chf | eur)
        self.assertFalse(methods['card'].supported_currency_ids)

    # === PAYMENT SESSION === #

    def test_payment_session_payload_uses_cents_and_reference(self):
        tx = self._create_transaction(flow='redirect')

        payload = tx._easycheckout_prepare_payment_session_payload()

        self.assertEqual(payload['amount'], 111111)
        self.assertEqual(payload['currency'], 'CHF')
        self.assertEqual(payload['metadata']['odoo_reference'], tx.reference)
        self.assertIn(f'ref={tx.reference}', payload['success_url'])
        self.assertTrue(payload['cancel_url'].endswith(
            'cancel=' + payment_utils.generate_access_token(tx.reference, env=self.env)
        ))

    def test_rendering_values_keep_the_payment_url_parameters(self):
        tx = self._create_transaction(flow='redirect')
        session = {'data': {
            'payment_url': 'https://easycheckout.io/pay/tok123?success_url=https%3A%2F%2Fodoo%2Fr',
            'order_id': self.order_id,
            'order_number': 'EC-0001',
        }}
        with patch(SEND_API_REQUEST, return_value=session):
            values = tx.with_context(payment_safe_write=True)._get_specific_rendering_values({})

        self.assertEqual(values['api_url'], 'https://easycheckout.io/pay/tok123')
        self.assertEqual(values['url_params']['success_url'], 'https://odoo/r')
        self.assertEqual(tx.provider_reference, str(self.order_id))

    # === WEBHOOK === #

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_signed_paid_webhook_confirms_transaction(self):
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        body = self._easycheckout_event()

        response = self._post_webhook(body, self._easycheckout_signature(body))

        self._run_processing()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(tx.state, 'done')

    def test_webhook_log_holds_no_customer_data(self):
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        body = self._easycheckout_event(reference=tx.reference)

        with self.assertLogs('odoo.addons.payment_easycheckout.controllers.main', 'INFO') as logs:
            self._post_webhook(body, self._easycheckout_signature(body))
        self._run_processing()

        log = '\n'.join(logs.output)
        self.assertIn('order.paid', log)
        self.assertNotIn('buyer@example.com', log)
        self.assertNotIn('Buyer', log)

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_webhook_with_wrong_signature_is_rejected(self):
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        body = self._easycheckout_event()

        response = self._post_webhook(body, self._easycheckout_signature(body, secret='whsec_other'))

        self._run_processing()

        self.assertEqual(response.status_code, 403)
        self.assertEqual(tx.state, 'draft')

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_webhook_with_old_signature_is_rejected(self):
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        body = self._easycheckout_event()
        signature = self._easycheckout_signature(body, timestamp=int(time.time()) - 3600)

        response = self._post_webhook(body, signature)

        self._run_processing()

        self.assertEqual(response.status_code, 403)
        self.assertEqual(tx.state, 'draft')

    @mute_logger(
        'odoo.addons.payment_easycheckout.controllers.main',
        'odoo.addons.payment.models.payment_transaction',
    )
    def test_paid_webhook_with_other_amount_does_not_confirm(self):
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        body = self._easycheckout_event(amount=1.0)

        self._post_webhook(body, self._easycheckout_signature(body))

        self._run_processing()

        self.assertNotEqual(tx.state, 'done')

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_failed_webhook_keeps_transaction_open(self):
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        body = self._easycheckout_event('order.failed')

        self._post_webhook(body, self._easycheckout_signature(body))

        self._run_processing()

        self.assertEqual(tx.state, 'pending')

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_refund_webhook_keeps_confirmed_transaction_done(self):
        tx = self._create_transaction(
            'redirect', provider_reference=str(self.order_id), state='done'
        )
        body = self._easycheckout_event('order.partially_refunded')

        self._post_webhook(body, self._easycheckout_signature(body))

        self._run_processing()

        self.assertEqual(tx.state, 'done')

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_refund_webhook_never_confirms_unpaid_transaction(self):
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        body = self._easycheckout_event('order.refunded')

        self._post_webhook(body, self._easycheckout_signature(body))

        self._run_processing()

        self.assertEqual(tx.state, 'cancel')

    # === RETURN === #

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_return_confirms_when_easycheckout_reports_paid(self):
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        url = self._build_url(EasyCheckoutController._return_url)
        order = {'data': {'payment_status': 'paid', 'total': self.amount, 'currency': 'CHF'}}
        with patch(SEND_API_REQUEST, return_value=order):
            response = self._make_http_get_request(url, params={'ref': tx.reference})
        self._run_processing()

        self.assertTrue(response.url.endswith('/payment/status'))
        self.assertEqual(tx.state, 'done')

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_return_without_payment_does_not_confirm(self):
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        url = self._build_url(EasyCheckoutController._return_url)
        order = {'data': {'payment_status': 'pending', 'total': self.amount, 'currency': 'CHF'}}
        with (
            patch(SEND_API_REQUEST, return_value=order) as api,
            patch(SLEEP),
            patch(OWN_TX, return_value=True),
        ):
            self._make_http_get_request(url, params={'ref': tx.reference})
        self._run_processing()

        self.assertEqual(tx.state, 'pending')
        self.assertEqual(api.call_count, 5)  # The first fetch and the retries.

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_return_waits_for_twint_confirmation(self):
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        url = self._build_url(EasyCheckoutController._return_url)
        pending = {'data': {'payment_status': 'pending', 'total': self.amount, 'currency': 'CHF'}}
        paid = {'data': {'payment_status': 'paid', 'total': self.amount, 'currency': 'CHF'}}
        with (
            patch(SEND_API_REQUEST, side_effect=[pending, pending, paid]) as api,
            patch(SLEEP),
            patch(OWN_TX, return_value=True),
        ):
            self._make_http_get_request(url, params={'ref': tx.reference})
        self._run_processing()

        self.assertEqual(api.call_count, 3)
        self.assertEqual(tx.state, 'done')

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_return_waits_in_the_session_that_started_the_payment(self):
        # A real session cookie, as set by Odoo when the customer clicks "Pay": the return route
        # (save_session=False) must still read it, otherwise the customer would never wait.
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        url = self._build_url(EasyCheckoutController._return_url)
        self.authenticate(None, None, session_extra={PaymentStatus.MONITORED_TX_ID_KEY: tx.id})
        pending = {'data': {'payment_status': 'pending', 'total': self.amount, 'currency': 'CHF'}}
        paid = {'data': {'payment_status': 'paid', 'total': self.amount, 'currency': 'CHF'}}
        with patch(SEND_API_REQUEST, side_effect=[pending, paid]) as api, patch(SLEEP):
            self._make_http_get_request(url, params={'ref': tx.reference})
        self._run_processing()

        self.assertEqual(api.call_count, 2)
        self.assertEqual(tx.state, 'done')

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_return_of_someone_else_does_not_wait(self):
        # No transaction of this browser session: a stranger must not keep a worker busy.
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        url = self._build_url(EasyCheckoutController._return_url)
        order = {'data': {'payment_status': 'pending', 'total': self.amount, 'currency': 'CHF'}}
        with patch(SEND_API_REQUEST, return_value=order) as api, patch(SLEEP) as sleep:
            self._make_http_get_request(url, params={'ref': tx.reference})
        self._run_processing()

        self.assertEqual(api.call_count, 1)
        sleep.assert_not_called()
        self.assertEqual(tx.state, 'pending')

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_return_does_not_wait_for_bank_transfer(self):
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        url = self._build_url(EasyCheckoutController._return_url)
        order = {'data': {
            'payment_status': 'pending_transfer', 'total': self.amount, 'currency': 'CHF',
        }}
        with (
            patch(SEND_API_REQUEST, return_value=order) as api,
            patch(SLEEP) as sleep,
            patch(OWN_TX, return_value=True),
        ):
            self._make_http_get_request(url, params={'ref': tx.reference})
        self._run_processing()

        self.assertEqual(api.call_count, 1)
        sleep.assert_not_called()
        self.assertEqual(tx.state, 'pending')

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_cancel_return_cancels_unpaid_transaction(self):
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        url = self._build_url(EasyCheckoutController._return_url)
        order = {'data': {'payment_status': 'pending', 'total': self.amount, 'currency': 'CHF'}}
        token = payment_utils.generate_access_token(tx.reference, env=self.env)
        with patch(SEND_API_REQUEST, return_value=order):
            self._make_http_get_request(url, params={'ref': tx.reference, 'cancel': token})
        self._run_processing()

        self.assertEqual(tx.state, 'cancel')

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_cancel_return_without_valid_token_does_not_cancel(self):
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        url = self._build_url(EasyCheckoutController._return_url)
        order = {'data': {'payment_status': 'pending', 'total': self.amount, 'currency': 'CHF'}}
        with patch(SEND_API_REQUEST, return_value=order):
            self._make_http_get_request(url, params={'ref': tx.reference, 'cancel': '1'})
        self._run_processing()

        self.assertEqual(tx.state, 'pending')

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_cancel_return_keeps_pending_bank_transfer(self):
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        url = self._build_url(EasyCheckoutController._return_url)
        order = {'data': {
            'payment_status': 'pending_transfer', 'total': self.amount, 'currency': 'CHF',
        }}
        token = payment_utils.generate_access_token(tx.reference, env=self.env)
        with patch(SEND_API_REQUEST, return_value=order):
            self._make_http_get_request(url, params={'ref': tx.reference, 'cancel': token})
        self._run_processing()

        self.assertEqual(tx.state, 'pending')

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_paid_webhook_after_cancel_confirms_transaction(self):
        tx = self._create_transaction(
            'redirect', provider_reference=str(self.order_id), state='cancel'
        )
        body = self._easycheckout_event()

        self._post_webhook(body, self._easycheckout_signature(body))

        self._run_processing()

        self.assertEqual(tx.state, 'done')

    @mute_logger('odoo.addons.payment_easycheckout.controllers.main')
    def test_return_when_easycheckout_unreachable_leaves_transaction_pending(self):
        tx = self._create_transaction('redirect', provider_reference=str(self.order_id))
        url = self._build_url(EasyCheckoutController._return_url)
        with patch(SEND_API_REQUEST, side_effect=ValidationError("Service Unavailable")):
            response = self._make_http_get_request(url, params={'ref': tx.reference})
        self._run_processing()

        self.assertTrue(response.url.endswith('/payment/status'))
        self.assertEqual(tx.state, 'pending')

    # === CRON === #

    def test_cron_confirms_paid_pending_transaction(self):
        tx = self._create_transaction(
            'redirect', provider_reference=str(self.order_id), state='pending'
        )
        order = {'data': {'payment_status': 'paid', 'total': self.amount, 'currency': 'CHF'}}
        with patch(SEND_API_REQUEST, return_value=order):
            self.env['payment.transaction']._cron_easycheckout_poll_pending()
        self._run_processing()

        self.assertEqual(tx.state, 'done')

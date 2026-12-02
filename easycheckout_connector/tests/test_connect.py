from contextlib import contextmanager

from odoo.tests import tagged

from odoo.addons.easycheckout_connector.tests.common import EasyCheckoutConnectorCommon


@tagged('post_install', '-at_install')
class TestEasyCheckoutConnect(EasyCheckoutConnectorCommon):

    @contextmanager
    def _shared_test_cursor(self):
        """ New cursors of the registry reuse the test cursor (Odoo 18). """
        self.env.flush_all()
        self.registry.enter_test_mode(self.cr)
        try:
            yield
        finally:
            self.registry.leave_test_mode()

    def routes(self, webhook_url):
        return {
            ('POST', '/api/auth/login'): {'token': 'jwt', 'merchant': {'email': 'shop@example.ch'}},
            ('POST', '/api/auth/gateway-key'): {'apiKey': 'eck_live_new'},
            ('GET', '/api/merchant/webhooks'): {'endpoints': [
                {'id': 7, 'url': webhook_url},
                {'id': 8, 'url': 'https://other.example.ch/hook'},
            ]},
            ('DELETE', '/api/merchant/webhooks'): {'success': True},
            ('POST', '/api/v1/webhooks/endpoints'): {'data': {'secret': 'whsec_new'}},
            ('GET', '/api/integration/settings'): {
                'settings': {'email': 'shop@example.de', 'country': 'DE', 'defaultCurrency': 'EUR'},
            },
        }

    def test_connect_keeps_key_and_secret_but_not_the_password(self):
        webhook_url = self.company.get_base_url() + '/easycheckout_connector/webhook'
        wizard = self.env['easycheckout.connect'].create({
            'email': 'shop@example.ch', 'password': 'geheim',
        })
        # The web client saves the wizard before it calls the button.
        self.env.flush_all()
        # The wipe runs in a cursor of its own; in test mode it wraps the test cursor.
        with self._shared_test_cursor(), self.fake_api(self.routes(webhook_url)) as calls:
            wizard.action_connect()

        self.assertEqual(self.company.easycheckout_api_key, 'eck_live_new')
        self.assertEqual(self.company.easycheckout_webhook_secret, 'whsec_new')
        self.env.flush_all()
        self.env.cr.execute("SELECT password FROM easycheckout_connect WHERE id = %s", [wizard.id])
        self.assertIsNone(self.env.cr.fetchone()[0])
        # Only the endpoint of the earlier connection to this database is removed.
        deleted = [c[3] for c in calls if c[0] == 'DELETE']
        self.assertEqual(deleted, [{'id': 7}])
        # The account country decides the currency of new checkouts.
        self.assertEqual(self.company.easycheckout_country_id.code, 'DE')
        self.assertEqual(self.company.easycheckout_currency_id.name, 'EUR')
        self.assertEqual(self.company._easycheckout_currency().name, 'EUR')

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.easycheckout_connector.tests.common import EasyCheckoutConnectorCommon
from odoo.addons.easycheckout_connector.tests.test_account_settings import SETTINGS


ACTIVE = {
    'planEligible': True,
    'addonActive': True,
    'brandingHidden': True,
    'bookUrl': 'https://easycheckout.io/dashboard/addons',
    'emailDomain': {
        'configured': True, 'domain': 'muster.ch', 'verified': False,
        'dnsRecords': [
            {'type': 'cname', 'host': 'em123.muster.ch', 'value': 'u1.wl.sendgrid.net', 'valid': True},
            {'type': 'cname', 'host': 's1._domainkey.muster.ch', 'value': 's1.domainkey.u1.wl.sendgrid.net', 'valid': False},
        ],
        'fromEmail': 'shop@muster.ch', 'fromName': 'Muster AG',
    },
    'checkoutDomain': {
        'eligible': True, 'configured': True, 'domain': 'shop.muster.ch', 'verified': False,
        'wartetAufFreischaltung': True,
        'dnsRecords': [{'type': 'CNAME', 'host': 'shop', 'value': 'abc.up.railway.app', 'valid': False}],
        'verificationToken': 'railway-verify=123', 'verificationHost': '_railway-verify.shop',
        'automatisch': True,
    },
}
NOT_BOOKED = {
    'planEligible': True,
    'addonActive': False,
    'brandingHidden': False,
    'bookUrl': 'https://easycheckout.io/dashboard/addons',
    'emailDomain': None,
    'checkoutDomain': None,
}
EMPTY_DOMAINS = {
    **ACTIVE,
    'emailDomain': {'configured': False, 'domain': None, 'verified': False, 'dnsRecords': [],
                    'fromEmail': None, 'fromName': None},
    'checkoutDomain': {'eligible': True, 'configured': False, 'domain': None, 'verified': False,
                       'dnsRecords': []},
}


@tagged('post_install', '-at_install')
class TestEasyCheckoutWhiteLabel(EasyCheckoutConnectorCommon):

    def routes(self, status=None, extra=None):
        return {
            ('GET', '/api/integration/settings'): {'settings': dict(SETTINGS)},
            ('GET', '/api/emails'): {'templates': []},
            ('GET', '/api/integration/whitelabel'): {'whitelabel': status or ACTIVE},
            **(extra or {}),
        }

    def open_settings(self, status=None):
        with self.fake_api(self.routes(status)):
            return self.env['easycheckout.account.settings'].create({})

    def test_reads_status_and_dns_records(self):
        settings = self.open_settings()
        self.assertTrue(settings.wl_available)
        self.assertTrue(settings.wl_addon_active)
        self.assertTrue(settings.wl_branding_hidden)
        self.assertEqual(settings.wl_mail_current_domain, 'muster.ch')
        self.assertFalse(settings.wl_mail_verified)
        self.assertEqual(settings.wl_mail_from_email, 'shop@muster.ch')
        self.assertEqual(len(settings.wl_mail_record_ids), 2)
        self.assertEqual(settings.wl_mail_record_ids.mapped('record_type'), ['CNAME', 'CNAME'])
        self.assertEqual(settings.wl_mail_record_ids.mapped('valid'), [True, False])
        self.assertEqual(settings.wl_checkout_current_domain, 'shop.muster.ch')
        self.assertTrue(settings.wl_checkout_waiting)
        self.assertEqual(settings.wl_checkout_record_ids.host, 'shop')
        self.assertEqual(settings.wl_checkout_verification_token, 'railway-verify=123')

    def test_not_booked_offers_dashboard(self):
        settings = self.open_settings(NOT_BOOKED)
        self.assertTrue(settings.wl_available)
        self.assertFalse(settings.wl_addon_active)
        self.assertFalse(settings.wl_mail_available)
        self.assertFalse(settings.wl_checkout_available)
        action = settings.action_wl_book()
        self.assertEqual(action['type'], 'ir.actions.act_url')
        self.assertEqual(action['url'], 'https://easycheckout.io/dashboard/addons')

    def test_unavailable_does_not_block_settings(self):
        def refuse(_json, _params):
            raise UserError("easyCheckout refused the request: Not found")
        with self.fake_api(self.routes(extra={('GET', '/api/integration/whitelabel'): refuse})):
            settings = self.env['easycheckout.account.settings'].create({})
        self.assertEqual(settings.company_name, 'Muster AG')
        self.assertFalse(settings.wl_available)
        self.assertIn('Not found', settings.wl_error)

    def test_add_mail_domain(self):
        settings = self.open_settings(EMPTY_DOMAINS)
        settings.write({
            'wl_mail_domain': ' Muster.CH ', 'wl_mail_from_email': 'shop@muster.ch',
            'wl_mail_from_name': 'Muster AG',
        })
        with self.fake_api(self.routes(extra={
            ('POST', '/api/email-domain'): {'success': True, 'domain': 'muster.ch', 'message': 'Angelegt'},
        })) as calls:
            action = settings.action_wl_mail_create()
        self.assertIn(('POST', '/api/email-domain', {
            'domain': 'muster.ch', 'fromEmail': 'shop@muster.ch', 'fromName': 'Muster AG',
        }, None), calls)
        # Reloaded: the status after the request, on the white label view of the same record.
        self.assertEqual(settings.wl_mail_current_domain, 'muster.ch')
        self.assertEqual(len(settings.wl_mail_record_ids), 2)
        self.assertEqual(settings.wl_message, 'Angelegt')
        self.assertEqual(action['res_id'], settings.id)
        self.assertEqual(
            action['views'][0][0],
            self.env.ref('easycheckout_connector.easycheckout_account_settings_view_form_whitelabel').id,
        )

    def test_spoofed_sender_shows_error(self):
        settings = self.open_settings(EMPTY_DOMAINS)
        settings.write({'wl_mail_domain': 'muster.ch', 'wl_mail_from_email': 'ceo@bank.ch'})

        def refuse(_json, _params):
            raise UserError("easyCheckout refused the request: Die Absenderadresse muss auf muster.ch liegen")
        with self.fake_api(self.routes(extra={('POST', '/api/email-domain'): refuse})), \
                self.assertRaisesRegex(UserError, 'muster.ch liegen'):
            settings.action_wl_mail_create()

    def test_sender_sends_only_changes(self):
        verified = {**ACTIVE, 'emailDomain': {**ACTIVE['emailDomain'], 'verified': True}}
        settings = self.open_settings(verified)
        settings.wl_mail_from_name = 'Muster Shop'
        with self.fake_api(self.routes(verified, extra={
            ('PUT', '/api/email-domain/sender'): {'success': True},
        })) as calls:
            settings.action_wl_mail_sender()
        self.assertIn(('PUT', '/api/email-domain/sender', {'fromName': 'Muster Shop'}, None), calls)

    def test_verify_and_remove(self):
        settings = self.open_settings()
        with self.fake_api(self.routes(extra={
            ('POST', '/api/email-domain/verify'): {'success': True, 'verified': False, 'message': 'DKIM fehlt'},
            ('POST', '/api/checkout-domain/verify'): {'verified': True},
            ('DELETE', '/api/checkout-domain'): {'success': True},
        })) as calls:
            settings.action_wl_mail_verify()
            self.assertEqual(settings.wl_message, 'DKIM fehlt')
            settings.action_wl_checkout_verify()
            settings.action_wl_checkout_remove()
        self.assertEqual(
            [call[:2] for call in calls if call[0] != 'GET'],
            [('POST', '/api/email-domain/verify'), ('POST', '/api/checkout-domain/verify'),
             ('DELETE', '/api/checkout-domain')],
        )

    def test_add_checkout_domain_needs_domain(self):
        settings = self.open_settings(EMPTY_DOMAINS)
        with self.fake_api(self.routes()) as calls, self.assertRaises(UserError):
            settings.action_wl_checkout_create()
        self.assertFalse([call for call in calls if call[0] != 'GET'])

    def test_only_managers_change(self):
        settings = self.open_settings()
        user = self.env['res.users'].create({
            'name': 'Buchhalterin', 'login': 'buchhalterin.wl@example.ch',
            'company_id': self.company.id, 'company_ids': [(6, 0, self.company.ids)],
            'groups_id': [(6, 0, [self.env.ref('account.group_account_invoice').id])],
        })
        with self.fake_api(self.routes(extra={
            ('DELETE', '/api/email-domain'): {'success': True},
        })) as calls, self.assertRaises(Exception):
            settings.with_user(user).action_wl_mail_remove()
        self.assertFalse([call for call in calls if call[0] != 'GET'])

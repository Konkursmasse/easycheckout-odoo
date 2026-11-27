import base64

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.easycheckout_connector.tests.common import EasyCheckoutConnectorCommon


# A 1x1 PNG.
PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='
)

SETTINGS = {
    'email': 'shop@example.ch',
    'companyName': 'Muster AG',
    'street': 'Bahnhofstrasse 1',
    'postalCode': '8001',
    'city': 'Zürich',
    'phone': None,
    'vatNumber': None,
    'invoiceIntro': None,
    'invoiceClosing': None,
    'iban': 'CH9300762011623852957',
    'qrIban': None,
    'qrPaymentEnabled': False,
    'sendOrderConfirmationEmail': True,
    'sendOrderInvoiceEmail': True,
    'hasLogo': True,
    'country': 'CH',
    'defaultCurrency': 'CHF',
}


@tagged('post_install', '-at_install')
class TestEasyCheckoutAccountSettings(EasyCheckoutConnectorCommon):

    def routes(self, extra=None, templates=None):
        return {
            ('GET', '/api/integration/settings'): {'settings': dict(SETTINGS)},
            ('GET', '/api/emails'): {'templates': templates or []},
            ('GET', '/api/integration/whitelabel'): {'whitelabel': {}},
            ('PUT', '/api/integration/settings'): {'settings': dict(SETTINGS)},
            ('POST', '/api/emails'): {'template': {}},
            ('DELETE', '/api/emails/77'): {'success': True},
            ('POST', '/api/merchant/logo'): {'logoUrl': 'x'},
            ('DELETE', '/api/merchant/logo'): {'success': True},
            **(extra or {}),
        }

    def open_settings(self, templates=None):
        with self.fake_api(self.routes(templates=templates)):
            return self.env['easycheckout.account.settings'].create({})

    def test_loads_settings_and_templates(self):
        settings = self.open_settings(templates=[
            {'id': 77, 'type': 'confirmation', 'subject': 'Danke', 'body': 'Hallo {{customer_name}}'},
        ])
        self.assertEqual(settings.company_name, 'Muster AG')
        self.assertEqual(settings.iban, 'CH9300762011623852957')
        self.assertTrue(settings.send_order_confirmation_email)
        self.assertTrue(settings.has_logo)
        self.assertEqual(len(settings.mail_ids), 6)
        # Shown, not editable, and kept on the company for new checkouts.
        self.assertEqual(settings.account_country_id.code, 'CH')
        self.assertEqual(settings.account_currency_id.name, 'CHF')
        self.assertEqual(self.company.easycheckout_currency_id.name, 'CHF')
        confirmation = settings.mail_ids.filtered(lambda m: m.mail_type == 'confirmation')
        self.assertEqual(confirmation.template_id, 77)
        self.assertEqual(confirmation.subject, 'Danke')
        self.assertTrue(confirmation.is_custom)

    def test_save_sends_only_changes(self):
        settings = self.open_settings()
        settings.write({'city': 'Winterthur', 'send_order_invoice_email': False, 'phone': ' '})
        with self.fake_api(self.routes()) as calls:
            settings.action_save()
        puts = [call for call in calls if call[0] == 'PUT']
        self.assertEqual(len(puts), 1)
        # The blank phone was empty before: nothing to send for it.
        self.assertEqual(puts[0][2], {'city': 'Winterthur', 'sendOrderInvoiceEmail': False})
        self.assertFalse([call for call in calls if call[1] == '/api/emails'])

    def test_nothing_changed_sends_nothing(self):
        settings = self.open_settings()
        with self.fake_api(self.routes()) as calls:
            settings.action_save()
        self.assertEqual(calls, [])

    def test_iban_is_never_sent(self):
        settings = self.open_settings()
        settings.write({'company_name': 'Neu AG'})
        with self.fake_api(self.routes()) as calls:
            settings.action_save()
        for _method, _endpoint, payload, _params in calls:
            self.assertNotIn('iban', payload or {})
            self.assertNotIn('qrIban', payload or {})
            self.assertNotIn('email', payload or {})

    def test_template_create_and_reset(self):
        settings = self.open_settings(templates=[
            {'id': 77, 'type': 'confirmation', 'subject': 'Danke', 'body': 'Hallo'},
        ])
        refund = settings.mail_ids.filtered(lambda m: m.mail_type == 'refund')
        confirmation = settings.mail_ids.filtered(lambda m: m.mail_type == 'confirmation')
        refund.write({'subject': 'Rückerstattung', 'body': 'Ihr Geld kommt zurück.'})
        confirmation.write({'subject': False, 'body': False})
        with self.fake_api(self.routes()) as calls:
            settings.action_save()
        posts = [call for call in calls if call[:2] == ('POST', '/api/emails')]
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][2]['type'], 'refund')
        self.assertEqual(posts[0][2]['subject'], 'Rückerstattung')
        self.assertIn(('DELETE', '/api/emails/77', None, None), calls)

    def test_template_needs_subject_and_text(self):
        settings = self.open_settings()
        settings.mail_ids.filtered(lambda m: m.mail_type == 'decline').subject = 'Nur Betreff'
        with self.fake_api(self.routes()), self.assertRaises(UserError):
            settings.action_save()

    def test_logo_upload_and_remove(self):
        settings = self.open_settings()
        settings.logo = base64.b64encode(PNG).decode()
        with self.fake_api(self.routes()) as calls:
            settings.action_save()
        self.assertEqual([call[:2] for call in calls], [('POST', '/api/merchant/logo')])

        settings = self.open_settings()
        settings.remove_logo = True
        with self.fake_api(self.routes()) as calls:
            settings.action_save()
        self.assertEqual([call[:2] for call in calls], [('DELETE', '/api/merchant/logo')])

    def test_other_company_refused(self):
        other = self.env['res.company'].create({'name': 'Andere AG'})
        with self.fake_api(self.routes()) as calls, self.assertRaises(UserError):
            self.env['easycheckout.account.settings'].create({'company_id': other.id})
        self.assertFalse([call for call in calls if call[0] != 'GET'])

    def test_only_managers_save(self):
        settings = self.open_settings()
        settings.city = 'Bern'
        user = self.env['res.users'].create({
            'name': 'Buchhalterin', 'login': 'buchhalterin@example.ch',
            'company_id': self.company.id, 'company_ids': [(6, 0, self.company.ids)],
            'groups_id': [(6, 0, [self.env.ref('account.group_account_invoice').id])],
        })
        with self.fake_api(self.routes()) as calls, self.assertRaises(Exception):
            settings.with_user(user).action_save()
        self.assertEqual(calls, [])

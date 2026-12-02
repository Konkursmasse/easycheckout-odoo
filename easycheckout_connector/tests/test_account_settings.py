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
    'qrPaymentAvailable': True,
    'invoiceTexts': {'titel': 'Faktura'},
    'invoiceTextDefaults': {
        'titel': 'Rechnung', 'zahlbarBis': 'Zahlbar bis', 'fusszeile': '',
    },
    'invoiceTextKeys': ['titel', 'zahlbarBis', 'fusszeile'],
    'invoiceTextLabels': {
        'titel': 'Titel', 'zahlbarBis': 'Zahlbar bis', 'fusszeile': 'Fusszeile',
    },
    'invoiceTextMaxLength': {'titel': 60, 'zahlbarBis': 60, 'fusszeile': 500},
}


@tagged('post_install', '-at_install')
class TestEasyCheckoutAccountSettings(EasyCheckoutConnectorCommon):

    def routes(self, extra=None, templates=None, settings=None):
        return {
            ('GET', '/api/integration/settings'): {'settings': dict(SETTINGS, **(settings or {}))},
            ('GET', '/api/emails'): {'templates': templates or []},
            ('GET', '/api/integration/whitelabel'): {'whitelabel': {}},
            ('PUT', '/api/integration/settings'): {'settings': dict(SETTINGS)},
            ('POST', '/api/emails'): {'template': {}},
            ('DELETE', '/api/emails/77'): {'success': True},
            ('POST', '/api/merchant/logo'): {'logoUrl': 'x'},
            ('DELETE', '/api/merchant/logo'): {'success': True},
            **(extra or {}),
        }

    def open_settings(self, templates=None, settings=None):
        with self.fake_api(self.routes(templates=templates, settings=settings)):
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
            'group_ids': [(6, 0, [self.env.ref('account.group_account_invoice').id])],
        })
        with self.fake_api(self.routes()) as calls, self.assertRaises(Exception):
            settings.with_user(user).action_save()
        self.assertEqual(calls, [])

    # === Invoice labels === #

    def test_loads_invoice_labels(self):
        settings = self.open_settings()
        self.assertTrue(settings.invoice_labels_available)
        # The footer is a text field of its own, not a line.
        self.assertEqual(settings.invoice_label_ids.mapped('key'), ['titel', 'zahlbarBis'])
        title = settings.invoice_label_ids.filtered(lambda l: l.key == 'titel')
        self.assertEqual((title.label, title.default_text, title.text), ('Titel', 'Rechnung', 'Faktura'))
        due = settings.invoice_label_ids.filtered(lambda l: l.key == 'zahlbarBis')
        self.assertFalse(due.text)
        self.assertFalse(settings.invoice_footer)

    def test_invoice_labels_send_only_changes(self):
        settings = self.open_settings()
        settings.invoice_label_ids.filtered(lambda l: l.key == 'zahlbarBis').text = 'Fällig am'
        settings.invoice_footer = 'Danke für Ihren Einkauf.'
        with self.fake_api(self.routes()) as calls:
            settings.action_save()
        puts = [call for call in calls if call[0] == 'PUT']
        self.assertEqual(puts[0][2], {'invoiceTexts': {
            'zahlbarBis': 'Fällig am', 'fusszeile': 'Danke für Ihren Einkauf.',
        }})

    def test_invoice_label_reset_sends_none(self):
        settings = self.open_settings()
        title = settings.invoice_label_ids.filtered(lambda l: l.key == 'titel')
        action = title.action_reset()
        self.assertEqual(action['res_id'], settings.id)
        self.assertFalse(title.text)
        with self.fake_api(self.routes()) as calls:
            settings.action_save()
        self.assertEqual([call for call in calls if call[0] == 'PUT'][0][2],
                         {'invoiceTexts': {'titel': None}})

    def test_reset_all_invoice_labels(self):
        settings = self.open_settings()
        settings.invoice_footer = 'Fuss'
        settings.action_reset_invoice_labels()
        self.assertFalse(any(settings.invoice_label_ids.mapped('text')))
        self.assertFalse(settings.invoice_footer)
        with self.fake_api(self.routes()) as calls:
            settings.action_save()
        # The footer was empty before: only the own title goes back to the standard.
        self.assertEqual([call for call in calls if call[0] == 'PUT'][0][2],
                         {'invoiceTexts': {'titel': None}})

    def test_invoice_label_too_long(self):
        settings = self.open_settings()
        settings.invoice_label_ids.filtered(lambda l: l.key == 'titel').text = 'x' * 61
        with self.fake_api(self.routes()) as calls, self.assertRaises(UserError):
            settings.action_save()
        self.assertEqual(calls, [])

    def test_older_easycheckout_without_labels(self):
        settings = self.open_settings(settings={
            'invoiceTextKeys': None, 'invoiceTexts': None, 'qrPaymentAvailable': None,
        })
        self.assertFalse(settings.invoice_labels_available)
        self.assertFalse(settings.invoice_label_ids)
        settings.city = 'Bern'
        with self.fake_api(self.routes()) as calls:
            settings.action_save()
        self.assertNotIn('invoiceTexts', [call for call in calls if call[0] == 'PUT'][0][2])

    # === QR bill === #

    def test_qr_bill_needs_swiss_iban(self):
        settings = self.open_settings(settings={'qrPaymentAvailable': False, 'iban': 'DE89370400440532013000'})
        self.assertFalse(settings.qr_payment_available)
        self.assertFalse(self.company.easycheckout_qr_available)
        settings.qr_payment_enabled = True
        with self.fake_api(self.routes()) as calls, self.assertRaises(UserError):
            settings.action_save()
        self.assertEqual(calls, [])

    def test_qr_bill_with_swiss_iban(self):
        settings = self.open_settings()
        self.assertTrue(self.company.easycheckout_qr_available)
        settings.qr_payment_enabled = True
        with self.fake_api(self.routes()) as calls:
            settings.action_save()
        self.assertEqual([call for call in calls if call[0] == 'PUT'][0][2], {'qrPaymentEnabled': True})

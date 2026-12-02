from odoo.tests import Form, tagged

from odoo.addons.easycheckout_connector.tests.common import EasyCheckoutConnectorCommon
from odoo.addons.easycheckout_connector.tests.test_account_settings import SETTINGS
from odoo.addons.easycheckout_connector.tests.test_whitelabel import ACTIVE


@tagged('post_install', '-at_install')
class TestEasyCheckoutSettingsForm(EasyCheckoutConnectorCommon):
    """ Save the settings the way the web client does.

    The client creates the wizard with what its view holds, readonly fields only with
    force_save. The label and e-mail lines came without their hidden keys, and saving in the
    browser failed with "Missing required field 'Key'"; the loaded values were lost, so every
    field counted as changed. The model tests wrote to the records directly and did not see it.
    """

    def routes(self):
        return {
            ('GET', '/api/integration/settings'): {'settings': dict(SETTINGS)},
            ('GET', '/api/emails'): {'templates': [
                {'id': 77, 'type': 'confirmation', 'subject': 'Danke', 'body': 'Hallo'},
            ]},
            ('GET', '/api/integration/whitelabel'): {'whitelabel': ACTIVE},
            ('PUT', '/api/integration/settings'): {'settings': dict(SETTINGS)},
        }

    def save_form(self):
        with self.fake_api(self.routes()):
            form = Form(self.env['easycheckout.account.settings'])
            with form.invoice_label_ids.edit(1) as line:
                line.text = 'Fällig am'
            return form.save()

    def test_lines_keep_their_keys(self):
        settings = self.save_form()
        self.assertEqual(settings.invoice_label_ids.mapped('key'), ['titel', 'zahlbarBis'])
        self.assertEqual(settings.invoice_label_ids[0].loaded_text, 'Faktura')
        self.assertTrue(all(settings.mail_ids.mapped('mail_type')))
        confirmation = settings.mail_ids.filtered(lambda m: m.mail_type == 'confirmation')
        self.assertEqual(confirmation.template_id, 77)
        self.assertEqual(confirmation.loaded_subject, 'Danke')
        self.assertEqual(confirmation.body, 'Hallo')
        self.assertEqual(settings.iban, 'CH9300762011623852957')

    def test_save_sends_only_the_change(self):
        settings = self.save_form()
        with self.fake_api(self.routes()) as calls:
            settings.action_save()
        self.assertEqual([call[:3] for call in calls],
                         [('PUT', '/api/integration/settings', {'invoiceTexts': {'zahlbarBis': 'Fällig am'}})])

    def test_white_label_view_reads_again(self):
        settings = self.save_form()
        with self.fake_api(self.routes()):
            settings.action_wl_manage()
        self.assertEqual(settings.wl_mail_record_ids.mapped('host'),
                         ['em123.muster.ch', 's1._domainkey.muster.ch'])
        self.assertTrue(all(settings.wl_mail_record_ids.mapped('kind')))
        self.assertEqual(settings.wl_mail_loaded_from_email, 'shop@muster.ch')

    def test_menu_opens_a_saved_wizard(self):
        """ The lines need a saved wizard for their buttons ("Please save your changes first"). """
        with self.fake_api(self.routes()):
            action = self.env['easycheckout.account.settings'].action_open_settings()
        settings = self.env['easycheckout.account.settings'].browse(action['res_id'])
        self.assertTrue(settings.exists())
        self.assertEqual(action['target'], 'new')
        title = settings.invoice_label_ids.filtered(lambda line: line.key == 'titel')
        self.assertEqual(title.text, 'Faktura')
        title.action_reset()
        self.assertFalse(title.text)
        menu_action = self.env.ref('easycheckout_connector.action_easycheckout_account_settings_open')
        self.assertEqual(
            self.env.ref('easycheckout_connector.menu_easycheckout_account_settings').action, menu_action
        )

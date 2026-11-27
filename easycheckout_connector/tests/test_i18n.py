from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestEasyCheckoutGerman(TransactionCase):
    """ The German translation is shipped and loaded (i18n/de.po). """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['res.lang']._activate_lang('de_DE')
        cls.env['ir.module.module']._load_module_terms(
            ['easycheckout_connector'], ['de_DE'], overwrite=True,
        )

    def test_field_labels_in_german(self):
        Settings = self.env['easycheckout.account.settings'].with_context(lang='de_DE')
        labels = Settings.fields_get(['invoice_footer', 'invoice_label_ids'], ['string'])
        self.assertEqual(labels['invoice_footer']['string'], "Fusszeile der Rechnung")
        self.assertEqual(labels['invoice_label_ids']['string'], "Beschriftungen der Rechnung")

    def test_messages_in_german(self):
        env = self.env(context=dict(self.env.context, lang='de_DE'))
        self.assertEqual(env._("Choose at least one payment method."),
                         "Wählen Sie mindestens eine Zahlungsart.")

    def test_tax_names_stay_untranslated(self):
        # The module finds its own taxes and tax groups by these names: a translation would
        # make a German user create a second tax group next to the first one.
        env = self.env(context=dict(self.env.context, lang='de_DE'))
        self.assertEqual(env._("VAT %s%%", "8.1"), "VAT 8.1%")

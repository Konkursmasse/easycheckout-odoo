from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestEasyCheckoutPaymentGerman(TransactionCase):
    """ The German translation of the payment app is shipped and loaded (i18n/de.po). """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['res.lang']._activate_lang('de_DE')
        cls.env['ir.module.module']._load_module_terms(
            ['payment_easycheckout'], ['de_DE'], overwrite=True,
        )

    def test_messages_in_german(self):
        env = self.env(context=dict(self.env.context, lang='de_DE'))
        self.assertEqual(env._("Please enter the API key first."),
                         "Bitte geben Sie zuerst den API-Schlüssel ein.")

    def test_payment_method_in_german(self):
        method = self.env.ref('payment_easycheckout.payment_method_sepa_direct_debit')
        self.assertEqual(method.with_context(lang='de_DE').name, "SEPA-Lastschrift")

{
    'name': 'easyCheckout Payment Provider – Cards, Apple Pay, Klarna',
    'version': '18.0.1.2.1',
    'category': 'Website/eCommerce',
    'sequence': 350,
    'summary': "Payment provider for Odoo eCommerce, portal and invoices: cards, Apple Pay, Google Pay, Klarna, SEPA Direct Debit, iDEAL, Bancontact, EPS and TWINT.",
    'author': 'lokal werbung GmbH',
    'website': 'https://easycheckout.io',
    'depends': ['payment'],
    'data': [
        'views/payment_easycheckout_templates.xml',
        'views/payment_provider_views.xml',

        'data/payment_provider_data.xml',
        'data/ir_cron_data.xml',
    ],
    'images': ['static/description/banner.png'],
    'post_init_hook': 'post_init_hook',
    'uninstall_hook': 'uninstall_hook',
    'license': 'LGPL-3',
    'installable': True,
}

{
    'name': 'easyCheckout – TWINT & Card Payments',
    'version': '18.0.1.0.1',
    'category': 'Accounting/Payment Providers',
    'sequence': 350,
    'summary': "Accept cards, Apple Pay, Google Pay, TWINT, SEPA Direct Debit and Klarna with easyCheckout.",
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

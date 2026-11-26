{
    'name': 'easyCheckout – Checkouts & Accounting',
    'version': '19.0.1.2.2',
    'category': 'Accounting/Accounting',
    'sequence': 351,
    'summary': "Sell with easyCheckout checkout pages and book every sale, fee and payout in Odoo.",
    'author': 'lokal werbung GmbH',
    'website': 'https://easycheckout.io',
    'depends': ['account', 'product'],
    'data': [
        'security/ir.access.csv',

        'data/product_data.xml',
        'data/ir_cron_data.xml',

        'wizard/easycheckout_connect_views.xml',
        'wizard/easycheckout_wizard_views.xml',
        'wizard/easycheckout_account_settings_views.xml',
        'views/easycheckout_checkout_views.xml',
        'views/easycheckout_order_views.xml',
        'views/easycheckout_payout_views.xml',
        'views/res_config_settings_views.xml',
        'views/easycheckout_menus.xml',
    ],
    'images': ['static/description/banner.png'],
    'license': 'LGPL-3',
    'installable': True,
    'application': True,
}

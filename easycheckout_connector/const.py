DEFAULT_API_URL = 'https://easycheckout.io'

# The key of the connector may manage checkouts and read orders and payouts.
INTEGRATION = 'odoo_connector'

# Currencies of easyCheckout: the account country decides (CH: CHF; DE, AT, FR, IT: EUR).
CURRENCIES = ('CHF', 'EUR')
FALLBACK_CURRENCY = 'CHF'

# VAT rates per account country, the standard rate first. Used to recognize the rate of an older
# order that does not record it. Since 27.11.2026 easyCheckout records the rate of every item.
VAT_RATES_BY_COUNTRY = {
    'CH': (8.1, 3.8, 2.6),
    'LI': (8.1, 3.8, 2.6),
    'DE': (19.0, 7.0),
    'AT': (20.0, 13.0, 10.0),
    'FR': (20.0, 10.0, 5.5, 2.1),
    'IT': (22.0, 10.0, 5.0, 4.0),
}
FALLBACK_VAT_COUNTRY = 'CH'

# TWINT exists only in Swiss francs.
CHF_ONLY_PAYMENT_METHODS = ('twint',)

WEBHOOK_EVENTS = ['order.created', 'order.paid', 'order.refunded', 'order.partially_refunded']
WEBHOOK_TOLERANCE = 300  # Seconds.

# Payment method on easyCheckout -> field of the checkout in Odoo.
PAYMENT_METHOD_FIELDS = {
    'card': 'pay_card',
    'twint': 'pay_twint',
    'apple_pay': 'pay_apple_pay',
    'google_pay': 'pay_google_pay',
    'klarna': 'pay_klarna',
    'sepa_debit': 'pay_sepa_debit',
    'bancontact': 'pay_bancontact',
    'eps': 'pay_eps',
    'giropay': 'pay_giropay',
    'ideal': 'pay_ideal',
}

PRODUCT_TYPES = [
    ('digital', "Digital / Service"),
    ('physical', "Physical"),
    ('food', "Food"),
    ('tickets', "Tickets"),
]

RECURRING_INTERVALS = [
    ('month', "Monthly"),
    ('year', "Yearly"),
]

CATEGORY_SELECTION = [
    ('multiple', "Several products"),
    ('single', "One product"),
]

CUSTOM_FIELD_TYPES = [
    ('text', "Text"),
    ('checkbox', "Checkboxes"),
]

# Design of the checkout page: key on easyCheckout -> field in Odoo.
DESIGN_FIELDS = {
    'primaryColor': 'design_primary_color',
    'textColor': 'design_text_color',
    'backgroundColor': 'design_background_color',
    'buttonColor': 'design_button_color',
    'buttonTextColor': 'design_button_text_color',
    'borderRadius': 'design_border_radius',
    'logoUrl': 'design_logo_url',
}

# The design easyCheckout gives a checkout created in its dashboard. A checkout created through
# the API starts without one, and the checkout page has no fallback for some of these colors.
DESIGN_DEFAULTS = {
    'primaryColor': '#4F46E5',
    'textColor': '#111827',
    'backgroundColor': '#FFFFFF',
    'buttonColor': '#4F46E5',
    'buttonTextColor': '#FFFFFF',
    'borderRadius': 12,
}

PAID_STATUSES = ('paid', 'partially_refunded', 'refunded')
# Orders paid by bank transfer or QR bill wait until the merchant confirms the payment.
WAITING_STATUSES = ('pending_transfer', 'pending_qr')

# Orders polled per run; the webhook is the main path, polling only catches up.
ORDER_POLL_LIMIT = 50
PAYOUT_POLL_LIMIT = 30

# Line types of a payout that belong to a sale or refund of an order.
PAYOUT_PAYMENT_TYPES = ('charge', 'payment')
PAYOUT_REFUND_TYPES = ('refund', 'payment_refund')

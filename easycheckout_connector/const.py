DEFAULT_API_URL = 'https://easycheckout.io'

# The key of the connector may manage checkouts and read orders and payouts.
INTEGRATION = 'odoo_connector'

WEBHOOK_EVENTS = ['order.paid', 'order.refunded', 'order.partially_refunded']
WEBHOOK_TOLERANCE = 300  # Seconds.

PAYMENT_METHODS = [
    ('card', "Card"),
    ('twint', "TWINT"),
]

PRODUCT_TYPES = [
    ('digital', "Digital"),
    ('physical', "Physical"),
    ('tickets', "Tickets"),
]

# Orders polled per run; the webhook is the main path, polling only catches up.
ORDER_POLL_LIMIT = 50
PAYOUT_POLL_LIMIT = 30

# Line types of a payout that belong to a sale or refund of an order.
PAYOUT_PAYMENT_TYPES = ('charge', 'payment')
PAYOUT_REFUND_TYPES = ('refund', 'payment_refund')

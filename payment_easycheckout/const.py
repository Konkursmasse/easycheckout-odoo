DEFAULT_API_URL = 'https://easycheckout.io'

# easyCheckout charges through Stripe. TWINT only works in CHF.
SUPPORTED_CURRENCIES = ['CHF', 'EUR']

# The codes of the payment methods to activate when easyCheckout is activated.
DEFAULT_PAYMENT_METHOD_CODES = {
    'card',
    'twint',
}

# Webhook events the module subscribes to.
WEBHOOK_EVENTS = [
    'order.paid',
    'order.failed',
    'order.refunded',
    'order.partially_refunded',
]

# Mapping of easyCheckout webhook events to the order status they report.
EVENT_STATUS_MAPPING = {
    'order.paid': 'paid',
    'order.failed': 'failed',
    'order.refunded': 'refunded',
    'order.partially_refunded': 'partially_refunded',
}

# easyCheckout order payment statuses that leave the transaction open. A failed attempt can be
# retried on the payment page; bank transfers and QR payments arrive later.
PENDING_STATUSES = ('pending', 'pending_transfer', 'pending_qr', 'failed')

# Maximum age, in seconds, of a signed webhook.
WEBHOOK_TOLERANCE = 300

# Pending transactions older than this many days are no longer polled.
POLL_MAX_AGE_DAYS = 3

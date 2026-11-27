import hashlib
import hmac
import json
import time
from contextlib import contextmanager
from unittest.mock import patch

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


REQUEST = (
    'odoo.addons.easycheckout_connector.models.res_company.ResCompany._easycheckout_request'
)


class EasyCheckoutConnectorCommon(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.currency = cls.company.currency_id
        cls.company.sudo().write({
            'easycheckout_api_key': 'eck_test_dummy',
            'easycheckout_webhook_secret': 'whsec_dummy',
            'easycheckout_fee_account_id': cls.company_data['default_account_expense'].id,
            # A Swiss account selling in the company currency, unless a test says otherwise.
            'easycheckout_country_id': cls.env.ref('base.ch').id,
            'easycheckout_currency_id': cls.currency.id,
        })
        cls.company._easycheckout_setup_accounting()
        cls.journal = cls.company.easycheckout_journal_id
        cls.clearing_account = cls.journal.default_account_id

    # === FAKE API === #

    @contextmanager
    def fake_api(self, routes):
        """ Answer the API requests of the module from `routes`.

        :param dict routes: `(method, endpoint)` -> response dict or callable(json, params).
        :return: The list of the requests made, as `(method, endpoint, json, params)`.
        """
        calls = []

        def request(company, method, endpoint, json=None, params=None, token=None, public=False,
                    files=None):
            calls.append((method, endpoint, json, params))
            answer = routes.get((method, endpoint))
            if answer is None:
                raise AssertionError(f"Unexpected API request {method} {endpoint}")
            return answer(json, params) if callable(answer) else answer

        with patch(REQUEST, new=request):
            yield calls

    def order_data(self, order_id=501, total=108.10, items=None, vat_amount=8.10, **values):
        return {
            'id': order_id,
            'order_number': f'EC-{order_id}',
            'checkout_id': None,
            'customer': {
                'email': 'kunde@example.ch', 'name': 'Anna Kunde', 'phone': None,
                'street': 'Bahnhofstrasse 1', 'postal_code': '8001', 'city': 'Zürich',
                'country': 'CH',
            },
            'items': items if items is not None else [
                {'productId': 31, 'name': 'Online-Kurs', 'price': total, 'quantity': 1,
                 'total': total},
            ],
            'subtotal': total,
            'vat_amount': vat_amount,
            'total': total,
            'currency': self.currency.name,
            'payment_method': 'twint',
            'payment_status': 'paid',
            'paid_at': '2026-10-27T16:28:54.316Z',
            'created_at': '2026-10-27T16:27:44.866Z',
            **values,
        }

    def import_order(self, data):
        with self.fake_api({}):
            return self.env['easycheckout.order']._easycheckout_import(
                self.company, data['id'], data=data
            )

    def clearing_balance(self):
        lines = self.env['account.move.line'].search([
            ('account_id', '=', self.clearing_account.id), ('parent_state', '=', 'posted'),
        ])
        return sum(lines.mapped('balance'))

    # === WEBHOOK === #

    def event_body(self, event_type='order.paid', order_id=501, **order):
        return json.dumps({
            'id': 'evt_0123', 'type': event_type, 'api_version': 'v1',
            'data': {'order': {'id': order_id, **order}},
        }).encode()

    def signature(self, body, secret='whsec_dummy', timestamp=None):
        timestamp = str(int(time.time()) if timestamp is None else timestamp)
        digest = hmac.new(secret.encode(), timestamp.encode() + b'.' + body, hashlib.sha256)
        return f't={timestamp},v1={digest.hexdigest()}'

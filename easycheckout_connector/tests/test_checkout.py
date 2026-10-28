from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.easycheckout_connector.tests.common import EasyCheckoutConnectorCommon


@tagged('post_install', '-at_install')
class TestEasyCheckoutCheckout(EasyCheckoutConnectorCommon):

    def routes(self):
        return {
            ('POST', '/api/v1/checkouts'): lambda json, params: {
                'data': {'id': 900, 'slug': json['slug']},
            },
            ('POST', '/api/v1/products'): lambda json, params: {'data': {'id': 910}},
            ('PUT', '/api/v1/checkouts/900'): {'data': {}},
            ('PUT', '/api/v1/products/910'): {'data': {}},
            ('DELETE', '/api/v1/checkouts/900'): {'data': {}},
            ('DELETE', '/api/v1/products/910'): {'data': {}},
        }

    def test_new_checkout_is_created_with_its_products(self):
        with self.fake_api(self.routes()) as calls:
            checkout = self.env['easycheckout.checkout'].create({
                'name': 'Online-Kurs Fotografie',
                'pay_twint': False,
                'line_ids': [(0, 0, {'name': 'Kurs', 'price': 99.0, 'vat_rate': 8.1})],
            })

        self.assertEqual(checkout.easycheckout_id, 900)
        self.assertTrue(checkout.slug.startswith('online-kurs-fotografie-'))
        self.assertTrue(checkout.url.endswith('/c/' + checkout.slug))
        self.assertEqual(checkout.line_ids.easycheckout_id, 910)
        create = next(c for c in calls if c[:2] == ('POST', '/api/v1/checkouts'))
        self.assertEqual(create[2]['payment_methods'], ['card'])
        self.assertEqual(create[2]['vat'], {'enabled': True, 'rate': 8.1, 'inclusive': True})
        product = next(c for c in calls if c[:2] == ('POST', '/api/v1/products'))
        self.assertEqual(product[2]['checkout_id'], 900)
        self.assertEqual(product[2]['price'], 99.0)

    def test_price_change_is_pushed(self):
        with self.fake_api(self.routes()):
            checkout = self.env['easycheckout.checkout'].create({
                'name': 'Kurs', 'line_ids': [(0, 0, {'name': 'Kurs', 'price': 99.0})],
            })
        with self.fake_api(self.routes()) as calls:
            checkout.line_ids.price = 79.0

        self.assertIn(('PUT', '/api/v1/products/910', calls[0][2], None), calls)
        self.assertEqual(calls[0][2]['price'], 79.0)

    def test_deleting_removes_it_on_easycheckout(self):
        with self.fake_api(self.routes()):
            checkout = self.env['easycheckout.checkout'].create({
                'name': 'Kurs', 'line_ids': [(0, 0, {'name': 'Kurs', 'price': 99.0})],
            })
        with self.fake_api(self.routes()) as calls:
            checkout.unlink()

        self.assertIn('/api/v1/checkouts/900', [c[1] for c in calls if c[0] == 'DELETE'])

    def test_taken_slug_is_retried(self):
        attempts = []

        def create(json, params):
            attempts.append(json['slug'])
            if len(attempts) == 1:
                raise UserError("easyCheckout refused the request: This slug is already taken.")
            return {'data': {'id': 900, 'slug': json['slug']}}

        routes = {**self.routes(), ('POST', '/api/v1/checkouts'): create}
        with self.fake_api(routes):
            checkout = self.env['easycheckout.checkout'].create({'name': 'Kurs'})

        self.assertEqual(len(attempts), 2)
        self.assertEqual(checkout.slug, attempts[1])

    def test_product_price_includes_its_tax(self):
        tax = self.env['account.tax'].create({
            'name': '8.1% excl.', 'amount': 8.1, 'type_tax_use': 'sale',
            'price_include_override': 'tax_excluded', 'company_id': self.company.id,
        })
        product = self.env['product.product'].create({
            'name': 'Workshop', 'type': 'service', 'list_price': 100.0,
            'taxes_id': [(6, 0, tax.ids)],
        })
        with self.fake_api(self.routes()):
            checkout = self.env['easycheckout.checkout'].create({
                'name': 'Workshop', 'line_ids': [(0, 0, {'product_id': product.id})],
            })

        line = checkout.line_ids
        self.assertEqual(line.price, 108.1)
        self.assertEqual(line.vat_rate, 8.1)
        self.assertEqual(line.product_type, 'digital')

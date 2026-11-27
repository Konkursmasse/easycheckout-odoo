import base64

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.easycheckout_connector.tests.common import EasyCheckoutConnectorCommon


# A 1x1 PNG.
PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='
)


@tagged('post_install', '-at_install')
class TestEasyCheckoutCheckout(EasyCheckoutConnectorCommon):

    def routes(self, extra=None):
        return {
            ('POST', '/api/v1/checkouts'): lambda json, params: {
                'data': {'id': 900, 'slug': json['slug']},
            },
            ('PUT', '/api/checkouts/900'): {'checkout': {}},
            ('POST', '/api/checkouts/900/products'): {'product': {'id': 910}},
            ('PUT', '/api/products/910'): {'product': {}},
            ('PUT', '/api/products/910/options'): {},
            ('POST', '/api/products/910/image'): {'success': True},
            ('DELETE', '/api/products/910/image'): {'success': True},
            ('POST', '/api/checkouts/900/categories'): {'category': {'id': 920}},
            ('PUT', '/api/categories/920'): {'category': {}},
            ('DELETE', '/api/categories/920'): {'success': True},
            ('DELETE', '/api/v1/checkouts/900'): {'data': {}},
            ('DELETE', '/api/v1/products/910'): {'data': {}},
            **(extra or {}),
        }

    def find(self, calls, method, endpoint):
        return [c for c in calls if c[:2] == (method, endpoint)]

    def test_new_checkout_is_created_with_its_products(self):
        with self.fake_api(self.routes()) as calls:
            checkout = self.env['easycheckout.checkout'].create({
                'name': 'Online-Kurs Fotografie',
                'pay_twint': False,
                'pay_klarna': True,
                'design_primary_color': '#ff0000',
                'line_ids': [(0, 0, {'name': 'Kurs', 'price': 99.0, 'vat_rate': 8.1})],
            })

        self.assertEqual(checkout.easycheckout_id, 900)
        self.assertTrue(checkout.slug.startswith('online-kurs-fotografie-'))
        self.assertTrue(checkout.url.endswith('/c/' + checkout.slug))
        self.assertEqual(checkout.line_ids.easycheckout_id, 910)
        settings = self.find(calls, 'PUT', '/api/checkouts/900')[0][2]
        self.assertEqual(settings['paymentMethods'], ['card', 'klarna'])
        self.assertEqual((settings['vatEnabled'], settings['vatRate'], settings['vatInclusive']),
                         (True, 8.1, True))
        self.assertEqual(settings['design']['primaryColor'], '#ff0000')
        product = self.find(calls, 'POST', '/api/checkouts/900/products')[0][2]
        self.assertEqual((product['name'], product['price']), ('Kurs', 99.0))

    def test_new_checkout_gets_the_default_design(self):
        # A checkout created through the API has no design; without colors the checkout page
        # showed a chosen option white on white.
        with self.fake_api(self.routes()) as calls:
            checkout = self.env['easycheckout.checkout'].create({'name': 'Shop'})
        design = self.find(calls, 'PUT', '/api/checkouts/900')[0][2]['design']
        self.assertEqual(design, {
            'primaryColor': '#4F46E5', 'textColor': '#111827', 'backgroundColor': '#FFFFFF',
            'buttonColor': '#4F46E5', 'buttonTextColor': '#FFFFFF', 'borderRadius': 12,
        })

        # Emptying a color in Odoo sends the default, not a design without that color.
        with self.fake_api(self.routes()) as calls:
            checkout.design_primary_color = False
        design = self.find(calls, 'PUT', '/api/checkouts/900')[0][2]['design']
        self.assertEqual(design['primaryColor'], '#4F46E5')

    def test_vat_follows_products_added_later(self):
        with self.fake_api(self.routes()):
            checkout = self.env['easycheckout.checkout'].create({'name': 'Shop'})
        with self.fake_api(self.routes()) as calls:
            line = self.env['easycheckout.checkout.line'].create({
                'checkout_id': checkout.id, 'name': 'T-Shirt', 'price': 25.0, 'vat_rate': 8.1,
            })
        settings = self.find(calls, 'PUT', '/api/checkouts/900')
        self.assertTrue(settings, "Adding a product with VAT must update the checkout")
        self.assertEqual((settings[-1][2]['vatEnabled'], settings[-1][2]['vatRate']), (True, 8.1))

        with self.fake_api(self.routes()) as calls:
            line.vat_rate = 2.6
        self.assertEqual(self.find(calls, 'PUT', '/api/checkouts/900')[-1][2]['vatRate'], 2.6)

        with self.fake_api(self.routes()) as calls:
            line.unlink()
        self.assertFalse(self.find(calls, 'PUT', '/api/checkouts/900')[-1][2]['vatEnabled'])

    def test_checkout_rate_ignores_products_without_vat(self):
        with self.fake_api(self.routes()) as calls:
            self.env['easycheckout.checkout'].create({
                'name': 'Buchhandlung',
                'line_ids': [
                    (0, 0, {'name': 'Gutschein', 'price': 50.0, 'vat_rate': 0.0}),
                    (0, 0, {'name': 'Buch', 'price': 30.0, 'vat_rate': 2.6}),
                    (0, 0, {'name': 'Kalender', 'price': 20.0, 'vat_rate': 2.6}),
                    (0, 0, {'name': 'Tasche', 'price': 15.0, 'vat_rate': 8.1}),
                ],
            })
        # A product without VAT listed first gave the checkout the rate 0 with VAT on.
        settings = self.find(calls, 'PUT', '/api/checkouts/900')[0][2]
        self.assertEqual((settings['vatEnabled'], settings['vatRate']), (True, 2.6))

    def test_checkout_rate_on_a_tie_is_the_highest(self):
        with self.fake_api(self.routes()) as calls:
            self.env['easycheckout.checkout'].create({
                'name': 'Laden',
                'line_ids': [
                    (0, 0, {'name': 'Buch', 'price': 30.0, 'vat_rate': 2.6}),
                    (0, 0, {'name': 'Tasche', 'price': 15.0, 'vat_rate': 8.1}),
                ],
            })
        self.assertEqual(self.find(calls, 'PUT', '/api/checkouts/900')[0][2]['vatRate'], 8.1)

    def test_product_without_vat_does_not_touch_the_checkout(self):
        with self.fake_api(self.routes()):
            checkout = self.env['easycheckout.checkout'].create({'name': 'Shop'})
        with self.fake_api(self.routes()) as calls:
            self.env['easycheckout.checkout.line'].create({
                'checkout_id': checkout.id, 'name': 'Gratis', 'price': 0.0,
            })
        self.assertFalse(self.find(calls, 'PUT', '/api/checkouts/900'))

    def test_saving_only_products_does_not_send_the_checkout_again(self):
        with self.fake_api(self.routes()):
            checkout = self.env['easycheckout.checkout'].create({
                'name': 'Shop', 'line_ids': [(0, 0, {'name': 'Kurs', 'price': 99.0, 'vat_rate': 8.1})],
            })
        # As the form saves it: only the products changed.
        with self.fake_api(self.routes()) as calls:
            checkout.write({'line_ids': [(1, checkout.line_ids.id, {'name': 'Kurs 2'})]})
        self.assertEqual([c[:2] for c in calls], [('PUT', '/api/products/910')])

        # A product with VAT added in the form updates the checkout once, not twice.
        with self.fake_api(self.routes({
            ('POST', '/api/checkouts/900/products'): {'product': {'id': 911}},
            ('PUT', '/api/products/911'): {'product': {}},
        })) as calls:
            checkout.write({'line_ids': [(0, 0, {'name': 'Buch', 'price': 30.0, 'vat_rate': 2.6})]})
        self.assertEqual(len(self.find(calls, 'PUT', '/api/checkouts/900')), 1)

        # A field of the checkout itself is still sent.
        with self.fake_api(self.routes()) as calls:
            checkout.write({'name': 'Shop 2', 'line_ids': [(1, checkout.line_ids[0].id, {'price': 98.0})]})
        self.assertEqual(self.find(calls, 'PUT', '/api/checkouts/900')[-1][2]['name'], 'Shop 2')

    def test_products_follow_the_kind_of_checkout(self):
        # easyCheckout issues tickets only for products of the kind "tickets": a checkout switched
        # to tickets with its products left on "digital" sold without a ticket.
        with self.fake_api(self.routes()):
            checkout = self.env['easycheckout.checkout'].create({
                'name': 'Konzert', 'product_type': 'digital',
                'line_ids': [
                    (0, 0, {'name': 'Eintritt', 'price': 30.0, 'product_type': 'digital'}),
                    (0, 0, {'name': 'Poster', 'price': 15.0, 'product_type': 'physical'}),
                ],
            })
        entry, poster = checkout.line_ids
        with self.fake_api(self.routes()) as calls:
            checkout.product_type = 'tickets'

        self.assertEqual(entry.product_type, 'tickets')
        self.assertEqual(poster.product_type, 'physical', "A kind set on purpose stays")
        sent = [c[2]['productType'] for c in self.find(calls, 'PUT', '/api/products/910')]
        self.assertEqual(sent, ['tickets'], "Only the changed product is sent, once")

        # A line changed in the same save keeps the kind chosen for it.
        with self.fake_api(self.routes()):
            checkout.write({
                'product_type': 'physical',
                'line_ids': [(1, entry.id, {'product_type': 'food'})],
            })
        self.assertEqual(entry.product_type, 'food')

        # Loading from easyCheckout does not touch the products: easyCheckout is the truth.
        checkout.with_context(easycheckout_no_sync=True).product_type = 'digital'
        self.assertEqual(poster.product_type, 'physical')

    def test_price_change_is_pushed(self):
        with self.fake_api(self.routes()):
            checkout = self.env['easycheckout.checkout'].create({
                'name': 'Kurs', 'line_ids': [(0, 0, {'name': 'Kurs', 'price': 99.0})],
            })
        with self.fake_api(self.routes()) as calls:
            checkout.line_ids.price = 79.0

        self.assertEqual([c[:2] for c in calls], [('PUT', '/api/products/910')])
        self.assertEqual(calls[0][2]['price'], 79.0)
        self.assertNotIn('githubRepo', calls[0][2])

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

        with self.fake_api(self.routes({('POST', '/api/v1/checkouts'): create})):
            checkout = self.env['easycheckout.checkout'].create({'name': 'Kurs'})

        self.assertEqual(len(attempts), 2)
        self.assertEqual(checkout.slug, attempts[1])

    def test_bank_transfer_alone_is_a_payment_method(self):
        with self.fake_api(self.routes()) as calls:
            self.env['easycheckout.checkout'].create({
                'name': 'Kurs', 'pay_card': False, 'pay_twint': False,
                'bank_transfer_enabled': True,
            })

        settings = self.find(calls, 'PUT', '/api/checkouts/900')[0][2]
        self.assertEqual(settings['paymentMethods'], [])
        self.assertTrue(settings['bankTransferEnabled'])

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

    def test_prices_without_vat(self):
        with self.fake_api(self.routes()) as calls:
            checkout = self.env['easycheckout.checkout'].create({
                'name': 'B2B', 'vat_inclusive': False,
                'line_ids': [(0, 0, {'name': 'Beratung', 'price': 100.0, 'vat_rate': 8.1})],
            })
        settings = self.find(calls, 'PUT', '/api/checkouts/900')[0][2]
        self.assertEqual((settings['vatEnabled'], settings['vatInclusive']), (True, False))

        with self.fake_api(self.routes()) as calls:
            checkout.vat_inclusive = True
        self.assertTrue(self.find(calls, 'PUT', '/api/checkouts/900')[-1][2]['vatInclusive'])

        # An Odoo product with VAT included gives its net price to a checkout without VAT.
        tax = self.env['account.tax'].create({
            'name': '8.1% incl.', 'amount': 8.1, 'type_tax_use': 'sale',
            'price_include_override': 'tax_included', 'company_id': self.company.id,
        })
        product = self.env['product.product'].create({
            'name': 'Workshop', 'type': 'service', 'list_price': 108.1,
            'taxes_id': [(6, 0, tax.ids)],
        })
        with self.fake_api(self.routes()):
            checkout.vat_inclusive = False
            line = self.env['easycheckout.checkout.line'].create({
                'checkout_id': checkout.id, 'product_id': product.id,
            })
        self.assertEqual(line.price, 100.0)

    def test_category_is_created_before_its_product(self):
        with self.fake_api(self.routes()) as calls:
            checkout = self.env['easycheckout.checkout'].create({'name': 'Shop'})
            checkout.write({'category_ids': [(0, 0, {'name': 'Kurse', 'single_product': True})]})
            checkout.write({'line_ids': [(0, 0, {
                'name': 'Kurs', 'price': 50.0, 'category_id': checkout.category_ids.id,
            })]})

        self.assertEqual(checkout.category_ids.easycheckout_id, 920)
        category = self.find(calls, 'POST', '/api/checkouts/900/categories')[0][2]
        self.assertTrue(category['singleProduct'])
        product = self.find(calls, 'POST', '/api/checkouts/900/products')[0][2]
        self.assertEqual(product['categoryId'], 920)

    def test_options_variants_and_info_fields_are_pushed(self):
        with self.fake_api(self.routes()):
            checkout = self.env['easycheckout.checkout'].create({
                'name': 'Shirts', 'line_ids': [(0, 0, {'name': 'Shirt', 'price': 30.0})],
            })
        line = checkout.line_ids
        with self.fake_api(self.routes()) as calls:
            line.write({
                'option_group_ids': [(0, 0, {'name': 'Grösse', 'option_ids': [
                    (0, 0, {'name': 'M', 'sequence': 1}),
                    (0, 0, {'name': 'XL', 'price_modifier': 5.0, 'sequence': 2}),
                ]})],
                'custom_field_ids': [(0, 0, {
                    'name': 'Farbe', 'field_type': 'checkbox', 'choices': 'Rot\nBlau\n',
                })],
            })
            line.action_generate_variants()
            xl = line.variant_ids.filtered(lambda v: v.option_ids.name == 'XL')
            line.write({'variant_ids': [(1, xl.id, {
                'track_inventory': True, 'inventory_count': 3, 'sku': 'SH-XL',
            })]})

        payload = self.find(calls, 'PUT', '/api/products/910/options')[-1][2]
        self.assertEqual(payload['groups'], [{'name': 'Grösse', 'options': [
            {'label': 'M', 'priceModifier': 0.0}, {'label': 'XL', 'priceModifier': 5.0},
        ]}])
        self.assertEqual(sorted(
            (v['key'], v['sku'], v['inventoryCount']) for v in payload['variants']
        ), [([0], None, None), ([1], 'SH-XL', 3)])
        self.assertEqual(payload['customFields'], [{
            'label': 'Farbe', 'fieldType': 'checkbox', 'required': False, 'options': ['Rot', 'Blau'],
        }])

    def test_image_is_uploaded(self):
        with self.fake_api(self.routes()) as calls:
            self.env['easycheckout.checkout'].create({
                'name': 'Kurs', 'line_ids': [(0, 0, {
                    'name': 'Kurs', 'price': 10.0, 'image': base64.b64encode(PNG).decode(),
                })],
            })

        self.assertEqual(len(self.find(calls, 'POST', '/api/products/910/image')), 1)

    def test_checkout_is_loaded_from_easycheckout(self):
        remote = {
            'id': 900, 'slug': 'shop-ab12', 'name': 'Shop', 'description': 'Alles',
            'isActive': True, 'currency': 'CHF', 'paymentMethods': '["twint","klarna"]',
            'bankTransferEnabled': True, 'productType': 'physical', 'deliveryEnabled': True,
            'vatInclusive': False,
            'categorySelection': 'single',
            'design': '{"primaryColor":"#123456","borderRadius":"12","headerStyle":"big"}',
            'categories': [{'id': 920, 'name': 'Shirts', 'singleProduct': False,
                            'allowQuantity': True, 'sortOrder': 1}],
            'products': [{
                'id': 910, 'name': 'Shirt', 'price': 30.0, 'vatRate': 8.1, 'categoryId': 920,
                'productType': 'physical', 'isActive': True, 'sortOrder': 1,
                'trackInventory': True, 'inventoryCount': 7, 'maxPerCustomer': 2,
                'recurringInterval': None, 'deliveryFee': 4.5,
                'imageUrl': 'data:image/png;base64,' + base64.b64encode(PNG).decode(),
                'optionGroups': [{'name': 'Grösse', 'options': [
                    {'id': 51, 'label': 'M', 'priceModifier': 0},
                    {'id': 52, 'label': 'XL', 'priceModifier': 5},
                ]}],
                'variants': [{'optionKey': '52', 'sku': 'SH-XL', 'inventoryCount': 3,
                              'isActive': True}],
                'customFields': [{'label': 'Name', 'fieldType': 'text', 'required': True,
                                  'options': '[]'}],
            }],
        }
        routes = self.routes({
            ('GET', '/api/v1/checkouts'): {
                'data': [{'id': 900, 'name': 'Shop', 'slug': 'shop-ab12'}],
            },
            ('GET', '/api/checkouts/900'): {'checkout': remote},
        })
        with self.fake_api(routes) as calls:
            self.env['easycheckout.checkout'].with_company(
                self.company
            ).action_import_from_easycheckout()

        self.assertFalse([c for c in calls if c[0] != 'GET'], "Loading must not write back.")
        checkout = self.env['easycheckout.checkout'].search([('easycheckout_id', '=', 900)])
        self.assertEqual((checkout.pay_card, checkout.pay_twint, checkout.pay_klarna),
                         (False, True, True))
        self.assertTrue(checkout.bank_transfer_enabled)
        self.assertFalse(checkout.vat_inclusive)
        self.assertEqual(checkout.category_selection, 'single')
        self.assertEqual((checkout.design_primary_color, checkout.design_border_radius),
                         ('#123456', 12))
        self.assertEqual(checkout.design_extra, {'headerStyle': 'big'})
        line = checkout.line_ids
        self.assertEqual(line.category_id, checkout.category_ids)
        self.assertEqual((line.inventory_count, line.max_per_customer, line.delivery_fee),
                         (7, 2, 4.5))
        self.assertTrue(line.image)
        self.assertEqual(line.option_group_ids.option_ids.mapped('name'), ['M', 'XL'])
        self.assertEqual(line.variant_ids.option_ids.name, 'XL')
        self.assertEqual(line.variant_ids.inventory_count, 3)
        self.assertTrue(line.custom_field_ids.required)

        # Saving in Odoo keeps the design settings Odoo has no field for.
        with self.fake_api(self.routes()) as calls:
            checkout.name = 'Shop 2'
        design = self.find(calls, 'PUT', '/api/checkouts/900')[0][2]['design']
        # Colors easyCheckout did not send get its defaults instead of none at all.
        self.assertEqual(design, {
            'headerStyle': 'big', 'primaryColor': '#123456', 'borderRadius': 12,
            'textColor': '#111827', 'backgroundColor': '#FFFFFF', 'buttonColor': '#4F46E5',
            'buttonTextColor': '#FFFFFF',
        })

    def test_license_keys_generated_and_own_are_both_added(self):
        with self.fake_api(self.routes()):
            checkout = self.env['easycheckout.checkout'].create({
                'name': 'Software', 'line_ids': [(0, 0, {'name': 'Lizenz', 'price': 49.0})],
            })
        wizard = self.env['easycheckout.license.wizard'].create({
            'line_id': checkout.line_ids.id, 'count': 3, 'codes': 'KEY-0001',
        })
        routes = self.routes({
            ('POST', '/api/products/910/lizenzen'): {'success': True},
            ('GET', '/api/products/910/lizenzen'): {'frei': 4, 'vergeben': 0},
        })
        with self.fake_api(routes) as calls:
            wizard.action_add()

        # A number typed before pasting own keys is not dropped.
        self.assertEqual([c[2] for c in self.find(calls, 'POST', '/api/products/910/lizenzen')],
                         [{'codes': 'KEY-0001'}, {'anzahl': 3}])
        self.assertEqual(checkout.line_ids.license_available, 4)

        empty = self.env['easycheckout.license.wizard'].create({'line_id': checkout.line_ids.id})
        with self.fake_api(routes), self.assertRaises(UserError):
            empty.action_add()

    # === COUNTRY AND CURRENCY === #

    def test_euro_account_sells_in_euro_without_twint(self):
        eur = self.env.ref('base.EUR')
        self.company.sudo().write({
            'easycheckout_country_id': self.env.ref('base.de').id,
            'easycheckout_currency_id': eur.id,
        })
        with self.fake_api(self.routes()) as calls:
            checkout = self.env['easycheckout.checkout'].create({
                'name': 'Kurs', 'line_ids': [(0, 0, {'name': 'Kurs', 'price': 119.0, 'vat_rate': 19.0})],
            })

        self.assertEqual(checkout.currency_id, eur)
        self.assertTrue(eur.active, "A foreign currency is activated for the checkout.")
        self.assertFalse(checkout.pay_twint)
        created = self.find(calls, 'POST', '/api/v1/checkouts')[0][2]
        self.assertEqual(created['currency'], 'EUR')
        settings = self.find(calls, 'PUT', '/api/checkouts/900')[0][2]
        self.assertEqual((settings['currency'], settings['vatRate']), ('EUR', 19.0))
        self.assertNotIn('twint', settings['paymentMethods'])

        # TWINT exists only in Swiss francs: never sent for a checkout in euros.
        with self.fake_api(self.routes()) as calls:
            checkout.pay_twint = True
        self.assertNotIn('twint', self.find(calls, 'PUT', '/api/checkouts/900')[0][2]['paymentMethods'])

    def test_swiss_account_keeps_twint(self):
        chf = self.env.ref('base.CHF')
        self.company.sudo().easycheckout_currency_id = chf
        with self.fake_api(self.routes()) as calls:
            checkout = self.env['easycheckout.checkout'].create({'name': 'Kurs'})

        self.assertEqual(checkout.currency_id, chf)
        self.assertTrue(checkout.pay_twint)
        settings = self.find(calls, 'PUT', '/api/checkouts/900')[0][2]
        self.assertEqual(settings['paymentMethods'], ['card', 'twint'])

    def test_foreign_currency_without_rate_is_flagged(self):
        foreign = self.env.ref('base.EUR') if self.company.currency_id.name != 'EUR'             else self.env.ref('base.CHF')
        self.env['res.currency.rate'].sudo().search([('currency_id', '=', foreign.id)]).unlink()
        checkout = self.env['easycheckout.checkout'].with_context(easycheckout_no_sync=True).create({
            'name': 'Kurs', 'currency_id': foreign.id,
        })
        self.assertTrue(checkout.currency_rate_missing)

        self.env['res.currency.rate'].create({
            'currency_id': foreign.id, 'company_id': self.company.id, 'name': '2026-01-01',
            'rate': 1.05,
        })
        checkout.invalidate_recordset(['currency_rate_missing'])
        self.assertFalse(checkout.currency_rate_missing)
        same = self.env['easycheckout.checkout'].with_context(easycheckout_no_sync=True).create({
            'name': 'Kurs', 'currency_id': self.company.currency_id.id,
        })
        self.assertFalse(same.currency_rate_missing)

    def test_qr_bill_refused_without_swiss_iban(self):
        self.company.sudo().easycheckout_qr_available = False
        with self.fake_api(self.routes()) as calls, self.assertRaises(UserError):
            self.env['easycheckout.checkout'].create({
                'name': 'Rechnung per QR',
                'qr_payment_enabled': True,
                'line_ids': [(0, 0, {'name': 'Kurs', 'price': 99.0, 'vat_rate': 8.1})],
            })
        self.assertFalse(self.find(calls, 'PUT', '/api/checkouts/900'))

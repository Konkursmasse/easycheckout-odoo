from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.easycheckout_connector.tests.common import EasyCheckoutConnectorCommon


@tagged('post_install', '-at_install')
class TestEasyCheckoutAccounting(EasyCheckoutConnectorCommon):

    # === ORDERS === #

    def test_paid_order_is_invoiced_and_paid(self):
        order = self.import_order(self.order_data())

        self.assertEqual(order.state, 'booked', order.error_message)
        invoice = order.invoice_id
        self.assertEqual(invoice.state, 'posted')
        self.assertEqual(invoice.move_type, 'out_invoice')
        self.assertEqual(invoice.amount_total, 108.10)
        self.assertEqual(invoice.amount_tax, 8.10)
        # Without a checkout the price includes VAT: one line, no adjustment line.
        self.assertEqual(len(invoice.invoice_line_ids), 1)
        self.assertTrue(invoice.invoice_line_ids.tax_ids.price_include)
        self.assertIn(invoice.payment_state, ('paid', 'in_payment'))
        self.assertEqual(invoice.partner_id.email, 'kunde@example.ch')
        self.assertEqual(invoice.partner_id.country_id.code, 'CH')
        # The money sits on the clearing account until the payout.
        self.assertAlmostEqual(self.clearing_balance(), 108.10)

    def test_order_is_imported_only_once(self):
        first = self.import_order(self.order_data())
        second = self.import_order(self.order_data())

        self.assertEqual(first, second)
        self.assertEqual(self.env['easycheckout.order'].search_count([
            ('company_id', '=', self.company.id),
        ]), 1)

    def test_unpaid_order_is_not_imported(self):
        order = self.import_order(self.order_data(payment_status='pending'))

        self.assertFalse(order)

    def test_voucher_discount_keeps_invoice_equal_to_paid_amount(self):
        items = [{'productId': 31, 'name': 'Kurs', 'price': 120.0, 'quantity': 1, 'total': 120.0}]
        order = self.import_order(self.order_data(total=100.0, vat_amount=7.49, items=items))

        self.assertEqual(order.state, 'booked', order.error_message)
        self.assertEqual(order.invoice_id.amount_total, 100.0)
        self.assertEqual(len(order.invoice_id.invoice_line_ids), 2)

    def mixed_checkout(self, checkout_id=80):
        """ A checkout whose first product has no VAT, as a voucher. """
        return self.env['easycheckout.checkout'].with_context(easycheckout_no_sync=True).create({
            'name': 'Buchhandlung', 'easycheckout_id': checkout_id, 'slug': f'buch-{checkout_id}',
            'line_ids': [
                (0, 0, {'name': 'Gutschein', 'price': 50.0, 'vat_rate': 0.0, 'easycheckout_id': 41}),
                (0, 0, {'name': 'Buch', 'price': 60.0, 'vat_rate': 2.6, 'easycheckout_id': 42}),
                (0, 0, {'name': 'Tasche', 'price': 40.0, 'vat_rate': 8.1, 'easycheckout_id': 43}),
            ],
        })

    def adjustments(self, order):
        lines = order.invoice_id.invoice_line_ids.filtered(lambda l: l.price_unit < 0)
        return sorted((l.tax_ids.amount, l.price_unit) for l in lines)

    def test_discount_is_shared_among_the_vat_rates(self):
        # A voucher of 10 on a book (2.6%) and a bag (8.1%): each rate carries its part. The first
        # product of the checkout has no VAT, which made the whole discount tax-free before.
        self.mixed_checkout()
        items = [
            {'productId': 42, 'name': 'Buch', 'price': 60.0, 'quantity': 1, 'total': 60.0},
            {'productId': 43, 'name': 'Tasche', 'price': 40.0, 'quantity': 1, 'total': 40.0},
        ]
        order = self.import_order(self.order_data(
            total=90.0, vat_amount=4.06, items=items, checkout_id=80, vat_inclusive=True,
        ))

        self.assertEqual(order.state, 'booked', order.error_message)
        self.assertEqual(order.invoice_id.amount_total, 90.0)
        self.assertEqual(self.adjustments(order), [(2.6, -6.0), (8.1, -4.0)])
        # 60 and 40 with VAT, less 6 and 4: 1.37 + 2.70.
        self.assertAlmostEqual(order.invoice_id.amount_tax, 4.07, places=2)

        # One rate only: the discount follows it, in one line.
        items = [{'productId': 42, 'name': 'Buch', 'price': 60.0, 'quantity': 1, 'total': 60.0}]
        order = self.import_order(self.order_data(
            order_id=502, total=50.0, vat_amount=1.27, items=items, checkout_id=80,
        ))
        self.assertEqual(self.adjustments(order), [(2.6, -10.0)])

    def test_item_without_product_takes_its_own_or_the_main_rate(self):
        self.mixed_checkout()
        items = [
            # A product deleted since: the main rate of the checkout, not the one of its first product.
            {'productId': 99, 'name': 'Alter Kurs', 'price': 108.10, 'quantity': 1, 'total': 108.10},
            # easyCheckout tells the rate it charged.
            {'productId': 98, 'name': 'Karte', 'price': 10.26, 'quantity': 1, 'total': 10.26,
             'vatRate': 2.6},
        ]
        order = self.import_order(self.order_data(
            total=118.36, vat_amount=8.36, items=items, checkout_id=80,
        ))

        self.assertEqual(order.state, 'booked', order.error_message)
        lines = order.invoice_id.invoice_line_ids
        self.assertEqual(sorted(lines.mapped(lambda l: (l.name, l.tax_ids.amount))),
                         [('Alter Kurs', 8.1), ('Karte', 2.6)])
        self.assertEqual(order.invoice_id.amount_total, 118.36)

    def test_order_without_vat_has_no_tax(self):
        order = self.import_order(self.order_data(total=50.0, vat_amount=0.0))

        self.assertEqual(order.invoice_id.amount_tax, 0.0)
        self.assertFalse(order.invoice_id.invoice_line_ids.tax_ids)

    def test_checkout_product_gives_rate_and_product(self):
        product = self.env['product.product'].create({'name': 'E-Book', 'type': 'service'})
        checkout = self.env['easycheckout.checkout'].with_context(easycheckout_no_sync=True).create({
            'name': 'E-Book', 'easycheckout_id': 77, 'slug': 'e-book-0001',
            'line_ids': [(0, 0, {'name': 'E-Book', 'price': 20.0, 'vat_rate': 2.6,
                                 'product_id': product.id, 'easycheckout_id': 31})],
        })
        items = [{'productId': 31, 'name': 'E-Book', 'price': 20.0, 'quantity': 2, 'total': 40.0}]
        order = self.import_order(self.order_data(
            total=40.0, vat_amount=1.01, items=items, checkout_id=77
        ))

        self.assertEqual(order.checkout_id, checkout)
        line = order.invoice_id.invoice_line_ids
        self.assertEqual(line.product_id, product)
        self.assertEqual(line.tax_ids.amount, 2.6)
        self.assertEqual(order.invoice_id.amount_total, 40.0)

    def test_own_taxes_get_a_group_named_after_the_rate(self):
        # Without a group Odoo took the first one of the company, and the invoice totals showed
        # e.g. "Tax 15%" for 8.1% VAT.
        Group = self.env['account.tax.group']
        Group.create({'name': 'Tax 15%', 'company_id': self.company.id, 'sequence': 0})
        order = self.import_order(self.order_data())
        tax = order.invoice_id.invoice_line_ids.tax_ids
        self.assertEqual(tax.tax_group_id.name, 'VAT 8.1%')
        self.assertEqual(tax.tax_group_id.company_id, self.company)

        # The excluded tax of the same rate shares the group.
        excluded = order._easycheckout_tax(8.1, inclusive=False)
        self.assertNotEqual(excluded, tax)
        self.assertEqual(excluded.tax_group_id, tax.tax_group_id)

        # A tax of ours from before, with the wrong group, is corrected when used.
        tax.tax_group_id = Group.search([('name', '=', 'Tax 15%')], limit=1)
        self.assertEqual(order._easycheckout_tax(8.1), tax)
        self.assertEqual(tax.tax_group_id.name, 'VAT 8.1%')

        # Another tax of the same rate keeps its group: it is not ours.
        foreign = self.env['account.tax'].create({
            'name': 'TVA 2.6%', 'amount': 2.6, 'type_tax_use': 'sale',
            'price_include_override': 'tax_included', 'company_id': self.company.id,
        })
        foreign_group = foreign.tax_group_id
        self.assertEqual(order._easycheckout_tax(2.6), foreign)
        self.assertEqual(foreign.tax_group_id, foreign_group)

    def test_net_prices_get_the_vat_on_top(self):
        # A checkout with prices without VAT: the items carry net prices, the VAT comes on top.
        self.env['easycheckout.checkout'].with_context(easycheckout_no_sync=True).create({
            'name': 'B2B', 'easycheckout_id': 78, 'slug': 'b2b-0001', 'vat_inclusive': False,
            'line_ids': [(0, 0, {'name': 'Beratung', 'price': 100.0, 'vat_rate': 8.1,
                                 'easycheckout_id': 32})],
        })
        items = [{'productId': 32, 'name': 'Beratung', 'price': 100.0, 'quantity': 2,
                  'total': 200.0}]
        order = self.import_order(self.order_data(
            total=216.20, vat_amount=16.20, subtotal=200.0, items=items, checkout_id=78
        ))

        self.assertEqual(order.state, 'booked', order.error_message)
        invoice = order.invoice_id
        self.assertEqual(len(invoice.invoice_line_ids), 1, "No adjustment line for the VAT")
        self.assertFalse(invoice.invoice_line_ids.tax_ids.price_include)
        self.assertEqual(invoice.amount_untaxed, 200.0)
        self.assertEqual(invoice.amount_tax, 16.20)
        self.assertEqual(invoice.amount_total, 216.20)

        # The refunded amount is what the customer paid back, VAT included.
        order._easycheckout_apply_refund(216.20)
        self.assertEqual(order.credit_note_ids.amount_total, 216.20)
        self.assertEqual(order.credit_note_ids.amount_tax, 16.20)
        self.assertAlmostEqual(self.clearing_balance(), 0.0)

    def test_order_tells_whether_its_prices_include_vat(self):
        # The checkout was switched to prices with VAT after the order: the order still counts.
        checkout = self.env['easycheckout.checkout'].with_context(easycheckout_no_sync=True).create({
            'name': 'B2B', 'easycheckout_id': 79, 'slug': 'b2b-0002', 'vat_inclusive': True,
            'line_ids': [(0, 0, {'name': 'Beratung', 'price': 100.0, 'vat_rate': 8.1,
                                 'easycheckout_id': 33})],
        })
        items = [{'productId': 33, 'name': 'Beratung', 'price': 100.0, 'quantity': 2,
                  'total': 200.0}]
        order = self.import_order(self.order_data(
            total=216.20, vat_amount=16.20, subtotal=200.0, items=items, checkout_id=79,
            vat_inclusive=False,
        ))

        self.assertEqual(order.state, 'booked', order.error_message)
        self.assertEqual(order.vat_basis, 'excluded')
        invoice = order.invoice_id
        self.assertEqual(len(invoice.invoice_line_ids), 1, "No adjustment line for the VAT")
        self.assertFalse(invoice.invoice_line_ids.tax_ids.price_include)
        self.assertEqual((invoice.amount_untaxed, invoice.amount_tax), (200.0, 16.20))

        # And the other way round: prices with VAT although the checkout now adds it on top.
        checkout.with_context(easycheckout_no_sync=True).vat_inclusive = False
        items = [{'productId': 33, 'name': 'Beratung', 'price': 108.10, 'quantity': 1,
                  'total': 108.10}]
        order = self.import_order(self.order_data(
            order_id=502, total=108.10, vat_amount=8.10, items=items, checkout_id=79,
            vat_inclusive=True,
        ))
        self.assertEqual(order.vat_basis, 'included')
        self.assertEqual(len(order.invoice_id.invoice_line_ids), 1)
        self.assertTrue(order.invoice_id.invoice_line_ids.tax_ids.price_include)
        self.assertEqual(order.invoice_id.amount_total, 108.10)

        # Older orders without the field: the checkout decides, as before.
        order = self.import_order(self.order_data(
            order_id=503, total=108.10, vat_amount=8.10, items=items, checkout_id=79,
            vat_inclusive=None,
        ))
        self.assertFalse(order.vat_basis)
        self.assertFalse(order.invoice_id.invoice_line_ids[0].tax_ids.price_include)

    # === REFUNDS === #

    def test_partial_then_full_refund_books_credit_notes(self):
        order = self.import_order(self.order_data())

        order._easycheckout_apply_refund(30.0)
        self.assertEqual(order.status, 'partially_refunded')
        self.assertEqual(order.amount_refunded, 30.0)
        self.assertEqual(order.credit_note_ids.amount_total, 30.0)

        order._easycheckout_apply_refund(30.0)  # The same event again.
        self.assertEqual(len(order.credit_note_ids), 1)

        order._easycheckout_apply_refund(108.10)
        self.assertEqual(order.status, 'refunded')
        self.assertEqual(sum(order.credit_note_ids.mapped('amount_total')), 108.10)
        self.assertAlmostEqual(self.clearing_balance(), 0.0)

    def mixed_order(self, order_id=501):
        """ An order whose first line has no VAT: a voucher of 50, a book of 60 (2.6%) and a bag
        of 40 (8.1%). """
        if not self.env['easycheckout.checkout'].search([('easycheckout_id', '=', 80)]):
            self.mixed_checkout()
        items = [
            {'productId': 41, 'name': 'Gutschein', 'price': 50.0, 'quantity': 1, 'total': 50.0},
            {'productId': 42, 'name': 'Buch', 'price': 60.0, 'quantity': 1, 'total': 60.0},
            {'productId': 43, 'name': 'Tasche', 'price': 40.0, 'quantity': 1, 'total': 40.0},
        ]
        order = self.import_order(self.order_data(
            order_id=order_id, total=150.0, vat_amount=4.52, items=items, checkout_id=80,
            vat_inclusive=True,
        ))
        self.assertEqual(order.state, 'booked', order.error_message)
        return order

    def refund_lines(self, credit_notes):
        return sorted((l.tax_ids.amount, l.price_unit) for l in credit_notes.invoice_line_ids)

    def test_partial_refund_is_shared_among_the_vat_rates(self):
        # The first line had no VAT: the whole refund was booked without VAT before.
        order = self.mixed_order()
        order._easycheckout_apply_refund(30.0)
        self.assertEqual(self.refund_lines(order.credit_note_ids),
                         [(0.0, 10.0), (2.6, 12.0), (8.1, 8.0)])
        self.assertEqual(order.credit_note_ids.amount_total, 30.0)

        # The rest: each rate gets what is left of it, so the VAT refunded equals the invoice.
        order._easycheckout_apply_refund(150.0)
        self.assertEqual(order.status, 'refunded')
        second = order.credit_note_ids.sorted('id')[-1]
        self.assertEqual(self.refund_lines(second), [(0.0, 40.0), (2.6, 48.0), (8.1, 32.0)])
        self.assertAlmostEqual(sum(order.credit_note_ids.mapped('amount_tax')),
                               order.invoice_id.amount_tax, places=2)
        self.assertAlmostEqual(self.clearing_balance(), 0.0)

    def test_full_refund_mirrors_the_invoice(self):
        order = self.mixed_order()
        order._easycheckout_apply_refund(150.0)

        invoice_lines = sorted((l.tax_ids.amount, l.price_unit, l.name)
                               for l in order.invoice_id.invoice_line_ids)
        credit_lines = sorted((l.tax_ids.amount, l.price_unit, l.name)
                              for l in order.credit_note_ids.invoice_line_ids)
        self.assertEqual(credit_lines, invoice_lines)
        self.assertEqual(order.credit_note_ids.amount_tax, order.invoice_id.amount_tax)
        self.assertEqual(order.credit_note_ids.amount_total, 150.0)
        self.assertAlmostEqual(self.clearing_balance(), 0.0)

    # === PAYOUTS === #

    def payout_routes(self, order, balanced=True, amount=None):
        gross = order.amount_total
        fee = 2.35
        net = round(gross - fee, 2)
        return {('GET', '/api/v1/payouts/po_test1'): {'data': {
            'id': 'po_test1', 'amount': net if amount is None else amount,
            'currency': self.currency.name, 'status': 'paid', 'arrival_date': '2026-10-29',
            'balanced': balanced, 'complete': True,
            'lines': [{
                'id': 'txn_1', 'type': 'charge', 'date': '2026-10-27',
                'order_id': order.easycheckout_id, 'order_number': order.name,
                'gross': gross, 'fee': fee, 'payment_fee': 0.85, 'platform_fee': 1.5, 'net': net,
            }],
        }}}

    def test_payout_moves_sales_to_bank_and_books_fees(self):
        order = self.import_order(self.order_data())
        with self.fake_api(self.payout_routes(order)):
            payout = self.env['easycheckout.payout']._easycheckout_import(self.company, {
                'id': 'po_test1', 'amount': 105.75, 'currency': self.currency.name,
                'status': 'paid', 'arrival_date': '2026-10-29',
            })

        self.assertEqual(payout.state, 'booked', payout.error_message)
        move = payout.move_id
        self.assertEqual(move.state, 'posted')
        self.assertEqual(move.journal_id, self.journal)
        transfer = move.line_ids.filtered(lambda l: l.account_id == self.company.transfer_account_id)
        fee = move.line_ids.filtered(
            lambda l: l.account_id == self.company.easycheckout_fee_account_id
        )
        self.assertAlmostEqual(transfer.balance, 105.75)
        self.assertAlmostEqual(fee.balance, 2.35)
        self.assertEqual(order.payout_id, payout)
        # Sale in, payout out: nothing left on the clearing account.
        self.assertAlmostEqual(self.clearing_balance(), 0.0)

    @mute_logger('odoo.addons.easycheckout_connector.models.easycheckout_payout')
    def test_unbalanced_payout_is_not_booked(self):
        order = self.import_order(self.order_data())
        with self.fake_api(self.payout_routes(order, balanced=False)):
            payout = self.env['easycheckout.payout']._easycheckout_import(self.company, {
                'id': 'po_test1', 'amount': 99.0, 'currency': self.currency.name,
                'status': 'paid', 'arrival_date': '2026-10-29',
            })

        self.assertEqual(payout.state, 'error')
        self.assertFalse(payout.move_id)

    @mute_logger('odoo.addons.easycheckout_connector.models.easycheckout_payout')
    def test_payout_waits_for_fee_account(self):
        self.company.easycheckout_fee_account_id = False
        order = self.import_order(self.order_data())
        with self.fake_api(self.payout_routes(order)):
            payout = self.env['easycheckout.payout']._easycheckout_import(self.company, {
                'id': 'po_test1', 'amount': 105.75, 'currency': self.currency.name,
                'status': 'paid', 'arrival_date': '2026-10-29',
            })

        self.assertEqual(payout.state, 'error')
        self.company.easycheckout_fee_account_id = self.company_data['default_account_expense']
        with self.fake_api(self.payout_routes(order)):
            payout.action_retry()
        self.assertEqual(payout.state, 'booked', payout.error_message)

    def test_payout_refund_line_books_missing_refund(self):
        order = self.import_order(self.order_data())
        routes = self.payout_routes(order)
        detail = routes[('GET', '/api/v1/payouts/po_test1')]['data']
        detail['lines'].append({
            'id': 'txn_2', 'type': 'refund', 'date': '2026-10-28',
            'order_id': order.easycheckout_id, 'order_number': order.name,
            'gross': -20.0, 'fee': 0.0, 'payment_fee': 0.0, 'platform_fee': 0.0, 'net': -20.0,
        })
        detail['amount'] = 85.75
        with self.fake_api(routes):
            payout = self.env['easycheckout.payout']._easycheckout_import(self.company, {
                'id': 'po_test1', 'amount': 85.75, 'currency': self.currency.name,
                'status': 'paid', 'arrival_date': '2026-10-29',
            })

        self.assertEqual(payout.state, 'booked', payout.error_message)
        self.assertEqual(order.amount_refunded, 20.0)
        self.assertAlmostEqual(self.clearing_balance(), 0.0)

    # === CRON === #

    def test_cron_skips_orders_before_import_date(self):
        self.company.easycheckout_import_from = '2026-10-28'
        routes = {('GET', '/api/v1/orders'): {'data': [self.order_data()]}}
        with self.fake_api(routes):
            self.env['easycheckout.order']._cron_easycheckout_sync_orders()

        self.assertFalse(self.env['easycheckout.order'].search([
            ('company_id', '=', self.company.id),
        ]))

    # === BANK TRANSFER AND REFUNDS FROM ODOO === #

    def test_bank_transfer_order_waits_until_marked_paid(self):
        waiting = self.order_data(
            payment_status='pending_transfer', payment_method='bank_transfer', paid_at=None,
        )
        order = self.import_order(waiting)

        self.assertEqual(order.state, 'waiting')
        self.assertEqual(order.status, 'pending_transfer')
        self.assertFalse(order.invoice_id)
        # Not paid yet: no payment date, only the day it was placed.
        self.assertFalse(order.paid_at)
        self.assertEqual(str(order.ordered_at), '2026-10-27 16:27:44')
        # The customer shows before a contact exists for the invoice.
        self.assertFalse(order.partner_id)
        self.assertEqual((order.customer_name, order.customer_email),
                         ('Anna Kunde', 'kunde@example.ch'))

        paid = {**waiting, 'payment_status': 'paid', 'paid_at': '2026-10-28T10:00:00.000Z'}
        routes = {
            ('POST', '/api/orders/501/mark-paid'): {'success': True},
            ('GET', '/api/v1/orders/501'): {'data': paid},
        }
        with self.fake_api(routes):
            order.action_mark_paid()

        self.assertEqual(order.state, 'booked', order.error_message)
        self.assertEqual(order.status, 'paid')
        self.assertIn(order.invoice_id.payment_state, ('paid', 'in_payment'))
        self.assertEqual(str(order.paid_at), '2026-10-28 10:00:00')
        self.assertEqual(str(order.ordered_at), '2026-10-27 16:27:44')

    def test_cron_imports_waiting_order_placed_after_import_date(self):
        self.company.easycheckout_import_from = '2026-10-27'
        waiting = self.order_data(payment_status='pending_qr', payment_method='qr', paid_at=None)
        routes = {('GET', '/api/v1/orders'): {'data': [waiting]}}
        with self.fake_api(routes):
            self.env['easycheckout.order']._cron_easycheckout_sync_orders()

        order = self.env['easycheckout.order'].search([('company_id', '=', self.company.id)])
        self.assertEqual(order.state, 'waiting')
        self.assertFalse(order.paid_at)

    def test_refund_from_odoo(self):
        order = self.import_order(self.order_data())
        wizard = self.env['easycheckout.refund.wizard'].create({
            'order_id': order.id, 'amount': 8.10,
        })
        with self.fake_api({('POST', '/api/orders/501/refund'): {'success': True}}) as calls:
            wizard.action_refund()

        self.assertEqual(calls[0][2], {'amount': 8.10})
        self.assertEqual(order.amount_refunded, 8.10)
        self.assertEqual(order.status, 'partially_refunded')
        # The webhook reports the same refund afterwards: nothing is booked twice.
        order._easycheckout_apply_refund(8.10)
        self.assertEqual(len(order.credit_note_ids), 1)

    def test_invoicing_user_cannot_mark_paid(self):
        order = self.import_order(self.order_data(payment_status='pending_transfer', paid_at=None))
        user = self.env['res.users'].create({
            'name': 'Rechnungen', 'login': 'rechnungen@example.ch',
            'company_id': self.company.id, 'company_ids': [(6, 0, self.company.ids)],
            'groups_id': [(6, 0, [self.env.ref('account.group_account_invoice').id])],
        })
        with self.fake_api({}) as calls, self.assertRaises(AccessError):
            order.with_user(user).action_mark_paid()

        self.assertFalse(calls, "easyCheckout must not be told anything.")

    # === COUNTRY, CURRENCY AND VAT === #

    def test_item_rate_recorded_by_easycheckout_is_booked(self):
        """ A German account: 19 % as easyCheckout recorded it, not a Swiss rate. """
        self.company.sudo().easycheckout_country_id = self.env.ref('base.de')
        items = [{'productId': 31, 'name': 'Kurs', 'price': 119.0, 'quantity': 1, 'total': 119.0,
                  'vatRate': 19, 'vat_rate': 19}]
        order = self.import_order(self.order_data(
            total=119.0, vat_amount=19.0, items=items, vat_rate=19,
        ))

        self.assertEqual(order.state, 'booked', order.error_message)
        self.assertEqual(order.invoice_id.amount_tax, 19.0)
        self.assertEqual(order.invoice_id.invoice_line_ids.tax_ids.amount, 19.0)

    def test_recorded_item_rate_beats_the_current_product_rate(self):
        checkout = self.mixed_checkout()
        items = [{'productId': 43, 'name': 'Tasche', 'price': 102.6, 'quantity': 1,
                  'total': 102.6, 'vat_rate': 2.6}]
        order = self.import_order(self.order_data(
            total=102.6, vat_amount=2.6, items=items, checkout_id=checkout.easycheckout_id,
        ))

        self.assertEqual(order.state, 'booked', order.error_message)
        self.assertEqual(order.invoice_id.invoice_line_ids.tax_ids.amount, 2.6)

    def test_older_order_rate_is_recognized_in_the_account_country(self):
        """ No recorded rate: 7 of 107 is the German reduced rate, not 8.1 %. """
        self.company.sudo().easycheckout_country_id = self.env.ref('base.de')
        order = self.import_order(self.order_data(total=107.0, vat_amount=7.0))

        self.assertEqual(order.state, 'booked', order.error_message)
        self.assertEqual(order.invoice_id.invoice_line_ids.tax_ids.amount, 7.0)
        self.assertEqual(order.invoice_id.amount_tax, 7.0)

    def test_foreign_currency_without_rate_is_not_booked_at_one(self):
        foreign = self.env.ref('base.EUR') if self.currency.name != 'EUR' else self.env.ref('base.CHF')
        self.env['res.currency.rate'].sudo().search([('currency_id', '=', foreign.id)]).unlink()
        order = self.import_order(self.order_data(currency=foreign.name))

        self.assertEqual(order.currency_id, foreign)
        self.assertEqual(order.state, 'error')
        self.assertIn(foreign.name, order.error_message)
        self.assertFalse(order.invoice_id)

        self.env['res.currency.rate'].create({
            'currency_id': foreign.id, 'company_id': self.company.id, 'name': '2026-01-01',
            'rate': 1.05,
        })
        booked = self.import_order(self.order_data(order_id=502, currency=foreign.name))
        self.assertEqual(booked.state, 'booked', booked.error_message)
        self.assertEqual(booked.invoice_id.currency_id, foreign)
        self.assertEqual(booked.invoice_id.amount_total, 108.10)

    def test_order_without_currency_takes_the_account_currency(self):
        eur = self.env.ref('base.EUR')
        self.company.sudo().easycheckout_currency_id = eur
        data = self.order_data()
        data.pop('currency')
        order = self.import_order(data)

        self.assertEqual(order.currency_id, eur)

# -*- coding: utf-8 -*-
from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import HttpCase, tagged

from ..models.user_profile import REF_KEY
from .common import AffiliateCase, make_package


@tagged('post_install', '-at_install')
class TestCommission(AffiliateCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.package = cls._package()
        cls.buyer = cls.env['res.partner'].create({'name': 'Khach Mua', 'email': 'buyer@customer.test'})
        cls.affiliate.write({'affiliate_commission_type': 'percent', 'affiliate_commission_rate': 10.0})

    def _paid_order(self, cost=1000.0, affiliate=None):
        order = self.env['user.profile'].with_context(**{REF_KEY: (affiliate or self.affiliate).affiliate_code}).create({
            'partner_id': self.buyer.id, 'profile_id': self.package.id, 'locked_cost': cost})
        order.payment_status = 'paid'
        return order

    def _payout(self, amount, affiliate=None, **vals):
        return self.env['isd.affiliate.payout'].create(dict(
            affiliate_id=(affiliate or self.affiliate).id, amount=amount, **vals))

    def test_commission_only_once_paid(self):
        order = self.env['user.profile'].with_context(**{REF_KEY: self.affiliate.affiliate_code}).create({
            'partner_id': self.buyer.id, 'profile_id': self.package.id, 'locked_cost': 1000.0})
        sale = order.sale_order_id
        self.assertEqual(sale.affiliate_commission_state, 'none')
        order.payment_status = 'half_paid'
        self.assertEqual(sale.affiliate_commission_state, 'none', 'half paid earns nothing yet')
        self.assertEqual(self.affiliate.affiliate_commission_earned, 0.0)
        order.payment_status = 'paid'
        self.assertEqual((sale.affiliate_commission, sale.affiliate_commission_state), (100.0, 'earned'))
        self.assertEqual(self.affiliate.affiliate_commission_earned, 100.0)
        self.assertEqual(self.affiliate.affiliate_commission_balance, 100.0)

    def test_fixed_amount_and_rate_change_keeps_old_orders(self):
        first = self._paid_order().sale_order_id
        self.affiliate.write({'affiliate_commission_type': 'fixed', 'affiliate_commission_rate': 50000.0})
        second = self._paid_order(cost=2000.0).sale_order_id
        self.assertEqual(first.affiliate_commission, 100.0, 'paid before the change: keeps 10%')
        self.assertEqual(second.affiliate_commission, 50000.0, 'fixed amount, whatever the price')
        self.assertEqual(self.affiliate.affiliate_commission_earned, 50100.0)

    def test_cancel_and_refund_reverse_the_commission(self):
        refunded = self._paid_order()
        cancelled = self._paid_order()
        kept = self._paid_order()
        refunded.payment_status = 'returned'
        self.assertEqual(refunded.sale_order_id.affiliate_commission_state, 'reversed')
        cancelled.sale_order_id._action_cancel()
        self.assertEqual(cancelled.sale_order_id.affiliate_commission_state, 'reversed')
        self.assertEqual(kept.sale_order_id.affiliate_commission_state, 'earned')
        self.assertEqual(self.affiliate.affiliate_commission_earned, 100.0)

    def test_refund_after_payout_leaves_a_negative_balance(self):
        order = self._paid_order()
        self._payout(100.0)
        order.payment_status = 'returned'
        self.assertEqual(self.affiliate.affiliate_commission_balance, -100.0)

    def test_payout(self):
        self._paid_order()
        payout = self._payout(60.0, note='VCB 123')
        self.assertEqual(payout.date, fields.Date.context_today(payout), 'the transfer date is today by default')
        self.assertEqual(self.affiliate.affiliate_commission_paid, 60.0)
        self.assertEqual(self.affiliate.affiliate_commission_balance, 40.0)
        self.assertIn('60', self.affiliate.message_ids[:1].body)
        with self.assertRaises(ValidationError):
            self._payout(40.01)
        with self.assertRaises(ValidationError):
            self._payout(0.0)
        self._payout(40.0)
        self.assertEqual(self.affiliate.affiliate_commission_balance, 0.0)

    def test_payouts_are_cancelled_never_deleted(self):
        self._paid_order()
        payout = self._payout(100.0)
        with self.assertRaises(UserError):
            payout.unlink()
        with self.assertRaises(UserError):
            payout.amount = 50.0
        payout.note = 'fixed the reference'
        payout.action_cancel()
        self.assertEqual(payout.state, 'cancelled')
        self.assertEqual(payout.cancelled_by_id, self.env.user)
        self.assertEqual(self.affiliate.affiliate_commission_paid, 0.0)
        self.assertEqual(self.affiliate.affiliate_commission_balance, 100.0)
        self.assertIn(payout, self.affiliate.affiliate_payout_ids, 'still in the history')

    def test_only_managers_record_payouts(self):
        self._paid_order()
        salesman = self.env['res.users'].create({
            'name': 'Sales', 'login': 'aff_sales', 'groups_id': [(6, 0, self.env.ref('base.group_user').ids)]})
        with self.assertRaises(AccessError):
            self._payout(10.0).with_user(salesman).read(['amount'])

    def test_default_commission_for_new_affiliates(self):
        param = self.env['ir.config_parameter'].sudo()
        param.set_param('isd_affiliate.commission_type', 'fixed')
        param.set_param('isd_affiliate.commission_rate', '30000')
        new = self.env['res.partner'].create({'name': 'New', 'is_affiliate': True})
        self.assertEqual((new.affiliate_commission_type, new.affiliate_commission_rate), ('fixed', 30000.0))
        contact = self.env['res.partner'].create({'name': 'Customer'})
        self.assertEqual(contact.affiliate_commission_rate, 0.0, 'not an affiliate: no commission')
        contact.company_type = 'affiliate'
        self.assertEqual(contact.affiliate_commission_rate, 30000.0)
        own = self.env['res.partner'].create({'name': 'Own', 'is_affiliate': True,
                                              'affiliate_commission_rate': 5.0})
        self.assertEqual(own.affiliate_commission_rate, 5.0)
        defaults = self.env['res.partner'].with_context(default_is_affiliate=True).default_get(
            ['affiliate_commission_type', 'affiliate_commission_rate', 'is_affiliate'])
        self.assertEqual(defaults['affiliate_commission_rate'], 30000.0)
        with self.assertRaises(ValidationError):
            new.write({'affiliate_commission_type': 'percent', 'affiliate_commission_rate': 120.0})

    def test_label(self):
        self.assertEqual(self.affiliate._affiliate_commission_label(), '10% per order')
        self.affiliate.affiliate_commission_rate = 7.5
        self.assertEqual(self.affiliate._affiliate_commission_label(), '7.5% per order')


@tagged('post_install', '-at_install')
class TestCommissionPage(HttpCase):

    def test_affiliate_sees_rate_commission_and_payments(self):
        portal = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Hoa Affiliate', 'login': 'hoa@affiliate.test', 'password': 'secret-123',
            'groups_id': [(6, 0, [self.env.ref('base.group_portal').id,
                                  self.env.ref('isd_affiliate.group_affiliate_portal').id])]})
        affiliate = portal.partner_id
        affiliate.write({'is_affiliate': True, 'affiliate_commission_type': 'percent',
                         'affiliate_commission_rate': 10.0})
        package = make_package(self.env)
        buyer = self.env['res.partner'].create({'name': 'Buyer', 'email': 'b@customer.test'})
        order = self.env['user.profile'].with_context(**{REF_KEY: affiliate.affiliate_code}).create({
            'partner_id': buyer.id, 'profile_id': package.id, 'locked_cost': 1000.0})
        order.payment_status = 'paid'
        self.env['isd.affiliate.payout'].create({'affiliate_id': affiliate.id, 'amount': 60.0, 'note': 'VCB-777'})
        cancelled = self.env['isd.affiliate.payout'].create({'affiliate_id': affiliate.id, 'amount': 40.0,
                                                             'note': 'WRONG-ONE'})
        cancelled.action_cancel()

        self.authenticate('hoa@affiliate.test', 'secret-123')
        html = self.url_open('/my-affiliate').text
        self.assertIn('10% per order', html)
        self.assertIn('isd_aff_payouts', html, 'the payment history')
        self.assertIn('VCB-777', html)
        self.assertNotIn('WRONG-ONE', html, 'cancelled payouts are not shown to the affiliate')
        self.assertNotIn('<input type="number"', html, 'nothing to edit')
        self.assertNotIn('Buyer', html, 'never who the buyer is')

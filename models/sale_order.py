# -*- coding: utf-8 -*-
import logging

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    # A real link to the affiliate, not free text like Customer Reference, so
    # orders can be filtered, grouped and counted per affiliate
    affiliate_id = fields.Many2one(
        'res.partner', string='Affiliate', index=True, tracking=True, copy=False,
        domain=[('is_affiliate', '=', True)], ondelete='restrict')
    affiliate_source_id = fields.Many2one(
        'isd.affiliate.source', string='Affiliate Source', copy=False, ondelete='restrict')
    profile_order_id = fields.Many2one(
        'user.profile', string='Profile Order', copy=False, readonly=True, ondelete='set null')

    # The commission is fixed on the order when it is paid (confirmed): a later
    # change of the affiliate's rate only applies to the orders that follow
    affiliate_commission = fields.Monetary(
        string='Commission', copy=False, readonly=True, tracking=True,
        help="The affiliate's commission on this order, fixed when the order was paid")
    affiliate_commission_state = fields.Selection([
        ('none', 'Not earned yet'),
        ('earned', 'Earned'),
        ('reversed', 'Reversed'),
    ], string='Commission Status', default='none', copy=False, readonly=True, tracking=True,
        help='Earned when the order is paid; reversed when it is cancelled or refunded')

    @api.constrains('affiliate_id', 'partner_id')
    def _check_affiliate_not_the_buyer(self):
        for order in self:
            if order.affiliate_id and order.affiliate_id._affiliate_is_self(order.partner_id):
                raise ValidationError(_(
                    'Order %(order)s: %(affiliate)s cannot be the affiliate of their own order '
                    '(same contact, email or phone).',
                    order=order.name, affiliate=order.affiliate_id.name))

    # ------------------------------------------------------------ commission
    def _affiliate_commission_amount(self):
        self.ensure_one()
        affiliate = self.affiliate_id
        if affiliate.affiliate_commission_type == 'fixed':
            amount = affiliate.affiliate_commission_rate
        else:
            amount = self.amount_total * affiliate.affiliate_commission_rate / 100.0
        return self.currency_id.round(max(amount, 0.0))

    def _affiliate_earn_commission(self):
        """Fix the commission of paid orders that have an affiliate."""
        for order in self:
            if order.state != 'sale' or not order.affiliate_id or order.affiliate_commission_state == 'reversed':
                continue
            # Last guard: an order that slipped in before the checks existed earns nothing
            if order.affiliate_id._affiliate_is_self(order.partner_id):
                _logger.warning('isd_affiliate: no commission on %s, the affiliate is the buyer', order.name)
                continue
            order.sudo().write({
                'affiliate_commission': order._affiliate_commission_amount(),
                'affiliate_commission_state': 'earned',
            })

    def _affiliate_reverse_commission(self):
        """A cancelled or refunded order earns nothing. What was already paid
        out stays paid: the affiliate's balance goes down, maybe below zero."""
        self.filtered(lambda o: o.affiliate_commission_state == 'earned').sudo().write(
            {'affiliate_commission_state': 'reversed'})

    def action_confirm(self):
        res = super().action_confirm()
        self.filtered(lambda o: o.affiliate_commission_state == 'none')._affiliate_earn_commission()
        return res

    def _action_cancel(self):
        res = super()._action_cancel()
        self._affiliate_reverse_commission()
        return res

    def write(self, vals):
        res = super().write(vals)
        if 'affiliate_id' in vals:
            # Another affiliate (or none) on a paid order: the commission follows
            for order in self.filtered(lambda o: o.state == 'sale' and o.affiliate_commission_state != 'reversed'):
                if order.affiliate_id:
                    order._affiliate_earn_commission()
                else:
                    order.sudo().write({'affiliate_commission': 0.0, 'affiliate_commission_state': 'none'})
        return res

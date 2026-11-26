# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class AffiliatePayout(models.Model):
    """Money transferred to an affiliate for their commission.

    A payout is never deleted: a mistake is cancelled, and stays in the
    history, as Cancelled, for the managers to check.
    """
    _name = 'isd.affiliate.payout'
    _description = 'Affiliate Commission Payout'
    _order = 'date desc, id desc'
    _rec_name = 'affiliate_id'

    affiliate_id = fields.Many2one(
        'res.partner', string='Affiliate', required=True, index=True, ondelete='restrict',
        domain=[('is_affiliate', '=', True)])
    date = fields.Date(string='Transfer Date', required=True, default=fields.Date.context_today)
    amount = fields.Monetary(string='Amount', required=True)
    currency_id = fields.Many2one(
        'res.currency', required=True, default=lambda self: self.env.company.currency_id)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    note = fields.Char(string='Note', help='The bank transfer reference, for instance')
    state = fields.Selection([('done', 'Paid'), ('cancelled', 'Cancelled')],
                             string='Status', default='done', required=True, readonly=True)
    cancelled_by_id = fields.Many2one('res.users', string='Cancelled by', readonly=True)
    cancelled_on = fields.Datetime(string='Cancelled on', readonly=True)
    balance_before = fields.Monetary(
        string='Commission Owed', related='affiliate_id.affiliate_commission_balance',
        currency_field='currency_id')

    @api.constrains('amount')
    def _check_amount(self):
        if any(p.amount <= 0 for p in self):
            raise ValidationError(_('The amount paid must be more than zero.'))

    @api.model_create_multi
    def create(self, vals_list):
        payouts = self.browse()
        for vals in vals_list:
            # One by one, so two payouts in one go cannot both use the same balance
            affiliate = self.env['res.partner'].browse(vals.get('affiliate_id'))
            owed = affiliate.sudo().affiliate_commission_balance
            currency = self.env['res.currency'].browse(vals.get('currency_id')) or self.env.company.currency_id
            if currency.compare_amounts(vals.get('amount') or 0.0, owed) > 0:
                raise ValidationError(_(
                    '%(name)s is owed %(owed)s: a payout cannot be more than that.',
                    name=affiliate.display_name, owed=currency.format(owed)))
            payout = super().create([vals])
            payout.affiliate_id.message_post(body=_(
                'Commission payout of %(amount)s recorded, transferred on %(date)s.',
                amount=payout.currency_id.format(payout.amount), date=payout.date))
            payouts |= payout
        return payouts

    def write(self, vals):
        if set(vals) - {'note'} and not self.env.context.get('isd_affiliate_payout_cancel'):
            raise UserError(_('A payout cannot be changed. Cancel it and record a new one.'))
        return super().write(vals)

    def unlink(self):
        raise UserError(_('A payout cannot be deleted. Cancel it instead: it stays in the history.'))

    def action_cancel(self):
        for payout in self.filtered(lambda p: p.state == 'done'):
            payout.with_context(isd_affiliate_payout_cancel=True).write({
                'state': 'cancelled',
                'cancelled_by_id': self.env.user.id,
                'cancelled_on': fields.Datetime.now(),
            })
            payout.affiliate_id.message_post(body=_(
                'Commission payout of %(amount)s from %(date)s cancelled.',
                amount=payout.currency_id.format(payout.amount), date=payout.date))
        return True

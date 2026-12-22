# -*- coding: utf-8 -*-
import random
import re
from urllib.parse import urlencode

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

_random = random.SystemRandom()

COMMISSION_TYPES = [('percent', '%'), ('fixed', 'Amount')]


def new_code_candidate():
    """XXXX-XXXX-XXXX in digits. Random, not a sequence, so no one can guess
    the next affiliate's code and try it on someone else's order."""
    digits = ''.join(_random.choice('0123456789') for _i in range(12))
    return '%s-%s-%s' % (digits[:4], digits[4:8], digits[8:])


class ResPartner(models.Model):
    _inherit = 'res.partner'

    # The third choice beside Individual and Company. An affiliate is a person
    # (is_company stays False) who is also flagged as an affiliate.
    company_type = fields.Selection(selection_add=[('affiliate', 'Affiliate')])
    is_affiliate = fields.Boolean(string='Is an Affiliate', index=True, copy=False)
    affiliate_code = fields.Char(string='Affiliate Code', readonly=True, copy=False, index=True)
    affiliate_state = fields.Selection([
        ('pending', 'Waiting for Approval'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ], string='Affiliate Status', default='approved', copy=False,
        help='Only an approved affiliate has links, and only their referrals are counted')
    affiliate_source_id = fields.Many2one(
        'isd.affiliate.source', string='Link Source', domain=[('status', '=', 'active')],
        ondelete='set null', help='The network the link below is made for')
    affiliate_link = fields.Char(string='Referral Link', compute='_compute_affiliate_link')
    affiliate_sale_count = fields.Integer(string='Referred Orders', compute='_compute_affiliate_sales')

    # Commission: a percentage of each paid order, or a fixed amount per order
    affiliate_commission_type = fields.Selection(
        COMMISSION_TYPES, string='Commission Type', default='percent')
    affiliate_commission_rate = fields.Float(
        string='Commission', digits=(16, 2),
        help='Per paid order. A change applies to the orders paid afterwards; '
             'the orders already paid keep their commission.')
    affiliate_currency_id = fields.Many2one('res.currency', compute='_compute_affiliate_commission')
    affiliate_commission_earned = fields.Monetary(
        string='Commission Earned', compute='_compute_affiliate_commission',
        currency_field='affiliate_currency_id')
    affiliate_commission_paid = fields.Monetary(
        string='Commission Paid', compute='_compute_affiliate_commission',
        currency_field='affiliate_currency_id')
    affiliate_commission_balance = fields.Monetary(
        string='Commission Owed', compute='_compute_affiliate_commission',
        currency_field='affiliate_currency_id')
    affiliate_payout_ids = fields.One2many('isd.affiliate.payout', 'affiliate_id', string='Commission Payouts')
    affiliate_sale_ids = fields.One2many('sale.order', 'affiliate_id', string='Referred Sale Orders')

    _affiliate_code_unique = models.Constraint(
        'unique(affiliate_code)',
        'This affiliate code is already used.',
    )

    # ------------------------------------------------------------ type
    @api.depends('is_company', 'is_affiliate')
    def _compute_company_type(self):
        super()._compute_company_type()
        for partner in self:
            if partner.is_affiliate and not partner.is_company:
                partner.company_type = 'affiliate'

    def _write_company_type(self):
        for partner in self:
            partner.is_affiliate = partner.company_type == 'affiliate'
        super()._write_company_type()

    @api.onchange('company_type')
    def onchange_company_type(self):
        super().onchange_company_type()
        becomes = self.company_type == 'affiliate' and not self.is_affiliate
        self.is_affiliate = self.company_type == 'affiliate'
        if becomes and not self.affiliate_commission_rate:
            self.update(self._default_commission())

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if res.get('is_affiliate') or res.get('company_type') == 'affiliate':
            res.update({k: v for k, v in self._default_commission().items() if k in fields_list})
        return res

    @api.constrains('is_affiliate', 'is_company')
    def _check_affiliate_is_a_person(self):
        if any(p.is_affiliate and p.is_company for p in self):
            raise ValidationError(_('An affiliate is a person, not a company.'))

    # ------------------------------------------------------------ commission
    @api.model
    def _default_commission(self):
        """The commission from Configuration, given to a contact when it becomes an affiliate."""
        param = self.env['ir.config_parameter'].sudo().get_param
        kind = param('isd_affiliate.commission_type') or 'percent'
        try:
            rate = float(param('isd_affiliate.commission_rate') or 0.0)
        except ValueError:
            rate = 0.0
        return {
            'affiliate_commission_type': kind if kind in dict(COMMISSION_TYPES) else 'percent',
            'affiliate_commission_rate': rate,
        }

    @staticmethod
    def _becomes_affiliate(vals):
        return bool(vals.get('is_affiliate') or vals.get('company_type') == 'affiliate')

    @api.constrains('affiliate_commission_type', 'affiliate_commission_rate')
    def _check_affiliate_commission(self):
        for partner in self:
            if partner.affiliate_commission_rate < 0:
                raise ValidationError(_('The commission cannot be negative.'))
            if partner.affiliate_commission_type == 'percent' and partner.affiliate_commission_rate > 100:
                raise ValidationError(_('A commission in percent cannot be over 100%.'))

    @api.depends('is_affiliate', 'affiliate_sale_ids.affiliate_commission',
                 'affiliate_sale_ids.affiliate_commission_state',
                 'affiliate_payout_ids.amount', 'affiliate_payout_ids.state')
    def _compute_affiliate_commission(self):
        currency = self.env.company.currency_id
        earned, paid = {}, {}
        affiliates = self.filtered('is_affiliate').filtered('id')
        if affiliates:
            # The sums come from the database: write the pending changes first
            self.env['sale.order'].flush_model(['affiliate_id', 'affiliate_commission', 'affiliate_commission_state'])
            self.env['isd.affiliate.payout'].flush_model(['affiliate_id', 'amount', 'state'])
            for partner, total in self.env['sale.order'].sudo()._read_group(
                    [('affiliate_id', 'in', affiliates.ids), ('affiliate_commission_state', '=', 'earned')],
                    ['affiliate_id'], ['affiliate_commission:sum']):
                earned[partner.id] = total
            for partner, total in self.env['isd.affiliate.payout'].sudo()._read_group(
                    [('affiliate_id', 'in', affiliates.ids), ('state', '=', 'done')],
                    ['affiliate_id'], ['amount:sum']):
                paid[partner.id] = total
        for partner in self:
            partner.affiliate_currency_id = currency
            partner.affiliate_commission_earned = earned.get(partner.id, 0.0)
            partner.affiliate_commission_paid = paid.get(partner.id, 0.0)
            partner.affiliate_commission_balance = currency.round(
                partner.affiliate_commission_earned - partner.affiliate_commission_paid)

    def _affiliate_commission_label(self):
        """"10% per order" or "50,000 ₫ per order", for the affiliate's page."""
        self.ensure_one()
        if self.affiliate_commission_type == 'fixed':
            amount = self.env.company.currency_id.format(self.affiliate_commission_rate)
        else:
            amount = '%s%%' % ('%g' % self.affiliate_commission_rate)
        return _('%s per order', amount)

    def action_affiliate_record_payout(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Record a Commission Payout'),
            'res_model': 'isd.affiliate.payout',
            'view_mode': 'form',
            'views': [(self.env.ref('isd_affiliate.view_affiliate_payout_form').id, 'form')],
            'target': 'new',
            'context': {'default_affiliate_id': self.id},
        }

    # ------------------------------------------------------------ code
    @api.model
    def _new_affiliate_code(self):
        Partner = self.sudo().with_context(active_test=False)
        for _attempt in range(50):
            code = new_code_candidate()
            if not Partner.search_count([('affiliate_code', '=', code)]):
                return code
        raise ValidationError(_('Could not find a free affiliate code, please try again.'))

    def _ensure_affiliate_code(self):
        for partner in self.filtered(lambda p: p.is_affiliate and not p.affiliate_code):
            partner.affiliate_code = self._new_affiliate_code()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if self._becomes_affiliate(vals) and 'affiliate_commission_rate' not in vals:
                vals.update({k: v for k, v in self._default_commission().items() if k not in vals})
        partners = super().create(vals_list)
        partners._ensure_affiliate_code()
        return partners

    def write(self, vals):
        newcomers = self.browse()
        if self._becomes_affiliate(vals) and 'affiliate_commission_rate' not in vals:
            newcomers = self.filtered(lambda p: not p.is_affiliate)
        res = super().write(vals)
        if self._becomes_affiliate(vals):
            self._ensure_affiliate_code()
        if newcomers:
            defaults = {k: v for k, v in self._default_commission().items() if k not in vals}
            if defaults:
                super(ResPartner, newcomers).write(defaults)
        return res

    # ------------------------------------------------------------ links
    @api.model
    def _affiliate_base_url(self):
        return (self.env['ir.config_parameter'].sudo().get_param('isd_affiliate.base_url') or '').strip()

    def _affiliate_link_for(self, source=None):
        """The referral link for one source, or False while there is none to give."""
        self.ensure_one()
        base = self._affiliate_base_url()
        if not (base and self.is_affiliate and self.affiliate_code and self.affiliate_state == 'approved'):
            return False
        params = {'ref': self.affiliate_code}
        if source:
            params['ssm'] = source.key
        # The base may already carry a query string of its own
        separator = '' if base.endswith(('?', '&')) else ('&' if '?' in base else '?')
        return base + separator + urlencode(params)

    @api.depends('affiliate_code', 'affiliate_state', 'affiliate_source_id.key', 'is_affiliate')
    def _compute_affiliate_link(self):
        for partner in self:
            partner.affiliate_link = partner._affiliate_link_for(partner.affiliate_source_id)

    # ------------------------------------------------------- approval
    def action_affiliate_approve(self):
        self.write({'affiliate_state': 'approved'})

    def action_affiliate_reject(self):
        self.write({'affiliate_state': 'rejected'})

    @api.model
    def _find_affiliate(self, code):
        """The approved affiliate behind a ref= code, or an empty recordset."""
        code = (code or '').strip()
        if not code:
            return self.browse()
        return self.sudo().search([
            ('affiliate_code', '=', code), ('is_affiliate', '=', True),
            ('affiliate_state', '=', 'approved')], limit=1)

    @staticmethod
    def _affiliate_phone_key(phone):
        """The last 9 digits, so 0912 345 678 and +84 912 345 678 compare equal."""
        digits = re.sub(r'\D', '', phone or '')
        return digits[-9:] if len(digits) >= 9 else ''

    def _affiliate_is_self(self, buyer):
        """True when this affiliate and the buyer are the same person.

        The affiliate's contact is not the customer's own (a past customer who
        signs up keeps both), so the contact alone proves nothing: the same
        email or phone number counts as the affiliate buying through their own
        link.
        """
        self.ensure_one()
        buyer = buyer.sudo()
        if not buyer:
            return False
        people, buyers = self.sudo(), buyer
        if people == buyers:
            return True
        emails = {(p.email or '').strip().lower() for p in people} - {''}
        if emails & ({(p.email or '').strip().lower() for p in buyers} - {''}):
            return True
        return bool(self._affiliate_phone_keys(people) & self._affiliate_phone_keys(buyers))

    def _affiliate_phone_keys(self, partners):
        # mobile is gone from res.partner in Odoo 19
        fields_ = [f for f in ('phone', 'mobile') if f in partners._fields]
        return {self._affiliate_phone_key(p[f]) for p in partners for f in fields_} - {''}

    # ---------------------------------------------------- referred sales
    def _compute_affiliate_sales(self):
        counts = {}
        affiliates = self.filtered('is_affiliate')
        if affiliates:
            groups = self.env['sale.order'].sudo()._read_group(
                [('affiliate_id', 'in', affiliates.ids), ('state', '!=', 'cancel')],
                ['affiliate_id'], ['__count'])
            counts = {partner.id: count for partner, count in groups}
        for partner in self:
            partner.affiliate_sale_count = counts.get(partner.id, 0)

    def action_view_affiliate_sales(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Referred Orders'),
            'res_model': 'sale.order',
            'view_mode': 'list,form',
            'domain': [('affiliate_id', '=', self.id)],
            'context': {'default_affiliate_id': self.id, 'create': False},
        }

    @api.model
    def _affiliate_signup_enabled(self):
        return self.env['ir.config_parameter'].sudo().get_param('isd_affiliate.signup_enabled') == 'True'

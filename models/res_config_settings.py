# -*- coding: utf-8 -*-
from odoo import fields, models

from .res_partner import COMMISSION_TYPES


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    # The module's own base URL: web.base.url stays as it is
    isd_affiliate_base_url = fields.Char(
        string='Referral Link Base URL', config_parameter='isd_affiliate.base_url',
        help='Where referral links point, e.g. https://bloompod.vn. Each link adds ?ref=<code>&ssm=<source>.')
    isd_affiliate_signup_enabled = fields.Boolean(
        string='Open Sign-up', config_parameter='isd_affiliate.signup_enabled',
        help='Lets anyone register as an affiliate on /register-affiliate')
    isd_affiliate_require_approval = fields.Boolean(
        string='Approve New Affiliates', config_parameter='isd_affiliate.require_approval',
        help='New affiliates wait for a manager: until then they have no link and their referrals are not counted')
    isd_affiliate_commission_type = fields.Selection(
        COMMISSION_TYPES, string='Default Commission Type', config_parameter='isd_affiliate.commission_type',
        default='percent')
    isd_affiliate_commission_rate = fields.Float(
        string='Default Commission', config_parameter='isd_affiliate.commission_rate', digits=(16, 2),
        help='Given to new affiliates. Each affiliate can then get their own rate.')

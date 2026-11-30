# -*- coding: utf-8 -*-
from odoo import http
from odoo.http import request

from odoo.addons.portal.controllers.portal import CustomerPortal

ORDER_LIMIT = 50


class AffiliateCustomerPortal(CustomerPortal):
    """An affiliate never lands on the generic portal home.

    Redirecting at sign-in alone is not enough: it only covers the one moment
    the session starts, and only when no other destination was asked for. An
    affiliate reaching /my any other way - a bookmark, the browser's back
    button, or signing in on /web/login after being bounced there with
    ?redirect=/my - would still end up on a page that is not theirs.

    Guarding the route itself is the only place that catches every way in.
    """

    @http.route()
    def home(self, **kw):
        user = request.env.user
        if not user._is_public() and user.partner_id.is_affiliate:
            return request.redirect('/my-affiliate')
        return super().home(**kw)


class AffiliatePortal(http.Controller):

    @http.route('/my/affiliate', type='http', auth='public', sitemap=False)
    def my_affiliate_old_address(self, **kw):
        return request.redirect('/my-affiliate', code=301)

    @http.route('/my-affiliate', type='http', auth='public', website=True, sitemap=False)
    def my_affiliate(self, **kw):
        if request.env.user._is_public():
            return request.redirect('/login-affiliate')
        partner = request.env.user.partner_id
        if not partner.is_affiliate:
            return request.redirect('/my')
        partner = partner.sudo()
        sources = request.env['isd.affiliate.source'].sudo().search([('status', '=', 'active')])
        links = [{'id': s.id, 'name': s.name, 'icon': bool(s.icon), 'url': partner._affiliate_link_for(s)}
                 for s in sources]
        Sale = request.env['sale.order'].sudo()
        orders = Sale.search([('affiliate_id', '=', partner.id)], order='date_order desc', limit=ORDER_LIMIT)
        state_labels = dict(Sale._fields['state']._description_selection(request.env))
        # Only what the affiliate needs: never who the buyer is
        rows = [{
            'date': order.date_order,
            'product': ', '.join(order.order_line.mapped('product_id.display_name')),
            'amount': order.amount_total,
            'currency': order.currency_id,
            'state': order.state,
            'state_label': state_labels.get(order.state, order.state),
            'source': order.affiliate_source_id.name or '',
            'commission': order.affiliate_commission if order.affiliate_commission_state == 'earned' else None,
            'commission_reversed': order.affiliate_commission_state == 'reversed',
        } for order in orders]
        # Payouts made to the affiliate; cancelled ones were mistakes, not money
        payouts = request.env['isd.affiliate.payout'].sudo().search(
            [('affiliate_id', '=', partner.id), ('state', '=', 'done')])
        counted = Sale.search([('affiliate_id', '=', partner.id), ('state', '!=', 'cancel')])
        paid = counted.filtered(lambda o: o.state == 'sale')
        return request.render('isd_affiliate.portal_my_affiliate', {
            'affiliate': partner,
            'links': links,
            'default_link': partner._affiliate_link_for(),
            'orders': rows,
            'order_count': len(counted),
            'paid_total': sum(paid.mapped('amount_total')),
            'currency': request.env.company.currency_id,
            'commission_label': partner._affiliate_commission_label(),
            'payouts': payouts,
            'page_name': 'affiliate',
        })

    @http.route('/affiliate/source-icon/<int:source_id>', type='http', auth='public', sitemap=False)
    def source_icon(self, source_id, **kw):
        """A source's icon for the affiliate page: portal users cannot read sources themselves."""
        source = request.env['isd.affiliate.source'].sudo().browse(source_id).exists()
        if not source or not source.icon or source.status != 'active':
            return request.not_found()
        stream = request.env['ir.binary']._get_image_stream_from(source, 'icon')
        return stream.get_response(max_age=3600)

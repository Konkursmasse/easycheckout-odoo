import json
import logging

from werkzeug.exceptions import Forbidden

from odoo import http
from odoo.http import request


_logger = logging.getLogger(__name__)


class EasyCheckoutConnectorController(http.Controller):
    _webhook_url = '/easycheckout_connector/webhook'

    @http.route(_webhook_url, type='http', auth='public', methods=['POST'], csrf=False)
    def easycheckout_connector_webhook(self):
        """ Book a paid or refunded easyCheckout order.

        The event only says which order changed: the order itself is fetched from easyCheckout
        with the API key, so a forged body could not book anything even with a valid signature.

        :return: An empty JSON object to acknowledge the event.
        :rtype: str
        :raise Forbidden: If no connected company signed the event.
        """
        raw_body = request.httprequest.get_data()
        signature = request.httprequest.headers.get('X-EasyCheckout-Signature')
        companies = request.env['res.company'].sudo().search([
            ('easycheckout_webhook_secret', '!=', False),
        ])
        company = companies.filtered(lambda c: c._easycheckout_verify_signature(raw_body, signature))[:1]
        if not company:
            _logger.warning("Received an easyCheckout webhook with an invalid signature.")
            raise Forbidden()
        try:
            event = json.loads(raw_body)
        except ValueError:
            return request.make_json_response({})

        order_data = (event.get('data') or {}).get('order') or {}
        order_id = order_data.get('id')
        if not order_id:
            return request.make_json_response({})
        _logger.info("easyCheckout event %s for order %s", event.get('type'), order_id)

        env = request.env(user=request.env.ref('base.user_root').id, context={
            'allowed_company_ids': company.ids,
        })
        company = company.with_env(env)
        order = env['easycheckout.order']._easycheckout_import(company, order_id)
        if order and event.get('type') in ('order.refunded', 'order.partially_refunded'):
            refunded = order_data.get('refundedAmount')
            if refunded is not None:
                order._easycheckout_apply_refund(float(refunded))
        return request.make_json_response({})

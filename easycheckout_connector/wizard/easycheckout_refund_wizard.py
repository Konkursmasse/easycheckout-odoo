from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare


class EasyCheckoutRefundWizard(models.TransientModel):
    _name = 'easycheckout.refund.wizard'
    _description = "Refund an easyCheckout Order"

    order_id = fields.Many2one(comodel_name='easycheckout.order', required=True)
    currency_id = fields.Many2one(related='order_id.currency_id')
    amount_refundable = fields.Monetary(compute='_compute_amount_refundable')
    amount = fields.Monetary(required=True)

    @api.depends('order_id')
    def _compute_amount_refundable(self):
        for wizard in self:
            wizard.amount_refundable = wizard.order_id.amount_total - wizard.order_id.amount_refunded

    @api.onchange('order_id')
    def _onchange_order_id(self):
        self.amount = self.amount_refundable

    def action_refund(self):
        """ Refund the customer through easyCheckout and book the credit note. """
        self.ensure_one()
        order = self.order_id
        # The money leaves before anything is written in Odoo: check the rights first.
        order.check_access('write')
        rounding = order.currency_id.rounding
        if float_compare(self.amount, 0.0, precision_rounding=rounding) <= 0 or float_compare(
            self.amount, self.amount_refundable, precision_rounding=rounding
        ) > 0:
            raise UserError(self.env._("Enter an amount up to %s.", self.amount_refundable))
        order.company_id._easycheckout_request(
            'POST', f'/api/orders/{order.easycheckout_id}/refund', json={'amount': self.amount},
        )
        # The refund webhook reports the same total later; booking is idempotent.
        order._easycheckout_apply_refund(order.amount_refunded + self.amount)
        return {'type': 'ir.actions.act_window_close'}

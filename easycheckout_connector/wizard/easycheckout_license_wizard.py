from odoo import fields, models
from odoo.exceptions import UserError


class EasyCheckoutLicenseWizard(models.TransientModel):
    _name = 'easycheckout.license.wizard'
    _description = "Add easyCheckout License Keys"

    line_id = fields.Many2one(comodel_name='easycheckout.checkout.line', required=True)
    count = fields.Integer(string="Generate", help="easyCheckout creates this many random keys.")
    codes = fields.Text(
        string="Own Keys", help="One key per line. They are added as well as generated keys.",
    )

    def action_add(self):
        self.ensure_one()
        line = self.line_id
        # Checked before easyCheckout is told; the company rule of the line applies as well.
        line.check_access('write')
        if not line.easycheckout_id:
            raise UserError(self.env._("Save the checkout first."))
        codes = (self.codes or '').strip()
        if self.count and not 0 < self.count <= 5000:
            raise UserError(self.env._("Generate between 1 and 5000 keys at a time."))
        if not codes and not self.count:
            raise UserError(self.env._("Enter how many keys to generate, or your own keys."))
        endpoint = f'/api/products/{line.easycheckout_id}/lizenzen'
        # Both are added when both are given: a number typed before pasting keys is not dropped.
        if codes:
            line.company_id._easycheckout_request('POST', endpoint, json={'codes': codes})
        if self.count:
            line.company_id._easycheckout_request('POST', endpoint, json={'anzahl': self.count})
        line.action_refresh_license_keys()
        return {'type': 'ir.actions.act_window_close'}

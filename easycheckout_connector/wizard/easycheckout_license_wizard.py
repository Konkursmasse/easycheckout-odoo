from odoo import fields, models
from odoo.exceptions import UserError


class EasyCheckoutLicenseWizard(models.TransientModel):
    _name = 'easycheckout.license.wizard'
    _description = "Add easyCheckout License Keys"

    line_id = fields.Many2one(comodel_name='easycheckout.checkout.line', required=True)
    count = fields.Integer(string="Generate", help="easyCheckout creates this many random keys.")
    codes = fields.Text(string="Own Keys", help="One key per line. Leave empty to generate keys.")

    def action_add(self):
        self.ensure_one()
        line = self.line_id
        # Checked before easyCheckout is told; the company rule of the line applies as well.
        line.check_access('write')
        if not line.easycheckout_id:
            raise UserError(self.env._("Save the checkout first."))
        if not self.codes and not 0 < self.count <= 5000:
            raise UserError(self.env._("Enter between 1 and 5000 keys to generate, or your own keys."))
        line.company_id._easycheckout_request(
            'POST', f'/api/products/{line.easycheckout_id}/lizenzen',
            json={'codes': self.codes} if self.codes else {'anzahl': self.count},
        )
        line.action_refresh_license_keys()
        return {'type': 'ir.actions.act_window_close'}

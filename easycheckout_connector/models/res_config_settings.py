from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    easycheckout_account_email = fields.Char(related='company_id.easycheckout_account_email')
    easycheckout_import_from = fields.Date(
        related='company_id.easycheckout_import_from', readonly=False
    )
    easycheckout_journal_id = fields.Many2one(
        related='company_id.easycheckout_journal_id', readonly=False
    )
    easycheckout_fee_account_id = fields.Many2one(
        related='company_id.easycheckout_fee_account_id', readonly=False
    )
    easycheckout_sale_product_id = fields.Many2one(
        related='company_id.easycheckout_sale_product_id', readonly=False
    )
    easycheckout_is_connected = fields.Boolean(compute='_compute_easycheckout_is_connected')

    def _compute_easycheckout_is_connected(self):
        for settings in self:
            settings.easycheckout_is_connected = settings.company_id._easycheckout_is_connected()

    def action_easycheckout_connect(self):
        return self.env['ir.actions.act_window']._for_xml_id(
            'easycheckout_connector.action_easycheckout_connect'
        )

    def action_easycheckout_disconnect(self):
        self.company_id.sudo().write({
            'easycheckout_api_key': False,
            'easycheckout_webhook_secret': False,
            'easycheckout_account_email': False,
        })

    def action_easycheckout_sync_now(self):
        self.env['easycheckout.order']._cron_easycheckout_sync_orders()
        self.env['easycheckout.payout']._cron_easycheckout_sync_payouts()

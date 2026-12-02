from odoo import api, fields, models
from odoo.exceptions import UserError


class EasyCheckoutAccountSettings(models.TransientModel):
    """ White label of the easyCheckout account, as in the easyCheckout dashboard.

    Own sender domain for the e-mails and own domain for the checkout pages. Booking the add-on
    itself stays in the easyCheckout dashboard (it is a paid subscription).
    """
    _inherit = 'easycheckout.account.settings'

    wl_available = fields.Boolean(readonly=True)
    wl_error = fields.Char(string="White Label Unavailable", readonly=True)
    wl_message = fields.Char(readonly=True)
    wl_plan_eligible = fields.Boolean(string="Plan Includes White Label", readonly=True)
    wl_addon_active = fields.Boolean(string="White Label Add-on Active", readonly=True)
    wl_branding_hidden = fields.Boolean(string="easyCheckout Branding Hidden", readonly=True)
    wl_book_url = fields.Char(readonly=True)

    # Own e-mail domain
    wl_mail_available = fields.Boolean(readonly=True)
    wl_mail_configured = fields.Boolean(readonly=True)
    wl_mail_verified = fields.Boolean(string="Verified", readonly=True)
    wl_mail_current_domain = fields.Char(string="E-mail Domain", readonly=True)
    wl_mail_domain = fields.Char(string="New E-mail Domain", help="e.g. muster.ch")
    wl_mail_from_email = fields.Char(
        string="Sender Address", help="Must be an address of your e-mail domain, e.g. shop@muster.ch",
    )
    wl_mail_from_name = fields.Char(string="Sender Name")
    wl_mail_loaded_from_email = fields.Char(readonly=True)
    wl_mail_loaded_from_name = fields.Char(readonly=True)
    wl_mail_record_ids = fields.One2many(
        comodel_name='easycheckout.account.settings.dns', inverse_name='settings_id',
        domain=[('kind', '=', 'mail')], string="DNS Records for E-mails",
    )

    # Own checkout domain
    wl_checkout_available = fields.Boolean(readonly=True)
    wl_checkout_configured = fields.Boolean(readonly=True)
    wl_checkout_verified = fields.Boolean(string="Active", readonly=True)
    wl_checkout_waiting = fields.Boolean(string="Waiting for Activation", readonly=True)
    wl_checkout_current_domain = fields.Char(string="Checkout Domain", readonly=True)
    wl_checkout_domain = fields.Char(string="New Checkout Domain", help="e.g. shop.muster.ch")
    wl_checkout_verification_host = fields.Char(string="Verification Host", readonly=True)
    wl_checkout_verification_token = fields.Char(string="Verification Value", readonly=True)
    wl_checkout_record_ids = fields.One2many(
        comodel_name='easycheckout.account.settings.dns', inverse_name='settings_id',
        domain=[('kind', '=', 'checkout')], string="DNS Records for the Checkout",
    )

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        values.update(self._wl_values(self.env.company))
        return values

    @api.model
    def _wl_values(self, company):
        """ Return the white label values of the wizard from easyCheckout. """
        try:
            answer = company._easycheckout_request('GET', '/api/integration/whitelabel')
        except UserError as error:
            # An older easyCheckout without the endpoint must not block the other settings.
            return {'wl_available': False, 'wl_error': str(error)}
        status = answer.get('whitelabel') or {}
        mail = status.get('emailDomain') or {}
        checkout = status.get('checkoutDomain') or {}
        records = {'mail': [fields.Command.clear()], 'checkout': [fields.Command.clear()]}
        for kind, part in (('mail', mail), ('checkout', checkout)):
            for record in part.get('dnsRecords') or []:
                records[kind].append(fields.Command.create({
                    'kind': kind,
                    'record_type': (record.get('type') or '').upper(),
                    'host': record.get('host') or record.get('name') or '',
                    'value': record.get('value') or record.get('data') or '',
                    'valid': bool(record.get('valid')),
                }))
        return {
            'wl_available': True,
            'wl_error': False,
            'wl_plan_eligible': bool(status.get('planEligible')),
            'wl_addon_active': bool(status.get('addonActive')),
            'wl_branding_hidden': bool(status.get('brandingHidden')),
            'wl_book_url': status.get('bookUrl') or False,
            'wl_mail_available': bool(status.get('emailDomain')),
            'wl_mail_configured': bool(mail.get('configured')),
            'wl_mail_verified': bool(mail.get('verified')),
            'wl_mail_current_domain': mail.get('domain') or False,
            'wl_mail_domain': False,
            'wl_mail_from_email': mail.get('fromEmail') or False,
            'wl_mail_from_name': mail.get('fromName') or False,
            'wl_mail_loaded_from_email': mail.get('fromEmail') or False,
            'wl_mail_loaded_from_name': mail.get('fromName') or False,
            'wl_checkout_available': bool(status.get('checkoutDomain')),
            'wl_checkout_configured': bool(checkout.get('configured')),
            'wl_checkout_verified': bool(checkout.get('verified')),
            'wl_checkout_waiting': bool(checkout.get('wartetAufFreischaltung')),
            'wl_checkout_current_domain': checkout.get('domain') or False,
            'wl_checkout_domain': False,
            'wl_checkout_verification_host': checkout.get('verificationHost') or False,
            'wl_checkout_verification_token': checkout.get('verificationToken') or False,
            # Each One2many clears only the lines of its own kind (its domain).
            'wl_mail_record_ids': records['mail'],
            'wl_checkout_record_ids': records['checkout'],
        }

    # === ACTIONS === #

    def _wl_check_manager(self):
        """ Same rule as for saving the settings: only managers of the current company. """
        self.ensure_one()
        self.check_access('write')
        if not self.env.user.has_group('account.group_account_manager'):
            raise UserError(self.env._("Only accounting managers can change these settings."))
        if self.company_id != self.env.company:
            raise UserError(self.env._("Open the settings in the company they belong to."))

    def _wl_request(self, method, endpoint, json=None):
        self._wl_check_manager()
        return self.company_id._easycheckout_request(method, endpoint, json=json)

    def _wl_open(self, view_xmlid):
        """ Show this same wizard record in another form view (a dialog closes otherwise). """
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'views': [(self.env.ref(view_xmlid).id, 'form')],
            'target': 'new',
            'name': self.env._("Account Settings"),
        }

    def _wl_reload(self, message=False):
        """ Read the white label again and stay on the white label view. """
        self.ensure_one()
        values = self._wl_values(self.company_id)
        values['wl_message'] = message
        self.write(values)
        return self._wl_open('easycheckout_connector.easycheckout_account_settings_view_form_whitelabel')

    def action_wl_manage(self):
        """ Open the white label view; the other tabs keep what was entered.

        Read the white label again: the web client saved the wizard with what the main view
        holds, and the DNS records and the loaded sender are not in it.
        """
        self.ensure_one()
        return self._wl_reload()

    def action_wl_back(self):
        self.ensure_one()
        self.wl_message = False
        return self._wl_open('easycheckout_connector.easycheckout_account_settings_view_form')

    def action_wl_refresh(self):
        self.ensure_one()
        return self._wl_reload()

    def action_wl_book(self):
        """ Open the add-on page of the easyCheckout dashboard: the add-on is a subscription. """
        self.ensure_one()
        if not self.wl_book_url:
            raise UserError(self.env._("Book the White Label add-on in the easyCheckout dashboard."))
        return {'type': 'ir.actions.act_url', 'url': self.wl_book_url, 'target': 'new'}

    def action_wl_mail_create(self):
        self.ensure_one()
        domain = (self.wl_mail_domain or '').strip().lower()
        if not domain:
            raise UserError(self.env._("Enter the e-mail domain, e.g. muster.ch."))
        payload = {'domain': domain}
        if (self.wl_mail_from_email or '').strip():
            payload['fromEmail'] = self.wl_mail_from_email.strip()
        if (self.wl_mail_from_name or '').strip():
            payload['fromName'] = self.wl_mail_from_name.strip()
        answer = self._wl_request('POST', '/api/email-domain', json=payload)
        return self._wl_reload(answer.get('message') or self.env._(
            "Domain added. Enter the DNS records below at your domain provider, then check it."
        ))

    def action_wl_mail_verify(self):
        self.ensure_one()
        answer = self._wl_request('POST', '/api/email-domain/verify')
        if answer.get('verified'):
            message = answer.get('message') or self.env._("The e-mail domain is verified.")
        else:
            message = answer.get('message') or self.env._(
                "Not verified yet. DNS changes can take a few hours."
            )
        return self._wl_reload(message)

    def action_wl_mail_sender(self):
        self.ensure_one()
        payload = {}
        from_email = (self.wl_mail_from_email or '').strip()
        from_name = (self.wl_mail_from_name or '').strip()
        if from_email != (self.wl_mail_loaded_from_email or ''):
            payload['fromEmail'] = from_email
        if from_name != (self.wl_mail_loaded_from_name or ''):
            payload['fromName'] = from_name
        if not payload:
            return self._wl_reload(self.env._("The sender is unchanged."))
        self._wl_request('PUT', '/api/email-domain/sender', json=payload)
        return self._wl_reload(self.env._("The sender is saved."))

    def action_wl_mail_remove(self):
        self.ensure_one()
        self._wl_request('DELETE', '/api/email-domain')
        return self._wl_reload(self.env._("The e-mail domain is removed. E-mails use the standard sender again."))

    def action_wl_checkout_create(self):
        self.ensure_one()
        domain = (self.wl_checkout_domain or '').strip().lower()
        if not domain:
            raise UserError(self.env._("Enter the checkout domain, e.g. shop.muster.ch."))
        answer = self._wl_request('POST', '/api/checkout-domain', json={'domain': domain})
        instructions = answer.get('instructions')
        message = instructions if isinstance(instructions, str) and instructions else self.env._(
            "Domain added. Enter the DNS records below at your domain provider, then check it."
        )
        return self._wl_reload(message)

    def action_wl_checkout_verify(self):
        self.ensure_one()
        answer = self._wl_request('POST', '/api/checkout-domain/verify')
        message = answer.get('message') or answer.get('error') or (
            self.env._("The checkout domain is active.") if answer.get('verified')
            else self.env._("Not active yet. DNS changes can take a few hours.")
        )
        return self._wl_reload(message)

    def action_wl_checkout_remove(self):
        self.ensure_one()
        self._wl_request('DELETE', '/api/checkout-domain')
        return self._wl_reload(self.env._("The checkout domain is removed."))


class EasyCheckoutAccountSettingsDns(models.TransientModel):
    _name = 'easycheckout.account.settings.dns'
    _description = "easyCheckout DNS Record"
    _order = 'id'

    settings_id = fields.Many2one(
        comodel_name='easycheckout.account.settings', required=True, ondelete='cascade'
    )
    kind = fields.Selection(
        selection=[('mail', "E-mail"), ('checkout', "Checkout")], required=True, readonly=True,
    )
    record_type = fields.Char(string="Type", readonly=True)
    host = fields.Char(readonly=True)
    value = fields.Char(readonly=True)
    valid = fields.Boolean(string="OK", readonly=True)

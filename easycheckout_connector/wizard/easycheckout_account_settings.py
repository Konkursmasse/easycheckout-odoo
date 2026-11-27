import base64

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.mimetypes import guess_mimetype


# The e-mails the merchant can word, as in the easyCheckout dashboard and the WordPress plugin.
MAIL_TYPES = [
    ('confirmation', "Order confirmation to the buyer",
     "{{customer_name}}, {{order_number}}, {{items}}, {{total}}, {{subtotal}}, {{vat_amount}}, "
     "{{company_name}}, {{company_address}}, {{company_email}}, {{date}}"),
    ('merchant_order', "\"New order\" to you",
     "{{customer_name}}, {{customer_email}}, {{order_number}}, {{items}}, {{total}}, "
     "{{company_name}}, {{date}}"),
    ('decline', "Payment failed (to the buyer)",
     "{{customer_name}}, {{order_number}}, {{total}}, {{company_name}}"),
    ('refund', "Refund confirmed (to the buyer)",
     "{{customer_name}}, {{order_number}}, {{total}}, {{company_name}}"),
    ('invoice', "Invoice to the buyer",
     "{{customer_name}}, {{invoice_number}}, {{invoice_date}}, {{due_date}}, {{total}}, "
     "{{invoice_url}}, {{company_name}}, {{company_email}}"),
    ('reminder', "Payment reminder",
     "{{customer_name}}, {{invoice_number}}, {{due_date}}, {{total}}, {{invoice_url}}, "
     "{{company_name}}"),
]

# Odoo field -> easyCheckout field of /api/integration/settings.
TEXT_FIELDS = {
    'company_name': 'companyName',
    'street': 'street',
    'postal_code': 'postalCode',
    'city': 'city',
    'phone': 'phone',
    'vat_number': 'vatNumber',
    'invoice_intro': 'invoiceIntro',
    'invoice_closing': 'invoiceClosing',
}
SWITCH_FIELDS = {
    'qr_payment_enabled': 'qrPaymentEnabled',
    'send_order_confirmation_email': 'sendOrderConfirmationEmail',
    'send_order_invoice_email': 'sendOrderInvoiceEmail',
}
LOGO_TYPES = ('image/jpeg', 'image/png', 'image/gif', 'image/webp')


class EasyCheckoutAccountSettings(models.TransientModel):
    _name = 'easycheckout.account.settings'
    _description = "easyCheckout Account Settings"

    # Always the current company: _easycheckout_request works as superuser, so a company
    # chosen by the client would reach the easyCheckout account of another company.
    company_id = fields.Many2one(
        comodel_name='res.company', required=True, readonly=True,
        default=lambda self: self.env.company,
    )
    account_email = fields.Char(string="Account", readonly=True)
    # Fixed when the easyCheckout account was opened.
    account_country_id = fields.Many2one(
        comodel_name='res.country', string="Country", readonly=True,
    )
    account_currency_id = fields.Many2one(
        comodel_name='res.currency', string="Currency", readonly=True,
    )

    # Company and invoice
    company_name = fields.Char()
    street = fields.Char()
    postal_code = fields.Char(string="ZIP")
    city = fields.Char()
    phone = fields.Char()
    vat_number = fields.Char(string="VAT Number")
    invoice_intro = fields.Text(string="Invoice Introduction")
    invoice_closing = fields.Text(string="Invoice Closing Text")
    iban = fields.Char(string="IBAN", readonly=True)
    qr_iban = fields.Char(string="QR-IBAN", readonly=True)
    qr_payment_enabled = fields.Boolean(string="Swiss QR-Bill")

    # Logo
    logo = fields.Image(string="New Logo", max_width=1024, max_height=1024)
    has_logo = fields.Boolean(readonly=True)
    remove_logo = fields.Boolean(string="Remove Logo")

    # E-mails
    send_order_confirmation_email = fields.Boolean(string="Send Order Confirmation")
    send_order_invoice_email = fields.Boolean(string="Send Invoice with PDF")
    mail_ids = fields.One2many(
        comodel_name='easycheckout.account.settings.mail', inverse_name='settings_id',
        string="E-mail Templates",
    )

    # What easyCheckout returned, to send only what changed.
    loaded = fields.Json(readonly=True)

    @api.constrains('company_id')
    def _check_company_id(self):
        for settings in self:
            if settings.company_id != self.env.company:
                raise ValidationError(self.env._("Open the settings in the company they belong to."))

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        company = self.env.company
        if values.get('company_id') and values['company_id'] != company.id:
            raise UserError(self.env._("Open the settings in the company they belong to."))
        values['company_id'] = company.id
        settings = company._easycheckout_request('GET', '/api/integration/settings')['settings']
        templates = {
            template['type']: template
            for template in company._easycheckout_request('GET', '/api/emails').get('templates') or []
            if template.get('type')
        }
        company._easycheckout_store_account(settings)
        values.update({
            'account_country_id': company.easycheckout_country_id.id,
            'account_currency_id': company.easycheckout_currency_id.id,
            'account_email': settings.get('email'),
            'iban': settings.get('iban'),
            'qr_iban': settings.get('qrIban'),
            'has_logo': bool(settings.get('hasLogo')),
            'loaded': settings,
            'mail_ids': [
                fields.Command.create({
                    'mail_type': mail_type,
                    'label': label,
                    'placeholders': placeholders,
                    'template_id': (templates.get(mail_type) or {}).get('id') or 0,
                    'subject': (templates.get(mail_type) or {}).get('subject') or False,
                    'body': (templates.get(mail_type) or {}).get('body') or False,
                    'loaded_subject': (templates.get(mail_type) or {}).get('subject') or False,
                    'loaded_body': (templates.get(mail_type) or {}).get('body') or False,
                })
                for mail_type, label, placeholders in MAIL_TYPES
            ],
        })
        for field, key in TEXT_FIELDS.items():
            values[field] = settings.get(key) or False
        for field, key in SWITCH_FIELDS.items():
            values[field] = bool(settings.get(key))
        return values

    def _settings_payload(self):
        """ Return the changed account settings in the format of easyCheckout. """
        self.ensure_one()
        loaded = self.loaded or {}
        payload = {}
        for field, key in TEXT_FIELDS.items():
            value = (self[field] or '').strip() or None
            if value != (loaded.get(key) or None):
                payload[key] = value
        for field, key in SWITCH_FIELDS.items():
            if self[field] != bool(loaded.get(key)):
                payload[key] = self[field]
        return payload

    def action_save(self):
        """ Send the settings, the logo and the e-mail templates to easyCheckout. """
        self.ensure_one()
        # Only managers may change what every buyer sees.
        self.check_access('write')
        if not self.env.user.has_group('account.group_account_manager'):
            raise UserError(self.env._("Only accounting managers can change these settings."))
        company = self.company_id
        if company != self.env.company:
            raise UserError(self.env._("Open the settings in the company they belong to."))
        payload = self._settings_payload()
        if payload:
            company._easycheckout_request('PUT', '/api/integration/settings', json=payload)
        self._save_logo()
        self.mail_ids._save()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'success',
                'message': self.env._("The settings are saved on easyCheckout."),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    def _save_logo(self):
        self.ensure_one()
        company = self.company_id
        if self.logo:
            # Odoo 20 keeps binary values as BinaryValue, older versions as base64.
            content = self.logo.content if hasattr(self.logo, 'content') else base64.b64decode(self.logo)
            mimetype = guess_mimetype(content)
            if mimetype not in LOGO_TYPES:
                raise UserError(self.env._("easyCheckout takes JPG, PNG, GIF or WebP logos."))
            company._easycheckout_request('POST', '/api/merchant/logo', files={
                'logo': (f"logo.{mimetype.split('/')[1]}", content, mimetype),
            })
        elif self.remove_logo and self.has_logo:
            company._easycheckout_request('DELETE', '/api/merchant/logo')


class EasyCheckoutAccountSettingsMail(models.TransientModel):
    _name = 'easycheckout.account.settings.mail'
    _description = "easyCheckout E-mail Template"
    _order = 'id'

    settings_id = fields.Many2one(
        comodel_name='easycheckout.account.settings', required=True, ondelete='cascade'
    )
    mail_type = fields.Char(required=True, readonly=True)
    label = fields.Char(string="E-mail", readonly=True)
    placeholders = fields.Char(readonly=True)
    template_id = fields.Integer(readonly=True)
    subject = fields.Char(help="Empty: the standard e-mail of easyCheckout.")
    body = fields.Text(help="HTML or plain text. Empty: the standard e-mail of easyCheckout.")
    loaded_subject = fields.Char(readonly=True)
    loaded_body = fields.Text(readonly=True)
    is_custom = fields.Boolean(compute='_compute_is_custom', string="Own Text")

    @api.depends('subject', 'body')
    def _compute_is_custom(self):
        for mail in self:
            mail.is_custom = bool(mail.subject or mail.body)

    def _save(self):
        """ Create, update or remove the own texts on easyCheckout. """
        for mail in self:
            company = mail.settings_id.company_id
            subject = (mail.subject or '').strip()
            body = (mail.body or '').strip()
            if subject == (mail.loaded_subject or '').strip() and body == (mail.loaded_body or '').strip():
                continue
            if subject and body:
                company._easycheckout_request('POST', '/api/emails', json={
                    'type': mail.mail_type, 'name': mail.label, 'subject': subject, 'body': body,
                    'isActive': True,
                })
            elif not subject and not body:
                if mail.template_id:
                    # Both fields emptied: back to the standard e-mail.
                    company._easycheckout_request('DELETE', f'/api/emails/{mail.template_id}')
            else:
                raise UserError(self.env._(
                    "%s: enter both a subject and a text, or leave both empty.", mail.label
                ))

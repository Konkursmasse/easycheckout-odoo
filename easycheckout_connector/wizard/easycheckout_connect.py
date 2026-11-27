from odoo.tools import urls

from odoo import fields, models
from odoo.exceptions import UserError

from odoo.addons.easycheckout_connector import const


class EasyCheckoutConnect(models.TransientModel):
    """ Sign in with the easyCheckout account once; Odoo keeps an API key, never the password. """
    _name = 'easycheckout.connect'
    _description = "Connect easyCheckout"

    email = fields.Char(required=True)
    # Required in the view only: a NOT NULL column would keep the wipe below from clearing it.
    password = fields.Char()
    import_from = fields.Date(
        string="Book Sales From", required=True, default=fields.Date.context_today,
        help="Orders and payouts before this date stay out of the Odoo accounting.",
    )

    def action_connect(self):
        self.ensure_one()
        password = self.password
        if not password:
            raise UserError(self.env._("Enter the password of your easyCheckout account (again after a failed attempt)."))
        try:
            # Do not write the wizard here as well: the wipe below commits first, and a second
            # update of the row would fail as a concurrent update and replay the whole request.
            return self._easycheckout_connect(password)
        finally:
            # The wizard row was saved before this call; wipe the password in its own transaction
            # so it is gone even when connecting fails and this transaction is rolled back.
            with self.env.registry.cursor() as cr:
                cr.execute("UPDATE easycheckout_connect SET password = NULL WHERE id = %s", [self.id])

    def _easycheckout_connect(self, password):
        company = self.env.company
        login = company._easycheckout_request(
            'POST', '/api/auth/login',
            json={'email': self.email.strip(), 'password': password},
            public=True,
        )
        token = login.get('token')
        if not token:
            raise UserError(self.env._("easyCheckout did not accept the login."))
        key = company._easycheckout_request(
            'POST', '/api/auth/gateway-key', params={'integration': const.INTEGRATION}, token=token,
        ).get('apiKey')
        if not key:
            raise UserError(self.env._("easyCheckout did not create an API key."))

        company.sudo().write({
            'easycheckout_api_key': key,
            'easycheckout_account_email': (login.get('merchant') or {}).get('email') or self.email,
            'easycheckout_import_from': self.import_from,
        })
        company._easycheckout_setup_accounting()
        # The account country decides the currency of the checkouts (CHF or EUR).
        company._easycheckout_refresh_account()

        from odoo.addons.easycheckout_connector.controllers.main import EasyCheckoutConnectorController
        webhook_url = urls.urljoin(company.get_base_url(), EasyCheckoutConnectorController._webhook_url)
        self._easycheckout_remove_webhooks(company, webhook_url, token)
        endpoint = company._easycheckout_request(
            'POST', '/api/v1/webhooks/endpoints',
            json={'url': webhook_url, 'events': const.WEBHOOK_EVENTS},
        )
        secret = (endpoint.get('data') or {}).get('secret')
        if not secret:
            raise UserError(self.env._("easyCheckout did not return a webhook secret."))
        company.sudo().easycheckout_webhook_secret = secret
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'success',
                'message': self.env._("Odoo is connected with easyCheckout."),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def _easycheckout_remove_webhooks(self, company, webhook_url, token):
        """ Delete the endpoints of earlier connections to this database.

        Only the newest secret is kept in Odoo, so older endpoints for the same address would fail
        on every event.
        """
        response = company._easycheckout_request('GET', '/api/merchant/webhooks', token=token)
        for endpoint in response.get('endpoints') or []:
            if endpoint.get('url') == webhook_url:
                company._easycheckout_request(
                    'DELETE', '/api/merchant/webhooks', params={'id': endpoint['id']}, token=token,
                )

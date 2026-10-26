#!/bin/bash
# Startet die Test-Instanz. Erwartet PGHOST/PGPORT/PGUSER/PGPASSWORD (Railway-Postgres),
# ADMIN_PW (Passwort fuer den Benutzer admin), MASTER_PW (Datenbank-Manager) und PUBLIC_URL.
set -euo pipefail

# Odoo verweigert den Superuser "postgres": eigene Rolle "odoo" anlegen (Passwort = MASTER_PW).
export PGPASSWORD
psql -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d postgres -v ON_ERROR_STOP=1 -tAc \
  "SELECT 1 FROM pg_roles WHERE rolname='odoo'" | grep -q 1 || \
  psql -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d postgres -v ON_ERROR_STOP=1 -c \
  "CREATE ROLE odoo LOGIN CREATEDB PASSWORD '${MASTER_PW}'"

CONF=/etc/odoo/test.conf
cat > "$CONF" <<EOF
[options]
addons_path = /mnt/extra-addons,/usr/lib/python3/dist-packages/odoo/addons
data_dir = /var/lib/odoo
db_host = ${PGHOST}
db_port = ${PGPORT}
db_user = odoo
db_password = ${MASTER_PW}
db_name = odoo
dbfilter = ^odoo$
list_db = False
admin_passwd = ${MASTER_PW}
proxy_mode = True
http_port = 8069
http_interface = 0.0.0.0
without_demo = True
EOF
chown odoo "$CONF"
mkdir -p /var/lib/odoo
chown -R odoo /var/lib/odoo

# Odoo liest PG*-Variablen vor der Konfigurationsdatei: ohne sie starten.
as_odoo() { env -u PGUSER -u PGPASSWORD -u PGHOST -u PGPORT runuser -u odoo -- "$@"; }

# Installiert beim ersten Start, aktualisiert das Modul bei jedem weiteren.
if [ ! -f /var/lib/odoo/.initialisiert ]; then
  as_odoo odoo -c "$CONF" -i website_sale,payment_easycheckout --stop-after-init
  touch /var/lib/odoo/.initialisiert
else
  as_odoo odoo -c "$CONF" -u payment_easycheckout --stop-after-init
fi

# Schweizer Firma in CHF, Admin-Passwort, oeffentliche Adresse fuer Rueckkehr und Webhook.
as_odoo odoo shell -c "$CONF" --no-http <<'PY'
import os
company = env.company
company.country_id = env.ref('base.ch')
chf = env.ref('base.CHF')
chf.active = True
if company.currency_id != chf:
    company.currency_id = chf
env.ref('base.user_admin').password = os.environ['ADMIN_PW']
params = env['ir.config_parameter'].sudo()
params.set_str('web.base.url', os.environ['PUBLIC_URL'])
params.set_bool('web.base.url.freeze', True)
env.cr.commit()
PY

exec env -u PGUSER -u PGPASSWORD -u PGHOST -u PGPORT runuser -u odoo -- odoo -c "$CONF"

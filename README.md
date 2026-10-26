# easyCheckout für Odoo

Odoo-Zahlungsanbieter für [easyCheckout](https://easycheckout.io): TWINT, Karten, Apple Pay und
Google Pay im Odoo-Shop, im Kundenportal und auf Odoo-Rechnungen.

| Branch | Odoo |
|---|---|
| `19.0` | Odoo 19 |
| `20.0` | Odoo 20 |

## Ablauf einer Zahlung

1. Der Käufer wählt in Odoo easyCheckout. Odoo legt per `POST /api/v1/payment-sessions` eine
   Zahlungssitzung an (Betrag in Rappen, Odoo-Referenz in `metadata.odoo_reference`) und leitet
   auf die easyCheckout-Zahlungsseite weiter.
2. Nach der Zahlung kommt der Käufer auf `/payment/easycheckout/return?ref=…` zurück. Die
   Rückkehr beweist nichts: Odoo fragt den Status mit dem API-Schlüssel ab
   (`GET /api/v1/orders/{id}`).
3. easyCheckout meldet `order.paid` signiert an `/payment/easycheckout/webhook`
   (`X-EasyCheckout-Signature: t=…,v1=HMAC-SHA256(secret, "t.body")`, 5 Minuten gültig).
4. Ein Cron fragt alle 15 Minuten offene Zahlungen der letzten 3 Tage ab, falls ein Webhook
   ausbleibt.

Ist die Zahlung bestätigt, bestätigt Odoo den Auftrag. Digitale Produkte: Datei im Produkt unter
**Dokumente** ablegen, „Zugänglich" = **Bei Auftragsbestätigung**.

Rückerstattungen laufen im easyCheckout-Dashboard; Odoo erhält dazu nur eine Notiz.

## Einrichtung

1. easyCheckout-Dashboard → **Odoo** → API-Schlüssel erstellen.
2. Odoo → Zahlungsanbieter → easyCheckout: Schlüssel einfügen, speichern,
   **Set up payment confirmation** klicken.
3. Anbieter aktivieren und veröffentlichen.

## Tests

`.github/workflows/test.yml` installiert das Modul im offiziellen Odoo-Docker-Image der
Manifest-Version und lässt die Modultests laufen.

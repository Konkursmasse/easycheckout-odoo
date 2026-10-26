# Test-Instanz: Odoo 20 mit eShop und dem easyCheckout-Modul.
FROM odoo:20.0

USER root
# Build-Kontext: dieser Ordner mit payment_easycheckout daneben kopiert (git archive 20.0 payment_easycheckout).
COPY payment_easycheckout /mnt/extra-addons/payment_easycheckout
COPY start.sh /start.sh
RUN chmod +x /start.sh

EXPOSE 8069
ENTRYPOINT ["/start.sh"]

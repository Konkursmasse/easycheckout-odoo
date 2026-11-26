def migrate(cr, version):
    """ Orders keep the day they were placed apart from the day they were paid, and their customer. """
    cr.execute("UPDATE easycheckout_order SET ordered_at = paid_at WHERE ordered_at IS NULL")
    # Waiting orders got their creation date as payment date before.
    cr.execute("UPDATE easycheckout_order SET paid_at = NULL WHERE state = 'waiting'")
    # Older orders had no customer of their own: take the one of their contact.
    cr.execute("""
        UPDATE easycheckout_order o
           SET customer_name = p.name, customer_email = p.email
          FROM res_partner p
         WHERE o.partner_id = p.id AND o.customer_name IS NULL
    """)

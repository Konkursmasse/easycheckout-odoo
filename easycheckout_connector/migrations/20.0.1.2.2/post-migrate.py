def migrate(cr, version):
    """ Orders now keep the day they were placed apart from the day they were paid. """
    cr.execute("UPDATE easycheckout_order SET ordered_at = paid_at WHERE ordered_at IS NULL")
    # Waiting orders got their creation date as payment date before.
    cr.execute("UPDATE easycheckout_order SET paid_at = NULL WHERE state = 'waiting'")

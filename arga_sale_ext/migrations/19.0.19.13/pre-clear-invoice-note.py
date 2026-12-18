def migrate(cr, version):
    # Only retire the computed invoice note. Keep the invoice and dispatch states.
    cr.execute("UPDATE sale_order SET arga_remaining_status = NULL WHERE arga_remaining_status = 'invoice'")

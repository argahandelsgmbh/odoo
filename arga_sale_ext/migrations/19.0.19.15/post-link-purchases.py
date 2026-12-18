import logging

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    purchases = env['purchase.order'].search([
        ('state', 'in', ['purchase', 'done']),
        ('origin', '!=', False),
        ('arga_source_orders', '=', False),
    ])
    linked = 0
    for start in range(0, len(purchases), 500):
        batch = purchases[start:start + 500]
        # Use the same exact, company-scoped reference matching as new POs.
        batch._compute_arga_source_orders()
        batch.flush_recordset(['arga_source_orders'])
        linked += len(batch.filtered('arga_source_orders'))
    env.flush_all()
    env.invalidate_all()
    orders = env['sale.order'].search([
        ('sale_order_status', 'in', ['waiting_purchase', 'check_stock', 'ready_warehouse', 'production']),
        ('arga_purchase_ids.state', 'in', ['purchase', 'done']),
    ])
    for start in range(0, len(orders), 500):
        batch = orders[start:start + 500]
        batch._compute_sale_order_status()
        batch.flush_recordset()
    logging.getLogger(__name__).info(
        'Arga linked %s historical purchases and refreshed %s sales', linked, len(orders))

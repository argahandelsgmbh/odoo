from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    orders = env['sale.order'].search([
        ('sale_order_status', 'in', ['ready_warehouse', 'waiting_purchase', 'production', 'check_stock']),
    ])
    for start in range(0, len(orders), 500):
        batch = orders[start:start + 500]
        batch._compute_sale_order_status()
        batch.flush_recordset()

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    orders = env['sale.order'].search([
        ('sale_order_status', '=', 'ready_warehouse'),
        ('stock_val', '!=', 'stock'),
        ('arga_purchase_ids.state', 'in', ['purchase', 'done']),
    ])
    for start in range(0, len(orders), 500):
        batch = orders[start:start + 500]
        batch._compute_sale_order_status()
        batch.flush_recordset()

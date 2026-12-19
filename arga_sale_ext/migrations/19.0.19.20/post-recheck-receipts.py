from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Sale = env['sale.order']
    Purchase = env['purchase.order']
    orders = Sale.search([
        ('state', 'in', ['sale', 'done']),
        ('sale_order_status', 'in', [
            'ready_warehouse', 'waiting_purchase', 'production', 'check_stock',
        ]),
    ])
    for start in range(0, len(orders), 200):
        batch = orders[start:start + 200]
        purchases = Purchase.search([
            ('company_id', 'in', batch.company_id.ids),
            ('origin', 'in', batch.mapped('name')),
        ])
        if not purchases:
            continue
        # Restore the stored inverse relation used for future receipt notifications.
        purchases._compute_arga_source_orders()
        purchases.flush_recordset(['arga_source_orders'])
        keys = {(po.company_id.id, po.origin) for po in purchases}
        linked = batch.filtered(lambda so: (so.company_id.id, so.name) in keys)
        linked._compute_sale_order_status()
        linked.flush_recordset()

# -*- coding: utf-8 -*-

from odoo import models, fields, api
from odoo.exceptions import ValidationError

class SaleOrderInh(models.Model):
    _inherit = 'sale.order'

    stock_val = fields.Selection([
        ('stock', 'Komplett ab Lager'),
        ('order', 'Komplett auf Bestellung'),
        ('mixed', 'Lager + Bestellung'),
    ], string='Beschaffungsart', tracking=True, copy=False)

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        if 'stock_val' in fields_list:
            vals.pop('stock_val', None)
        return vals

    commitment_date = fields.Datetime('Liefertermin Bestätigt', copy=False)
    batch_payment_id = fields.Many2one('account.batch.payment')

    sale_order_status = fields.Selection([
        ('waiting_purchase', 'Waiting for Purchase'),
        ('production', 'In Production'),
        ('partial_received', 'Partially Received'),
        ('ready_warehouse', 'Ready in Warehouse'),
        ('available_stock', 'Available from Stock'),
        ('delivery_planned', 'Delivery Planned'),
        ('delivered', 'Delivered'),
    ], string="Workflow Status", compute="_compute_sale_order_status", store=True)


    def action_recompute_sale_order_status(self):
        for order in self:
            order._compute_sale_order_status()


    @api.depends(
        'state',
        'stock_val',
        'order_line.qty_delivered',
    )
    def _compute_sale_order_status(self):
        PurchaseOrder = self.env['purchase.order']

        for order in self:
            order.sale_order_status = False

            if order.state not in ('sale', 'done'):
                continue

            # Delivered
            if order.order_line and all(
                    line.display_type or line.qty_delivered >= line.product_uom_qty
                    for line in order.order_line
            ):
                order.sale_order_status = 'delivered'
                continue

            # 100% Stock
            if order.stock_val == 'stock':
                order.sale_order_status = 'available_stock'
                continue

            # Find PO created from this Sale Order
            purchase_orders = PurchaseOrder.search([
                ('origin', '=', order.name)
            ])

            # No PO created
            if not purchase_orders:
                order.sale_order_status = 'waiting_purchase'
                continue

            receipt_statuses = purchase_orders.mapped('receipt_status')

            # Partial received
            if any(status == 'partial' for status in receipt_statuses):
                order.sale_order_status = 'partial_received'
                continue

            # Fully received
            if receipt_statuses and all(
                    status == 'full' for status in receipt_statuses
            ):
                outgoing = order.picking_ids.filtered(
                    lambda p: p.picking_type_id.code == 'outgoing'
                              and p.state not in ('done', 'cancel')
                )

                if outgoing:
                    # Check if delivery is ready (stock reserved/available)
                    ready_delivery = outgoing.filtered(
                        lambda p: p.state in ('assigned', 'confirmed')
                    )

                    if ready_delivery:
                        order.sale_order_status = 'delivery_planned'
                    else:
                        order.sale_order_status = 'ready_warehouse'
                else:
                    order.sale_order_status = 'ready_warehouse'

                continue

            # PO exists but nothing received
            order.sale_order_status = 'production'

    po_receipt_status = fields.Selection([
        ('pending', 'Not Received'),
        ('partial', 'Partially Received'),
        ('full', 'Fully Received'),
    ], string='Receipt Status',
        compute='_compute_receipt_status')

    def _compute_receipt_status(self):
        for order in self:
            purchase_orders = self.env['purchase.order'].search([
                ('origin', '=', order.name)
            ])

            if not purchase_orders:
                order.po_receipt_status = 'pending'
                continue

            statuses = purchase_orders.mapped('receipt_status')

            if all(s == 'full' for s in statuses):
                order.po_receipt_status = 'full'
            elif any(s in ['partial', 'full'] for s in statuses):
                order.po_receipt_status = 'partial'
            else:
                order.po_receipt_status = 'pending'

    def _arga_check_procurement(self):
        if self.env.su and self.env.context.get('install_demo'):
            return
        for order in self:
            if not order.stock_val and not order._arga_web_checkout():
                raise ValidationError(
                    'Bitte wählen Sie vor der Auftragsbestätigung eine Beschaffungsart aus: '
                    'Komplett ab Lager, Komplett auf Bestellung oder Lager + Bestellung.'
                )

    def _arga_web_checkout(self):
        self.ensure_one()
        return bool('website_id' in self._fields and self.website_id
                    and (self.env.su or not self.env.user._is_internal()))

    def action_confirm(self):
        self.filtered(lambda order: order.state in ('draft', 'sent'))._arga_check_procurement()
        return super().action_confirm()

    def write(self, vals):
        if vals.get('state') == 'sale' and not vals.get('stock_val'):
            self.filtered(lambda order: order.state != 'sale')._arga_check_procurement()
        if 'stock_val' in vals and not vals['stock_val']:
            if any(vals.get('state', order.state) == 'sale' and order.stock_val for order in self):
                raise ValidationError('Bitte wählen Sie eine Beschaffungsart aus.')
        result = super().write(vals)
        if 'commitment_date' in vals:
            self._arga_sync_appointment()
        return result

    def _arga_sync_appointment(self):
        Task = self.env['project.task']
        for order in self:
            stamp = order.commitment_date
            day = stamp and fields.Datetime.context_timestamp(
                order.with_context(tz='Europe/Berlin'), stamp).date()
            tasks = Task.search([('sale_line_id.order_id', '=', order.id),
                                 ('active', '=', True)]).filtered(
                                     lambda t: not t.is_closed and t.arga_route_order_id == order)
            for task in tasks:
                values = {}
                if task.delivery_date != day:
                    values['delivery_date'] = day
                if stamp and task.date_deadline != stamp:
                    values['date_deadline'] = stamp
                if values:
                    task.with_context(arga_sync=True).write(values)
            deliveries = order.picking_ids.filtered(
                lambda p: p.picking_type_code == 'outgoing'
                and p.state not in ('done', 'cancel') and p.delivery_date != day)
            if deliveries:
                deliveries.with_context(arga_sync=True).write({'delivery_date': day})

    def _arga_change_day(self, day):
        # Legacy Date fields lack time. Keep the agreed German wall time.
        from datetime import datetime, time
        import pytz
        self.ensure_one()
        if not day:
            raise ValidationError('Bitte den bestätigten Termin im Datums- und Uhrzeitfeld aufheben.')
        zone = pytz.timezone('Europe/Berlin')
        old = self.commitment_date
        clock = pytz.utc.localize(old).astimezone(zone).time() if old else time.min
        try:
            stamp = zone.localize(datetime.combine(day, clock), is_dst=None)
        except pytz.InvalidTimeError as exc:
            raise ValidationError('Bitte eine eindeutige Uhrzeit wählen.') from exc
        self.write({'commitment_date': stamp.astimezone(pytz.utc).replace(tzinfo=None)})


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def button_validate(self):
        res = super().button_validate()

        sale_orders = self.env['sale.order']

        for picking in self:
            if picking.picking_type_id.code == 'incoming' and picking.purchase_id:
                origin = picking.purchase_id.origin

                if origin:
                    orders = self.env['sale.order'].search([
                        ('name', '=', origin)
                    ])
                    sale_orders |= orders

        if sale_orders:
            sale_orders._compute_sale_order_status()

        return res

# class SaleOrderLineInh(models.Model):
#     _inherit = 'sale.order.line'
#
#     number = fields.Integer(string="Sr#")
#
#     @api.depends('sequence', 'order_id')
#     def _compute_get_number(self):
#         for order in self.mapped('order_id'):
#             number = 1
#             for line in order.order_line:
#                 line.number = number
#                 number += 1

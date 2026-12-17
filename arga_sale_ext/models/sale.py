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

    arga_purchase_ids = fields.Many2many(
        'purchase.order', 'arga_approval_so_po_rel', 'so_id', 'po_id',
        readonly=True, copy=False)

    sale_order_status = fields.Selection([
        ('waiting_purchase', 'Waiting for Purchase'),
        ('production', 'In Production'),
        ('partial_received', 'Partially Received'),
        ('ready_warehouse', 'LB – Komplett bereit'),
        ('tlb', 'TLB – Teillieferbereit'),
        ('part_tlb', 'TLB – Rest teilweise bereit'),
        ('available_stock', 'LB – Komplett ab Lager'),
        ('delivery_planned', 'Delivery Planned'),
        ('delivered', 'Delivered'),
        ('part_delivered', 'Teillieferung – Rest prüfen'),
        ('appointment', 'Termin bestätigt'),
        ('part_stock', 'LB – Restlieferung'),
        ('part_order', 'Teillieferung – Rest in Produktion'),
        ('part_mixed', 'Teillieferung – Rest gemischt'),
        ('check_stock', 'Bestand prüfen'),
        ('check_dispatch', 'Lieferung prüfen'),
        ('rfq', 'Anfrage offen'),
    ], string='Workflow Status', compute='_compute_sale_order_status', store=True)

    arga_remaining_status = fields.Selection([
        ('tlb', 'Teilweise bereit'), ('part_tlb', 'Rest teilweise bereit'),
        ('stock', 'Auf Lager'), ('order', 'In Produktion'),
        ('mixed', 'Lager + Bestellung'), ('check', 'Verfügbarkeit prüfen'),
        ('part_stock', 'Teillieferung – Rest auf Lager'),
        ('part_order', 'Teillieferung – Rest in Produktion'),
        ('part_mixed', 'Teillieferung – Rest gemischt'),
        ('part_check', 'Teillieferung – Rest prüfen'),
    ], string='Reststatus', compute='_compute_sale_order_status', store=True)

    arga_workflow_color = fields.Integer(compute='_compute_arga_colors')
    arga_rest_color = fields.Integer(compute='_compute_arga_colors')

    @api.depends('sale_order_status', 'arga_remaining_status')
    def _compute_arga_colors(self):
        palette = {
            # Sales tags: 3- LB (lilac), TLB (yellow), 2- Üretimde (orange).
            'available_stock': 11, 'ready_warehouse': 11, 'part_stock': 11, 'stock': 11,
            'tlb': 3, 'part_tlb': 3, 'appointment': 4, 'production': 2, 'order': 2,
            'partial_received': 2, 'part_order': 2, 'mixed': 2, 'part_mixed': 2,
            'check_stock': 1, 'check_dispatch': 1, 'part_delivered': 1,
            'check': 1, 'part_check': 1, 'delivered': 10,
        }
        for order in self:
            order.arga_workflow_color = palette.get(order.sale_order_status, 0)
            order.arga_rest_color = palette.get(order.arga_remaining_status, 0)

    def action_recompute_sale_order_status(self):
        self._compute_sale_order_status()

    @api.depends(
        'state', 'stock_val', 'commitment_date', 'company_id',
        'order_line.product_id.type', 'order_line.product_id.uom_id', 'order_line.is_downpayment',
        'order_line.product_uom_qty', 'order_line.product_uom_id',
        'order_line.qty_delivered', 'order_line.display_type',
        'order_line.move_ids.state', 'order_line.move_ids.product_uom_qty',
        'order_line.move_ids.product_uom', 'order_line.move_ids.location_dest_id.usage',
        'arga_purchase_ids.order_line.product_id', 'arga_purchase_ids.order_line.product_qty',
        'arga_purchase_ids.order_line.qty_received', 'arga_purchase_ids.order_line.product_uom_id',
        'order_line.move_ids.quantity', 'order_line.move_ids.location_dest_id', 'order_line.move_ids.product_id',
        'picking_ids.state', 'arga_purchase_ids.state', 'arga_purchase_ids.receipt_status',
    )
    def _compute_sale_order_status(self):
        for order in self:
            order.arga_remaining_status = False
            order.sale_order_status = order._arga_dispatch_status()

    def _arga_dispatch_status(self):
        self.ensure_one()
        if self.state not in ('sale', 'done'):
            return False
        goods = self.order_line.filtered(lambda line: (
            not line.display_type and not line.is_downpayment
            and line.product_id.type == 'consu' and line.product_uom_qty > 0))
        if not goods:
            return 'appointment' if self.commitment_date else False
        outstanding = goods.filtered(lambda line: line.product_uom_id.compare(
            line.qty_delivered, line.product_uom_qty) < 0)
        if not outstanding:
            return 'delivered'
        partial = any(line.product_uom_id.compare(line.qty_delivered, 0) > 0 for line in goods)
        reserved = {line: self._arga_reserved_qty(line) for line in outstanding}
        missing = outstanding.filtered(lambda line: line.product_uom_id.compare(
            reserved[line], line.product_uom_qty - line.qty_delivered) < 0)
        has_ready = any(line.product_uom_id.compare(qty, 0) > 0 for line, qty in reserved.items())
        purchases = self.arga_purchase_ids.filtered(lambda po: po.state != 'cancel')
        confirmed = purchases.filtered(lambda po: po.state in ('purchase', 'done'))
        pending = confirmed.order_line.filtered(lambda l: l.product_id and l.product_qty > l.qty_received)
        # A reservation is evidence of availability, the salesperson's choice alone is not.
        if not missing:
            rest = 'stock'
        elif has_ready:
            rest = 'tlb'
        elif self._arga_pending_covers(missing, pending):
            rest = 'order'
        else:
            rest = 'check'
        if self.commitment_date:
            self.arga_remaining_status = ('part_' if partial else '') + rest
            return 'appointment'
        if partial:
            return 'part_' + rest if rest != 'check' else 'part_delivered'
        if rest == 'tlb':
            return 'tlb'
        if not missing:
            return 'available_stock' if self.stock_val == 'stock' else 'ready_warehouse'
        if self.stock_val == 'stock':
            return 'check_stock'
        if not purchases:
            return 'waiting_purchase'
        if not confirmed:
            return 'rfq'
        if all(po.receipt_status == 'full' for po in purchases):
            return 'check_dispatch'
        if any(po.receipt_status in ('full', 'partial') for po in confirmed):
            return 'partial_received'
        return 'production' if rest in ('order', 'mixed') else 'check_dispatch'

    @api.model
    def _arga_pending_covers(self, missing, pending):
        for product in missing.product_id:
            unit = product.uom_id
            need = sum(l.product_uom_id._compute_quantity(
                l.product_uom_qty - l.qty_delivered, unit, round=False)
                for l in missing if l.product_id == product)
            supply = sum(l.product_uom_id._compute_quantity(
                l.product_qty - l.qty_received, unit, round=False)
                for l in pending if l.product_id == product and len(l.order_id.arga_source_orders) == 1)
            if unit.compare(supply, need) < 0:
                return False
        return True

    @api.model
    def _arga_reserved_qty(self, line):
        moves = line.move_ids.filtered(lambda m: m.state in ('assigned', 'partially_available') and m.product_id == line.product_id
                                       and m.location_dest_id.usage == 'customer'
                                       and m.product_uom_qty > 0)
        return sum(m.product_uom._compute_quantity(
            min(m.quantity, m.product_uom_qty), line.product_uom_id, round=False) for m in moves)

    po_receipt_status = fields.Selection([
        ('pending', 'Not Received'),
        ('partial', 'Partially Received'),
        ('full', 'Fully Received'),
    ], string='Receipt Status',
        compute='_compute_receipt_status')

    @api.depends('arga_purchase_ids.state', 'arga_purchase_ids.receipt_status')
    def _compute_receipt_status(self):
        for order in self:
            purchase_orders = order.arga_purchase_ids.filtered(lambda po: po.state in ('purchase', 'done'))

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


class ArgaPurchaseWorkflow(models.Model):
    _inherit = 'purchase.order'

    arga_source_orders = fields.Many2many(
        'sale.order', 'arga_approval_so_po_rel', 'po_id', 'so_id',
        compute='_compute_arga_source_orders', store=True, copy=False)

    @api.depends('origin', 'company_id')
    def _compute_arga_source_orders(self):
        # The RFQ wizard writes the sales reference into origin.
        references = {po: {part.strip() for part in (po.origin or '').split(',') if part.strip()}
                      for po in self}
        names = set().union(*references.values())
        matched = {}
        if names:
            for order in self.env['sale.order'].search([
                ('company_id', 'in', self.company_id.ids), ('name', 'in', list(names))]):
                key = (order.company_id.id, order.name)
                matched[key] = order.id if key not in matched else False
        for po in self:
            ids = [matched.get((po.company_id.id, name)) for name in references[po]]
            po.arga_source_orders = [fields.Command.set([i for i in ids if i])]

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

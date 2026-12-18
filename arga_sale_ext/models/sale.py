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

    arga_cargo = fields.Boolean('Kargo', copy=False, tracking=True)
    arga_pickup = fields.Boolean('Selbstabholer', copy=False, tracking=True)

    @api.onchange('arga_cargo')
    def _onchange_arga_cargo(self):
        if self.arga_cargo:
            self.arga_pickup = False

    @api.onchange('arga_pickup')
    def _onchange_arga_pickup(self):
        if self.arga_pickup:
            self.arga_cargo = False

    @api.constrains('arga_cargo', 'arga_pickup')
    def _check_arga_route(self):
        for order in self:
            if order.arga_cargo and order.arga_pickup:
                raise ValidationError('Bitte nur Kargo oder Selbstabholer auswählen.')

    sale_order_status = fields.Selection([
        ('waiting_purchase', '1-WB (Wartet auf Bestellung)'),
        ('production', '2-IP (In Produktion)'),
        ('ready_warehouse', '3-LB (Lieferbereit)'),
        ('tlb', '4-TLB (Teillieferbereit)'),
        ('appointment', '5-T (Terminiert)'),
        ('check_stock', '6-BP (Bestand prüfen)'),
        ('part_delivered', '7-TGL (Teilweise geliefert)'),
        ('external', '8-SA/K (Selbstabholer / Kargo)'),
        ('delivered', '9-GG (Geliefert)'),
    ], string='Workflow Status', compute='_compute_sale_order_status', store=True, index=True)

    arga_remaining_status = fields.Selection([
        ('stock', '3-LB (Rest lieferbereit)'), ('tlb', '4-TLB (Rest teilweise bereit)'),
        ('order', '2-IP (Rest in Produktion)'), ('check', 'Verfügbarkeit prüfen'),
        ('reserve', 'Reservierung prüfen'), ('cargo', 'Kargo'), ('pickup', 'Selbstabholer'),
        ('partial', 'Teilweise bereit'), ('none_ready', 'Keine Reservierung'),
    ], string='Reststatus', compute='_compute_sale_order_status', store=True)

    arga_stock_gap = fields.Boolean('Bestandsfehler', compute='_compute_sale_order_status', store=True)
    arga_at_risk = fields.Boolean('Termin gefährdet', compute='_compute_sale_order_status', store=True)

    arga_workflow_color = fields.Integer(compute='_compute_arga_colors')
    arga_rest_color = fields.Integer(compute='_compute_arga_colors')

    @api.depends('sale_order_status', 'arga_remaining_status')
    def _compute_arga_colors(self):
        palette = {
            'waiting_purchase': 0, 'production': 2, 'ready_warehouse': 11, 'tlb': 5,
            'appointment': 4, 'check_stock': 1, 'part_delivered': 3, 'external': 7,
            'delivered': 10, 'stock': 11, 'order': 2, 'check': 1, 'reserve': 1,
            'pickup': 7, 'cargo': 7, 'partial': 5, 'none_ready': 1,
        }
        for order in self:
            order.arga_workflow_color = palette.get(order.sale_order_status, 0)
            order.arga_rest_color = palette.get(order.arga_remaining_status, 0)

    def action_recompute_sale_order_status(self):
        self._compute_sale_order_status()

    @api.depends(
        'state', 'stock_val', 'commitment_date', 'company_id', 'arga_cargo', 'arga_pickup',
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
            order.arga_stock_gap = False
            order.arga_at_risk = False
            order.arga_remaining_status = False
            order.sale_order_status = order._arga_dispatch_status()

    def _arga_dispatch_status(self):
        self.ensure_one()
        if self.state not in ('sale', 'done'):
            return False
        goods = self.order_line.filtered(lambda line: (
            not line.display_type and not line.is_downpayment
            and line.product_id.type == 'consu' and line.product_uom_qty > 0))
        route = 'cargo' if self.arga_cargo else 'pickup' if self.arga_pickup else False
        if not goods:
            self.arga_remaining_status = route
            return 'external' if route else 'appointment' if self.commitment_date else False
        outstanding = goods.filtered(lambda line: line.product_uom_id.compare(
            line.qty_delivered, line.product_uom_qty) < 0)
        if not outstanding:
            return 'delivered'
        partial = any(line.product_uom_id.compare(line.qty_delivered, 0) > 0 for line in goods)
        reserved = {line: self._arga_reserved_qty(line) for line in outstanding}
        missing = outstanding.filtered(lambda line: line.product_uom_id.compare(
            reserved[line], line.product_uom_qty - line.qty_delivered) < 0)
        has_ready = any(line.product_uom_id.compare(qty, 0) > 0 for line, qty in reserved.items())
        self.arga_stock_gap = self.stock_val == 'stock' and not has_ready
        self.arga_at_risk = bool(self.commitment_date and missing)
        if self.commitment_date:
            if not has_ready:
                self.arga_remaining_status = 'none_ready'
                return 'check_stock'
            self.arga_remaining_status = 'partial' if missing else route
            return 'appointment'
        if route:
            self.arga_remaining_status = route
            return 'external'
        if has_ready:
            if partial:
                self.arga_remaining_status = 'tlb' if missing else 'stock'
                return 'part_delivered'
            return 'tlb' if missing else 'ready_warehouse'
        confirmed = self.arga_purchase_ids.filtered(lambda po: po.state in ('purchase', 'done'))
        pending = confirmed.order_line.filtered(lambda l: l.product_id and l.product_qty > l.qty_received)
        covered = self._arga_pending_covers(missing, pending)
        if partial:
            self.arga_remaining_status = 'order' if covered else 'check'
            return 'part_delivered'
        if self.arga_stock_gap:
            self.arga_remaining_status = 'reserve'
            return 'check_stock'
        if covered:
            return 'production'
        if any(po.receipt_status in ('partial', 'full') for po in confirmed):
            self.arga_remaining_status = 'reserve'
        return 'waiting_purchase'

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

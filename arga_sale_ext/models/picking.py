# -*- coding: utf-8 -*-

from odoo import models, fields, api


class StockPickingInh(models.Model):
    _inherit = 'stock.picking'

    delivery_date = fields.Date(string='Delivery Date', copy=False)

    arga_appointment = fields.Datetime(
        string='Liefertermin Bestätigt', related='sale_id.commitment_date',
        readonly=False, compute_sudo=False, copy=False)

    def write(self, vals):
        result = super().write(vals)
        if 'delivery_date' in vals and not self.env.context.get('arga_sync'):
            for record in self:
                if record.picking_type_code == 'outgoing' and record.state not in ('done', 'cancel'):
                    order = record.sale_id
                    if order:
                        order._arga_change_day(record.delivery_date)
        return result

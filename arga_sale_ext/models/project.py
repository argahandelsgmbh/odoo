# -*- coding: utf-8 -*-

from odoo import models, fields, api

class ProjectTaskInh(models.Model):
    _inherit = 'project.task'

    delivery_date = fields.Date(string='Delivery Date', copy=False)

    arga_appointment = fields.Datetime(
        string='Liefertermin Bestätigt', related='sale_order_id.commitment_date',
        readonly=False, compute_sudo=False, copy=False)

    def write(self, vals):
        result = super().write(vals)
        if 'delivery_date' in vals and not self.env.context.get('arga_sync'):
            for record in self:
                if not record.is_closed:
                    order = record.sale_order_id
                    if order:
                        order._arga_change_day(record.delivery_date)
        return result


class Project(models.Model):
    _inherit = 'project.project'

    arga_appointment = fields.Datetime(
        string='Liefertermin Bestätigt', related='sale_order_id.commitment_date',
        readonly=False, compute_sudo=False, copy=False)

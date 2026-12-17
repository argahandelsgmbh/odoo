# -*- coding: utf-8 -*-

from odoo import models, fields, api

class ProjectTaskInh(models.Model):
    _inherit = 'project.task'

    delivery_date = fields.Date(string='Delivery Date', copy=False)

    arga_route_order_id = fields.Many2one('sale.order', compute='_compute_arga_route_order',
                                         store=True, index=True, copy=False)

    @api.depends('sale_line_id.order_id', 'sale_line_id.product_id.default_code',
                 'sale_line_id.product_id.type', 'sale_line_id.product_id.service_tracking')
    def _compute_arga_route_order(self):
        codes = {'LOM-63', 'LOM-70', 'LOM-85', '863', '870', '885'}
        for task in self:
            line = task.sale_line_id
            product = line.product_id
            route = (product and product.type == 'service'
                     and product.service_tracking in ('task_global_project', 'task_in_project')
                     and (product.default_code or '').strip().upper() in codes)
            task.arga_route_order_id = line.order_id if route else False

    @api.model_create_multi
    def create(self, vals_list):
        tasks = super().create(vals_list)
        if any(vals.get('sale_line_id') for vals in vals_list):
            tasks.mapped('arga_route_order_id').filtered('commitment_date')._arga_sync_appointment()
        return tasks

    arga_appointment = fields.Datetime(
        string='Liefertermin Bestätigt', related='arga_route_order_id.commitment_date',
        readonly=False, compute_sudo=False, copy=False)

    def write(self, vals):
        result = super().write(vals)
        if 'delivery_date' in vals and not self.env.context.get('arga_sync'):
            for record in self:
                if not record.is_closed:
                    order = record.arga_route_order_id
                    if order:
                        order._arga_change_day(record.delivery_date)
        return result


class Project(models.Model):
    _inherit = 'project.project'

    arga_appointment = fields.Datetime(
        string='Liefertermin Bestätigt', related='sale_order_id.commitment_date',
        readonly=False, compute_sudo=False, copy=False)

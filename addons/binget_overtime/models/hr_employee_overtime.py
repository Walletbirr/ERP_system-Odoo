# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

MONTH_SELECTION = [
    ('1', 'January'), ('2', 'February'), ('3', 'March'), ('4', 'April'),
    ('5', 'May'), ('6', 'June'), ('7', 'July'), ('8', 'August'),
    ('9', 'September'), ('10', 'October'), ('11', 'November'), ('12', 'December'),
]

# Pay multipliers, same as the overtime sheet (NH / RH / WD / HD).
RATE_EVENING = 1.5
RATE_MIDNIGHT = 1.75
RATE_SUNDAY = 2.0
RATE_HOLIDAY = 2.5


class HrEmployeeOvertime(models.Model):
    _name = 'hr.employee.overtime'
    _description = 'Employee Monthly Overtime'
    _order = 'year desc, month desc, employee_id'

    employee_id = fields.Many2one(
        'hr.employee', string='Employee', required=True, ondelete='cascade')
    month = fields.Selection(
        MONTH_SELECTION, string='Month', required=True,
        default=lambda self: str(fields.Date.context_today(self).month))
    year = fields.Integer(
        string='Year', required=True,
        default=lambda self: fields.Date.context_today(self).year)
    hours_evening = fields.Float(
        string='Evening Hours (x1.5)', digits=(16, 2))
    hours_midnight = fields.Float(
        string='Midnight Hours (x1.75)', digits=(16, 2))
    hours_sunday = fields.Float(
        string='Sunday Hours (x2)', digits=(16, 2))
    hours_holiday = fields.Float(
        string='Holiday Hours (x2.5)', digits=(16, 2))
    total_hours = fields.Float(
        string='Total Hours', compute='_compute_hours', store=True,
        digits=(16, 2))
    weighted_hours = fields.Float(
        string='Weighted Hours', compute='_compute_hours', store=True,
        digits=(16, 2),
        help="Hours x pay rate, added up. The payroll Overtime rule "
             "multiplies this by wage / 30 / 8.")
    estimated_amount = fields.Float(
        string='Estimated Amount (Birr)', compute='_compute_estimated_amount',
        digits=(16, 2),
        help="Information only: contract wage / 30 / 8 x weighted hours. "
             "The payslip is what pays it.")
    company_id = fields.Many2one(
        'res.company', string='Company', required=True,
        default=lambda self: self.env.company)

    _sql_constraints = [
        ('uniq_employee_month_year',
         'unique(employee_id, month, year, company_id)',
         'An overtime record already exists for this employee for the '
         'selected month. Edit the existing record instead of creating a '
         'new one.'),
    ]

    @api.depends('hours_evening', 'hours_midnight', 'hours_sunday',
                 'hours_holiday')
    def _compute_hours(self):
        for rec in self:
            rec.total_hours = (rec.hours_evening + rec.hours_midnight
                               + rec.hours_sunday + rec.hours_holiday)
            rec.weighted_hours = (rec.hours_evening * RATE_EVENING
                                  + rec.hours_midnight * RATE_MIDNIGHT
                                  + rec.hours_sunday * RATE_SUNDAY
                                  + rec.hours_holiday * RATE_HOLIDAY)

    @api.depends('weighted_hours', 'employee_id')
    def _compute_estimated_amount(self):
        for rec in self:
            contract = rec.employee_id.sudo().contract_id
            wage = contract.wage if contract else 0.0
            rec.estimated_amount = round(wage / 30.0 / 8.0 * rec.weighted_hours, 2)

    @api.constrains('hours_evening', 'hours_midnight', 'hours_sunday',
                    'hours_holiday')
    def _check_hours(self):
        for rec in self:
            if min(rec.hours_evening, rec.hours_midnight, rec.hours_sunday,
                   rec.hours_holiday) < 0:
                raise ValidationError(_("Overtime hours cannot be negative."))

    @api.depends('employee_id', 'month', 'year')
    def _compute_display_name(self):
        month_label = dict(MONTH_SELECTION)
        for rec in self:
            if not rec.id or not rec.employee_id:
                # Unsaved record: leave it empty so the header shows "New",
                # same as the Attendance form.
                rec.display_name = False
            else:
                rec.display_name = "%s - %s %s" % (
                    rec.employee_id.name, month_label.get(rec.month, ''),
                    rec.year)

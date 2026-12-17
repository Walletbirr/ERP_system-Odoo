# -*- coding: utf-8 -*-
from odoo import fields, models


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    # Read-only history on the profile. Entry happens in Employees >
    # Overtime (same pattern as Attendance).
    overtime_ids = fields.One2many(
        'hr.employee.overtime', 'employee_id', string='Overtime')

    # The profile tabs are stepped through in this order (Next / Previous).
    _PROFILE_STEP_ORDER = [
        'personal', 'guarantee', 'education', 'experience',
        'contract', 'allowance', 'commitment', 'document', 'attendance',
        'overtime',
    ]

    profile_step = fields.Selection(
        selection_add=[('overtime', 'Overtime')],
        ondelete={'overtime': 'set default'})

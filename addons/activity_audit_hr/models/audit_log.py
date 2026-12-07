import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class AuditLog(models.Model):
    _inherit = 'audit.log'

    # Everything below is a snapshot taken when the entry is written, so it stays
    # correct after the person changes department, job or manager.
    employee_id = fields.Many2one('hr.employee', 'Employee', readonly=True, index=True,
                                  ondelete='set null')
    department_id = fields.Many2one('hr.department', 'Department', readonly=True, index=True,
                                    ondelete='set null')
    department_name = fields.Char('Department', readonly=True, index=True)
    job_name = fields.Char('Job', readonly=True, index=True)
    manager_user_ids = fields.Many2many(
        'res.users', 'audit_log_manager_user_rel', 'log_id', 'user_id',
        string='Visible to Managers', readonly=True,
        help="Managers of the person's department and of every department above it, "
             "as they were when the action happened. They can see this entry.")

    @api.model_create_multi
    def create(self, vals_list):
        try:
            stamps = self._hr_stamps(vals_list)
            for vals, stamp in zip(vals_list, stamps):
                for key, value in stamp.items():
                    vals.setdefault(key, value)
        except Exception:
            # never block the audit write itself because the HR lookup failed
            _logger.warning("audit: could not stamp department/job", exc_info=True)
        return super().create(vals_list)

    @api.model
    def _hr_stamps(self, vals_list):
        """One dict of stamp values per vals, in the same order."""
        uids = {v.get('user_id') for v in vals_list if v.get('user_id')}
        employees = {}
        if uids:
            found = self.env['hr.employee'].sudo().with_context(active_test=True).search(
                [('user_id', 'in', list(uids))])
            for emp in found:
                employees.setdefault(emp.user_id.id, []).append(emp)
        cache = {}
        result = []
        for vals in vals_list:
            uid = vals.get('user_id')
            candidates = employees.get(uid) or []
            if not candidates:
                result.append({})
                continue
            # users with employees in several companies: take the one of the entry's company
            emp = next((e for e in candidates if e.company_id.id == vals.get('company_id')),
                       candidates[0])
            if emp.id not in cache:
                cache[emp.id] = self._hr_stamp_for(emp)
            result.append(cache[emp.id])
        return result

    @api.model
    def _hr_stamp_for(self, emp):
        dept = emp.department_id
        stamp = {
            'employee_id': emp.id,
            'job_name': (emp.job_id.name or emp.job_title or False),
        }
        if dept:
            chain = dept.browse([int(i) for i in (dept.parent_path or '').split('/') if i]) or dept
            managers = chain.mapped('manager_id.user_id')
            stamp.update(
                department_id=dept.id,
                department_name=dept.complete_name or dept.name,
                manager_user_ids=[(6, 0, managers.ids)],
            )
        return stamp

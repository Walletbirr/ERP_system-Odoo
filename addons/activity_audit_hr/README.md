# Activity Audit Trail - HR Organization (Odoo 18)

Bridge between `activity_audit` and `hr`. The core audit module is unchanged and stays independent of HR.

## What it does
- Every new audit entry is stamped with the user's **employee, department, job**, and the
  **managers of that department and all departments above it**. The stamp is a snapshot:
  if someone changes department later, old entries still show where they were at the time.
- **Visibility**: admins / Audit Managers see everything; a department manager sees their own entries
  plus those of their department and every sub-department; everyone else sees only their own.
- Audit Logs is a plain list. Every column is searchable and filterable: type a department, job or person in the
  search box. Filters: **My activity**, **My team**, **Date**. Optional group-bys: Department, Job.

## Limits
- Entries written before this module was installed have no stamp: only admins and their own user see them.
- A user with no employee record, or an employee with no department, is not stamped.
- A department with no manager set gives no manager visibility for that level.
- A new manager does not see entries written before they became manager (visibility is stamped at write time).
- Hierarchy = department tree (hr.department parent), not the employee "Manager" field.

## Install
    odoo -d <db> -i activity_audit_hr --no-http --stop-after-init

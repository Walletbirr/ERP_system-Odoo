{
    'name': 'Employee Overtime',
    'version': '18.0.1.0.1',
    'category': 'Human Resources',
    'summary': 'HR-managed monthly overtime hours, feeding the payroll Overtime rule',
    'description': """
Employee Overtime
=================
Lets HR record, per employee per month, the overtime hours worked, split
by the four pay rates used in the overtime sheet:

- Evening hours   x 1.5
- Midnight hours  x 1.75
- Sunday hours    x 2.0
- Holiday hours   x 2.5

One record per employee per month. The module stores the hours and works
out the weighted hours (hours x rate). The payroll salary rule "Overtime"
turns the weighted hours into Birr:  wage / 30 / 8 x weighted hours.

Also adds an Overtime tab (read-only history) to the custom employee
profile, right after Attendance. Entry happens in Employees > Overtime.
    """,
    'author': 'Custom Development',
    'depends': ['hr', 'hr_contract', 'employee_profile_custom'],
    'data': [
        'security/ir.model.access.csv',
        'views/hr_employee_overtime_views.xml',
        'views/hr_employee_views.xml',
    ],
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}

{
    'name': 'Activity Audit Trail - HR Organization',
    'version': '18.0.1.0.0',
    'category': 'Technical',
    'summary': 'Stamps department and job on every audit entry and lets department '
               'managers see their own and their team\'s activity.',
    'depends': ['activity_audit', 'hr'],
    'data': [
        'security/security.xml',
        'views/audit_log_views.xml',
    ],
    'license': 'LGPL-3',
}

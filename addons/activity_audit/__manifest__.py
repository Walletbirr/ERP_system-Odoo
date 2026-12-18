{
    'name': 'Activity Audit Trail',
    'version': '18.0.1.0.0',
    'category': 'Technical',
    'summary': 'Immutable audit log of every create/update/delete/read, login and logout, '
               'with user, IP, session and field-level old/new values.',
    'depends': ['base', 'web'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'views/audit_log_views.xml',
        'views/audit_rule_views.xml',
        'views/menus.xml',
        'data/ir_config_parameter.xml',
        'data/ir_cron.xml',
    ],
    'assets': {
        'web.assets_backend': ['activity_audit/static/src/scss/audit.scss'],
    },
    'application': True,
    'license': 'LGPL-3',
}

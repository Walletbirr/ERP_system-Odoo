{
    'name': 'Payment Multiple Lines',
    'version': '18.0.1.0.0',
    'category': 'Accounting',
    'summary': 'Pay several expense/income lines (account, partner, tax, amount) in one payment',
    'depends': ['account', 'base_accounting_kit'],
    'data': [
        'security/ir.model.access.csv',
        'views/account_payment_views.xml',
    ],
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}

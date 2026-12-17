# -*- coding: utf-8 -*-
{
    'name': 'Payslip Batch Confirm All',
    'version': '18.0.1.1.1',
    'summary': 'Adds a Confirm All button to Payslip Batches to confirm every payslip in one click',
    'description': """
        Adds a "Confirm All Payslips" button on the Payslips Batch (hr.payslip.run)
        form view. Clicking it computes and confirms every payslip currently in the
        batch (skipping any already confirmed or cancelled), instead of opening and
        confirming each payslip one by one. Before confirming, a popup shows the
        total of every salary rule (pension, tax, net ...) across the batch.
    """,
    'category': 'Human Resources/Payroll',
    'author': 'Custom',
    'depends': ['payroll'],
    'data': [
        'security/ir.model.access.csv',
        'views/payslip_batch_confirm_wizard_views.xml',
        'views/hr_payslip_run_views.xml',
    ],
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}

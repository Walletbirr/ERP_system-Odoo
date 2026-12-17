# -*- coding: utf-8 -*-
from odoo import api, fields, models, _


class PayslipBatchConfirmWizard(models.TransientModel):
    """Preview shown before confirming a whole payslip batch.

    Computes the payslips that are still pending, then adds up every salary
    rule across all of them (total pension, total tax, total net ...), so the
    person sees exactly what is about to be posted before clicking Confirm.
    """
    _name = 'payslip.batch.confirm.wizard'
    _description = 'Confirm All Payslips Preview'

    run_id = fields.Many2one(
        'hr.payslip.run', string="Payslip Batch", required=True,
        readonly=True, ondelete='cascade',
    )
    company_id = fields.Many2one(
        'res.company', default=lambda self: self.env.company, readonly=True,
    )
    currency_id = fields.Many2one(
        'res.currency', related='company_id.currency_id', readonly=True,
    )
    slip_count = fields.Integer(string="Payslips to Confirm", readonly=True)
    total_gross = fields.Monetary(string="Total Gross", readonly=True)
    total_net = fields.Monetary(string="Total Net Pay", readonly=True)
    has_errors = fields.Boolean(readonly=True)
    error_details = fields.Text(string="Problems", readonly=True)
    line_ids = fields.One2many(
        'payslip.batch.confirm.wizard.line', 'wizard_id',
        string="Totals per Salary Rule", readonly=True,
    )

    def _prepare_summary(self):
        """Compute the pending payslips and fill in the totals."""
        self.ensure_one()
        currency = self.currency_id
        pending = self.run_id.slip_ids.filtered(
            lambda slip: slip.state not in ('done', 'cancel')
        )

        # Compute first, exactly like the confirmation will do, so the totals
        # shown here are the ones that get posted. A payslip whose rules fail
        # is reported and left out of the totals.
        good_slips = self.env['hr.payslip']
        errors = []
        for slip in pending:
            try:
                with self.env.cr.savepoint():
                    if slip.state in ('draft', 'verify'):
                        slip.compute_sheet()
                good_slips |= slip
            except Exception as e:  # noqa: BLE001 - shown to the user below
                ref = slip.employee_id.name or slip.number or slip.name or str(slip.id)
                errors.append("- %s: %s" % (ref, str(e).strip().splitlines()[-1] if str(e).strip() else repr(e)))

        # Add up every rule across all payslips.
        totals = {}
        for line in good_slips.mapped('line_ids'):
            # Rules without a category (e.g. Prorate Days) are not money.
            if not line.category_id:
                continue
            key = line.salary_rule_id.id or line.code
            entry = totals.setdefault(key, {
                'sequence': line.sequence,
                'name': line.name,
                'code': line.code,
                'category_name': line.category_id.name,
                'category_code': line.category_id.code,
                'total': 0.0,
            })
            entry['total'] += line.total

        line_vals = []
        total_gross = total_net = 0.0
        for entry in sorted(totals.values(), key=lambda e: (e['sequence'], e['code'] or '')):
            amount = currency.round(entry['total'])
            if entry['category_code'] == 'GROSS':
                total_gross += amount
            elif entry['category_code'] == 'NET':
                total_net += amount
            line_vals.append((0, 0, {
                'sequence': entry['sequence'],
                'name': entry['name'],
                'code': entry['code'],
                'category_name': entry['category_name'],
                'category_code': entry['category_code'],
                'total': amount,
            }))

        self.write({
            'slip_count': len(good_slips),
            'total_gross': total_gross,
            'total_net': total_net,
            'has_errors': bool(errors),
            'error_details': "\n".join(errors),
            'line_ids': line_vals,
        })

    def action_confirm(self):
        """Run the existing confirm-all action and close the popup."""
        self.ensure_one()
        self.run_id.action_confirm_all_payslips()
        return {'type': 'ir.actions.act_window_close'}


class PayslipBatchConfirmWizardLine(models.TransientModel):
    _name = 'payslip.batch.confirm.wizard.line'
    _description = 'Confirm All Payslips Preview Line'
    _order = 'sequence, id'

    wizard_id = fields.Many2one(
        'payslip.batch.confirm.wizard', required=True, ondelete='cascade',
    )
    currency_id = fields.Many2one(
        'res.currency', related='wizard_id.currency_id', readonly=True,
    )
    sequence = fields.Integer()
    name = fields.Char(string="Salary Rule")
    code = fields.Char()
    category_name = fields.Char(string="Category")
    category_code = fields.Char()
    total = fields.Monetary(string="Total")

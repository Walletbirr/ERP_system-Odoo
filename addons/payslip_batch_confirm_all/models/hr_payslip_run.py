# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class HrPayslipRun(models.Model):
    """Extends the payslip batch to add a one-click confirm-all action."""
    _inherit = 'hr.payslip.run'

    pending_slip_count = fields.Integer(
        string="Payslips Pending Confirmation",
        compute='_compute_pending_slip_count',
    )

    @api.depends('slip_ids.state')
    def _compute_pending_slip_count(self):
        # Same filter used by action_confirm_all_payslips: anything not already
        # done or cancelled. Used to hide the button once there's nothing left
        # for it to do - e.g. right after "Confirm All" finishes, or once every
        # slip in the batch has been confirmed individually.
        for run in self:
            run.pending_slip_count = len(run.slip_ids.filtered(
                lambda slip: slip.state not in ('done', 'cancel')
            ))

    def action_open_confirm_all_wizard(self):
        """Open the preview popup showing the totals of every salary rule
        for the payslips that are about to be confirmed."""
        self.ensure_one()
        if not self.pending_slip_count:
            raise UserError(_(
                "There are no payslips left to confirm in this batch "
                "(they may already be confirmed or cancelled)."
            ))
        wizard = self.env['payslip.batch.confirm.wizard'].create({
            'run_id': self.id,
        })
        wizard._prepare_summary()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Confirm All Payslips"),
            'res_model': 'payslip.batch.confirm.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_confirm_all_payslips(self):
        """Compute (if needed) and confirm every payslip in this batch
        that isn't already confirmed or cancelled. Payslips that fail
        are skipped and reported at the end instead of stopping the
        whole batch."""
        self.ensure_one()

        slips_to_confirm = self.slip_ids.filtered(
            lambda slip: slip.state not in ('done', 'cancel')
        )

        if not slips_to_confirm:
            raise UserError(_(
                "There are no payslips left to confirm in this batch "
                "(they may already be confirmed or cancelled)."
            ))

        failed = []
        for slip in slips_to_confirm:
            try:
                # action_payslip_done() computes the sheet internally
                # before confirming, so no separate compute step is needed.
                slip.action_payslip_done()
            except Exception as e:
                failed.append((slip.number or slip.name or str(slip.id), str(e)))

        if failed:
            details = "\n".join(
                "- %s: %s" % (ref, msg) for ref, msg in failed
            )
            raise UserError(_(
                "%(count)s payslip(s) were confirmed. %(failed_count)s could "
                "not be confirmed:\n%(details)s"
            ) % {
                'count': len(slips_to_confirm) - len(failed),
                'failed_count': len(failed),
                'details': details,
            })

        return True

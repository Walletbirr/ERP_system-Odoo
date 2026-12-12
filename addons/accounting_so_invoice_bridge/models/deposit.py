import logging

from odoo import _, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import formatLang

_logger = logging.getLogger(__name__)


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _bridge_apply_deposits(self):
        for move in self.filtered(
                lambda m: m.move_type == 'out_invoice'
                and m.state == 'posted'):
            proofs = move.x_sale_order_ids.payment_proof_ids.sudo().filtered(
                lambda p: p.state == 'approved' and p.deposit_used)
            if not proofs:
                continue
            new = proofs.filtered(lambda p: not p.deposit_applied)
            if new:
                entry, applied = move._bridge_apply_deposit(new)
                new.write({'deposit_applied': True,
                           'deposit_move_id': entry.id if entry else False})
                if applied:
                    move.message_post(body=_(
                        "Customer deposit of %(amount)s applied to this "
                        "invoice.", amount=formatLang(
                            self.env, applied,
                            currency_obj=move.currency_id)))
                continue
            # The invoice was reset to draft and posted again: its deposit
            # entry still exists, so just put it back on the invoice.
            for entry in proofs.deposit_move_id:
                credit = entry.line_ids.filtered(
                    lambda l: l.credit and not l.reconciled)
                lines = move._bridge_receivable_lines()
                if credit and lines:
                    (credit | lines).reconcile()

    def _bridge_receivable_lines(self):
        return self.line_ids.filtered(
            lambda l: l.account_id.account_type == 'asset_receivable'
            and not l.reconciled)

    def _bridge_apply_deposit(self, proofs):
        """Move the deposit onto this invoice with one small journal entry:
        debit the deposit account, credit the customer's receivable, then
        match that credit with the invoice. Returns (entry, amount)."""
        self.ensure_one()
        company = self.company_id
        currency = self.currency_id
        if currency != company.currency_id:
            raise UserError(_(
                "The customer deposit can only be used on invoices in %s.",
                company.currency_id.name))
        invoice_lines = self._bridge_receivable_lines()
        if len(proofs.deposit_account_id) > 1:
            raise UserError(_(
                "The payment proofs of %s use different deposit accounts.",
                self.display_name))
        account = proofs[:1].deposit_account_id
        amount = min(sum(proofs.mapped('deposit_used')), self.amount_residual)
        if not invoice_lines or not account or currency.is_zero(amount) \
                or amount < 0:
            return self.env['account.move'], 0.0
        partner = self.partner_id
        journal = self.env['account.journal'].search([
            ('type', '=', 'general'), ('company_id', '=', company.id),
        ], limit=1)
        if not journal:
            raise UserError(_(
                "No miscellaneous journal exists to record the use of the "
                "customer deposit."))
        label = _("Customer deposit used for %s", self.name)
        entry = self.env['account.move'].create({
            'move_type': 'entry',
            'journal_id': journal.id,
            'date': fields.Date.context_today(self),
            'ref': label,
            'line_ids': [
                (0, 0, {'account_id': account.id, 'partner_id': partner.id,
                        'name': label, 'debit': amount, 'credit': 0.0}),
                (0, 0, {'account_id': invoice_lines[0].account_id.id,
                        'partner_id': invoice_lines[0].partner_id.id,
                        'name': label, 'debit': 0.0, 'credit': amount}),
            ],
        })
        entry.action_post()
        (entry.line_ids.filtered('credit') | invoice_lines).reconcile()
        # Tidy-up only: when the deposit account allows reconciliation (it is
        # often the customer's own receivable account), match the debit of
        # the entry with the customer's open credits so no pair of opposite
        # items stays open. The balances are right either way.
        debit_line = entry.line_ids.filtered('debit')
        if account.reconcile:
            credits = self.env['account.move.line'].sudo().search([
                ('company_id', '=', company.id),
                ('account_id', '=', account.id),
                ('partner_id', 'child_of', partner.commercial_partner_id.id),
                ('parent_state', '=', 'posted'),
                ('reconciled', '=', False),
                ('amount_residual', '<', 0),
                ('id', 'not in', entry.line_ids.ids),
            ], order='date, id')
            for credit in credits:
                if debit_line.reconciled:
                    break
                try:
                    with self.env.cr.savepoint():
                        (credit | debit_line).reconcile()
                except Exception:
                    _logger.exception(
                        "Could not match the deposit entry %s with the "
                        "customer's open credit; balances are not affected.",
                        entry.name)
        return entry, amount

from odoo import api, fields, models, Command, _
from odoo.exceptions import UserError, ValidationError


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    is_multi_line = fields.Boolean(string='Multiple lines', copy=False)
    multi_line_ids = fields.One2many(
        'account.payment.multi.line', 'payment_id', string='Payment Lines', copy=False)

    # ------------------------------------------------------------------
    # Amount = sum of the lines (tax included)
    # ------------------------------------------------------------------
    @api.onchange('multi_line_ids', 'is_multi_line')
    def _onchange_multi_line_amount(self):
        if self.is_multi_line:
            self.amount = sum(self.multi_line_ids.mapped('amount_total'))

    @api.constrains('is_multi_line', 'multi_line_ids')
    def _check_multi_lines(self):
        for pay in self.filtered('is_multi_line'):
            if not pay.multi_line_ids:
                raise ValidationError(_("Add at least one line to a multi-line payment."))

    @api.model
    def _multi_total_from_vals(self, vals):
        """Total of the one2many create-commands sent with a new payment."""
        journal = self.env['account.journal'].browse(vals.get('journal_id'))
        company = journal.company_id or self.env.company
        currency = (self.env['res.currency'].browse(vals.get('currency_id'))
                    or journal.currency_id or company.currency_id)
        total = 0.0
        for cmd in vals.get('multi_line_ids') or []:
            if cmd[0] != 0:
                continue
            line = cmd[2]
            tax_ids = []
            for tcmd in line.get('tax_ids') or []:
                if tcmd[0] == 6:
                    tax_ids = list(tcmd[2])
                elif tcmd[0] == 4:
                    tax_ids.append(tcmd[1])
            amount = line.get('amount') or 0.0
            taxes = self.env['account.tax'].browse(tax_ids)
            if taxes:
                total += taxes.compute_all(amount, currency=currency)['total_included']
            else:
                total += amount
        return total

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('is_multi_line'):
                vals['amount'] = self._multi_total_from_vals(vals)
        return super().create(vals_list)

    def write(self, vals):
        touches_lines = 'multi_line_ids' in vals or 'is_multi_line' in vals
        if touches_lines and not self.env.context.get('skip_multi_amount_sync'):
            if any(p.move_id.state == 'posted' for p in self):
                raise UserError(_("Reset the payment to draft before changing its lines."))
        res = super().write(vals)
        if touches_lines and not self.env.context.get('skip_multi_amount_sync'):
            for pay in self.filtered('is_multi_line'):
                total = sum(pay.multi_line_ids.mapped('amount_total'))
                if not pay.currency_id.is_zero(total - pay.amount):
                    pay.with_context(skip_multi_amount_sync=True).write({'amount': total})
        return res

    # ------------------------------------------------------------------
    # Journal entry generation
    # ------------------------------------------------------------------
    def _prepare_move_lines_per_type(self, write_off_line_vals=None, force_balance=None):
        res = super()._prepare_move_lines_per_type(
            write_off_line_vals=write_off_line_vals, force_balance=force_balance)
        if not self.is_multi_line:
            return res

        sign = 1 if self.payment_type == 'outbound' else -1
        line_vals = []
        for line in self.multi_line_ids.sorted('sequence'):
            line_vals += line._prepare_move_line_vals(sign)

        total_currency = sum(v['amount_currency'] for v in line_vals)
        total_balance = sum(v['balance'] for v in line_vals)
        # Liquidity (bank / outstanding) side balances the lines exactly.
        if res['liquidity_lines']:
            res['liquidity_lines'][0].update(
                amount_currency=-total_currency, balance=-total_balance)
        res.update(
            counterpart_lines=[],
            write_off_lines=line_vals,
            withholding_lines=[],
        )
        return res

    def _synchronize_to_moves(self, changed_fields):
        multi = self.filtered('is_multi_line')
        super(AccountPayment, self - multi)._synchronize_to_moves(changed_fields)
        triggers = set(self._get_trigger_fields_to_synchronize()) | {'multi_line_ids', 'is_multi_line'}
        if not triggers & set(changed_fields):
            return
        for pay in multi:
            move = pay.move_id
            if not move or move.state == 'posted':
                continue
            per_type = pay._prepare_move_lines_per_type()
            # Rebuild every journal item from the payment lines.
            commands = [Command.delete(line.id) for line in move.line_ids]
            for vals in per_type['liquidity_lines'] + per_type['write_off_lines']:
                commands.append(Command.create(vals))
            to_write = {
                'date': pay.date,
                'partner_id': pay.partner_id.id,
                'currency_id': pay.currency_id.id,
                'partner_bank_id': pay.partner_bank_id.id,
                'line_ids': commands,
            }
            if 'journal_id' in changed_fields:
                to_write.update({'name': '/', 'journal_id': pay.journal_id.id})
            move.with_context(skip_invoice_sync=True).write(to_write)

    def _synchronize_from_moves(self, changed_fields):
        # The entry of a multi-line payment has many lines; never derive the payment from it.
        multi = self.filtered('is_multi_line')
        return super(AccountPayment, self - multi)._synchronize_from_moves(changed_fields)

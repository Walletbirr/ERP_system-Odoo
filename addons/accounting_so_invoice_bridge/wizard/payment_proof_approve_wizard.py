from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import formatLang


class PaymentProofApproveWizard(models.TransientModel):
    _name = 'sale.order.payment.proof.approve.wizard'
    _description = 'Approve Payment Proof'

    # Explicit short relation (PostgreSQL 63-character identifier limit).
    proof_ids = fields.Many2many(
        'sale.order.payment.proof',
        'payment_proof_approve_wiz_rel', 'wizard_id', 'proof_id',
        string='Payment Proofs', required=True)
    company_id = fields.Many2one(
        'res.company', compute='_compute_company_id')
    currency_id = fields.Many2one(
        'res.currency', compute='_compute_company_id')
    journal_id = fields.Many2one(
        'account.journal', string='Bank / Cash Journal',
        domain="[('type', 'in', ('bank', 'cash')), "
               "('company_id', '=', company_id)]",
        help="The bank (or cash) journal the customer's payment arrived in. "
             "It is preselected when the invoice of this order is paid.")
    multi_bank = fields.Boolean(
        string='Multi Bank',
        help="Tick it when the payment was split between several banks. "
             "You then enter each bank and the amount it received; the "
             "total can never be more than the order total.")
    can_split = fields.Boolean(compute='_compute_company_id')
    bank_line_ids = fields.One2many(
        'sale.order.payment.proof.approve.wizard.line', 'wizard_id',
        string='Banks',
        help="Every bank / cash journal the customer's payment went into, "
             "with the amount deposited in each. They will be listed on the "
             "invoice's Pay dialog.")
    sale_order_id = fields.Many2one(
        'sale.order', string='Order', compute='_compute_company_id')
    partner_id = fields.Many2one(
        'res.partner', string='Customer', compute='_compute_company_id')
    order_total = fields.Monetary(
        string='Order Total', currency_field='currency_id',
        compute='_compute_company_id')
    bank_total = fields.Monetary(
        string='Total Deposited', currency_field='currency_id',
        compute='_compute_bank_total')
    bank_difference = fields.Monetary(
        string='Still to Enter', currency_field='currency_id',
        compute='_compute_bank_total',
        help="Order total minus the amounts entered. Zero when the banks "
             "cover the whole order; negative when more was entered.")
    bank_state = fields.Selection(
        [('empty', 'Nothing entered'), ('partial', 'Partial'),
         ('full', 'Complete'), ('over', 'Too much')],
        compute='_compute_bank_total')
    amount_received = fields.Monetary(
        string='Amount Received', currency_field='currency_id',
        help="The amount that actually arrived in the bank. It starts as the "
             "order total. Any difference is booked to the Over / Under "
             "account you choose.")
    over_under = fields.Monetary(
        string='Over / Under', currency_field='currency_id',
        compute='_compute_over_under',
        help="Amount received minus the order total: positive when the bank "
             "received more, negative when it received less.")
    over_under_account_id = fields.Many2one(
        'account.account', string='Over / Under Account',
        domain="[('deprecated', '=', False)]",
        help="The account the difference between the amount received and the "
             "order total is booked to. Chosen by the accountant.")
    use_deposit = fields.Boolean(string='Pay from customer deposit')
    deposit_account_id = fields.Many2one(
        'account.account', string='Deposit Account',
        domain="[('deprecated', '=', False)]",
        help="The account the customer's deposit is held in.")
    deposit_amount = fields.Monetary(
        string='Deposit to Use', currency_field='currency_id')
    deposit_covers_all = fields.Boolean(compute='_compute_deposit_covers_all')
    preview_html = fields.Html(
        string='Files', compute='_compute_preview_html', sanitize=False)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if 'amount_received' in fields_list:
            proof_ids = []
            for command in self.env.context.get('default_proof_ids') or []:
                if isinstance(command, (list, tuple)) and command[0] == 6:
                    proof_ids = command[2]
            proofs = self.env['sale.order.payment.proof'].browse(
                proof_ids).exists()
            if len(proofs) == 1:
                res['amount_received'] = proofs.sale_order_id.amount_total
        return res

    @api.depends('proof_ids')
    def _compute_company_id(self):
        for wizard in self:
            order = wizard.proof_ids[:1].sale_order_id
            wizard.company_id = order.company_id or self.env.company
            wizard.currency_id = (
                order.currency_id or wizard.company_id.currency_id)
            wizard.order_total = order.amount_total if len(
                wizard.proof_ids) == 1 else 0.0
            wizard.sale_order_id = order if len(wizard.proof_ids) == 1 \
                else False
            wizard.partner_id = order.partner_id if len(
                wizard.proof_ids) == 1 else False
            wizard.can_split = len(wizard.proof_ids) == 1

    def _to_pay(self):
        """What must still arrive in the banks: order total minus deposit."""
        self.ensure_one()
        deposit = self.deposit_amount if self.use_deposit else 0.0
        return max(self.order_total - deposit, 0.0)

    @api.depends('use_deposit', 'deposit_amount', 'order_total',
                 'multi_bank', 'can_split', 'currency_id')
    def _compute_deposit_covers_all(self):
        for wizard in self:
            currency = wizard.currency_id
            wizard.deposit_covers_all = bool(
                wizard.use_deposit and wizard.can_split
                and not wizard.multi_bank and currency
                and wizard.deposit_amount
                and currency.compare_amounts(
                    wizard.order_total, wizard.deposit_amount) <= 0)

    def _sync_received(self):
        for wizard in self:
            if wizard.can_split and not wizard.multi_bank:
                wizard.amount_received = wizard._to_pay()

    @api.onchange('use_deposit')
    def _onchange_use_deposit(self):
        for wizard in self:
            if not wizard.use_deposit:
                wizard.deposit_amount = 0.0
                wizard.deposit_account_id = False
        self._sync_received()

    @api.onchange('deposit_amount')
    def _onchange_deposit_amount(self):
        for wizard in self:
            wizard.deposit_amount = max(min(
                wizard.deposit_amount, wizard.order_total), 0.0)
        self._sync_received()

    @api.depends('bank_line_ids.amount', 'order_total', 'currency_id',
                 'use_deposit', 'deposit_amount')
    def _compute_bank_total(self):
        for wizard in self:
            total = sum(wizard.bank_line_ids.mapped('amount'))
            wizard.bank_total = total
            currency = wizard.currency_id
            wizard.bank_difference = currency.round(
                wizard._to_pay() - total) if currency else 0.0
            if not currency or currency.is_zero(total):
                wizard.bank_state = 'empty'
            elif currency.compare_amounts(total, wizard._to_pay()) > 0:
                wizard.bank_state = 'over'
            elif currency.is_zero(wizard.bank_difference):
                wizard.bank_state = 'full'
            else:
                wizard.bank_state = 'partial'

    @api.depends('can_split', 'multi_bank', 'amount_received',
                 'bank_line_ids.amount', 'order_total', 'currency_id',
                 'use_deposit', 'deposit_amount')
    def _compute_over_under(self):
        for wizard in self:
            currency = wizard.currency_id
            if not currency or not wizard.can_split:
                wizard.over_under = 0.0
                continue
            if wizard.multi_bank:
                received = sum(wizard.bank_line_ids.mapped('amount'))
            else:
                received = wizard.amount_received
            wizard.over_under = currency.round(received - wizard._to_pay())

    @api.depends('proof_ids')
    def _compute_preview_html(self):
        for wizard in self:
            parts = [Markup('<span class="me-3">%s</span>') % Markup(proof.preview_links)
                     for proof in wizard.proof_ids if proof.preview_links]
            wizard.preview_html = Markup('').join(parts) if parts else False

    def action_approve(self):
        self.ensure_one()
        currency = self.currency_id
        deposit = self.deposit_amount \
            if (self.use_deposit and self.can_split) else 0.0
        if self.use_deposit and self.can_split:
            if not self.deposit_account_id:
                raise UserError(_("Choose the account the deposit is in."))
            if currency.compare_amounts(deposit, 0) <= 0:
                raise UserError(_(
                    "Enter the amount taken from the customer deposit, or "
                    "untick the deposit box."))
        if deposit and not self.multi_bank and currency.compare_amounts(
                self.order_total, deposit) <= 0:
            # The whole order is paid from the deposit: no bank needed.
            self.proof_ids.action_approve(
                deposit_amount=deposit,
                deposit_account=self.deposit_account_id)
            return {'type': 'ir.actions.act_window_close'}
        if not self.multi_bank:
            if not self.journal_id:
                raise UserError(_(
                    "Select the bank the customer's payment arrived in."))
            if not self.can_split:
                # Several proofs at once: one bank, the whole order amount.
                self.proof_ids.action_approve(journal=self.journal_id)
                return {'type': 'ir.actions.act_window_close'}
            if currency.compare_amounts(self.amount_received, 0) <= 0:
                raise UserError(_(
                    "Enter the amount received in %s (it must be greater "
                    "than zero).", self.journal_id.display_name))
            lines = [(self.journal_id, self.amount_received)]
        else:
            rows = self.bank_line_ids
            if not rows:
                raise UserError(_(
                    "Add at least one bank and the amount it received."))
            if rows.filtered(lambda l: not l.journal_id):
                raise UserError(_("Choose the bank on every row."))
            if len(rows.journal_id) != len(rows):
                raise UserError(_(
                    "The same bank is listed twice. Use one row per bank."))
            for line in rows:
                if currency.compare_amounts(line.amount, 0) <= 0:
                    raise UserError(_(
                        "Enter the amount received in %s (it must be greater "
                        "than zero).", line.journal_id.display_name))
            lines = [(line.journal_id, line.amount) for line in rows]
        if not currency.is_zero(self.over_under) \
                and not self.over_under_account_id:
            raise UserError(_(
                "Choose the account the over / under of %s is booked to.",
                formatLang(self.env, self.over_under, currency_obj=currency)))
        self.proof_ids.action_approve(
            bank_lines=lines, over_under_account=self.over_under_account_id,
            deposit_amount=deposit,
            deposit_account=self.deposit_account_id)
        return {'type': 'ir.actions.act_window_close'}


class PaymentProofApproveWizardLine(models.TransientModel):
    _name = 'sale.order.payment.proof.approve.wizard.line'
    _description = 'Approve Payment Proof - Bank Row'
    _order = 'sequence, id'

    wizard_id = fields.Many2one(
        'sale.order.payment.proof.approve.wizard', required=True,
        ondelete='cascade')
    sequence = fields.Integer(default=10)
    journal_id = fields.Many2one(
        'account.journal', string='Bank', required=True,
        domain="[('type', 'in', ('bank', 'cash'))]")
    currency_id = fields.Many2one(related='wizard_id.currency_id')
    amount = fields.Monetary(
        string='Amount Received', required=True,
        currency_field='currency_id')

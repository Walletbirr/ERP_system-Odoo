from odoo import api, fields, models, Command


class AccountPaymentMultiLine(models.Model):
    _name = 'account.payment.multi.line'
    _description = 'Payment Line'
    _order = 'sequence, id'

    payment_id = fields.Many2one(
        'account.payment', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    currency_id = fields.Many2one(related='payment_id.currency_id')
    account_id = fields.Many2one('account.account', string='Account', required=True)
    partner_id = fields.Many2one('res.partner', string='Partner')
    name = fields.Char(string='Label / Purpose')
    tax_ids = fields.Many2many(
        'account.tax', string='Taxes',
        domain="[('type_tax_use', 'in', ('sale', 'purchase'))]")
    amount = fields.Monetary(string='Amount', currency_field='currency_id')
    amount_tax = fields.Monetary(
        string='Tax', currency_field='currency_id', compute='_compute_totals', store=True)
    amount_total = fields.Monetary(
        string='Total', currency_field='currency_id', compute='_compute_totals', store=True)

    def _compute_taxes_res(self):
        """Run Odoo's tax engine on this line. Returns None when there are no taxes."""
        self.ensure_one()
        if not self.tax_ids:
            return None
        pay = self.payment_id
        return self.tax_ids.compute_all(
            self.amount,
            currency=pay.currency_id or pay.company_id.currency_id,
            quantity=1.0,
            partner=self.partner_id or pay.partner_id,
        )

    @api.depends('amount', 'tax_ids', 'partner_id',
                 'payment_id.currency_id', 'payment_id.partner_id')
    def _compute_totals(self):
        for line in self:
            res = line._compute_taxes_res()
            if res:
                line.amount_tax = res['total_included'] - res['total_excluded']
                line.amount_total = res['total_included']
            else:
                line.amount_tax = 0.0
                line.amount_total = line.amount

    def _prepare_move_line_vals(self, sign):
        """Journal item values for this line (base line + one line per tax).
        sign = +1 for outbound payments (debit expense), -1 for inbound (credit income)."""
        self.ensure_one()
        pay = self.payment_id
        company = pay.company_id
        currency = pay.currency_id
        date = pay.date or fields.Date.context_today(self)
        partner = self.partner_id or pay.partner_id
        label = self.name or pay.memo or ''

        def to_balance(amount_currency):
            return currency._convert(amount_currency, company.currency_id, company, date)

        res = self._compute_taxes_res()
        base = res['total_excluded'] if res else self.amount
        vals = [{
            'name': label,
            'account_id': self.account_id.id,
            'partner_id': partner.id,
            'currency_id': currency.id,
            'amount_currency': sign * base,
            'balance': to_balance(sign * base),
            'tax_ids': [Command.set(self.tax_ids.ids)],
            'tax_tag_ids': [Command.set(res['base_tags'])] if res else [],
        }]
        for tax in (res['taxes'] if res else []):
            vals.append({
                'name': tax['name'],
                'account_id': tax['account_id'] or self.account_id.id,
                'partner_id': partner.id,
                'currency_id': currency.id,
                'amount_currency': sign * tax['amount'],
                'balance': to_balance(sign * tax['amount']),
                'tax_repartition_line_id': tax['tax_repartition_line_id'],
                'tax_tag_ids': [Command.set(tax['tag_ids'])],
            })
        return vals

from odoo import models, fields


class ResCompany(models.Model):
    _inherit = 'res.company'

    # =========================================================
    # CONFIGURABLE DEFAULTS FOR LC MANAGEMENT
    # =========================================================
    # Fee account is intentionally NOT configured here - it's picked per LC
    # from the reference the user sets on the record itself, so there's
    # nothing to default company-wide.
    #
    # This replaces the old behaviour where the Opening/Settlement VAT
    # account was found by hard-coding a search for the literal account
    # name "VAT REC/PAY". If the Chart of Accounts ever renamed that
    # account, the field would simply come up empty with no way to fix it
    # short of a code change. Now it's a normal configuration field: set it
    # once per company, and every new LC/settlement line pre-fills from it
    # while still allowing the accountant to override it per record.
    lc_default_vat_account_id = fields.Many2one(
        'account.account',
        string="Default LC VAT Account",
        help="Automatically suggested as the Opening/Settlement VAT account "
             "on new Letters of Credit. Can still be changed per LC."
    )
    # Kept in a system parameter, NOT as a column on res.company. A new
    # column on the company table would break every screen of the ERP if
    # the code were restarted before the module upgrade; this cannot.
    lc_vat_rate = fields.Float(
        string="Bank Charge VAT Rate (%)",
        compute='_compute_lc_vat_rate', inverse='_inverse_lc_vat_rate',
        help="VAT charged by the bank on LC service and SWIFT charges. The "
             "VAT amounts on the LC and on each settlement are calculated "
             "from this rate and cannot be typed in. Changing the rate "
             "affects new entries only; amounts already calculated stay.")

    def _lc_vat_rate_key(self):
        self.ensure_one()
        return "lc_management.vat_rate.%s" % (self.id or 0)

    def _compute_lc_vat_rate(self):
        icp = self.env['ir.config_parameter'].sudo()
        for company in self:
            value = icp.get_param(company._lc_vat_rate_key(), '15')
            try:
                company.lc_vat_rate = float(value)
            except ValueError:
                company.lc_vat_rate = 15.0

    def _inverse_lc_vat_rate(self):
        icp = self.env['ir.config_parameter'].sudo()
        for company in self:
            icp.set_param(company._lc_vat_rate_key(), str(company.lc_vat_rate))
    lc_default_accountant_id = fields.Many2one(
        'res.users',
        string="Default LC Accountant",
        help="Suggested by default as who to send new-account requests and "
             "payment approvals to. Can be overridden per request."
    )

    def action_open_lc_settings(self):
        """Opens a small, self-contained settings form scoped to just the
        LC Management fields on this company record. Deliberately does NOT
        hook into Settings > General Settings (res.config.settings) - this
        stays entirely inside the LC Management module's own menu."""
        company = self.env.company
        return {
            'type': 'ir.actions.act_window',
            'name': 'LC Management Settings',
            'res_model': 'res.company',
            'res_id': company.id,
            'view_mode': 'form',
            'view_id': self.env.ref('lc_management.view_lc_company_settings_form').id,
            'target': 'current',
            # Pin this to the LC Management > Configuration menu explicitly,
            # so the app stays "LC Management" in the sidebar no matter
            # where this action gets triggered from, instead of falling
            # back to whatever app res.company records are normally
            # associated with (Settings).
            'menu_id': self.env.ref('lc_management.menu_lc_config_settings').id,
        }

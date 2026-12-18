from odoo import _, api, fields, models, tools
from odoo.exceptions import ValidationError


# Odoo's own bookkeeping, not something a person did. Applied only to models with no explicit
# rule, so creating a rule for a model brings its full logging back. Turn everything off with the
# system parameter activity_audit.hide_system_noise = False.
SYSTEM_MODELS = frozenset({
    'stock.quant',              # on-hand quantities, recomputed on every stock move
    'stock.valuation.layer',    # valuation entries created by stock moves
    'procurement.group',        # created when an order is confirmed
    'resource.resource',        # created with every employee
    'hr.payslip.line',          # computed salary rule results (Compute Sheet)
    'hr.payslip.worked_days',   # computed from attendance / contract
})
# Records Odoo generates itself, recognised by a field that points back to what generated them
# (e.g. the stock valuation journal entry created by a delivery points to its stock move).
SYSTEM_RECORD_FIELDS = {
    'account.move': ('stock_move_id',),
}
# Only the CREATION is Odoo's doing: a delivery / its lines made by confirming an order. What a
# person later does to them (e.g. validating the delivery) is still logged.
SYSTEM_CREATE_FIELDS = {
    'stock.picking': ('group_id',),
    'stock.move': ('picking_id',),
    'stock.move.line': ('picking_id',),
}
# Records created together with another one in the same save, because that one needs them
# (an employee needs a contact and a resource; a user needs a partner).
SYSTEM_DEPENDENCIES = {
    'hr.employee': ('work_contact_id', 'resource_id'),
    'res.users': ('partner_id',),
    'hr.payslip': ('move_id',),     # the journal entry made when a payslip is confirmed
}
# Line-like models Odoo does not declare with ondelete='cascade', so they cannot be auto-detected.
# Their changes are shown inside the parent's entry (the delivery), not as separate rows.
DEFAULT_PARENT_FIELDS = {
    'stock.move': 'picking_id',
    'stock.move.line': 'picking_id',
}
# Screen state, not business data: the lock / unlock switches of the profile cards in the custom
# employee form, and the open tab (Profile Step), are saved on the employee, so every pencil click or
# tab change would otherwise be an "update".
SYSTEM_FIELD_PREFIXES = {
    # lock switches (locked_*), the open tab and the onboarding flag. NOT profile_document_ids: that is data.
    'hr.employee': ('locked_', 'profile_step', 'profile_wizard_active'),
}
# Same idea, matched by the label shown on screen, in case a field is named differently.
SYSTEM_FIELD_LABELS = {
    'hr.employee': ('profile step', 'onboarding in progress'),
}
SYSTEM_FIELDS = {
    '*': {'access_token', 'last_used'},
    'account.move': {'checked', 'posted_before', 'manual_journal_items'},   # set while posting / editing lines
    'stock.move': {'state', 'date', 'picked'},      # follow the picking being validated
    'stock.move.line': {'date', 'picked'},
    'sale.order': {'procurement_group_id'},         # set on confirmation
    'purchase.order': {'group_id'},                 # set on confirmation
    # 'number' and 'move_id' are set by Odoo; 'date' is the accounting date it fills in on Done.
    # 'compute_date' is kept on purpose: it is what says "this payslip was computed".
    'hr.payslip': {'number', 'move_id', 'date'},
    'res.partner': {'signup_type', 'total_invoiced'},   # totals Odoo recalculates when invoices are posted
}


class AuditRule(models.Model):
    """Which models are audited, and which operations are logged."""
    _name = 'audit.rule'
    _description = 'Audit Rule'
    _rec_name = 'model_id'

    model_id = fields.Many2one(
        'ir.model', string='Model', required=True, ondelete='cascade',
        domain=[('transient', '=', False)])
    model_name = fields.Char(related='model_id.model', store=True, index=True)
    log_create = fields.Boolean('Log Create', default=True)
    log_write = fields.Boolean('Log Update', default=True)
    log_unlink = fields.Boolean('Log Delete', default=True)
    log_read = fields.Boolean(
        'Log Read', default=False,
        help="Logs when a single record is opened/read. Can produce a lot of data.")
    excluded_field_ids = fields.Many2many(
        'ir.model.fields', string='Excluded Fields',
        domain="[('model_id', '=', model_id)]",
        help="Changes to these fields are not logged.")
    parent_field_id = fields.Many2one(
        'ir.model.fields', string='Parent Field', ondelete='set null',
        domain="[('model_id', '=', model_id), ('ttype', '=', 'many2one')]",
        help="For line-like models: the many2one pointing to the document they belong to. "
             "Their changes are then logged on that document. Leave empty for auto-detection.")
    standalone = fields.Boolean(
        'Always Log Separately',
        help="Never merge this model into a parent document, even if it looks like a line.")
    state = fields.Selection(
        [('draft', 'Draft'), ('subscribed', 'Active')], default='draft', required=True)
    action_id = fields.Many2one('ir.actions.server', readonly=True, copy=False)

    _sql_constraints = [('model_uniq', 'unique(model_id)', 'This model already has an audit rule.')]

    @api.constrains('model_id')
    def _check_model(self):
        for rule in self:
            if rule.model_id.model.startswith('audit.'):
                raise ValidationError(_("The audit models cannot be audited."))

    # ------------------------------------------------------------ cache
    @api.model
    @tools.ormcache('model_name')
    def _get_rule_data(self, model_name):
        """Explicit active rule wins (untick all operations to EXCLUDE a model).
        Otherwise, if 'audit everything' is on, use sane defaults."""
        rule = self.sudo().search(
            [('model_name', '=', model_name), ('state', '=', 'subscribed')], limit=1)
        if rule:
            data = {
                'create': rule.log_create,
                'write': rule.log_write,
                'unlink': rule.log_unlink,
                'read': rule.log_read,
                'excluded': frozenset(rule.excluded_field_ids.mapped('name')),
            }
            return data if any(data[k] for k in ('create', 'write', 'unlink', 'read')) else False
        icp = self.env['ir.config_parameter'].sudo()
        if icp.get_param('activity_audit.audit_all', 'False') != 'True':
            return False
        extra = {m.strip() for m in (icp.get_param('activity_audit.exclude_models') or '').split(',') if m.strip()}
        if model_name in extra:
            return False
        excluded = set()
        if icp.get_param('activity_audit.hide_system_noise', 'True') == 'True':
            if model_name in SYSTEM_MODELS:
                return False
            excluded = set(SYSTEM_FIELDS['*'] | SYSTEM_FIELDS.get(model_name, set()))
            prefixes = SYSTEM_FIELD_PREFIXES.get(model_name)
            if prefixes and model_name in self.env:
                excluded |= {n for n in self.env[model_name]._fields if n.startswith(prefixes)}
            labels = SYSTEM_FIELD_LABELS.get(model_name)
            if labels and model_name in self.env:
                excluded |= {n for n, f in self.env[model_name]._fields.items()
                             if (f.string or '').strip().lower() in labels}
        # your own additions: activity_audit.ignore_fields = "hr.payslip:number,sale.order:note"
        for item in (icp.get_param('activity_audit.ignore_fields') or '').split(','):
            m, _sep, f = item.strip().partition(':')
            if _sep and m.strip() == model_name and f.strip():
                excluded.add(f.strip())
        excluded = frozenset(excluded)
        return {'create': True, 'write': True, 'unlink': True, 'read': False, 'excluded': excluded}

    @api.model
    @tools.ormcache('model_name')
    def _get_parent_field(self, model_name):
        """Name of the many2one that links this (line-like) model to its parent document,
        or False. Auto-detected: a many2one with ondelete='cascade' whose target has a
        one2many pointing back (sale.order.line.order_id, account.move.line.move_id...)."""
        rule = self.sudo().search(
            [('model_name', '=', model_name), ('state', '=', 'subscribed')], limit=1)
        if rule:
            if rule.standalone:
                return False
            if rule.parent_field_id:
                return rule.parent_field_id.name
        model = self.env.get(model_name)
        if model is None:
            return False
        default = DEFAULT_PARENT_FIELDS.get(model_name)
        if default and default in model._fields:
            return default
        for fname, field in model._fields.items():
            if field.type != 'many2one' or field.ondelete != 'cascade':
                continue
            if field.comodel_name == model_name or field.comodel_name not in self.env:
                continue
            parent = self.env[field.comodel_name]
            if any(f.type == 'one2many' and f.comodel_name == model_name and f.inverse_name == fname
                   for f in parent._fields.values()):
                return fname
        return False

    @api.model_create_multi
    def create(self, vals_list):
        res = super().create(vals_list)
        self.env.registry.clear_cache()
        return res

    def write(self, vals):
        res = super().write(vals)
        self.env.registry.clear_cache()
        return res

    def unlink(self):
        self.mapped('action_id').sudo().unlink()
        res = super().unlink()
        self.env.registry.clear_cache()
        return res

    # ------------------------------------------------------- subscribe
    def action_subscribe(self):
        for rule in self.filtered(lambda r: r.state == 'draft'):
            action = self.env['ir.actions.server'].sudo().create({
                'name': _('Audit History'),
                'model_id': rule.model_id.id,
                'binding_model_id': rule.model_id.id,
                'state': 'code',
                'code': "action = env['audit.log'].action_open_history(model.model, records.ids)",
            })
            rule.write({'state': 'subscribed', 'action_id': action.id})
        return True

    def action_unsubscribe(self):
        for rule in self.filtered(lambda r: r.state == 'subscribed'):
            rule.action_id.sudo().unlink()
            rule.write({'state': 'draft'})
        return True

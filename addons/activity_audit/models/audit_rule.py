from odoo import _, api, fields, models, tools
from odoo.exceptions import ValidationError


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
        return {'create': True, 'write': True, 'unlink': True, 'read': False, 'excluded': frozenset()}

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

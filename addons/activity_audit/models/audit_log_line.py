from odoo import _, api, fields, models
from odoo.exceptions import UserError


class AuditLogLine(models.Model):
    """One row = one field that changed inside an audit.log entry."""
    _name = 'audit.log.line'
    _description = 'Audit Log Field Change'
    _order = 'id'

    log_id = fields.Many2one('audit.log', required=True, readonly=True, index=True, ondelete='cascade')
    field_name = fields.Char('Field', readonly=True, index=True)
    field_label = fields.Char('Label', readonly=True)
    field_type = fields.Char('Type', readonly=True)
    old_value = fields.Text('Old Value', readonly=True)
    new_value = fields.Text('New Value', readonly=True)

    old_display = fields.Char('Before', compute='_compute_display')
    new_display = fields.Char('After', compute='_compute_display')

    timestamp = fields.Datetime(related='log_id.timestamp')
    user_id = fields.Many2one(related='log_id.user_id')
    operation = fields.Selection(related='log_id.operation')
    model_name = fields.Char(related='log_id.model_name')
    res_id = fields.Integer(related='log_id.res_id')

    @api.depends('old_value', 'new_value', 'field_type')
    def _compute_display(self):
        for line in self:
            pretty = self.env['audit.log']._pretty
            # the list of records in a batch entry has no "before": show nothing, not a red "(empty)"
            no_before = line.field_type == 'child' and not line.old_value
            line.old_display = '' if no_before else (
                pretty(line.field_type, line.old_value) or _('(empty)'))[:300]
            line.new_display = (pretty(line.field_type, line.new_value) or _('(empty)'))[:300]

    def write(self, vals):
        raise UserError(_("Audit log entries are immutable."))

    def unlink(self):
        if not self.env.context.get('audit_purge'):
            raise UserError(_("Audit log entries cannot be deleted."))
        return super().unlink()

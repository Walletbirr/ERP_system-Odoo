from odoo import _, fields, models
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

    timestamp = fields.Datetime(related='log_id.timestamp')
    user_id = fields.Many2one(related='log_id.user_id')
    operation = fields.Selection(related='log_id.operation')
    model_name = fields.Char(related='log_id.model_name')
    res_id = fields.Integer(related='log_id.res_id')

    def write(self, vals):
        raise UserError(_("Audit log entries are immutable."))

    def unlink(self):
        if not self.env.context.get('audit_purge'):
            raise UserError(_("Audit log entries cannot be deleted."))
        return super().unlink()

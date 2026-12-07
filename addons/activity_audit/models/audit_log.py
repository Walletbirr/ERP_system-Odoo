import hashlib
import logging
import uuid
from datetime import timedelta

from odoo import _, api, fields, models, tools
from odoo.exceptions import UserError
from odoo.http import request

_logger = logging.getLogger(__name__)

OPERATIONS = [
    ('create', 'Create'),
    ('write', 'Update'),
    ('unlink', 'Delete'),
    ('read', 'Read'),
    ('login', 'Login'),
    ('logout', 'Logout'),
    ('login_failed', 'Login Failed'),
    ('module_install', 'Module Install'),
    ('module_upgrade', 'Module Upgrade'),
    ('module_uninstall', 'Module Uninstall'),
]


class AuditLog(models.Model):
    """One row = one operation on one record (or one auth event)."""
    _name = 'audit.log'
    _description = 'Audit Log'
    _order = 'id desc'
    _rec_name = 'event_id'

    event_id = fields.Char('Event ID', required=True, readonly=True, index=True, copy=False)
    timestamp = fields.Datetime(required=True, readonly=True, index=True, default=fields.Datetime.now)
    operation = fields.Selection(OPERATIONS, required=True, readonly=True, index=True)

    # who
    user_id = fields.Many2one('res.users', 'User', readonly=True, index=True, ondelete='set null')
    user_login = fields.Char('Login', readonly=True, index=True)
    ip_address = fields.Char('IP Address', readonly=True, index=True)
    user_agent = fields.Char('User Agent', readonly=True)
    session_hash = fields.Char('Session', readonly=True, index=True,
                               help="Hash of the session id: tells sessions of the same account apart.")
    source = fields.Selection(
        [('web', 'Web UI'), ('import', 'Import'), ('api', 'External API'), ('system', 'System / Cron')],
        readonly=True, index=True)
    request_id = fields.Char('Request ID', readonly=True, index=True,
                             help="All changes made by one HTTP request share this ID.")

    # what
    model_id = fields.Many2one('ir.model', 'Model', readonly=True, index=True, ondelete='set null')
    model_name = fields.Char('Model Name', readonly=True, index=True)
    res_id = fields.Integer('Resource ID', readonly=True, index=True)
    record_name = fields.Char('Record', readonly=True)
    summary = fields.Char(readonly=True)
    line_ids = fields.One2many('audit.log.line', 'log_id', 'Changes', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True, index=True, ondelete='set null')

    _sql_constraints = [('event_id_uniq', 'unique(event_id)', 'Event ID must be unique.')]

    def init(self):
        tools.create_index(self._cr, 'audit_log_model_res_idx', self._table, ['model_name', 'res_id'])
        tools.create_index(self._cr, 'audit_log_user_ts_idx', self._table, ['user_id', 'timestamp'])

    # ------------------------------------------------------ immutability
    def write(self, vals):
        raise UserError(_("Audit log entries are immutable."))

    def unlink(self):
        if not self.env.context.get('audit_purge'):
            raise UserError(_("Audit log entries cannot be deleted."))
        return super().unlink()

    # ------------------------------------------------------------ helpers
    @api.model
    def _get_request_info(self):
        info = {'uid': False, 'ip_address': False, 'user_agent': False,
                'session_hash': False, 'request_id': False, 'source': 'system'}
        try:
            if request and request.httprequest:
                hr = request.httprequest
                info['source'] = 'api' if hr.path.startswith(('/xmlrpc', '/jsonrpc', '/json/')) else 'web'
                info['ip_address'] = hr.remote_addr
                info['user_agent'] = (hr.headers.get('User-Agent') or '')[:255] or False
                if request.session:
                    info['uid'] = request.session.uid
                    sid = request.session.sid
                    if sid:
                        info['session_hash'] = hashlib.sha256(sid.encode()).hexdigest()[:16]
                rid = getattr(request, '_audit_request_id', None)
                if not rid:
                    rid = str(uuid.uuid4())
                    try:
                        request._audit_request_id = rid
                    except Exception:
                        pass
                info['request_id'] = rid
        except Exception:
            _logger.debug("audit: could not read request info", exc_info=True)
        if self.env.context.get('import_file') or self.env.context.get('import_compat'):
            info['source'] = 'import'
        return info

    @api.model
    def _fmt(self, field, value):
        """Readable string for a value read with load='_classic_read'."""
        if value is None:
            return ''
        t = field.type
        if t == 'boolean':
            return 'True' if value else 'False'
        if value is False:
            return ''
        if t == 'many2one':
            if isinstance(value, (tuple, list)):
                return '%s (id %s)' % (value[1], value[0])
            return str(value)
        if t == 'many2many':
            return '[%s]' % ', '.join(str(i) for i in sorted(value))
        if t == 'selection':
            return str(dict(field._description_selection(self.env)).get(value, value))
        return str(value)[:10000]

    @api.model
    def _record(self, operation, model_name, ids, names=None, lines=None, summary=None):
        """Create one audit.log row per id.
        lines: {res_id: [dict(field_name, field_label, field_type, old_value, new_value)]}"""
        info = self._get_request_info()
        uid = info.pop('uid') or self.env.uid
        company_id = self.env.company.id
        log_env = self.with_context(audit_skip=True).sudo()
        user = log_env.env['res.users'].browse(uid).exists()
        model = log_env.env['ir.model']._get(model_name)
        vals_list = []
        for rid in ids:
            entry = (lines or {}).get(rid) or []
            vals_list.append(dict(
                info,
                event_id=str(uuid.uuid4()),
                operation=operation,
                user_id=user.id or False,
                user_login=user.login or False,
                model_id=model.id or False,
                model_name=model_name,
                res_id=rid,
                record_name=(names or {}).get(rid) or False,
                company_id=company_id,
                summary=summary or (', '.join(l['field_name'] for l in entry))[:250] or False,
                line_ids=[(0, 0, l) for l in entry],
            ))
        return log_env.create(vals_list)

    @api.model
    def _merge_lines(self, lines):
        """Same field changed several times in one transaction -> first old, last new."""
        merged = {}
        for l in lines:
            key = (l['field_name'], l['field_label'])
            if key in merged:
                merged[key]['new_value'] = l['new_value']
            else:
                merged[key] = dict(l)
        return [l for l in merged.values() if l['old_value'] != l['new_value']]

    @api.model
    def _is_confirm_after_create(self, model, rid, lines):
        """True when this write is only the status change (plus the dates Odoo stamps with it)
        that follows the creation of the same record by the same user within a few seconds.
        This is the "New -> fill in -> Confirm" case: the browser saves the record, then runs the
        Confirm button as a separate request. It is one action for the user, so one entry.
        Window = system parameter activity_audit.merge_confirm_seconds (default 10, 0 = off)."""
        seconds = int(self.env['ir.config_parameter'].sudo().get_param(
            'activity_audit.merge_confirm_seconds', 10) or 0)
        if seconds <= 0:
            return False
        names = {l['field_name'] for l in lines}
        if 'state' not in names or model not in self.env:
            return False
        model_fields = self.env[model]._fields
        for n in names - {'state'}:
            f = model_fields.get(n)
            if f is None or f.type not in ('date', 'datetime'):
                return False
        uid = self._get_request_info().get('uid') or self.env.uid
        limit = fields.Datetime.now() - timedelta(seconds=seconds)
        return bool(self.sudo().with_context(audit_skip=True).search_count([
            ('operation', '=', 'create'), ('model_name', '=', model), ('res_id', '=', rid),
            ('user_id', '=', uid), ('timestamp', '>=', limit)], limit=1))

    @api.model
    def _flush_events(self):
        """Runs at the end of the transaction: collapse the buffered events to one entry
        per (record, operation) and write them."""
        data = self.env.cr.precommit.data.get('activity_audit')
        if not data or not data.get('events'):
            return
        events, data['events'] = data['events'], []
        groups = {}
        for e in events:
            groups.setdefault((e['model'], e['id']), []).append(e)
        batches = {'create': {}, 'write': {}, 'unlink': {}}

        def put(op, model, rid, name, lines):
            b = batches[op].setdefault(model, {'ids': [], 'names': {}, 'lines': {}})
            b['ids'].append(rid)
            b['names'][rid] = name
            b['lines'][rid] = lines

        for (model, rid), evs in groups.items():
            name = next((e['name'] for e in reversed(evs) if e['name']), None)
            created = any(e['op'] == 'create' for e in evs)
            if created:
                put('create', model, rid, name, [])
            lines = self._merge_lines([l for e in evs if e['op'] == 'write' for l in e['lines']])
            if created:      # edits made in the same save as the creation are part of it
                lines = []
            elif lines and self._is_confirm_after_create(model, rid, lines):
                lines = []   # created and confirmed by the same person within seconds: one entry
            if lines:
                put('write', model, rid, name, lines)
            for e in evs:
                if e['op'] == 'unlink':
                    put('unlink', model, rid, name, e['lines'])
        for op in ('create', 'write', 'unlink'):
            for model, b in batches[op].items():
                self._record(op, model, b['ids'], b['names'], b['lines'],
                             summary='Created' if op == 'create' else None)
        self.env.flush_all()

    @api.model
    def _record_event(self, operation, user=None, login=None):
        """Auth events (login / logout / login_failed)."""
        info = self._get_request_info()
        log_env = self.with_context(audit_skip=True).sudo()
        users = log_env.env['res.users']
        if user is None and login:
            user = users.search([('login', '=', login)], limit=1)
        if not user:
            user = users.browse(info['uid'] or self.env.uid).exists()
        info.pop('uid')
        return log_env.create(dict(
            info,
            event_id=str(uuid.uuid4()),
            operation=operation,
            user_id=user.id or False,
            user_login=(user.login or login or '')[:200] or False,
            model_name='res.users',
            res_id=user.id or 0,
            record_name=(user.login or login or '')[:200] or False,
            company_id=user.company_id.id or False,
        ))

    @api.model
    def action_open_history(self, model_name, res_ids):
        return {
            'type': 'ir.actions.act_window',
            'name': _('Audit History'),
            'res_model': 'audit.log',
            'view_mode': 'list,form',
            'domain': [('model_name', '=', model_name), ('res_id', 'in', res_ids)],
        }

    @api.model
    def _cron_purge(self):
        days = int(self.env['ir.config_parameter'].sudo().get_param('activity_audit.retention_days', 0) or 0)
        if days <= 0:
            return
        limit = fields.Datetime.now() - timedelta(days=days)
        self.sudo().with_context(audit_purge=True, audit_skip=True).search(
            [('timestamp', '<', limit)], limit=50000).unlink()

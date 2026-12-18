import hashlib
import re
import logging
import uuid
from datetime import timedelta

from odoo import _, api, fields, models, tools
from odoo.exceptions import UserError
from odoo.http import request

from .audit_rule import SYSTEM_CREATE_FIELDS, SYSTEM_DEPENDENCIES, SYSTEM_RECORD_FIELDS

_logger = logging.getLogger(__name__)

# changes with every delivery of this module, so the server log shows which code is really running
AUDIT_BUILD = '2026-12-14-h'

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
    headline = fields.Char(compute='_compute_headline', string='What happened')

    _sql_constraints = [('event_id_uniq', 'unique(event_id)', 'Event ID must be unique.')]

    def init(self):
        tools.create_index(self._cr, 'audit_log_model_res_idx', self._table, ['model_name', 'res_id'])
        tools.create_index(self._cr, 'audit_log_user_ts_idx', self._table, ['user_id', 'timestamp'])

    @api.depends('operation', 'user_id', 'user_login', 'model_id', 'model_name', 'record_name',
                 'res_id', 'summary', 'line_ids.field_name', 'line_ids.old_value', 'line_ids.new_value')
    def _compute_headline(self):
        """One plain sentence: who did what to which record."""
        module_verbs = {'module_install': _('installed'), 'module_upgrade': _('upgraded'),
                        'module_uninstall': _('uninstalled')}
        for log in self:
            who = log.user_id.name or log.user_login or _('Unknown user')
            op = log.operation
            what = log.model_id.name or log.model_name or ''
            rec = log.record_name or ('#%s' % log.res_id)
            if op in ('create', 'write') and not log.res_id and log.summary:
                text = '%s: %s' % (who, log.summary)          # one entry for a whole batch
            elif op == 'create':
                text = _('%(who)s created %(what)s %(rec)s', who=who, what=what, rec=rec)
            elif op == 'unlink':
                text = _('%(who)s deleted %(what)s %(rec)s', who=who, what=what, rec=rec)
            elif op == 'write':
                state = log.line_ids.filtered(lambda l: l.field_name == 'state')[:1]
                done = log.line_ids.filtered(lambda l: l.field_name == 'date_done' and not l.old_value)[:1]
                computed = log.line_ids.filtered(lambda l: l.field_name == 'compute_date')[:1]
                if computed:
                    text = _('%(who)s computed %(what)s %(rec)s', who=who, what=what, rec=rec)
                    if state:
                        text += _(' (status: %(old)s → %(new)s)',
                                  old=state.old_value or _('(empty)'), new=state.new_value or _('(empty)'))
                elif state:
                    text = _('%(who)s changed the status of %(what)s %(rec)s: %(old)s → %(new)s',
                             who=who, what=what, rec=rec,
                             old=state.old_value or _('(empty)'), new=state.new_value or _('(empty)'))
                elif done:
                    text = _('%(who)s validated %(what)s %(rec)s', who=who, what=what, rec=rec)
                else:
                    text = _('%(who)s updated %(what)s %(rec)s', who=who, what=what, rec=rec)
            elif op in module_verbs:
                text = _('%(who)s %(verb)s module %(rec)s', who=who, verb=module_verbs[op], rec=rec)
            elif op == 'login':
                text = _('%s logged in', who)
            elif op == 'logout':
                text = _('%s logged out', who)
            elif op == 'login_failed':
                text = _('Failed login attempt for %s', log.user_login or who)
            else:
                text = '%s: %s' % (op, who)
            log.headline = text

    # ------------------------------------------------------ popup / navigation
    def action_open_details(self):
        """Row click: the clear, one-screen detail popup."""
        self.ensure_one()
        view = self.env.ref('activity_audit.audit_log_view_form_popup')
        return {
            'type': 'ir.actions.act_window',
            'name': _('Audit Log Details'),
            'res_model': 'audit.log',
            'res_id': self.id,
            'views': [(view.id, 'form')],
            'target': 'new',
            'context': {'dialog_size': 'large'},
        }

    def action_open_record(self):
        """Open the audited document itself, if it still exists."""
        self.ensure_one()
        if self.model_name not in self.env:
            raise UserError(_("This kind of record is no longer available."))
        if not self.env[self.model_name].browse(self.res_id).exists():
            raise UserError(_("This record no longer exists. It may have been deleted."))
        return {
            'type': 'ir.actions.act_window',
            'res_model': self.model_name,
            'res_id': self.res_id,
            'views': [(False, 'form')],
            'target': 'current',
        }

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
            ids = sorted(value)
            comodel = self.env[field.comodel_name].sudo().with_context(audit_skip=True)
            names = {r.id: r.display_name for r in comodel.browse(ids[:50]).exists()}
            return ', '.join(names.get(i) or '#%s' % i for i in ids[:50])[:10000]
        if t == 'selection':
            return str(dict(field._description_selection(self.env)).get(value, value))
        if t == 'datetime':
            # Odoo stores UTC; show the time the way the person doing the action saw it,
            # so it matches the entry's own timestamp
            dt = fields.Datetime.to_datetime(value)
            if dt:
                return fields.Datetime.context_timestamp(self, dt).strftime('%Y-%m-%d %H:%M:%S')
        return str(value)[:10000]

    @api.model
    def _pretty(self, field_type, value):
        """Display form of a stored value: no technical ids, Yes/No for booleans."""
        value = value or ''
        if field_type == 'boolean':
            return {'True': _('Yes'), 'False': _('No')}.get(value, value)
        return re.sub(r' \(id \d+\)$', '', value)

    def _register_hook(self):
        super()._register_hook()
        _logger.info("activity_audit: code loaded, build %s", AUDIT_BUILD)

    @api.model
    def _readable_summary(self, entry):
        """'Status: Quotation → Sales Order; Quantity: 1 → 2' instead of raw field names."""
        def short(v):
            v = (v or '').replace('\n', ' ')
            return v if len(v) <= 40 else v[:37] + '...'
        ordered = sorted(entry, key=lambda l: l['field_name'] != 'state')     # status first
        parts = []
        for l in ordered[:3]:
            ftype = l.get('field_type')
            label = l['field_label'] or l['field_name']
            old, new = short(self._pretty(ftype, l['old_value'])), short(self._pretty(ftype, l['new_value']))
            if l.get('field_type') == 'child':
                parts.append('%s: %s' % (label, new or old))
            elif old and new:
                parts.append('%s: %s → %s' % (label, old, new))
            elif new:
                parts.append('%s: %s' % (label, new))
            else:
                parts.append('%s cleared' % label)
        if len(ordered) > 3:
            parts.append('+%d more' % (len(ordered) - 3))
        return '; '.join(parts)[:250]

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
                summary=summary or self._readable_summary(entry) or False,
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
        out, seen = [], set()
        for l in merged.values():
            if l['old_value'] == l['new_value']:
                continue
            # two fields with the same label and the same change read as a duplicate: show it once
            # compare what people read: no "(id 3)", spaces and capitals don't matter
            # ("Male" in a selection field and "Male (id 3)" in a many2one field are the same change)
            norm = lambda v: ' '.join(self._pretty('', v).split()).casefold()
            key = (norm(l['field_label']), norm(l['old_value']), norm(l['new_value']))
            if key not in seen:
                seen.add(key)
                out.append(l)
        return out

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
        if 'state' not in names or 'compute_date' in names or model not in self.env:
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
    def _system_generated_ids(self, model, ids, mapping=None):
        """ids of records Odoo created as a side effect of something else: one of the fields
        listed for the model in `mapping` (default SYSTEM_RECORD_FIELDS) is set."""
        mapping = SYSTEM_RECORD_FIELDS if mapping is None else mapping
        if model not in self.env:
            return set()
        Model = self.env[model]
        fnames = [f for f in mapping.get(model, ()) if f in Model._fields]
        if not fnames:
            return set()
        records = Model.sudo().with_context(audit_skip=True).browse(ids).exists()
        return {r.id for r in records if any(r[f] for f in fnames)}

    @api.model
    def _drop_system_events(self, events):
        """Remove what Odoo did by itself, so one click leaves the entries of the record the person
        worked on and not the dozen things Odoo created or updated because of it."""
        icp = self.env['ir.config_parameter'].sudo()
        # optional: ignore everything done by scheduled jobs / scripts (no person, no web request)
        if (icp.get_param('activity_audit.hide_system_jobs', 'False') == 'True'
                and self._get_request_info()['source'] == 'system'):
            return []
        if icp.get_param('activity_audit.hide_system_noise', 'True') != 'True':
            return events
        skip_all, skip_create = set(), set()
        whole, creates = {}, {}
        created = {(e['model'], e['id']) for e in events if e['op'] == 'create'}
        for e in events:
            if e['op'] == 'unlink':
                continue
            if e['model'] in SYSTEM_RECORD_FIELDS:
                whole.setdefault(e['model'], set()).add(e['id'])
            if e['op'] == 'create' and e['model'] in SYSTEM_CREATE_FIELDS:
                creates.setdefault(e['model'], set()).add(e['id'])
        for m, ids in whole.items():
            skip_all |= {(m, i) for i in self._system_generated_ids(m, list(ids))}
        for m, ids in creates.items():
            skip_create |= {(m, i) for i in self._system_generated_ids(m, list(ids), SYSTEM_CREATE_FIELDS)}
        # dependencies created in the same save as the record that needs them
        for e in events:
            fnames = SYSTEM_DEPENDENCIES.get(e['model'])
            if e['op'] == 'unlink' or not fnames or e['model'] not in self.env:
                continue
            rec = self.env[e['model']].sudo().with_context(audit_skip=True).browse(e['id']).exists()
            for f in fnames:
                if f in rec._fields and rec[f] and (rec._fields[f].comodel_name, rec[f].id) in created:
                    skip_all.add((rec._fields[f].comodel_name, rec[f].id))
        if not (skip_all or skip_create):
            return events
        return [e for e in events
                if (e['model'], e['id']) not in skip_all
                and not (e['op'] == 'create' and (e['model'], e['id']) in skip_create)]

    @api.model
    def _flush_events(self):
        """Runs at the end of the transaction: collapse the buffered events to one entry
        per (record, operation) and write them."""
        data = self.env.cr.precommit.data.get('activity_audit')
        if not data or not data.get('events'):
            return
        events, data['events'] = data['events'], []
        events = self._drop_system_events(events)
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
        threshold = int(self.env['ir.config_parameter'].sudo().get_param(
            'activity_audit.batch_threshold', 5) or 0)
        for op in ('create', 'write', 'unlink'):
            for model, b in batches[op].items():
                if op != 'unlink' and threshold and len(b['ids']) >= threshold:
                    self._record_batch(op, model, b)       # e.g. 100 payslips from one batch = 1 entry
                else:
                    self._record(op, model, b['ids'], b['names'], b['lines'],
                                 summary='Created' if op == 'create' else None)
        self.env.flush_all()

    @api.model
    def _record_batch(self, operation, model_name, batch, max_listed=200):
        """One entry for many records created / updated by a single action. The entry lists the
        records (up to max_listed) and, for updates, the field changes they have in common."""
        ids, names, lines = batch['ids'], batch['names'], batch['lines']
        label = self.env['ir.model']._get(model_name).name or model_name
        n = len(ids)
        agg = {}
        for rid in ids:
            for l in lines.get(rid) or []:
                agg.setdefault((l['field_name'], l['field_label'], l['field_type']), set()).add(
                    (l['old_value'], l['new_value']))
        entry, uniform = [], []
        for (fname, flabel, ftype), pairs in sorted(agg.items(), key=lambda kv: kv[0][0] != 'state'):
            if len(pairs) == 1:
                old, new = next(iter(pairs))
                line = dict(field_name=fname, field_label=flabel, field_type=ftype,
                            old_value=old, new_value=new)
                uniform.append(line)
            else:
                line = dict(field_name=fname, field_label=flabel, field_type=ftype,
                            old_value=_('(varies)'), new_value=_('(varies)'))
            entry.append(line)
        verb = _('Created record') if operation == 'create' else _('Updated record')
        for rid in ids[:max_listed]:
            entry.append(dict(field_name='record', field_label=verb, field_type='child',
                              old_value=False, new_value=names.get(rid) or '#%s' % rid))
        if n > max_listed:
            entry.append(dict(field_name='record', field_label=verb, field_type='child',
                              old_value=False, new_value=_('... and %d more', n - max_listed)))
        fnames = {k[0] for k in agg}
        if operation == 'create':
            summary = _('Created %(n)d %(label)s records', n=n, label=label)
        elif 'compute_date' in fnames:
            summary = _('Computed %(n)d %(label)s records', n=n, label=label)
        elif 'date_done' in fnames:
            summary = _('Validated %(n)d %(label)s records', n=n, label=label)
        else:
            summary = _('Updated %(n)d %(label)s records', n=n, label=label)
        detail = self._readable_summary(uniform)
        if detail:
            summary = '%s; %s' % (summary, detail)
        return self._record(operation, model_name, [0], {0: _('%(n)d %(label)s records', n=n, label=label)},
                            {0: entry}, summary=summary[:250])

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

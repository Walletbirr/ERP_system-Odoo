import re

from odoo import api, models

MAGIC = {'id', 'create_uid', 'create_date', 'write_uid', 'write_date', '__last_update', 'display_name',
         # Odoo-internal bookkeeping, not user actions
         'is_manually_modified', 'message_main_attachment_id'}
SENSITIVE = ('password', 'passwd', 'secret', 'token', 'api_key', 'apikey')
NEVER_AUDIT = {
    # pure technical noise: audited would flood the log and add no value
    'bus.bus', 'bus.presence', 'ir.logging', 'res.users.log', 'res.device.log', 'ir.cron.progress',
    'ir.cron.trigger', 'ir.attachment', 'ir.model.data', 'ir.translation', 'ir.http',
    'mail.message', 'mail.notification', 'mail.followers', 'mail.tracking.value', 'mail.mail',
    'mail.message.reaction', 'mail.guest', 'discuss.channel.member', 'iap.account',
    # module install/upgrade/uninstall are logged as explicit events instead
    'ir.module.module',
}


class Base(models.AbstractModel):
    _inherit = 'base'

    # ------------------------------------------------------------ helpers
    def _audit_rule(self):
        """Rule data dict if this model is audited, else False. Must stay cheap:
        it runs on every create/write/unlink in the system."""
        if self.env.context.get('audit_skip') or self._transient:
            return False
        name = self._name
        if name.startswith('audit.') or name in NEVER_AUDIT:
            return False
        pool = self.pool
        if not pool.ready or 'audit.rule' not in pool:
            return False
        return self.env['audit.rule']._get_rule_data(name)

    def _audit_split_fields(self, names, rule):
        """-> (tracked: [fname] read & diffed, special: {fname: placeholder text})"""
        tracked, special = [], {}
        for n in names:
            f = self._fields.get(n)
            if f is None or n in MAGIC or n in rule['excluded']:
                continue
            if any(s in n.lower() for s in SENSITIVE):
                special[n] = '***'
                continue
            # A stored computed field is Odoo's own arithmetic (a customer's Total Invoiced, a balance)
            # unless it is editable on screen (readonly=False: the quantity or price of an order line).
            # Only the editable ones are something a person did.
            if not f.store or f.type == 'one2many' or (f.compute and f.readonly):
                continue
            if f.type == 'binary':
                special[n] = '<binary data>'
                continue
            tracked.append(n)
        return tracked, special

    def _audit_snapshot(self, fnames):
        if not fnames or not self:
            return {}
        rows = self.sudo().with_context(audit_skip=True).read(fnames, load='_classic_read')
        return {row['id']: row for row in rows}

    def _audit_display(self):
        """The record's name; models without a proper name show as 'some.model,15', so say 'Model #15'."""
        name = self.display_name or ''
        if re.fullmatch(r'[\w.]+,\d+', name):
            return '%s #%s' % (self._description or self._name, self.id)
        return name

    def _audit_names(self):
        return {r.id: r._audit_display() for r in self.sudo().with_context(audit_skip=True)}

    def _audit_lines(self, tracked, special, old, new, mode='write'):
        fmt = self.env['audit.log']._fmt
        result = {}
        for rid in self.ids:
            o, n, lines = old.get(rid, {}), new.get(rid, {}), []
            for name in tracked:
                f = self._fields[name]
                ov, nv = o.get(name), n.get(name)
                if mode == 'create' and not nv:
                    continue
                if mode == 'unlink' and not ov:
                    continue
                ovs, nvs = fmt(f, ov), fmt(f, nv)
                if ovs != nvs:
                    lines.append(self._audit_line(f, ovs, nvs))
            if mode != 'unlink':
                for name, text in special.items():
                    lines.append(self._audit_line(self._fields[name], '', text))
            result[rid] = lines
        return result

    def _audit_line(self, field, old, new):
        return {
            'field_name': field.name,
            'field_label': field.string,
            'field_type': field.type,
            'old_value': old,
            'new_value': new,
        }

    # ---------------------------------------------------- parent / child
    def _audit_tx(self):
        """Per-transaction bookkeeping (cleared by Odoo on commit/rollback)."""
        data = self.env.cr.precommit.data
        return data.setdefault('activity_audit', {
            'creating': {}, 'new': {}, 'deleting': {}, 'events': [], 'registered': False})

    def _audit_parent_info(self):
        """(parent_field, parent_model, parent_rule) if this model's records are lines of an
        audited parent document, else False."""
        fname = self.env['audit.rule']._get_parent_field(self._name)
        if not fname or fname not in self._fields:
            return False
        pmodel = self._fields[fname].comodel_name
        prule = self.env[pmodel]._audit_rule()
        if not prule or not prule['write']:
            return False
        return fname, pmodel, prule

    def _audit_child_collect(self, parent, kind, lines=None):
        """-> {parent_id: [line dicts]} describing what happened to these child records."""
        fname, pmodel, _prule = parent
        tx = self._audit_tx()
        if tx['creating'].get(pmodel):           # parent is being created right now
            return {}
        skip_new = tx['new'].get(pmodel, ())
        deleting = tx['deleting'].get(pmodel, ())
        by_parent = {}
        for rec in self.sudo().with_context(audit_skip=True):
            pid = rec[fname].id
            if not pid or pid in skip_new or pid in deleting:
                continue
            child = rec._audit_display()
            prefix = (rec[fname].display_name or '') + ' - '       # "S00126 - [code] Product" -> "[code] Product"
            if len(prefix) > 3 and child.startswith(prefix):
                child = child[len(prefix):]
            if kind == 'added':
                entries = [self._audit_child_line('Line added', '', child)]
            elif kind == 'removed':
                entries = [self._audit_child_line('Line removed', child, '')]
            else:
                entries = [
                    dict(l, field_label='%s > %s' % (child, l['field_label']),
                         field_name='%s.%s' % (self._name, l['field_name']))
                    for l in (lines or {}).get(rec.id, [])]
            if entries:
                by_parent.setdefault(pid, []).extend(entries)
        return by_parent

    def _audit_child_line(self, label, old, new):
        return {'field_name': self._name, 'field_label': label, 'field_type': 'child',
                'old_value': old, 'new_value': new}

    def _audit_emit(self, op, model, ids, names=None, lines=None):
        """Buffer events; they are merged and written once, at the end of the transaction,
        so one save / import / click gives ONE entry per record."""
        tx = self._audit_tx()
        for rid in ids:
            tx['events'].append({
                'op': op, 'model': model, 'id': rid,
                'name': (names or {}).get(rid), 'lines': list((lines or {}).get(rid) or [])})
        if not tx['registered']:
            tx['registered'] = True
            env = self.env
            self.env.cr.precommit.add(lambda: env['audit.log']._flush_events())

    def _audit_child_flush(self, parent, by_parent):
        if not by_parent:
            return
        pmodel = parent[1]
        pids = list(by_parent)
        names = self.env[pmodel].browse(pids)._audit_names()
        self._audit_emit('write', pmodel, pids, names, by_parent)

    # -------------------------------------------------------------- hooks
    @api.model_create_multi
    def create(self, vals_list):
        rule = self._audit_rule()
        if not rule:
            return super().create(vals_list)
        tx = self._audit_tx()
        creating = tx['creating']
        creating[self._name] = creating.get(self._name, 0) + 1
        try:
            records = super().create(vals_list)
        finally:
            creating[self._name] -= 1
        if records:
            tx['new'].setdefault(self._name, set()).update(records.ids)
            if rule['create']:
                parent = records._audit_parent_info()
                if parent:      # a line added to an existing document
                    records._audit_child_flush(parent, records._audit_child_collect(parent, 'added'))
                else:           # a document: ONE short entry, no field detail
                    records._audit_emit('create', records._name, records.ids, records._audit_names())
        return records

    def write(self, vals):
        rule = self._audit_rule()
        if not rule or not rule['write'] or not self:
            return super().write(vals)
        tracked, special = self._audit_split_fields(vals.keys(), rule)
        old = self._audit_snapshot(tracked)
        res = super().write(vals)
        new = self._audit_snapshot(tracked)
        lines = self._audit_lines(tracked, special, old, new)
        parent = self._audit_parent_info()
        if parent:              # edit of a line -> logged on its document
            self._audit_child_flush(parent, self._audit_child_collect(parent, 'changed', lines))
        else:
            ids = [rid for rid, l in lines.items() if l]      # skip no-op writes
            if ids:
                self._audit_emit('write', self._name, ids, self._audit_names(), lines)
        return res

    def unlink(self):
        rule = self._audit_rule()
        if not rule or not self:
            return super().unlink()
        self._audit_tx()['deleting'].setdefault(self._name, set()).update(self.ids)
        if not rule['unlink']:
            return super().unlink()
        parent = self._audit_parent_info()
        if parent:              # a line removed from a document
            by_parent = self._audit_child_collect(parent, 'removed')
            res = super().unlink()
            self._audit_child_flush(parent, by_parent)
            return res
        # a document: keep a full snapshot of what is being deleted
        tracked, _unused = self._audit_split_fields(self._fields.keys(), rule)
        old = self._audit_snapshot(tracked)
        names = self._audit_names()
        ids, model = self.ids, self._name
        lines = self._audit_lines(tracked, {}, old, {}, mode='unlink')
        res = super().unlink()
        self._audit_emit('unlink', model, ids, names, lines)
        return res

    def read(self, fields=None, load='_classic_read'):
        res = super().read(fields, load=load)
        if len(self) == 1:                           # form open, not list/internal bulk reads
            rule = self._audit_rule()
            if rule and rule['read']:
                self.env['audit.log']._record('read', self._name, self.ids, self._audit_names())
        return res

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestAudit(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for model in ('res.partner', 'res.partner.bank'):
            rule = cls.env['audit.rule'].create({'model_id': cls.env['ir.model']._get(model).id})
            rule.action_subscribe()
        cls.Log = cls.env['audit.log']

    def setUp(self):
        super().setUp()
        # the batch rule is tested on its own below; keep the other tests per-record
        self.env['ir.config_parameter'].sudo().set_param('activity_audit.batch_threshold', '0')

    def _end_of_transaction(self):
        self.env.cr.precommit.run()      # what Odoo does at commit: writes the buffered entries

    def _logs(self, partner, op=None):
        domain = [('model_name', '=', 'res.partner'), ('res_id', '=', partner.id)]
        if op:
            domain.append(('operation', '=', op))
        return self.Log.search(domain)

    def test_create_is_one_short_entry(self):
        p = self.env['res.partner'].create({
            'name': 'Audit Test', 'bank_ids': [(0, 0, {'acc_number': '111'})]})
        p.write({'comment': 'written in the same save'})
        self._end_of_transaction()
        self.assertEqual(len(self._logs(p)), 1)                 # ONE entry for the whole save
        create = self._logs(p, 'create')
        self.assertEqual(len(create), 1)
        self.assertFalse(create.line_ids)                       # no detail on creation
        self.assertFalse(self.Log.search([('model_name', '=', 'res.partner.bank')]))

    def test_edits_and_lines_are_logged_on_the_document(self):
        p = self.env['res.partner'].create({'name': 'Audit Test'})
        self._end_of_transaction()

        p.write({'name': 'Audit Test 2'})
        p.write({'name': 'Audit Test 3'})                       # two writes, one save
        self._end_of_transaction()
        log = self._logs(p, 'write')
        self.assertEqual(len(log), 1)
        line = log.line_ids
        self.assertEqual((line.field_name, line.old_value, line.new_value),
                         ('name', 'Audit Test', 'Audit Test 3'))

        p.write({'name': 'Audit Test 3'})                       # no-op: nothing logged
        self._end_of_transaction()
        self.assertEqual(len(self._logs(p, 'write')), 1)

        p.write({'bank_ids': [(0, 0, {'acc_number': '222'})]})  # line added later
        self._end_of_transaction()
        p.bank_ids.write({'acc_number': '333'})                 # line edited
        self._end_of_transaction()
        p.bank_ids.unlink()                                     # line removed
        self._end_of_transaction()
        labels = ' | '.join(self._logs(p, 'write').mapped('line_ids.field_label'))
        self.assertIn('Line added', labels)
        self.assertIn('Line removed', labels)
        self.assertFalse(self.Log.search([('model_name', '=', 'res.partner.bank')]))

    def test_confirm_right_after_create_is_one_entry(self):
        # status-like change on a record created seconds ago by the same user
        p = self.env['res.partner'].create({'name': 'Quick Confirm'})
        self._end_of_transaction()
        lines = [dict(field_name='state', field_label='Status', field_type='selection',
                      old_value='draft', new_value='sale')]
        self.assertTrue(self.Log._is_confirm_after_create('res.partner', p.id, lines))
        # a different field is a real edit
        lines2 = [dict(field_name='name', field_label='Name', field_type='char',
                       old_value='a', new_value='b')]
        self.assertFalse(self.Log._is_confirm_after_create('res.partner', p.id, lines2))
        # outside the window it is logged
        self.env['ir.config_parameter'].sudo().set_param('activity_audit.merge_confirm_seconds', '0')
        self.assertFalse(self.Log._is_confirm_after_create('res.partner', p.id, lines))

    def test_system_noise_is_hidden_by_default(self):
        icp = self.env['ir.config_parameter'].sudo()
        icp.set_param('activity_audit.audit_all', 'True')
        icp.set_param('activity_audit.hide_system_noise', 'True')
        self.env.registry.clear_cache()
        Rule = self.env['audit.rule']
        self.assertFalse(Rule._get_rule_data('stock.quant'))
        self.assertFalse(Rule._get_rule_data('stock.valuation.layer'))
        data = Rule._get_rule_data('account.move')
        self.assertTrue({'checked', 'posted_before', 'manual_journal_items'} <= data['excluded'])
        self.assertNotIn('state', data['excluded'])             # the Post itself stays visible
        icp.set_param('activity_audit.hide_system_noise', 'False')
        self.env.registry.clear_cache()
        self.assertTrue(Rule._get_rule_data('stock.quant'))

    def test_system_generated_records_are_skipped(self):
        from unittest.mock import patch
        from odoo.addons.activity_audit.models import audit_log as audit_log_mod
        with patch.dict(audit_log_mod.SYSTEM_RECORD_FIELDS, {'res.partner': ('ref',)}):
            auto = self.env['res.partner'].create({'name': 'Generated', 'ref': 'by-odoo'})
            manual = self.env['res.partner'].create({'name': 'By a person'})
            self.assertEqual(self.Log._system_generated_ids('res.partner', [auto.id, manual.id]), {auto.id})
            events = [{'op': 'create', 'model': 'res.partner', 'id': auto.id, 'name': 'x', 'lines': []},
                      {'op': 'create', 'model': 'res.partner', 'id': manual.id, 'name': 'y', 'lines': []}]
            kept = self.Log._drop_system_events(events)
            self.assertEqual([e['id'] for e in kept], [manual.id])

    def test_headline_and_popup(self):
        p = self.env['res.partner'].create({'name': 'Headline Test'})
        self._end_of_transaction()
        log = self._logs(p, 'create')
        self.assertIn('created', log.headline)
        self.assertIn('Headline Test', log.headline)
        action = log.action_open_details()
        self.assertEqual((action['target'], action['res_id']), ('new', log.id))
        self.assertEqual(log.action_open_record()['res_id'], p.id)
        pid = p.id
        p.unlink()
        self._end_of_transaction()
        with self.assertRaises(UserError):
            log.action_open_record()

    def test_only_editable_computed_fields_are_tracked(self):
        rule = {'excluded': frozenset()}
        # Odoo's own arithmetic (stored, computed, read-only) is not something a person did
        tracked, _s = self.env['res.partner']._audit_split_fields(['commercial_partner_id', 'name'], rule)
        self.assertNotIn('commercial_partner_id', tracked)
        self.assertIn('name', tracked)
        # a stored computed field the user can edit on screen (like quantity / price) is tracked
        found = None
        for mname in self.env.registry:
            for fname, f in self.env[mname]._fields.items():
                if f.store and f.compute and not f.readonly and f.type in ('float', 'char', 'integer'):
                    found = (mname, fname)
                    break
            if found:
                break
        if found:
            tracked, _s = self.env[found[0]]._audit_split_fields([found[1]], rule)
            self.assertEqual(tracked, [found[1]])

    def test_nameless_records_get_a_readable_name(self):
        partner = self.env['res.partner'].create({'name': 'Named'})
        self.assertEqual(partner._audit_display(), 'Named')

    def test_readable_summary_and_status_headline(self):
        status = dict(field_name='state', field_label='Status', field_type='selection',
                      old_value='Quotation', new_value='Sales Order')
        date = dict(field_name='date_order', field_label='Order Date', field_type='datetime',
                    old_value='a', new_value='b')
        self.assertTrue(self.Log._readable_summary([date, status]).startswith(
            'Status: Quotation → Sales Order'))
        p = self.env['res.partner'].create({'name': 'Status Test'})
        log = self.Log._record('write', 'res.partner', [p.id], {p.id: 'Status Test'}, {p.id: [status]})
        self.assertIn('changed the status', log.headline)
        self.assertIn('Quotation → Sales Order', log.headline)

    def test_dependencies_and_create_only_filters(self):
        from unittest.mock import patch
        from odoo.addons.activity_audit.models import audit_log as m
        Partner = self.env['res.partner']
        parent = Partner.create({'name': 'Needed by child'})
        child = Partner.create({'name': 'Child', 'parent_id': parent.id})
        def ev(op, rec):
            return {'op': op, 'model': 'res.partner', 'id': rec.id, 'name': rec.name, 'lines': []}
        with patch.dict(m.SYSTEM_DEPENDENCIES, {'res.partner': ('parent_id',)}):
            kept = self.Log._drop_system_events([ev('create', parent), ev('create', child)])
            self.assertEqual([e['id'] for e in kept], [child.id])        # created together: parent hidden
            kept = self.Log._drop_system_events([ev('create', child)])
            self.assertEqual([e['id'] for e in kept], [child.id])        # parent already existed: untouched
        auto = Partner.create({'name': 'Auto', 'ref': 'x'})
        with patch.dict(m.SYSTEM_CREATE_FIELDS, {'res.partner': ('ref',)}):
            kept = self.Log._drop_system_events([ev('create', auto), ev('write', auto)])
            self.assertEqual([e['op'] for e in kept], ['write'])         # creation hidden, later edits kept

    def test_module_event_names_the_module(self):
        module = self.env['ir.module.module'].search([('name', '=', 'base')], limit=1)
        module._audit_module_event('module_upgrade')
        log = self.Log.search([('operation', '=', 'module_upgrade'), ('record_name', '=', 'base')],
                              limit=1, order='id desc')
        self.assertIn('Upgraded module', log.summary)
        self.assertIn('(base)', log.summary)
        self.assertIn('upgraded module base', log.headline)

    def test_delivery_lines_belong_to_the_picking(self):
        if 'stock.move' not in self.env:
            self.skipTest('stock not installed')
        Rule = self.env['audit.rule']
        self.assertEqual(Rule._get_parent_field('stock.move'), 'picking_id')
        self.assertEqual(Rule._get_parent_field('stock.move.line'), 'picking_id')
        for model in ('stock.move', 'stock.move.line'):
            self.assertIn('picked', Rule._get_rule_data(model)['excluded'])

    def test_a_batch_is_one_entry(self):
        self.env['ir.config_parameter'].sudo().set_param('activity_audit.batch_threshold', '3')
        partners = self.env['res.partner'].create([{'name': 'Batch %d' % i} for i in range(5)])
        self._end_of_transaction()
        batch = self.Log.search([('model_name', '=', 'res.partner'), ('res_id', '=', 0),
                                 ('operation', '=', 'create')], order='id desc', limit=1)
        self.assertIn('Created 5', batch.summary)
        self.assertEqual(len(batch.line_ids), 5)                          # the records are listed
        self.assertFalse(self._logs(partners[0]))                         # no per-record rows
        self.assertIn(': Created 5', batch.headline)
        # an update that is the same for every record keeps its before/after
        partners.write({'ref': 'same ref'})
        self._end_of_transaction()
        upd = self.Log.search([('model_name', '=', 'res.partner'), ('res_id', '=', 0),
                               ('operation', '=', 'write')], order='id desc', limit=1)
        self.assertTrue(upd.line_ids.filtered(lambda l: l.field_name == 'ref'))
        # below the threshold, records stay separate
        self.env['ir.config_parameter'].sudo().set_param('activity_audit.batch_threshold', '10')
        two = self.env['res.partner'].create([{'name': 'A'}, {'name': 'B'}])
        self._end_of_transaction()
        self.assertTrue(self._logs(two[0], 'create'))

    def test_values_are_readable(self):
        # times are shown in the acting user's time zone, so they match the entry's timestamp
        dt_field = self.env['res.partner']._fields['create_date']
        shown = self.Log.with_context(tz='Africa/Addis_Ababa')._fmt(dt_field, '2026-12-09 08:11:42')
        self.assertEqual(shown, '2026-12-09 11:11:42')
        # many2many shows names, not ids
        c1 = self.env['res.partner.category'].create({'name': 'VIP'})
        c2 = self.env['res.partner.category'].create({'name': 'Retail'})
        text = self.Log._fmt(self.env['res.partner']._fields['category_id'], [c1.id, c2.id])
        self.assertIn('VIP', text)
        self.assertIn('Retail', text)
        self.assertNotIn(str(c1.id), text.replace('VIP', ''))
        # no technical ids / True-False in what people read
        self.assertEqual(self.Log._pretty('boolean', 'True'), 'Yes')
        self.assertEqual(self.Log._pretty('many2one', 'Administrator (id 2)'), 'Administrator')

    def test_compute_is_its_own_step(self):
        p = self.env['res.partner'].create({'name': 'Compute Test'})
        self._end_of_transaction()
        lines = [dict(field_name='state', field_label='Status', field_type='selection',
                      old_value='Draft', new_value='Waiting'),
                 dict(field_name='compute_date', field_label='Compute Date', field_type='date',
                      old_value='', new_value='2026-12-09')]
        # never swallowed by the "confirm right after create" merge
        self.assertFalse(self.Log._is_confirm_after_create('res.partner', p.id, lines))
        log = self.Log._record('write', 'res.partner', [p.id], {p.id: 'Compute Test'}, {p.id: lines})
        self.assertIn('computed', log.headline)
        self.assertIn('Draft → Waiting', log.headline)
        batch = self.Log._record_batch('write', 'res.partner', {
            'ids': [1, 2], 'names': {1: 'a', 2: 'b'}, 'lines': {1: lines, 2: lines}})
        self.assertTrue(batch.summary.startswith('Computed 2'))

    def test_duplicate_lines_and_ui_flags(self):
        gender = dict(field_name='gender', field_label='Gender', field_type='selection',
                      old_value='', new_value='Male')
        twin = dict(gender, field_name='gender_id', field_type='many2one', new_value='Male (id 3)')  # as on your employees
        name = dict(field_name='name', field_label='Name', field_type='char', old_value='a', new_value='b')
        sloppy = dict(gender, field_name='y_gender', field_label='Gender ', new_value='male')   # trailing space, case
        merged = self.Log._merge_lines([name, gender, twin, sloppy])
        self.assertEqual([l['field_label'] for l in merged], ['Name', 'Gender'])
        # prefix rule: UI switches are not logged
        from unittest.mock import patch
        from odoo.addons.activity_audit.models import audit_rule as r
        icp = self.env['ir.config_parameter'].sudo()
        icp.set_param('activity_audit.audit_all', 'True')
        icp.set_param('activity_audit.hide_system_noise', 'True')
        with patch.dict(r.SYSTEM_FIELD_PREFIXES, {'res.partner.category': ('par',)}):
            self.env.registry.clear_cache()
            self.assertIn('parent_id', self.env['audit.rule']._get_rule_data('res.partner.category')['excluded'])
        self.env.registry.clear_cache()

    def test_profile_documents_are_still_logged(self):
        from odoo.addons.activity_audit.models import audit_rule as r
        prefixes = r.SYSTEM_FIELD_PREFIXES['hr.employee']
        self.assertTrue('profile_step'.startswith(prefixes))
        self.assertTrue('profile_wizard_active'.startswith(prefixes))
        self.assertTrue('locked_personal'.startswith(prefixes))
        self.assertFalse('profile_document_ids'.startswith(prefixes))      # real data

    def test_delete_keeps_snapshot(self):
        p = self.env['res.partner'].create({'name': 'To Delete'})
        self._end_of_transaction()
        pid = p.id
        p.unlink()
        self._end_of_transaction()
        log = self.Log.search([('model_name', '=', 'res.partner'), ('res_id', '=', pid),
                               ('operation', '=', 'unlink')])
        self.assertEqual(len(log), 1)
        self.assertIn('To Delete', log.line_ids.mapped('old_value'))

    def test_users_only_see_their_own_activity(self):
        user = self.env['res.users'].create({
            'name': 'Plain User', 'login': 'plain_audit_user',
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id])]})
        admin = self.env.ref('base.user_admin')
        self.Log._record_event('login', user=user)
        self.Log._record_event('login', user=admin)
        seen = self.Log.with_user(user).search([('operation', '=', 'login')])
        self.assertTrue(seen)
        self.assertEqual(seen.mapped('user_id'), user)                       # only their own
        self.assertIn(admin, self.Log.with_user(admin).search([('operation', '=', 'login')]).mapped('user_id'))

    def test_logs_are_immutable(self):
        p = self.env['res.partner'].create({'name': 'Immutable'})
        self._end_of_transaction()
        log = self._logs(p, 'create')
        with self.assertRaises(UserError):
            log.write({'summary': 'tampered'})
        with self.assertRaises(UserError):
            log.unlink()

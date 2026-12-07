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

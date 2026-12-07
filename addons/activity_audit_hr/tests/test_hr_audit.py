from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestHrAudit(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        group = cls.env.ref('base.group_user')

        def mk_user(login):
            return Users.create({'name': login, 'login': login, 'email': login + '@x.com',
                                 'groups_id': [(6, 0, [group.id])]})

        cls.boss, cls.lead, cls.worker, cls.other, cls.loner = (
            mk_user(n) for n in ('boss', 'lead', 'worker', 'other', 'loner'))
        Dept, Emp = cls.env['hr.department'], cls.env['hr.employee']
        cls.d_top = Dept.create({'name': 'Finance'})
        cls.d_sub = Dept.create({'name': 'Accounting', 'parent_id': cls.d_top.id})
        cls.d_oth = Dept.create({'name': 'Sales'})
        cls.job = cls.env['hr.job'].create({'name': 'Accountant'})

        def mk_emp(user, dept, job=False):
            return Emp.create({'name': user.name, 'user_id': user.id,
                               'department_id': dept.id, 'job_id': job.id if job else False})

        cls.e_boss = mk_emp(cls.boss, cls.d_top)
        cls.e_lead = mk_emp(cls.lead, cls.d_sub)
        cls.e_worker = mk_emp(cls.worker, cls.d_sub, cls.job)
        cls.e_other = mk_emp(cls.other, cls.d_oth)
        cls.d_top.manager_id = cls.e_boss
        cls.d_sub.manager_id = cls.e_lead
        cls.d_oth.manager_id = cls.e_other

    def _log(self, user):
        return self.env['audit.log']._record_event('login', user=user)

    def test_stamp(self):
        log = self._log(self.worker)
        self.assertEqual(log.department_id, self.d_sub)
        self.assertEqual(log.department_name, 'Finance / Accounting')
        self.assertEqual(log.job_name, 'Accountant')
        self.assertEqual(log.employee_id, self.e_worker)
        self.assertEqual(log.manager_user_ids, self.lead | self.boss)

    def test_stamp_is_a_snapshot(self):
        log = self._log(self.worker)
        self.e_worker.department_id = self.d_oth
        self.assertEqual(log.department_name, 'Finance / Accounting')

    def test_user_without_employee(self):
        log = self._log(self.loner)
        self.assertFalse(log.department_id)
        self.assertFalse(log.manager_user_ids)

    def test_visibility(self):
        logs = {u: self._log(u) for u in (self.boss, self.lead, self.worker, self.other, self.loner)}
        self.env.flush_all()

        def seen(user):
            return self.env['audit.log'].with_user(user).search([('id', 'in', [l.id for l in logs.values()])])

        self.assertEqual(seen(self.worker), logs[self.worker])
        self.assertEqual(seen(self.lead), logs[self.lead] | logs[self.worker])
        self.assertEqual(seen(self.boss), logs[self.boss] | logs[self.lead] | logs[self.worker])
        self.assertEqual(seen(self.other), logs[self.other])
        self.assertEqual(seen(self.loner), logs[self.loner])

# -*- coding: utf-8 -*-
"""Deleting linked tasks, and who can read a link."""
from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests.common import new_test_user, tagged

from .test_scheduling import SchedulingCase, d


@tagged("post_install", "-at_install")
class TestDeleteLinkedTasks(SchedulingCase):

    def _chain(self, project=None):
        a, b, c = (self._task(n, d(day), d(day, 17), **({"project": project} if project else {}))
                   for n, day in (("A", 2), ("B", 3), ("C", 4)))
        self._link(a, b)
        self._link(b, c)
        return a, b, c

    def test_delete_a_task_that_others_wait_for(self):
        a, b, c = self._chain()
        self.project.allow_task_dependencies = True
        self.env.flush_all()
        self.assertEqual(c.state, "04_waiting_normal")
        user = new_test_user(self.env, login="link_user", email="link_user@example.com",
                             groups="base.group_user,project.group_project_user")
        b.with_user(user).unlink()
        self.env.invalidate_all()
        self.assertEqual((a | c).exists(), a | c, "only the deleted task goes")
        self.assertFalse(c.predecessor_ids)
        self.assertFalse(c.depend_on_ids)
        self.assertEqual(c.state, "01_in_progress", "nothing blocks it any more")
        self.assertEqual((c.date_start, c.date_end), (d(4), d(4, 17)), "dates are not moved")
        self.assertFalse(a.as_predecessor_ids)

    def test_delete_the_project(self):
        project = self._project("Linked")
        tasks = self.Task.browse()
        for task in self._chain(project):
            tasks |= task
        project.unlink()
        self.assertFalse(tasks.exists())

    def test_database_cascades(self):
        """Raw deletes (project cascade, SQL) must not hit a restrict either."""
        self.env.flush_all()
        self.env.cr.execute("""
            SELECT a.attname, c.confdeltype FROM pg_constraint c
              JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
             WHERE c.conrelid = 'project_task_predecessor'::regclass AND c.contype = 'f'
               AND a.attname IN ('task_id', 'parent_task_id')""")
        self.assertEqual({name: str(kind).strip("b'") for name, kind in self.env.cr.fetchall()},
                         {"task_id": "c", "parent_task_id": "c"})


@tagged("post_install", "-at_install")
class TestLinkVisibility(SchedulingCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        groups = "base.group_user,project.group_project_user"
        cls.user, cls.member = (
            new_test_user(cls.env, login=login, email=login + "@example.com", groups=groups)
            for login in ("links_user", "links_member"))
        cls.manager = new_test_user(cls.env, login="links_manager", email="links_manager@example.com",
                                    groups="base.group_user,project.group_project_manager")

    def setUp(self):
        super().setUp()
        self.secret = self._project("Secret", privacy_visibility="followers", allow_task_dependencies=True)
        self.secret.message_subscribe(self.member.partner_id.ids)
        self.s1, self.s2 = (self._task(n, d(2), d(2, 17), project=self.secret) for n in ("SECRET-1", "SECRET-2"))
        self.hidden = self._link(self.s1, self.s2) or self.env["project.task.predecessor"].search(
            [("task_id", "=", self.s2.id)])
        self.open = self._project("Open", privacy_visibility="employees", allow_task_dependencies=True)
        self.o1, self.o2 = (self._task(n, d(day), d(day, 17), project=self.open) for n, day in (("O1", 2), ("O2", 3)))

    def _links(self, user):
        return self.env["project.task.predecessor"].with_user(user).search(
            [("task_id", "in", (self.s1 | self.s2 | self.o1 | self.o2).ids)])

    def test_confidential_links(self):
        self.assertFalse(self._links(self.user))
        with self.assertRaises(AccessError):
            self.hidden.with_user(self.user).read(["parent_task_id"])
        self.assertEqual(self._links(self.member), self.hidden)
        self.assertEqual(self._links(self.manager), self.hidden)

    def test_link_to_a_hidden_task(self):
        """One visible end is not enough: the other name would show."""
        cross = self.env["project.task.predecessor"].create(
            {"task_id": self.o2.id, "parent_task_id": self.s1.id, "type": "FS"})
        self.assertNotIn(cross, self._links(self.user))
        with self.assertRaises(AccessError):
            self.env["project.task.predecessor"].with_user(self.user).create(
                {"task_id": self.o2.id, "parent_task_id": self.s2.id, "type": "FS"})
        # a user working on the open project keeps the hidden dependency intact
        link = self.env["project.task.predecessor"].with_user(self.user).create(
            {"task_id": self.o2.id, "parent_task_id": self.o1.id, "type": "FS"})
        self.assertEqual(self.o2.sudo().depend_on_ids, self.s1 | self.o1)
        link.unlink()
        self.env.invalidate_all()
        self.assertEqual(self.o2.sudo().depend_on_ids, self.s1)
        self.assertEqual(self.o2.state, "04_waiting_normal", "still waits for the hidden task")
        self.o2.with_user(self.user).write({"date_start": d(4), "date_end": d(4, 17)})
        self.assertEqual(self.o2.date_start, d(4))

    def test_ordinary_user_can_link_and_drag(self):
        Link = self.env["project.task.predecessor"].with_user(self.user)
        link = Link.create({"task_id": self.o2.id, "parent_task_id": self.o1.id, "type": "FS"})
        self.assertEqual(self._links(self.user), link)
        self.assertEqual(self.o2.depend_on_ids, self.o1)
        self.o1.with_user(self.user).write({"date_start": d(4), "date_end": d(4, 17)})
        self.assertGreaterEqual(self.o2.date_start, self.o1.date_end, "successors are still pushed")
        link.lag_hours = 2
        link.unlink()
        self.assertFalse(self.o2.depend_on_ids)

    def test_assignee_of_single_tasks(self):
        """Not invited to the project but assigned to both tasks: sees the link, like the tasks."""
        (self.s1 | self.s2).write({"user_ids": [Command.set(self.user.ids)]})
        self.assertEqual(self._links(self.user), self.hidden)


@tagged("post_install", "-at_install")
class TestConfidentialProjectData(SchedulingCase):
    """Baselines, resource links, infos, detail plans and the progress window name
    projects and tasks: readable exactly when the project or task is."""

    TASK_MODELS = ("project.task.info", "project.task.resource.link", "project.task.detail.plan")
    MODELS = TASK_MODELS + ("project.baseline", "project.baseline.line")

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        groups = "base.group_user,project.group_project_user"
        cls.user, cls.member, cls.assignee, cls.follower = (
            new_test_user(cls.env, login=login, email=login + "@example.com", groups=groups)
            for login in ("cp_user", "cp_member", "cp_assignee", "cp_follower"))
        cls.manager = new_test_user(cls.env, login="cp_manager", email="cp_manager@example.com",
                                    groups="base.group_user,project.group_project_manager")
        cls.employee = new_test_user(cls.env, login="cp_employee", email="cp_employee@example.com",
                                     groups="base.group_user")
        cls.resource = cls.env["resource.resource"].create({"name": "Crane", "calendar_id": cls.calendar.id})

    def _data(self, privacy):
        project = self._project("%s project" % privacy, privacy_visibility=privacy)
        project.message_unsubscribe(project.message_partner_ids.ids)
        task = self._task("%s task" % privacy, d(2), d(2, 17), project=project)
        task.message_unsubscribe(task.message_partner_ids.ids)
        task.user_ids = [Command.clear()]
        self.env["project.task.resource.link"].create({"task_id": task.id, "resource_id": self.resource.id})
        self.env["project.task.detail.plan"].create(
            {"task_id": task.id, "resource_id": self.resource.id, "date_from": d(2), "date_to": d(2, 17)})
        baseline = self.env["project.baseline"].create({"name": "B", "project_id": project.id})
        baseline.action_save_snapshot()
        self.env.flush_all()
        self.env.invalidate_all()
        return project, task

    def _seen(self, user, project, task):
        domains = dict.fromkeys(self.TASK_MODELS, [("task_id", "=", task.id)])
        domains["project.baseline"] = [("project_id", "=", project.id)]
        domains["project.baseline.line"] = [("baseline_id.project_id", "=", project.id)]
        seen = set()
        for model, domain in domains.items():
            self.assertTrue(self.env[model].search(domain), model)
            if self.env[model].with_user(user).search(domain):
                seen.add(model)
        return seen

    def test_confidential_project(self):
        project, task = self._data("followers")
        project.message_subscribe(self.member.partner_id.ids)
        self.env.invalidate_all()
        self.assertEqual(self._seen(self.user, project, task), set())
        self.assertEqual(self._seen(self.member, project, task), set(self.MODELS))
        self.assertEqual(self._seen(self.manager, project, task), set(self.MODELS))
        link = self.env["project.task.resource.link"].search([("task_id", "=", task.id)])
        info = self.env["project.task.info"].search([("task_id", "=", task.id)], limit=1)
        for record, vals in ((link, {"load_factor": 0.5}), (info, {"end": "hacked"})):
            with self.assertRaises(AccessError):
                record.with_user(self.user).write(vals)

    def test_open_projects_are_unchanged(self):
        for privacy in ("employees", "portal"):
            project, task = self._data(privacy)
            for user in (self.user, self.manager):
                self.assertEqual(self._seen(user, project, task), set(self.MODELS), privacy)

    def test_not_stricter_than_the_task(self):
        """Assigned to, or following, one task of a confidential project."""
        project, task = self._data("followers")
        other = self._task("other", d(3), d(3, 17), project=project)
        self.env["project.task.resource.link"].create({"task_id": other.id, "resource_id": self.resource.id})
        task.user_ids = self.assignee
        task.message_subscribe(self.follower.partner_id.ids)
        self.env.invalidate_all()
        for user in (self.assignee, self.follower):
            self.assertTrue(task.with_user(user).has_access("read"))
            self.assertEqual(self._seen(user, project, task), set(self.TASK_MODELS), "the project itself stays closed")
            self.assertFalse(self.env["project.task.resource.link"].with_user(user).search([("task_id", "=", other.id)]))
            self.assertIn(task.name, self.env["project.task.resource.link"].with_user(user).search(
                [("task_id", "=", task.id)]).name)

    def test_private_task(self):
        private = self.Task.create({"name": "mine", "project_id": False, "user_ids": [Command.set(self.assignee.ids)]})
        private.message_unsubscribe(private.message_partner_ids.ids)
        link = self.env["project.task.resource.link"].create({"task_id": private.id, "resource_id": self.resource.id})
        for user, allowed in ((self.assignee, True), (self.user, False), (self.manager, False)):
            self.assertEqual(private.with_user(user).has_access("read"), allowed)
            self.assertEqual(link.with_user(user).has_access("read"), allowed, user.login)

    def test_resource_link_list_does_not_fail(self):
        """It used to be an AccessError as a whole when one link was confidential."""
        self._data("followers")
        project, task = self._data("employees")
        spec = {"name": {}, "task_id": {"fields": {"display_name": {}}}, "project_id": {"fields": {"display_name": {}}}}
        rows = self.env["project.task.resource.link"].with_user(self.user).web_search_read(
            [("resource_id", "=", self.resource.id)], spec)["records"]
        self.assertEqual([row["task_id"]["display_name"] for row in rows], [task.display_name])
        self.assertNotIn("followers", str(rows))

    def test_task_moved_into_a_confidential_project(self):
        project, task = self._data("employees")
        secret = self._project("Secret", privacy_visibility="followers")
        task.write({"project_id": secret.id})
        self.env.invalidate_all()
        Baseline = self.env["project.baseline"].with_user(self.user).search([("project_id", "=", project.id)])
        self.assertTrue(Baseline)
        self.assertFalse(Baseline.line_ids, "the old snapshot must not show where the task is now")

    def test_ordinary_user_keeps_the_chart(self):
        """Resources, baselines, scheduling and the PDF on an open project, while
        the same resource is booked on a confidential one."""
        self._data("followers")
        project, task = self._data("employees")
        as_user = project.with_user(self.user)
        self.assertEqual([b["line_count"] for b in as_user.get_baselines()], [1])
        fresh = self._task("fresh", d(4), d(4, 17), project=project)
        link = self.env["project.task.resource.link"].with_user(self.user).create(
            {"task_id": fresh.id, "resource_id": self.resource.id})
        link.load_factor = 0.5
        self.assertTrue(fresh.with_user(self.user).info_ids)
        text = str(as_user.check_violations())
        text += str(self.env["report.dobtor_project.gantt_report"].with_user(self.user)._get_report_values(project.ids)["rows_data"])
        self.assertIn("fresh", text)
        self.assertNotIn("followers task", text)

    def test_confidential_bookings_still_block_the_resource(self):
        """Hidden from the user, not from the scheduler."""
        _secret, hidden = self._data("followers")
        project = self._project("Open", privacy_visibility="employees")
        task = self._task("T", d(2), d(2, 17), project=project)
        leaves = self.Task.with_user(self.user).add_leave_level(self.calendar, self.resource, [], task.ids)
        self.assertEqual([leave["date_from"] for leave in leaves], [d(2)])
        self.assertNotIn(hidden.name, str(leaves))

    def test_progress_window(self):
        _project, task = self._data("followers")
        spec = {"task_id": {"fields": {"display_name": {}}}, "project_id": {"fields": {"display_name": {}}}, "progress": {}}
        for user in (self.user, self.employee):
            Wizard = self.env["project.task.progress.report"].with_user(user)
            for call in (
                lambda: Wizard.web_save({"task_id": task.id, "note": "x"}, spec),
                lambda: Wizard.with_context(default_task_id=task.id).create({"note": "x"}).task_id.sudo().name,
                lambda: Wizard.with_context(active_id=task.id).default_get(["task_id", "progress"]),
                lambda: Wizard.onchange({"task_id": task.id}, ["task_id"], spec),
                lambda: Wizard.with_context(default_task_id=task.id).onchange({}, [], spec),
            ):
                with self.assertRaises(AccessError) as caught, self.env.cr.savepoint():
                    call()
                self.assertNotIn(task.name, str(caught.exception))
        _open, visible = self._data("employees")
        Wizard = self.env["project.task.progress.report"].with_user(self.user)
        wizard = Wizard.with_context(active_id=visible.id).create({"note": "half way", "progress": 50})
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            wizard.write({"task_id": task.id})
        self.assertFalse(wizard.with_user(self.member).has_access("read"), "somebody else's window")
        wizard.action_confirm()
        self.assertEqual(visible.progress, 50)

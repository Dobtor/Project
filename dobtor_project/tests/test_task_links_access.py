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

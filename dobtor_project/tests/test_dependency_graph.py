# -*- coding: utf-8 -*-
"""Scheduler graph handling, lag semantics, critical path, permissions.

Calendar (from SchedulingCase): Mon-Fri 08-12 / 13-17 UTC, project tz UTC.
2026-11-02 is a Monday.
"""
import importlib.util
import pathlib

from odoo.tests.common import new_test_user, tagged

from .test_scheduling import SchedulingCase, d


@tagged("post_install", "-at_install")
class TestSchedulerGraph(SchedulingCase):

    def _plan(self):
        self.Task.scheduler_plan(self.project.id)

    def test_diamond_is_not_a_cycle(self):
        """A→B, A→C, B→D, C→D used to flag D as 「偵測到循環依賴」."""
        a = self._task("A", hours=8)
        b = self._task("B", hours=8)
        c = self._task("C", hours=16)
        dd = self._task("D", hours=8)
        for s, t in ((a, b), (a, c), (b, dd), (c, dd)):
            self._link(s, t)
        self._plan()
        for t in (a, b, c, dd):
            self.assertFalse(t.p_loop, t.name)
        self.assertNotIn("loop", {v["type"] for v in self.project.check_violations()})
        self.assertEqual(a.date_start, d(2))
        self.assertEqual((b.date_start, b.date_end), (d(3), d(3, 17)))
        self.assertEqual((c.date_start, c.date_end), (d(3), d(4, 17)))
        # D waits for the LATER of B and C.
        self.assertEqual((dd.date_start, dd.date_end), (d(5), d(5, 17)))

    def test_unequal_paths_propagate_from_the_last_predecessor(self):
        """A→B→E→D and A→C→D, D→F. The long path reaches D one level later
        than the short one; D and everything after it must follow the long
        path (the BFS used to stop at D the second time it was reached)."""
        a, b, e, c, dd, f = (self._task(n, hours=8) for n in "ABECDF")
        for s, t in ((a, b), (b, e), (e, dd), (a, c), (c, dd), (dd, f)):
            self._link(s, t)
        self._plan()
        self.assertEqual(e.date_start, d(4))
        self.assertEqual(dd.date_start, d(5))
        self.assertEqual(f.date_start, d(6))
        self.assertFalse(any(t.p_loop for t in (a, b, e, c, dd, f)))

    def test_critical_path_is_the_longest_chain(self):
        a = self._task("A", hours=8)
        b = self._task("B", hours=8)      # short branch: 1 day of float
        c = self._task("C", hours=16)     # long branch
        dd = self._task("D", hours=8)
        for s, t in ((a, b), (a, c), (b, dd), (c, dd)):
            self._link(s, t)
        self._plan()
        self.assertEqual(
            {t.name for t in (a, b, c, dd) if t.critical_path}, {"A", "C", "D"})

    def test_stale_loop_flag_is_cleared(self):
        a = self._task("A", hours=8)
        b = self._task("B", hours=8)
        self._link(a, b)
        b.write({"p_loop": True})
        self._plan()
        self.assertFalse(b.p_loop)

    def test_topo_order_detects_only_real_cycles(self):
        order, cyclic = self.Task._ap_topo_order(
            [1, 2, 3, 4], {1: [2, 3], 2: [4], 3: [4]})
        self.assertEqual(cyclic, set())
        self.assertEqual(order[0], 1)
        self.assertEqual(order[-1], 4)
        # 1 → 2 → 3 → 1 is a cycle; 4 is only downstream of it.
        order, cyclic = self.Task._ap_topo_order(
            [1, 2, 3, 4, 5], {1: [2], 2: [3], 3: [1, 4], 5: [1]})
        self.assertEqual(cyclic, {1, 2, 3})
        self.assertEqual(order, [5])

    def test_cycle_marks_p_loop_in_the_propagation(self):
        """Cycles cannot be created through the ORM (constraint), so feed one
        straight into the propagation step."""
        tasks = [{"id": i, "schedule_mode": "auto", "p_loop": False,
                  "constrain_type": "asap", "constrain_date": False}
                 for i in (1, 2, 3)]
        params = {"scheduling_type": "forward", "predecessors_ap": [
            {"id": 1, "type": "FS", "lag_hours": 0, "parent_task_id": 1, "task_id": 2},
            {"id": 2, "type": "FS", "lag_hours": 0, "parent_task_id": 2, "task_id": 1},
        ]}
        out = self.Task._ap_propagate(tasks, params)
        flags = {t["id"]: t["p_loop"] for t in out}
        self.assertEqual(flags, {1: True, 2: True, 3: False})


@tagged("post_install", "-at_install")
class TestLagSemantics(SchedulingCase):
    """lag_hours = the REQUIRED gap, in working hours (MS Project)."""

    def _link_lag(self, src, tgt, kind="FS", lag=0.0):
        return self.Pred.create({"parent_task_id": src.id, "task_id": tgt.id,
                                 "type": kind, "lag_hours": lag})

    def test_scheduler_honours_fs_lag_in_working_hours(self):
        a = self._task("A", hours=8)
        b = self._task("B", hours=8)
        self._link_lag(a, b, lag=8.0)
        self.Task.scheduler_plan(self.project.id)
        # A Mon 08-17; one working day of lag → Tue 17:00 → B starts Wed.
        self.assertEqual(a.date_end, d(2, 17))
        self.assertEqual((b.date_start, b.date_end), (d(4), d(4, 17)))

    def test_scheduler_honours_ss_lag(self):
        a = self._task("A", hours=40)
        b = self._task("B", hours=8)
        self._link_lag(a, b, kind="SS", lag=16.0)
        self.Task.scheduler_plan(self.project.id)
        # A starts Mon 08:00; 16 working hours later is Tue 17:00 → Wed.
        self.assertEqual(a.date_start, d(2))
        self.assertEqual(b.date_start, d(4))

    def test_lag_over_a_weekend(self):
        a = self._task("A", d(6), d(6, 17), schedule_mode="manual")     # Friday
        b = self._task("B", d(9), d(9, 17), schedule_mode="manual")
        pred = self._link_lag(a, b)
        pred.write({"lag_hours": 8.0})
        # Fri 17:00 + 8 working hours = Mon 17:00 → B starts Tuesday.
        self.assertEqual(b.date_start, d(10))

    def test_cascade_honours_lag_and_keeps_it(self):
        a = self._task("A", d(2), d(2, 17), schedule_mode="manual")
        b = self._task("B", d(4), d(4, 17), schedule_mode="manual")
        pred = self._link_lag(a, b, lag=8.0)
        diff = a.action_move_and_cascade(vals={"date_start": d(3), "date_end": d(3, 17)})
        # A ends Tue 17:00, + 8 h → Wed 17:00 → B pushed to Thursday.
        self.assertEqual(b.date_start, d(5))
        self.assertEqual(pred.lag_hours, 8.0)
        self.assertEqual(diff["predecessors"], {})

    def test_no_push_when_the_gap_already_exceeds_the_lag(self):
        a = self._task("A", d(2), d(2, 17), schedule_mode="manual")
        b = self._task("B", d(9), d(9, 17), schedule_mode="manual")
        pred = self._link_lag(a, b, lag=8.0)
        a.action_move_and_cascade(vals={"date_start": d(3), "date_end": d(3, 17)})
        self.assertEqual(b.date_start, d(9))
        self.assertEqual(pred.lag_hours, 8.0)

    def test_new_link_has_zero_lag_even_with_a_gap(self):
        a = self._task("A", d(2), d(2, 17), schedule_mode="manual")
        b = self._task("B", d(9), d(9, 17), schedule_mode="manual")
        pred = self._link(a, b)
        b.action_move_and_cascade(vals={"date_start": d(10), "date_end": d(10, 17)})
        self.assertEqual(pred.lag_hours, 0.0)

    def test_compact_left_resets_lag_by_design(self):
        a = self._task("A", d(2), d(2, 17), schedule_mode="manual")
        b = self._task("B", d(4), d(4, 17), schedule_mode="manual")
        pred = self._link_lag(a, b, lag=8.0)
        self.Task.action_compact_left(self.project.id)
        self.assertEqual(pred.lag_hours, 0.0)
        self.assertEqual(b.date_start, d(3))


@tagged("post_install", "-at_install")
class TestSchedulePermissionsAndUnits(SchedulingCase):

    def test_project_user_can_auto_schedule(self):
        """_project_check_date wrote project.project without sudo → AccessError
        for group_project_user on 自動排程."""
        a = self._task("A", hours=8)
        b = self._task("B", hours=8)
        self._link(a, b)
        user = new_test_user(self.env, login="sched_proj_user",
                             groups="base.group_user,project.group_project_user")
        self.Task.with_user(user).scheduler_plan(self.project.id)
        self.assertEqual(b.date_start, d(3))

    def test_percent_migration(self):
        res = self.env["resource.resource"].create({"name": "Mig", "max_capacity": 100.0})
        t = self._task("A", d(2), d(2, 17), schedule_mode="manual")
        link = self.env["project.task.resource.link"].create(
            {"task_id": t.id, "resource_id": res.id, "load_factor": 100.0})
        ok = self.env["project.task.resource.link"].create(
            {"task_id": t.id, "resource_id": self.env["resource.resource"].create(
                {"name": "Mig2"}).id, "load_factor": 0.5})
        path = (pathlib.Path(__file__).resolve().parent.parent
                / "migrations" / "18.0.1.3.0" / "post-migrate.py")
        spec = importlib.util.spec_from_file_location("dp_mig_1_3_0", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.env.flush_all()
        mod.migrate(self.env.cr, "18.0.1.2.0")
        self.env.invalidate_all()
        self.assertEqual(link.load_factor, 1.0)
        self.assertEqual(res.max_capacity, 1.0)
        self.assertEqual(ok.load_factor, 0.5)

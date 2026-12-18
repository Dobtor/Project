# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from collections import deque
from datetime import timedelta
import logging

_logger = logging.getLogger(__name__)


class ProjectTaskNativeScheduler(models.Model):
    _inherit = 'project.task'
    
    def _scheduler_plan_start_calc(self, project):
        """Main scheduling entry point - optimized to avoid N+1 queries.

        The entire scheduling operation is wrapped in a DB savepoint so that
        if anything fails mid-way (e.g. after schedule_end has already been
        cleared by _project_check_date), the transaction rolls back to the
        pre-scheduling state and no data is permanently lost.
        """
        _logger.info("Starting schedule calculation for project: %s (ID: %s)", project.name, project.id)

        cr = self.env.cr

        scheduling_type = project.scheduling_type

        # Wrap the entire scheduling in a savepoint.  If any step fails
        # (especially after _project_check_date has cleared schedule_end),
        # the savepoint rollback restores the original values.
        with cr.savepoint():
            self._scheduler_plan_start_calc_inner(project, scheduling_type)

        _logger.info("Schedule calculation completed for project: %s (ID: %s)", project.name, project.id)

    def _scheduler_plan_start_calc_inner(self, project, scheduling_type):
        """Inner scheduling logic — called inside a savepoint."""
        tasks_ap = []
        project_id = project.id
        leave_ids = list()
        attendance_ids = list()
        t_params = {}

        # Tasks - search with active filter
        domain = [('project_id', '=', project_id), '|', ('active', '=', True), ('active', '=', False)]
        arch_tasks = self.env['project.task'].search(domain)
        tasks_list = arch_tasks.sorted(key=lambda x: x.sorting_seq)

        t_params = {
            'leave_ids': leave_ids,
            'attendance_ids': attendance_ids,
            'scheduling_type': scheduling_type,
            'project_id': project_id,
            'project': project
        }

        # OPTIMIZATION: Fetch ALL predecessors for ALL tasks in ONE query
        task_ids = tasks_list.ids
        all_predecessors = self.env['project.task.predecessor'].search([
            '|',
            ('task_id', 'in', task_ids),
            ('parent_task_id', 'in', task_ids)
        ])

        # Build predecessors_ap list from batch query result
        predecessors_ap = []
        predecessor_data = all_predecessors.read(['id', 'type', 'lag_hours', 'parent_task_id', 'task_id'])
        for pred in predecessor_data:
            predecessors_ap.append({
                "id": pred['id'],
                "type": pred['type'],
                "lag_hours": pred['lag_hours'] or 0.0,
                "parent_task_id": pred['parent_task_id'][0] if pred['parent_task_id'] else False,
                "task_id": pred['task_id'][0] if pred['task_id'] else False,
            })

        t_params["predecessors_ap"] = predecessors_ap

        # Batch delete all detail plans
        detail_plan_model = self.env['project.task.detail.plan']
        detail_plan_model.search([('task_id', 'in', task_ids)]).unlink()

        # OPTIMIZATION: Prefetch task resources to avoid N+1 queries
        tasks_list.mapped('task_resource_ids')
        
        # Batch fetch all task resources info
        task_resource_map = {}
        for task in tasks_list:
            if hasattr(task, 'task_resource_ids'):
                task_resource_map[task.id] = task.task_resource_ids

        for task in tasks_list:
            task_resource_ids = task_resource_map.get(task.id, False)

            cal_id, task_res, t_params = self.make_res_cal_leave(task_resource_ids, t_params, task_ids)

            soon_date_start = None
            soon_date_end = None
            late_date_start = None
            late_date_end = None

            if scheduling_type == "forward":
                soon_date_start = task.date_start or None
                soon_date_end = task.date_end or None

            if scheduling_type == "backward":
                late_date_start = task.date_start or None
                late_date_end = task.date_end or None

            tasks_ap.append({
                "id": task.id,
                "plan_duration": task.plan_duration,
                "plan_offset": task.plan_offset,
                "soon_date_start": soon_date_start,
                "soon_date_end": soon_date_end,
                "late_date_start": late_date_start,
                "late_date_end": late_date_end,
                "schedule_mode": task.schedule_mode,
                "project_id": project,
                "constrain_type": task.constrain_type,
                "constrain_date": task.constrain_date,
                "detail_plan": task.detail_plan,
                "name": task.name,
                "cal_id": cal_id,
                "task_resource_ids": task_resource_ids,
                "task_res": task_res,
                "fixed_calc_type": task.fixed_calc_type,
                "p_loop": False
            })

        # Project dates check
        p_date_start, p_date_end = self._project_check_date(project, scheduling_type)
        project_ap = {
            "id": project.id,
            "project_obj": project,
            "date_start": p_date_start,
            "date_end": p_date_end
        }

        # Remove task info by critical path
        info_name = "cp_{}".format(project.id)
        self._task_info_remove(info_name)

        # Calc First Step
        tasks_ap = self._ap_calc_tasks_list(project_ap=project_ap, tasks_ap=tasks_ap, t_params=t_params, revers_step=False)

        # Calc new project date
        project_ap = self._project_get_date(project_ap, tasks_ap, scheduling_type)

        # Calc Revers Step
        tasks_ap = self._ap_calc_tasks_list(project_ap=project_ap, tasks_ap=tasks_ap, t_params=t_params, revers_step=True)

        # Calc Critical Path
        for task_cp in tasks_ap:
            self._critical_path_calc(task=task_cp)

        # Check ALAP constraints
        for task_alap in tasks_ap:
            if task_alap["constrain_type"] == "alap":
                alap_run = False
                if scheduling_type == "forward":
                    soon_date_end = task_alap["soon_date_end"]
                    late_date_end = task_alap["late_date_end"]
                    if late_date_end > soon_date_end:
                        alap_run = True
                        task_alap["soon_date_start"] = task_alap["late_date_start"]
                        task_alap["soon_date_end"] = task_alap["late_date_end"]
                        if "late_detail_plan" in task_alap.keys():
                            task_alap["soon_detail_plan"] = task_alap["late_detail_plan"]
                else:
                    soon_date_start = task_alap["soon_date_start"]
                    late_date_start = task_alap["late_date_start"]
                    if soon_date_start > late_date_start:
                        alap_run = True
                        task_alap["late_date_start"] = task_alap["soon_date_start"]
                        task_alap["late_date_end"] = task_alap["soon_date_end"]
                        if "soon_detail_plan" in task_alap.keys():
                            task_alap["late_detail_plan"] = task_alap["soon_detail_plan"]

                if alap_run:
                    self._ap_calc_scheduler_recur_work(
                        task_id=task_alap["id"], project=project_ap, tasks=tasks_ap, t_params=t_params, revers_step=False
                    )

        # Write result to tasks — batch browse + deferred recompute
        calc_tasks = [t for t in tasks_ap if "calc" in t]
        calc_task_ids = [t["id"] for t in calc_tasks]
        task_obj_map = {
            t.id: t
            for t in self.env['project.task'].browse(calc_task_ids)
        } if calc_task_ids else {}

        # Collect (task_obj, vals) pairs first, then write in a deferred
        # recompute block so field recomputations happen only once at the end.
        write_queue = []
        for task_new in calc_tasks:
            task_obj = task_obj_map.get(task_new["id"])
            if not task_obj:
                continue

            vals = {}
            vals = self._task_info_add(task=task_new, vals=vals, info_name=info_name)

            if scheduling_type == "forward":
                task_date_start = "soon_date_start"
                task_date_end = "soon_date_end"
                detail_plan = "soon_detail_plan"
            else:
                task_date_start = "late_date_start"
                task_date_end = "late_date_end"
                detail_plan = "late_detail_plan"

            vals["date_start"] = task_new[task_date_start]
            vals["date_end"] = task_new[task_date_end]

            if detail_plan in task_new:
                save_detail_plan = False
                if task_obj.project_id and task_obj.project_id.detail_plan:
                    save_detail_plan = task_obj.project_id.detail_plan
                elif task_obj.detail_plan:
                    save_detail_plan = True

                if save_detail_plan:
                    task_detail_lines = self._add_detail_plan(task_new[detail_plan])
                    if task_detail_lines:
                        vals["detail_plan_ids"] = task_detail_lines

            if "critical_path" in task_new:
                vals["critical_path"] = task_new["critical_path"]

            vals["p_loop"] = task_new["p_loop"]
            write_queue.append((task_obj, vals))

        # Batch write: skip date snap and cascade push during scheduling
        for task_obj, vals in write_queue:
            task_obj.with_context(
                skip_date_snap=True,
                skip_cascade_push=True,
                skip_auto_complete=True,
            ).write(vals)

        # A task flagged by an earlier run that is no longer on a cycle (or that
        # this run did not touch) must not keep reporting a loop.
        stale_loop = arch_tasks.filtered(
            lambda t: t.p_loop and t.id not in {
                tn["id"] for tn in calc_tasks if tn["p_loop"]})
        if stale_loop:
            stale_loop.with_context(
                skip_date_snap=True, skip_cascade_push=True, skip_auto_complete=True,
            ).write({'p_loop': False})

    def _project_get_date(self, project_ap, tasks_ap, scheduling_type):
        prj_task_date = []
        if scheduling_type == "forward":
            date_obj = "soon_date_end"
            p_date_obj = "date_end"
            limit = max
        elif scheduling_type == "backward":
            date_obj = "late_date_start"
            p_date_obj = "date_start"
            limit = min
        else:
            return False

        for task in tasks_ap:
            if task[date_obj] and "calc" in task.keys():
                prj_task_date.append(task[date_obj])

        if prj_task_date:
            new_date = limit(prj_task_date)
            project_ap[p_date_obj] = new_date

        return project_ap

    def _ap_calc_tasks_list(self, project_ap, tasks_ap, t_params, revers_step=False):
        """One scheduling pass (forward = early dates, backward = late dates).

        1. every root (no incoming link in the pass direction) is anchored on the
           project start/end;
        2. every other task is scheduled once, in topological order, from ALL of
           its predecessors — see :meth:`_ap_propagate`.
        """
        search_tasks = []
        scheduling_type = t_params["scheduling_type"]
        project_id = t_params["project_id"]

        if revers_step:
            if scheduling_type == "forward":
                scheduling_type = "backward"
            elif scheduling_type == "backward":
                scheduling_type = "forward"

        if scheduling_type == "forward":
            search_tasks = self.env['project.task'].search([
                ('project_id', '=', project_id),
                ('predecessor_count', '=', 0)
            ])

        if scheduling_type == "backward":
            search_tasks = self.env['project.task'].search([
                ('project_id', '=', project_id),
                ('predecessor_parent', '=', 0)
            ])

        # Use local scheduling_type — do NOT mutate t_params to avoid
        # polluting subsequent calls (e.g. ALAP processing after reverse step).
        local_params = dict(t_params, scheduling_type=scheduling_type)

        for search_task in search_tasks:
            tasks_ap = self._ap_calc_scheduler_first_work(
                task=search_task, tasks=tasks_ap, project=project_ap, t_params=local_params, revers_step=revers_step
            )
        return self._ap_propagate(tasks_ap, local_params)

    def _ap_calc_scheduler_first_work(self, task, tasks, project, t_params, revers_step=False):
        """Anchor a root task (no predecessor in the pass direction) on the
        project start (forward) or end (backward). Propagation to its
        successors is done afterwards, once, by :meth:`_ap_propagate`."""
        scheduling_type = t_params["scheduling_type"]

        if task.child_ids:
            return tasks

        vals = {}
        if task.schedule_mode != "auto":
            vals["calc"] = True
            return [self._task_date_update(x_task, task.id, vals) for x_task in tasks]

        task_obj = self._task_from_list(tasks, task.id)
        if not task_obj:
            return tasks

        if scheduling_type == "forward":
            direction = "normal"
            date_type = "date_start"
            cp_date_start = "soon_date_start"
            cp_date_end = "soon_date_end"
        elif scheduling_type == "backward":
            direction = "revers"
            date_type = "date_end"
            cp_date_start = "late_date_start"
            cp_date_end = "late_date_end"
        else:
            return tasks

        new_date = project[date_type]
        if not new_date:
            return tasks

        # Use plan_offset to preserve relative position from planning mode
        plan_offset = task_obj.get("plan_offset", 0)
        if plan_offset:
            proj_obj = t_params.get("project")
            if proj_obj and proj_obj.use_calendar and proj_obj.resource_calendar_id:
                # plan_offset is in working hours — convert via calendar
                offset_task = {
                    "id": 0,
                    "name": "_offset_calc",
                    "project_id": proj_obj,
                    "task_resource_ids": task_obj.get("task_resource_ids", self.env['project.task.resource.link']),
                    "task_res": task_obj.get("task_res", [{"calendar_id": proj_obj.resource_calendar_id.id or -1,
                                                             "resource_id": -1, "load_factor": 1, "load_control": "no"}]),
                    "fixed_calc_type": "duration",
                    "plan_duration": plan_offset,
                }
                offset_level = self._get_calendar_level(
                    offset_task, new_date, plan_offset, t_params, direction=direction)
                if offset_level:
                    new_date = self._get_date_from_level(
                        offset_level, "date_to" if direction == "normal" else "date_from",
                        "max" if direction == "normal" else "min") or new_date
                else:
                    new_date = new_date + timedelta(hours=plan_offset)
            else:
                new_date = new_date + timedelta(hours=plan_offset)

        calendar_level, date_start, date_end = self._ap_calc_period(
            task_obj=task_obj, direction=direction, new_date=new_date, date_type=date_type, t_params=t_params
        )

        vals[cp_date_start] = date_start
        vals[cp_date_end] = date_end

        vals, calendar_level = self._scheduler_work_constrain(
            task_obj, vals, calendar_level, scheduling_type, t_params
        )

        if calendar_level:
            vals["detail_plan"] = calendar_level

        return [self._task_date_update(x_task, task.id, vals) for x_task in tasks]

    def _ap_calc_scheduler_recur_work(self, task_id, project, tasks, t_params, revers_step=False):
        """Re-propagate everything downstream of ``task_id`` (e.g. after an ALAP
        task was moved). Kept under its historical name for callers."""
        return self._ap_propagate(tasks, t_params, seed_ids={task_id})

    # ------------------------------------------------------------------
    # Dependency graph: topological propagation
    # ------------------------------------------------------------------

    @staticmethod
    def _ap_topo_order(node_ids, outgoing):
        """Kahn topological sort.

        :param node_ids: iterable of node ids
        :param outgoing: {node: [successor, ...]} (successors outside
                         ``node_ids`` are ignored)
        :returns: (order, cyclic) — ``order`` lists every node that is not on
                  or behind a cycle, predecessors before successors; ``cyclic``
                  is the set of nodes that sit ON a cycle (can reach themselves).
                  Nodes merely downstream of a cycle are in neither.

        A node reached twice — a diamond A→B→D, A→C→D — is NOT a cycle: it is
        simply emitted after its last predecessor.
        """
        nodes = set(node_ids)
        in_deg = {n: 0 for n in nodes}
        for n in nodes:
            for m in outgoing.get(n, ()):
                if m in nodes:
                    in_deg[m] += 1
        queue = deque(sorted(n for n, k in in_deg.items() if k == 0))
        order = []
        while queue:
            n = queue.popleft()
            order.append(n)
            for m in outgoing.get(n, ()):
                if m not in nodes:
                    continue
                in_deg[m] -= 1
                if in_deg[m] == 0:
                    queue.append(m)

        cyclic = set()
        leftover = nodes - set(order)
        for n in leftover:
            # Does n reach itself through leftover nodes only?
            seen = set()
            stack = [m for m in outgoing.get(n, ()) if m in leftover]
            while stack:
                m = stack.pop()
                if m == n:
                    cyclic.add(n)
                    break
                if m in seen:
                    continue
                seen.add(m)
                stack.extend(x for x in outgoing.get(m, ()) if x in leftover)
        return order, cyclic

    def _ap_shift_work_hours(self, task_id, dt, hours):
        """``dt`` moved by ``hours`` of WORKING time (negative = earlier), on the
        work calendar of ``task_id``'s project; calendar hours without one."""
        if not dt or not hours:
            return dt
        task = self.env['project.task'].browse(task_id) if task_id else self.env['project.task']
        if not task:
            return dt + timedelta(hours=hours)
        return task._shift_work_hours(dt, hours)

    def _ap_link_candidate(self, link, source, target, scheduling_type, t_params):
        """Dates ``target`` must take to satisfy ONE link from ``source``.

        Forward (early dates; ``source`` is the predecessor):
            FS: start >= src.end   + lag      SS: start >= src.start + lag
            FF: end   >= src.end   + lag      SF: end   >= src.start + lag
        Backward (late dates; ``source`` is the successor, ``target`` the
        predecessor of the original link):
            FS: end   <= succ.start - lag     SS: start <= succ.start - lag
            FF: end   <= succ.end   - lag     SF: start <= succ.end   - lag

        ``lag_hours`` is the REQUIRED gap in working hours (MS Project
        semantics). Returns ``(vals, calendar_level)`` or ``(None, None)``
        when the source has no dates to derive from.
        """
        link_type = link["type"]
        lag = link.get("lag_hours") or 0.0
        if scheduling_type == "forward":
            s_start, s_end = source.get("soon_date_start"), source.get("soon_date_end")
            cp_start, cp_end = "soon_date_start", "soon_date_end"
            anchor = {"FS": s_end, "SS": s_start, "FF": s_end, "SF": s_start}.get(link_type)
            by_start = link_type in ("FS", "SS")
            sign = 1
        else:
            s_start, s_end = source.get("late_date_start"), source.get("late_date_end")
            cp_start, cp_end = "late_date_start", "late_date_end"
            anchor = {"FS": s_start, "SS": s_start, "FF": s_end, "SF": s_end}.get(link_type)
            by_start = link_type in ("SS", "SF")
            sign = -1
        if not anchor:
            return None, None
        new_date = self._ap_shift_work_hours(target["id"], anchor, sign * lag)
        if by_start:
            direction, date_type = "normal", "date_start"
        else:
            direction, date_type = "revers", "date_end"
        calendar_level, date_start, date_end = self._ap_calc_period(
            task_obj=target, direction=direction, new_date=new_date, date_type=date_type, t_params=t_params
        )
        if not date_start or not date_end:
            return None, None
        return {cp_start: date_start, cp_end: date_end}, calendar_level

    def _ap_propagate(self, tasks, t_params, seed_ids=None):
        """Schedule every non-root task once, after ALL its predecessors.

        Tasks are visited in topological order of the link graph (pass
        direction), and each one takes the tightest of the dates its incoming
        links require — the latest start in a forward pass, the earliest end in
        a backward one — so converging paths (diamonds) are handled exactly and
        independently of traversal order. Only tasks that genuinely sit on a
        dependency cycle get ``p_loop``.

        :param seed_ids: when given, only tasks downstream of these are
                         re-scheduled (the seeds themselves keep their dates).
        """
        scheduling_type = t_params["scheduling_type"]
        if scheduling_type == "forward":
            src_f, dst_f = "parent_task_id", "task_id"
        elif scheduling_type == "backward":
            src_f, dst_f = "task_id", "parent_task_id"
        else:
            return tasks

        task_map = {t["id"]: t for t in tasks}
        incoming = {}
        outgoing = {}
        for link in t_params["predecessors_ap"]:
            s, d = link[src_f], link[dst_f]
            if s in task_map and d in task_map:
                incoming.setdefault(d, []).append(link)
                outgoing.setdefault(s, []).append(d)

        order, cyclic = self._ap_topo_order(task_map.keys(), outgoing)
        for tid in cyclic:
            task_map[tid]["p_loop"] = True
            task_map[tid]["calc"] = True

        scope = None
        if seed_ids is not None:
            scope = set()
            stack = [m for s in seed_ids for m in outgoing.get(s, ())]
            while stack:
                m = stack.pop()
                if m in scope or m in seed_ids:
                    continue
                scope.add(m)
                stack.extend(outgoing.get(m, ()))

        pick = max if scheduling_type == "forward" else min
        key_field = "soon_date_start" if scheduling_type == "forward" else "late_date_end"

        for tid in order:
            links = incoming.get(tid)
            if not links:
                continue
            if scope is not None and tid not in scope:
                continue
            task_obj = task_map[tid]
            if task_obj["schedule_mode"] != "auto":
                task_obj["calc"] = True
                continue
            candidates = []
            for link in links:
                vals, level = self._ap_link_candidate(
                    link, task_map[link[src_f]], task_obj, scheduling_type, t_params)
                if vals:
                    candidates.append((vals, level))
            if not candidates:
                continue
            vals, calendar_level = pick(candidates, key=lambda c: c[0][key_field])
            vals = dict(vals)
            vals, calendar_level = self._scheduler_work_constrain(
                task_obj, vals, calendar_level, scheduling_type, t_params
            )
            if calendar_level:
                vals["detail_plan"] = calendar_level
            self._task_date_update(task_obj, tid, vals)
        return tasks

    def _project_check_date(self, project, scheduling_type):
        """Check and set project schedule dates for scheduling.

        Uses schedule_start/schedule_end (Datetime) instead of native
        date_start (Date) to avoid type conflict with Odoo 18.
        """
        date_start = project.schedule_start
        date_end = project.schedule_end
        # schedule_start / schedule_end are scheduler bookkeeping, not user
        # input: the caller (scheduler_plan) has already checked write access on
        # the TASKS. project.project is read-only for group_project_user, so a
        # plain write here made 自動排程 an AccessError for every non-manager.
        project = project.sudo()

        if scheduling_type == "forward":
            pvals = {}
            if not date_start:
                # Already dated: schedule from where the chart starts instead of
                # dragging the whole project to today.
                first_task_date = project._first_task_date()
                date_start = (first_task_date if not project._is_planning_project(first_task_date)
                              else fields.Datetime.now())
                pvals['schedule_start'] = date_start
            pvals['schedule_end'] = date_end = None
            project.write(pvals)

        if scheduling_type == "backward":
            pvals = {}
            if not date_end:
                date_end = fields.Datetime.now()
                pvals['schedule_end'] = date_end
            pvals['schedule_start'] = date_start = None
            project.write(pvals)

        return date_start, date_end

    def _ap_calc_date(self, date_input, date_type, plan_duration):
        new_date_start = None
        new_date_end = None

        if date_type == "date_start":
            new_date_start = date_input
            if plan_duration == 0:
                new_date_end = new_date_start
            else:
                new_date_end = date_input + timedelta(hours=plan_duration)

        if date_type == "date_end":
            new_date_end = date_input
            if plan_duration == 0:
                new_date_start = new_date_end
            else:
                new_date_start = date_input - timedelta(hours=plan_duration)

        return new_date_start, new_date_end

    def _ap_calc_period(self, task_obj, direction, new_date, date_type, t_params, cal_value=None):
        if not cal_value:
            cal_value = {
                "start_value": "date_from",
                "start_type_op": "min",
                "end_value": "date_to",
                "end_type_op": "max"
            }

        if task_obj:
            plan_duration = task_obj["plan_duration"]
            calendar_level = self._get_calendar_level(task_obj, new_date, plan_duration, t_params, direction=direction)

            if calendar_level:
                date_start = self._get_date_from_level(calendar_level, cal_value["start_value"], cal_value["start_type_op"])
                date_end = self._get_date_from_level(calendar_level, cal_value["end_value"], cal_value["end_type_op"])
            else:
                date_start, date_end = self._ap_calc_date(new_date, date_type, plan_duration)

            return calendar_level, date_start, date_end
        else:
            return False, False, False

    def _task_date_update(self, task, task_id, vals):
        if task["id"] == task_id:
            if "p_loop" in vals.keys():
                task["p_loop"] = vals["p_loop"]
                task["calc"] = True
                return task

            if "calc" in vals.keys():
                task["calc"] = True
                return task

            if "soon_date_start" in vals.keys() and "soon_date_end" in vals.keys():
                date_start = "soon_date_start"
                date_end = "soon_date_end"
                detail_plan = "soon_detail_plan"
                task["calc"] = True
            elif "late_date_start" in vals.keys() and "late_date_end" in vals.keys():
                date_start = "late_date_start"
                date_end = "late_date_end"
                detail_plan = "late_detail_plan"
                task["calc"] = True
            else:
                return task

            task[date_start] = vals[date_start]
            task[date_end] = vals[date_end]

            if "detail_plan" in vals.keys():
                task[detail_plan] = vals["detail_plan"]
                del vals["detail_plan"]

        return task

    def _task_from_list(self, tasks, task_id):
        task_list = []
        if tasks and task_id:
            search_objs = filter(lambda x: x['id'] == task_id, tasks)

            if search_objs:
                search_objs_list = list(search_objs)
                if search_objs_list and search_objs_list[0]:
                    task_list = search_objs_list[0]

        return task_list

    def _scheduler_work_constrain(self, task_obj, vals, calendar_level, scheduling_type, t_params):
        """Override a task's link-derived schedule (``vals``) with its date
        constraint, per the precedence in auto_scheduling.md §4.3.

        ``constrain_type`` is a single exclusive value per task, so there is no
        multi-constraint conflict to arbitrate — the precedence is expressed
        directly by which branch fires:

          * MSO / MFO          → unconditional hard pin (start / end).
          * SNET / SNLT /
            FNET / FNLT        → pin only when the link-derived date *violates*
                                 the boundary (otherwise the link date stands).
          * ASAP / ALAP        → no constraint; the link-derived date is kept
                                 (skipped by the guard below).

        In every constrained case the constraint wins over the predecessor-link
        date already in ``vals`` (which itself already won over plain ASAP/ALAP).
        The branches are mutually exclusive (``elif``) to make that explicit.
        """
        if scheduling_type == "forward":
            cp_date_start = "soon_date_start"
            cp_date_end = "soon_date_end"
        elif scheduling_type == "backward":
            cp_date_start = "late_date_start"
            cp_date_end = "late_date_end"
        else:
            return vals, calendar_level

        constrain_type = task_obj["constrain_type"]
        constrain_date = task_obj["constrain_date"]

        if constrain_type and constrain_type not in ["asap", "alap"] and constrain_date and vals:
            direction = date_type = None

            # Hard pins (unconditional) — highest precedence.
            if constrain_type == "mso":
                direction = "normal"
                date_type = "date_start"
            elif constrain_type == "mfo":
                direction = "revers"
                date_type = "date_end"
            # Boundary constraints — pin only when the link date violates them.
            elif constrain_type == "fnet":
                if vals[cp_date_end] < constrain_date:
                    direction = "revers"
                    date_type = "date_end"
            elif constrain_type == "fnlt":
                if vals[cp_date_end] > constrain_date:
                    direction = "revers"
                    date_type = "date_end"
            elif constrain_type == "snet":
                if vals[cp_date_start] < constrain_date:
                    direction = "normal"
                    date_type = "date_start"
            elif constrain_type == "snlt":
                if vals[cp_date_start] > constrain_date:
                    direction = "normal"
                    date_type = "date_start"

            if direction and date_type:
                calendar_level_new, date_start, date_end = self._ap_calc_period(
                    task_obj=task_obj, direction=direction, new_date=constrain_date, date_type=date_type, t_params=t_params
                )

                if date_start and date_end:
                    vals[cp_date_start] = date_start
                    vals[cp_date_end] = date_end

                if calendar_level_new:
                    calendar_level = calendar_level_new

        return vals, calendar_level


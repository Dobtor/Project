/** @odoo-module **/

import { Component, useState, onWillStart, onWillUpdateProps } from "@odoo/owl";
import { PLANNING_T0 } from "./gantt_utils";

const { DateTime } = luxon;

/**
 * Alternate visualisations for the native Gantt, rendered as an overlay so the
 * main Gantt DOM is never touched (default "gantt" mode is unaffected):
 *
 *   - resource : OmniPlan-style resource view — one lane per resource with its
 *                assigned task bars and over-allocation (overlap) highlighting.
 *   - network  : PERT / network diagram — a node per task laid out in
 *                dependency layers, with dependency links drawn as SVG lines.
 *   - calendar : month grid with tasks placed on the days they span.
 *
 * All three reuse `model.data` (records already carry _dateStart / _dateEnd and
 * the resourceField), so no extra RPC is needed.
 *
 * Props:
 *   mode      : "resource" | "network" | "calendar"
 *   model     : the GanttModel instance
 *   archInfo  : parsed arch (for field names)
 *   onClose   : () => void
 */
export class GanttAltView extends Component {
    static template = "dobtor_project.GanttAltView";
    static props = {
        mode: { type: String },
        model: { type: Object },
        archInfo: { type: Object },
        onClose: { type: Function, optional: true },
        onSetMode: { type: Function, optional: true },
    };

    setup() {
        // Names for resource ids (res.users / resource.resource) resolved lazily,
        // because m2m fields (e.g. user_ids) only carry ids in the gantt records.
        this.resNames = useState({});
        // Calendar: the month shown (ISO date of its 1st), null = default month.
        this.cal = useState({ month: null });
        this._nameToken = 0;
        onWillStart(() => this._loadResourceNames());
        onWillUpdateProps(() => this._loadResourceNames());
    }

    setMode(mode) {
        if (this.props.onSetMode) this.props.onSetMode(mode);
    }

    close() {
        if (this.props.onClose) this.props.onClose();
    }

    /** The field carrying resource assignment (explicit resourceField, else userId). */
    get _resourceField() {
        return this.props.archInfo.resourceField || this.props.archInfo.userId || "";
    }

    /** Normalise a record's resource value to a list of {id, name}. */
    _resourceRefs(rec) {
        const field = this._resourceField;
        if (!field) return [];
        const v = rec[field];
        if (!v) return [];
        // many2one pair [id, name]
        if (Array.isArray(v) && v.length === 2 && typeof v[1] === "string") {
            return [{ id: v[0], name: v[1] }];
        }
        // many2many: array of ids
        if (Array.isArray(v)) {
            return v.filter(x => typeof x === "number")
                    .map(id => ({ id, name: this.resNames[id] || ("#" + id) }));
        }
        return [{ id: v, name: this.resNames[v] || String(v) }];
    }

    async _loadResourceNames() {
        const field = this._resourceField;
        if (!field) return;
        const ids = new Set();
        for (const rec of this.records) {
            const v = rec[field];
            if (Array.isArray(v) && !(v.length === 2 && typeof v[1] === "string")) {
                for (const id of v) if (typeof id === "number") ids.add(id);
            }
        }
        const missing = [...ids].filter(id => !(id in this.resNames));
        if (!missing.length) return;
        const model = (field === this.props.archInfo.userId)
            ? "res.users"
            : (this.props.archInfo.resourceModel || "resource.resource");
        const token = ++this._nameToken;
        try {
            const recs = await this.props.model.orm.read(model, missing, ["display_name"]);
            // Drop the result if a newer load started meanwhile (e.g. project
            // switched), so stale ids/names don't leak in.
            if (token !== this._nameToken) return;
            for (const r of recs) this.resNames[r.id] = r.display_name;
        } catch (_e) { /* names are best-effort */ }
    }

    // --- shared helpers -----------------------------------------------------

    get records() {
        return (this.props.model.data?.records || []).filter(
            r => !r._isGroup && !r._isMilestoneRecord && r._dateStart && r._dateEnd
                 && r._dateStart.isValid && r._dateEnd.isValid);
    }

    get timeStart() {
        const recs = this.records;
        if (!recs.length) return DateTime.now().startOf("month");
        return recs.reduce((m, r) => (r._dateStart < m ? r._dateStart : m),
            recs[0]._dateStart).startOf("day");
    }

    get timeEnd() {
        const recs = this.records;
        if (!recs.length) return DateTime.now().endOf("month");
        return recs.reduce((m, r) => (r._dateEnd > m ? r._dateEnd : m),
            recs[0]._dateEnd).endOf("day");
    }

    get dayWidth() {
        return 24;
    }

    /**
     * Hours that make up one "day" on this overlay's axis.
     *
     * A planning row's position is PLANNED HOURS from T+0, not clock time, so a
     * day there is hours_per_day — measuring it in 24s would draw an 8-hour task
     * a third of the length it has on the gantt behind this overlay.
     */
    get _hoursPerDay() {
        if (!this.props.model.isPlanningChart?.()) return 24;
        return this.props.model.data?.calendarInfo?.hours_per_day || 8;
    }

    get totalDays() {
        const hours = this.timeEnd.diff(this.timeStart, "hours").hours;
        return Math.max(1, Math.ceil(hours / this._hoursPerDay));
    }

    get timelineWidth() {
        return this.totalDays * this.dayWidth;
    }

    _xOf(dt) {
        if (!dt || !dt.isValid) return 0;
        const days = dt.diff(this.timeStart, "hours").hours / this._hoursPerDay;
        return Math.max(0, days * this.dayWidth);
    }

    _barStyle(rec) {
        const left = this._xOf(rec._dateStart);
        const right = this._xOf(rec._dateEnd);
        const width = Math.max(right - left, 4);
        return `left:${left}px;width:${width}px;`;
    }

    recName(rec) {
        return rec.display_name || rec[this.props.archInfo.name] || "";
    }

    // --- resource view ------------------------------------------------------

    /** [{id, name, tasks:[rec], overloads:[{left,width}]}] */
    get resourceLanes() {
        const byRes = new Map();
        for (const rec of this.records) {
            // A summary task's assignee is not extra load: its children carry
            // the work, so counting it too doubles every lane.
            if (rec._hasChildren) continue;
            for (const ref of this._resourceRefs(rec)) {
                if (!byRes.has(ref.id)) byRes.set(ref.id, { id: ref.id, name: ref.name, tasks: [] });
                byRes.get(ref.id).tasks.push(rec);
            }
        }
        const lanes = [...byRes.values()];
        for (const lane of lanes) {
            lane.tasks.sort((a, b) => a._dateStart - b._dateStart);
            lane.overloads = this._computeOverloads(lane.tasks);
        }
        lanes.sort((a, b) => a.name.localeCompare(b.name));
        return lanes;
    }

    /**
     * Date axis for the resource lanes: one tick per day at exactly the x the
     * bars use (_xOf), a month marker on the 1st (and on the first tick).
     */
    get resourceTicks() {
        const ticks = [];
        const planning = !!this.props.model.isPlanningChart?.();
        const n = Math.min(this.totalDays, 1000);
        const wk = this.props.model.data?.calendarInfo?._workingWeekdays;
        for (let d = 0; d < n; d++) {
            const day = this.timeStart.plus({ days: d });
            let label;
            let month = false;
            if (planning) {
                label = String(d);
            } else if (d === 0 || day.day === 1) {
                label = day.toFormat("M/d");
                month = true;
            } else {
                label = String(day.day);
            }
            ticks.push({
                key: "t" + d,
                left: d * this.dayWidth,
                label,
                month,
                off: !planning && (wk && wk.size ? !wk.has(day.weekday) : day.weekday > 5),
                title: planning ? `T+${d}` : day.toFormat("yyyy-MM-dd ccc"),
            });
        }
        return ticks;
    }

    /** Time spans where 2+ of a resource's tasks overlap (capacity 1). */
    _computeOverloads(tasks) {
        const events = [];
        for (const t of tasks) {
            events.push({ t: t._dateStart, d: 1 });
            events.push({ t: t._dateEnd, d: -1 });
        }
        events.sort((a, b) => (a.t - b.t) || (a.d - b.d));
        const spans = [];
        let running = 0;
        let segStart = null;
        for (const ev of events) {
            const prev = running;
            running += ev.d;
            if (prev < 2 && running >= 2) segStart = ev.t;
            else if (prev >= 2 && running < 2 && segStart) {
                const left = this._xOf(segStart);
                const width = Math.max(this._xOf(ev.t) - left, 2);
                spans.push({ left, width });
                segStart = null;
            }
        }
        return spans;
    }

    // --- calendar view ------------------------------------------------------

    /** Default month: today's when the project runs through it, else its first. */
    get _defaultCalendarMonth() {
        const today = DateTime.now();
        if (this.records.length && today >= this.timeStart && today <= this.timeEnd) {
            return today.startOf("month");
        }
        return this.timeStart.startOf("month");
    }

    get calendarMonth() {
        return this.cal.month
            ? DateTime.fromISO(this.cal.month).startOf("month")
            : this._defaultCalendarMonth;
    }

    calPrev() {
        this.cal.month = this.calendarMonth.minus({ months: 1 }).toISODate();
    }

    calNext() {
        this.cal.month = this.calendarMonth.plus({ months: 1 }).toISODate();
    }

    calToday() {
        this.cal.month = DateTime.now().startOf("month").toISODate();
    }

    _isWorkingDay(day) {
        const info = this.props.model.data?.calendarInfo;
        if (!info) return true;
        const wk = info._workingWeekdays;
        if (wk && wk.size && !wk.has(day.weekday)) return false;
        return !(info._leaveDays && info._leaveDays.has(day.toISODate()));
    }

    /**
     * Month grid, one row per week. A task is drawn as ONE bar per week row
     * spanning the days it covers (split around non-working days of the
     * project calendar), instead of a copy of its name in every day cell.
     */
    get calendarWeeks() {
        const MAX_LANES = 4;
        const first = this.calendarMonth;
        const gridStart = first.minus({ days: (first.weekday % 7) });
        const today = DateTime.now().toISODate();
        // Summary tasks are the span of their children — drawing both doubles
        // every week.
        const recs = this.records.filter(r => !r._hasChildren);
        const weeks = [];
        for (let w = 0; w < 6; w++) {
            const weekStart = gridStart.plus({ days: w * 7 });
            if (w > 0 && weekStart.month !== first.month && weekStart > first) break;
            const days = [];
            for (let d = 0; d < 7; d++) {
                const day = weekStart.plus({ days: d });
                days.push({
                    key: day.toISODate(),
                    date: day,
                    label: day.day,
                    inMonth: day.month === first.month,
                    isToday: day.toISODate() === today,
                    working: this._isWorkingDay(day),
                    more: 0,
                });
            }
            const weekEnd = weekStart.plus({ days: 7 });
            // Runs of consecutive covered working days, per task.
            const runs = [];
            for (const rec of recs) {
                if (rec._dateEnd <= weekStart || rec._dateStart >= weekEnd) continue;
                let run = null;
                days.forEach((day, idx) => {
                    const covers = rec._dateStart < day.date.endOf("day")
                        && rec._dateEnd > day.date.startOf("day")
                        && day.working;
                    if (covers) {
                        if (run) run.span++;
                        else run = { rec, col: idx, span: 1 };
                    } else if (run) {
                        runs.push(run);
                        run = null;
                    }
                });
                if (run) runs.push(run);
            }
            runs.sort((a, b) => (a.col - b.col) || (b.span - a.span));
            const laneEnd = [];
            const segments = [];
            for (const run of runs) {
                let lane = laneEnd.findIndex(end => end <= run.col);
                if (lane === -1) lane = laneEnd.length;
                if (lane >= MAX_LANES) {
                    for (let c = run.col; c < run.col + run.span; c++) days[c].more++;
                    continue;
                }
                laneEnd[lane] = run.col + run.span;
                segments.push({
                    key: `${run.rec.id}_${run.col}`,
                    rec: run.rec,
                    style: `grid-column:${run.col + 1} / span ${run.span};grid-row:${lane + 2};`,
                });
            }
            weeks.push({ key: `w${w}`, days, segments });
        }
        return weeks;
    }

    get calendarTitle() {
        if (this.calendarIsPlanning) {
            return "規劃模式 — 相對日程（T0 = 專案起點）";
        }
        return this.calendarMonth.toFormat("yyyy LLLL");
    }

    /**
     * Planning mode: tasks have no real dates (virtual timeline anchored at
     * PLANNING_T0). Native Odoo calendar cannot show these at all — this is the
     * differentiating value of keeping a custom calendar. We render a grid of
     * relative days labelled T+0, T+1, … instead of calendar dates.
     */
    get calendarIsPlanning() {
        const recs = this.records;
        return recs.length > 0 && recs.every(r => r._isVirtualDates);
    }

    _planLabel(n) {
        return `T${n > 0 ? "+" : ""}${n}`;
    }

    get planningCalendarRows() {
        const recs = this.records;
        if (!recs.length) return [];
        // A planning "date" is T0 + PLANNED HOURS (unscaled): a working day is
        // hours_per_day of it, so the T+N grid counts in those, not in 24s.
        const hpd = this.props.model.data?.calendarInfo?.hours_per_day || 8;
        const spans = recs.map(r => {
            const s = Math.floor(r._dateStart.diff(PLANNING_T0, "hours").hours / hpd);
            let e = Math.ceil(r._dateEnd.diff(PLANNING_T0, "hours").hours / hpd) - 1;
            if (e < s) e = s;
            return { rec: r, s, e };
        });
        // reduce (not Math.min(...spread)) — spread of a task-sized array would
        // overflow the call stack on large projects.
        let minOff = Infinity, maxOff = -Infinity;
        for (const sp of spans) {
            if (sp.s < minOff) minOff = sp.s;
            if (sp.e > maxOff) maxOff = sp.e;
        }
        const PER_ROW = 7;
        const rows = [];
        for (let base = minOff; base <= maxOff; base += PER_ROW) {
            const cells = [];
            for (let i = 0; i < PER_ROW && base + i <= maxOff; i++) {
                const off = base + i;
                const hit = spans.filter(sp => sp.s <= off && off <= sp.e);
                cells.push({
                    key: "p" + off,
                    label: this._planLabel(off),
                    tasks: hit.slice(0, 4).map(sp => sp.rec),
                    more: Math.max(0, hit.length - 4),
                });
            }
            rows.push({ key: "r" + base, days: cells });
        }
        return rows;
    }

    get weekdayLabels() {
        return ["日", "一", "二", "三", "四", "五", "六"];
    }

    // --- network / PERT view ------------------------------------------------

    /**
     * Nodes laid out in dependency layers (longest-path depth).
     *
     * Summary tasks are left out: they are containers, not activities, and
     * showed up as disconnected boxes. Tasks with no link at all go to a band
     * BELOW the graph instead of crowding the first column, and each layer is
     * ordered by its predecessors' positions (barycentre) to cut crossings.
     */
    get networkLayout() {
        const recs = this.records.filter(r => !r._hasChildren);
        const preds = this.props.model.data?.predecessors || [];
        const idSet = new Set(recs.map(r => r.id));
        const succ = new Map();
        const predsOf = new Map();
        const indeg = new Map();
        for (const r of recs) indeg.set(r.id, 0);
        const taskField = this.props.archInfo.predecessorTaskId || "task_id";
        const parentField = this.props.archInfo.predecessorParentTaskId || "parent_task_id";
        const edges = [];
        const linked = new Set();
        for (const p of preds) {
            const from = Array.isArray(p[parentField]) ? p[parentField][0] : p[parentField];
            const to = Array.isArray(p[taskField]) ? p[taskField][0] : p[taskField];
            if (!idSet.has(from) || !idSet.has(to)) continue;
            if (!succ.has(from)) succ.set(from, []);
            succ.get(from).push(to);
            if (!predsOf.has(to)) predsOf.set(to, []);
            predsOf.get(to).push(from);
            indeg.set(to, (indeg.get(to) || 0) + 1);
            edges.push({ from, to });
            linked.add(from);
            linked.add(to);
        }
        const connected = recs.filter(r => linked.has(r.id));
        const isolated = recs.filter(r => !linked.has(r.id));
        // longest-path layering via Kahn's algorithm
        const layer = new Map();
        const queue = [];
        for (const r of connected) {
            if ((indeg.get(r.id) || 0) === 0) { layer.set(r.id, 0); queue.push(r.id); }
        }
        const indegWork = new Map(indeg);
        let head = 0;
        while (head < queue.length) {
            const cur = queue[head++];
            for (const nxt of (succ.get(cur) || [])) {
                layer.set(nxt, Math.max(layer.get(nxt) || 0, (layer.get(cur) || 0) + 1));
                indegWork.set(nxt, indegWork.get(nxt) - 1);
                if (indegWork.get(nxt) === 0) queue.push(nxt);
            }
        }
        const NODE_W = 150, NODE_H = 56, GAP_X = 60, GAP_Y = 24;
        const byLayer = new Map();
        for (const r of connected) {
            const l = layer.get(r.id) || 0;
            if (!byLayer.has(l)) byLayer.set(l, []);
            byLayer.get(l).push(r);
        }
        const pos = new Map();
        const order = new Map();  // id -> index within its layer
        const nodes = [];
        const pushNode = (r, x, y) => {
            pos.set(r.id, { x, y });
            nodes.push({
                id: r.id, name: this.recName(r), x, y, w: NODE_W, h: NODE_H,
                critical: !!r[this.props.archInfo.criticalPath],
                progress: Math.round(r._progress || 0),
            });
        };
        let maxRows = 0;
        for (const [l, group] of [...byLayer.entries()].sort((a, b) => a[0] - b[0])) {
            if (l > 0) {
                const bary = (r) => {
                    const ps = (predsOf.get(r.id) || []).filter(id => order.has(id));
                    if (!ps.length) return Infinity;
                    return ps.reduce((s, id) => s + order.get(id), 0) / ps.length;
                };
                group.sort((a, b) => bary(a) - bary(b));
            }
            group.forEach((r, i) => {
                order.set(r.id, i);
                pushNode(r, l * (NODE_W + GAP_X) + 20, i * (NODE_H + GAP_Y) + 20);
            });
            maxRows = Math.max(maxRows, group.length);
        }
        // Unlinked tasks: a separate band under the graph, wrapped in rows.
        const bandTop = (maxRows ? maxRows * (NODE_H + GAP_Y) + 20 : 0) + (connected.length ? 40 : 20);
        const perRow = Math.max(4, byLayer.size);
        isolated.forEach((r, i) => {
            pushNode(r, (i % perRow) * (NODE_W + GAP_X) + 20,
                bandTop + Math.floor(i / perRow) * (NODE_H + GAP_Y));
        });
        const links = [];
        for (const e of edges) {
            const a = pos.get(e.from), b = pos.get(e.to);
            if (!a || !b) continue;
            links.push({
                x1: a.x + NODE_W, y1: a.y + NODE_H / 2,
                x2: b.x, y2: b.y + NODE_H / 2,
            });
        }
        const width = nodes.reduce((m, n) => Math.max(m, n.x + n.w), 200) + 40;
        const height = nodes.reduce((m, n) => Math.max(m, n.y + n.h), 200) + 40;
        return {
            nodes, links, width, height,
            isolatedTop: isolated.length && connected.length ? bandTop - 14 : null,
        };
    }
}

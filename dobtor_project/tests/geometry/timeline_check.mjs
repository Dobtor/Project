/**
 * Which axis a chart is drawn on, decided by the shipped gantt_timeline.js.
 *
 *   node dobtor_project/tests/geometry/timeline_check.mjs
 */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const src = readFileSync(
    resolve(here, "../../static/src/components/gantt_view/gantt_timeline.js"), "utf8");
const { isPlanningProject, isPlanningChart, settleRow, realDateSpan } = await import(
    "data:text/javascript;charset=utf-8," + encodeURIComponent(src));

const T0 = 946684800000;   // any stand-in for PLANNING_T0
const dated = (from, to) => ({ _realStart: from, _realEnd: to, _dateStart: from, _dateEnd: to });
const virtual = (offset = 0) => ({
    _realStart: null, _realEnd: null, _isVirtualDates: true,
    _dateStart: T0 + offset, _dateEnd: T0 + offset + 8,
});

// The server's answer (project._is_planning_project) wins over the loaded rows.
assert.equal(isPlanningProject(false, 5, [dated(5, 6), virtual(16)], true), true);
assert.equal(isPlanningProject(false, 5, [dated(5, 6), virtual(16)], false), false);
assert.equal(isPlanningProject("2026-01-01", 5, [virtual(16)], true), false);

// One date among planned tasks does not take the others' bars away ...
const planned = (offset) => ({ ...virtual(offset), _planOffset: offset });
assert.equal(isPlanningProject(false, null, [planned(16), dated(5, 6)]), true);
// ... but an undated task nobody placed is not a plan.
assert.equal(isPlanningProject(false, null, [planned(0), dated(5, 6)]), false);
// A dated task keeps the offset it once had; that is not a plan either.
assert.equal(isPlanningProject(false, null, [{ ...dated(5, 6), _planOffset: 16 }]), false);

// No schedule_start and no plan: planning only while nothing is dated.
assert.equal(isPlanningProject(false, null, [virtual(), virtual(8)]), true);
assert.equal(isPlanningProject(false, null, []), true);
assert.equal(isPlanningProject(false, null, [virtual(), virtual(), dated(5, 6)]), false);
assert.equal(isPlanningProject("2026-01-01", null, [virtual()]), false);
// Dated tasks hidden by a filter still count.
assert.equal(isPlanningProject(false, 5, [virtual()]), false);
// A task with only an end date is dated; a milestone deadline is not a task date.
assert.equal(isPlanningProject(false, null, [{ _realEnd: 9 }]), false);
assert.equal(isPlanningProject(false, null, [{ _isMilestoneRecord: true, _realEnd: 9 }]), true);

// Several projects: the planning axis only when all of them are planned.
const group = (mode) => ({ _isPlanningMode: mode });
assert.equal(isPlanningChart([group(true), group(true)]), true);
assert.equal(isPlanningChart([group(true), group(false)]), false);
assert.equal(isPlanningChart([]), false);

// On a calendar chart an undated row keeps its line and loses its T+0 dates.
let row = settleRow(virtual(16), false);
assert.deepEqual([row._dateStart, row._dateEnd, row._isVirtualDates, row._isUndated],
    [null, null, false, true]);
row = settleRow(virtual(16), true);
assert.deepEqual([row._dateStart, row._isVirtualDates], [T0 + 16, true]);
row = settleRow(dated(5, 6), false);
assert.deepEqual([row._dateStart, row._dateEnd, row._isUndated], [5, 6, undefined]);

// The span shown in the project header ignores the T+0 stand-ins.
assert.deepEqual(realDateSpan([virtual(), dated(5, 9), dated(3, 4), { _realEnd: 12 }]),
    { start: 3, end: 12 });
assert.deepEqual(realDateSpan([virtual()]), { start: null, end: null });

console.log("timeline_check: ok");

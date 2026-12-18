/** @odoo-module **/

/**
 * Which timeline a chart is drawn on — pure decisions, NO IMPORTS.
 *
 * A task is stored either with real dates (date_start / date_end) or, in
 * planning mode, with none: its position is then plan_offset working hours from
 * T+0. Planning rows are given FABRICATED dates around the year 2000 so that one
 * renderer can draw both, which means the two kinds must never share an axis.
 *
 * A project is in planning mode when it has no schedule_start AND none of its
 * tasks carries a real date. A missing schedule_start alone is not enough: it is
 * only written by the scheduler, so a project whose dates were typed in, or set
 * by another module, has none — and was drawn as T+9694.
 */

/** Whether the row carries a date somebody stored, as opposed to a T+0 one. */
export function hasRealDate(row) {
    return Boolean(!row._isMilestoneRecord && (row._realStart || row._realEnd));
}

/**
 * @param {any} scheduleStart the project's stored schedule_start
 * @param {any} firstTaskDate earliest task date known to the server; covers the
 *   tasks a search filter left out, so the mode does not flip with the filter
 * @param {Object[]} rows the project's loaded tasks
 */
export function isPlanningProject(scheduleStart, firstTaskDate, rows = []) {
    return !scheduleStart && !firstTaskDate && !rows.some(hasRealDate);
}

/**
 * One chart has one axis. With several projects on it, the planning axis is used
 * only when every one of them is in planning mode.
 */
export function isPlanningChart(groups = []) {
    return groups.length > 0 && groups.every(g => g._isPlanningMode);
}

/**
 * Take a row without dates off a calendar chart (in place).
 *
 * Its T+0 dates would stretch the axis from 2000 to today. There is no honest
 * date to draw it at, so it keeps its line in the outline and loses its bar
 * until somebody gives it a date.
 */
export function settleRow(row, planningChart) {
    if (planningChart || !row._isVirtualDates) return row;
    row._isVirtualDates = false;
    row._isUndated = true;
    row._dateStart = null;
    row._dateEnd = row._realEnd || null;
    return row;
}

/** Earliest start and latest end among the rows' real dates. */
export function realDateSpan(rows = []) {
    let start = null;
    let end = null;
    for (const row of rows) {
        if (!hasRealDate(row)) continue;
        const from = row._realStart || row._realEnd;
        const to = row._realEnd || row._realStart;
        if (!start || from < start) start = from;
        if (!end || to > end) end = to;
    }
    return { start, end };
}

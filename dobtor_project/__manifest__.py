# -*- coding: utf-8 -*-
{
    "name": "Dobtor Project - Gantt Native",
    "summary": "Native Gantt View for Project Management with Scheduling Engine",
    "description": """
Dobtor Project - Gantt Native View for Odoo 18
===============================================

This module provides a comprehensive Gantt chart view for project management with:

* Native Gantt View (ganttaps)
* Forward/Backward Scheduling Engine
* Task Predecessors and Dependencies (FS, SS, FF, SF)
* Critical Path Analysis
* Resource Management and Load Control
* Calendar Integration
* Detail Planning
* Color Customization
* Export/Import Functionality
* PDF Report Generation

Migrated from Odoo 12 modules:
- web_gantt_native
- web_widget_colorpicker
- web_widget_time_delta
- project_native
- project_native_exchange
- project_native_report
    """,
    "category": "Project",
    "version": "18.0.1.5.1",
    "author": "Dobtor S.I.",
    "license": "OPL-1",
    "website": "https://www.dobtor.com",
    "depends": [
        "project",
        "hr_timesheet",
        "resource",
        "web",
    ],
    "data": [
        "security/dobtor_project_security.xml",
        "security/ir.model.access.csv",
        "views/project_project_views.xml",
        "views/project_task_views.xml",
        "views/project_task_resource_views.xml",
        "views/resource_views.xml",
        "wizard/project_exchange_views.xml",
        "wizard/task_progress_report_views.xml",
        "report/project_gantt_report.xml",
    ],
    "assets": {
        "web.assets_backend": [
            # SCSS
            "dobtor_project/static/src/scss/gantt_native.scss",
            # Gantt View Components - ordered by dependency
            "dobtor_project/static/src/components/gantt_view/gantt_utils.js",
            "dobtor_project/static/src/components/gantt_view/gantt_timeline.js",
            "dobtor_project/static/src/components/gantt_view/gantt_preview.js",
            "dobtor_project/static/src/components/gantt_view/gantt_arch_parser.js",
            "dobtor_project/static/src/components/gantt_view/gantt_scrollmap.js",
            "dobtor_project/static/src/components/gantt_view/gantt_worktime.js",
            "dobtor_project/static/src/components/gantt_view/gantt_plan_axis.js",
            "dobtor_project/static/src/components/gantt_view/gantt_arrow_path.js",
            "dobtor_project/static/src/components/gantt_view/gantt_arrows.js",
            "dobtor_project/static/src/components/gantt_view/gantt_arrow_draw_hook.js",
            "dobtor_project/static/src/components/gantt_view/gantt_bar_drag_hook.js",
            "dobtor_project/static/src/components/gantt_view/gantt_bar_resize_hook.js",
            "dobtor_project/static/src/components/gantt_view/gantt_deadline_drag_hook.js",
            "dobtor_project/static/src/components/gantt_view/gantt_progress_drag_hook.js",
            "dobtor_project/static/src/components/gantt_view/gantt_marquee_hook.js",
            "dobtor_project/static/src/components/gantt_view/gantt_tree_drag_hook.js",
            "dobtor_project/static/src/components/gantt_view/gantt_gutter_hook.js",
            "dobtor_project/static/src/components/gantt_view/gantt_context_menu.js",
            "dobtor_project/static/src/components/gantt_view/gantt_tooltip.js",
            "dobtor_project/static/src/components/gantt_view/gantt_inspector.js",
            "dobtor_project/static/src/components/gantt_view/gantt_alt_views.js",
            "dobtor_project/static/src/components/gantt_view/gantt_model.js",
            "dobtor_project/static/src/components/gantt_view/gantt_colors.js",
            "dobtor_project/static/src/components/gantt_view/gantt_renderer_axis.js",
            "dobtor_project/static/src/components/gantt_view/gantt_renderer_gestures.js",
            "dobtor_project/static/src/components/gantt_view/gantt_renderer.js",
            "dobtor_project/static/src/components/gantt_view/gantt_controller.js",
            "dobtor_project/static/src/components/gantt_view/gantt_view.js",
            "dobtor_project/static/src/components/gantt_view/gantt_view.xml",
        ],
    },
    "post_init_hook": "_post_init_hook",
    "installable": True,
    "auto_install": False,
    "application": False,
}

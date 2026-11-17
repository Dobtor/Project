# -*- coding: utf-8 -*-
"""Load factors and capacities typed as percentages.

``project.task.resource.link.load_factor`` and ``resource.resource.max_capacity``
are fractions (1.0 = 100 %) — that is what the calendar engine, the cost roll-up
and the overload check compute with. The task form labelled the column "負載 %"
and showed a raw float, so users typed 100 for "full time"; the overload message
then multiplied by 100 again and read "負載 19000% 超過容量 10000%", and the
calendar engine treated the task as a hundred people.

The views now use the percentage widget (type 100, store 1.0). This converts the
values already entered the old way: nothing above 10 (= 1000 %) is a plausible
fraction, so such values are divided by 100.
"""
import logging

_logger = logging.getLogger(__name__)

THRESHOLD = 10.0


def migrate(cr, version):
    if not version:
        return
    cr.execute(
        "UPDATE project_task_resource_link SET load_factor = load_factor / 100.0 "
        "WHERE load_factor > %s", (THRESHOLD,))
    links = cr.rowcount
    cr.execute(
        "UPDATE resource_resource SET max_capacity = max_capacity / 100.0 "
        "WHERE max_capacity > %s", (THRESHOLD,))
    resources = cr.rowcount
    if links or resources:
        _logger.info(
            "dobtor_project: converted %s load factor(s) and %s capacity value(s) "
            "from percent to fraction", links, resources)

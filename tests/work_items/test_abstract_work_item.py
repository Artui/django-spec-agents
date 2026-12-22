from __future__ import annotations

from django.db import models

from django_spec_agents.work_items.abstract_work_item import AbstractWorkItem


def test_a_project_can_add_its_own_constraint_to_the_inherited_ones() -> None:
    added = models.UniqueConstraint(fields=["queue_run_id"], name="one_item_per_queue_run")

    class ExtendedWorkItem(AbstractWorkItem):
        class Meta(AbstractWorkItem.Meta):
            abstract = True
            constraints = AbstractWorkItem.Meta.constraints + [added]

    assert [c.name for c in ExtendedWorkItem._meta.constraints] == [
        "%(app_label)s_%(class)s_dedupe",
        "one_item_per_queue_run",
    ]

from __future__ import annotations

from functools import partial
from typing import Any

from django.db import router, transaction

from django_spec_agents.contrib.store.models import WidgetAttachment
from django_spec_agents.contrib.store.utils import delete_unreferenced, widget_key
from django_spec_agents.widgets.abstract_widget import AbstractWidget


def release_widget_attachments(sender: Any, instance: AbstractWidget, **kwargs: Any) -> None:
    """Drop a deleted widget's references now, and the files nothing else refers to on commit."""
    links = WidgetAttachment.objects.filter(widget_key=widget_key(instance))
    released = list(links.values_list("attachment_id", flat=True))
    links.delete()
    if released:
        using = router.db_for_write(WidgetAttachment)
        transaction.on_commit(partial(delete_unreferenced, released), using=using)


__all__ = ["release_widget_attachments"]

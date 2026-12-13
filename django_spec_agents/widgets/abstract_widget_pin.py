from __future__ import annotations

from django.conf import settings
from django.db import models


class AbstractWidgetPin(models.Model):
    """One viewer's pin of a widget, at their own `position`: a shared widget stays as it is.

    The consumer adds `widget`, a foreign key to its own widget model, and its `Meta`
    inherits this one, which allows one pin per viewer and widget.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    position = models.PositiveIntegerField(default=0)

    class Meta:
        abstract = True
        ordering = ("position", "pk")
        constraints = (
            models.UniqueConstraint(
                fields=("user", "widget"), name="%(app_label)s_%(class)s_one_per_viewer"
            ),
        )


__all__ = ["AbstractWidgetPin"]

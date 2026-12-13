from __future__ import annotations

from django_spec_agents.widgets.abstract_widget import AbstractWidget


class UnguardedWidget(AbstractWidget):
    """Installed with no policy: the system check refuses it."""

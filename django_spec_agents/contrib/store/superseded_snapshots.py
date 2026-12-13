from __future__ import annotations

from django.db.models import F, OuterRef, Q, QuerySet, Subquery

from django_spec_agents.contrib.store.models import StoredSnapshot


def superseded_snapshots(rows: QuerySet[StoredSnapshot]) -> QuerySet[StoredSnapshot]:
    """The rows of ``rows`` no ``latest_snapshot`` read can return, judged per owner and run."""
    same_run = StoredSnapshot.objects.filter(
        owner_id=OuterRef("owner_id"), run_id=OuterRef("run_id")
    ).order_by("-id")
    newest = Subquery(same_run.values("id")[:1])
    newest_complete = Subquery(same_run.filter(state="complete").values("id")[:1])
    return (
        rows.annotate(_newest=newest, _newest_complete=newest_complete)
        .filter(Q(_newest_complete__gt=F("id")) | Q(state="interrupted", _newest__gt=F("id")))
        .order_by()
    )


__all__ = ["superseded_snapshots"]

"""Give approval claims a table, move the ones held as tool effects, and refuse new ones there.

It is one transaction, so no moment exists in which two releases can both claim an approval.
"""

from typing import Any

import django
from django.db import migrations, models

LABEL = "django_spec_agents_store"
CLAIMED = "approval_claimed"
SETTLED = "approval_settled"
KEY_PREFIX = "approval:"
BATCH = 1000

# Django 5.1 renamed the argument, and 6.0 removed the old name.
NOT_A_CLAIM: dict[str, Any] = {
    "condition" if django.VERSION >= (5, 1) else "check": ~models.Q(status__in=[CLAIMED, SETTLED])
}


def _lock(schema_editor, model):
    """Keep a claim or a settle of another process from landing between the copy and the delete."""
    if schema_editor.connection.vendor == "postgresql":
        table = schema_editor.quote_name(model._meta.db_table)
        schema_editor.execute(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE")


def _move(rows, into, build):
    into.bulk_create((build(row) for row in rows.iterator()), batch_size=BATCH)
    rows.delete()


def to_claims(apps, schema_editor):
    db = schema_editor.connection.alias
    effect = apps.get_model(LABEL, "StoredToolEffect")
    claim = apps.get_model(LABEL, "StoredApprovalClaim")
    _lock(schema_editor, effect)

    def build(row):
        # Settling a row had overwritten the end of its lease, so both columns take that time.
        return claim(
            owner_id=row.owner_id,
            run_id=row.run_id,
            tool_call_digest=row.tool_call_id.removeprefix(KEY_PREFIX),
            claimed_by=row.idempotency_key,
            claimed_at=row.started_at,
            lease_expires_at=row.ended_at,
            settled_at=row.ended_at if row.status == SETTLED else None,
        )

    rows = effect.objects.using(db).filter(status__in=[CLAIMED, SETTLED])
    _move(rows, claim.objects.using(db), build)


def to_effects(apps, schema_editor):
    db = schema_editor.connection.alias
    effect = apps.get_model(LABEL, "StoredToolEffect")
    claim = apps.get_model(LABEL, "StoredApprovalClaim")
    _lock(schema_editor, claim)

    def build(row):
        return effect(
            owner_id=row.owner_id,
            run_id=row.run_id,
            tool_call_id=f"{KEY_PREFIX}{row.tool_call_digest}",
            tool_name="",
            status=CLAIMED if row.settled_at is None else SETTLED,
            started_at=row.claimed_at,
            ended_at=row.settled_at or row.lease_expires_at,
            idempotency_key=row.claimed_by,
        )

    _move(claim.objects.using(db).all(), effect.objects.using(db), build)


class Migration(migrations.Migration):
    dependencies = [
        ("django_spec_agents_store", "0015_widget_attachment"),
    ]

    operations = [
        migrations.CreateModel(
            name="StoredApprovalClaim",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("owner_id", models.CharField(blank=True, default="", max_length=255)),
                ("run_id", models.CharField(max_length=255)),
                ("tool_call_digest", models.CharField(max_length=64)),
                ("claimed_by", models.TextField()),
                ("claimed_at", models.DateTimeField()),
                ("lease_expires_at", models.DateTimeField()),
                (
                    "settled_at",
                    models.DateTimeField(blank=True, default=None, null=True),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("owner_id", "run_id", "tool_call_digest"),
                        name="django_spec_agents_approval_claim_owner_run_call_unique",
                    )
                ],
            },
        ),
        migrations.RunPython(to_claims, to_effects),
        migrations.AddConstraint(
            model_name="storedtooleffect",
            constraint=models.CheckConstraint(
                **NOT_A_CLAIM,
                name="django_spec_agents_tool_effect_is_no_approval_claim",
            ),
        ),
    ]

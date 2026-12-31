"""Keep the keys a retry is sent with; the event constraint replaces the index it covers."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("django_spec_agents_store", "0017_indexes_match_queries"),
    ]

    operations = [
        migrations.CreateModel(
            name="StoredSnapshotKey",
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
                ("idempotency_digest", models.CharField(max_length=64)),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("owner_id", "run_id", "idempotency_digest"),
                        name="django_spec_agents_snapshot_key_owner_run_key_unique",
                    )
                ],
            },
        ),
        migrations.AddField(
            model_name="storedrun",
            name="registration_id",
            field=models.TextField(blank=True, default=None, null=True),
        ),
        migrations.AddField(
            model_name="storedsnapshot",
            name="idempotency_key",
            field=models.TextField(blank=True, default=None, null=True),
        ),
        migrations.AddField(
            model_name="storedstepevent",
            name="idempotency_digest",
            field=models.CharField(blank=True, default=None, max_length=64, null=True),
        ),
        migrations.AddField(
            model_name="storedstepevent",
            name="idempotency_key",
            field=models.TextField(blank=True, default=None, null=True),
        ),
        migrations.AddConstraint(
            model_name="storedstepevent",
            constraint=models.UniqueConstraint(
                fields=("owner_id", "run_id", "idempotency_digest"),
                name="django_spec_agents_step_event_owner_run_key_unique",
            ),
        ),
        migrations.RemoveIndex(
            model_name="storedstepevent",
            name="django_spec_owner_i_6c7e72_idx",
        ),
    ]

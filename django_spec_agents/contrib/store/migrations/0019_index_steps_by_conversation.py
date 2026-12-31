"""Find a thread's snapshots and step events without reading all of its owner's."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("django_spec_agents_store", "0018_step_retry_keys"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="storedsnapshot",
            index=models.Index(
                fields=["owner_id", "conversation_id", "run_id"],
                name="django_spec_owner_i_193391_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="storedstepevent",
            index=models.Index(
                fields=["owner_id", "conversation_id", "run_id"],
                name="django_spec_owner_i_03a905_idx",
            ),
        ),
    ]

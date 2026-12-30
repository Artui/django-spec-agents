"""Match the indexes to the store's queries; the new ones come first, so none is missed."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("django_spec_agents_store", "0016_approval_claims"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="storedconversation",
            index=models.Index(
                fields=["owner_id", "scope", "-updated_at"],
                name="django_spec_owner_i_25e206_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="storedrun",
            index=models.Index(
                fields=["owner_id", "conversation_id", "started_at"],
                name="django_spec_owner_i_6b1351_idx",
            ),
        ),
        migrations.RemoveIndex(
            model_name="storedattachment",
            name="django_spec_owner_i_d45445_idx",
        ),
        migrations.RemoveIndex(
            model_name="storedconversation",
            name="django_spec_owner_i_173ba7_idx",
        ),
        migrations.RemoveIndex(
            model_name="storedtooleffect",
            name="django_spec_owner_i_0b5512_idx",
        ),
        migrations.AlterField(
            model_name="conversationattachment",
            name="conversation",
            field=models.ForeignKey(
                db_index=False,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="attachment_links",
                to="django_spec_agents_store.storedconversation",
            ),
        ),
        migrations.AlterField(
            model_name="storedmessage",
            name="conversation",
            field=models.ForeignKey(
                db_index=False,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="message_rows",
                to="django_spec_agents_store.storedconversation",
            ),
        ),
        migrations.AlterField(
            model_name="storedrunevent",
            name="log",
            field=models.ForeignKey(
                db_index=False,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="events",
                to="django_spec_agents_store.storedrunlog",
            ),
        ),
    ]

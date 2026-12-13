import hashlib
import json

from django.db import migrations, transaction


def _digest(message):
    # A frozen copy of ``contrib.store.utils.message_digest``. Were the two to part, the
    # next save of a copied thread would rewrite its rows once and lose nothing.
    text = json.dumps(message, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def copy_to_rows(apps, schema_editor):
    """Give every message its row, one conversation per transaction, so it can be repeated."""
    db = schema_editor.connection.alias
    conversations = apps.get_model("django_spec_agents_store", "StoredConversation").objects
    rows = apps.get_model("django_spec_agents_store", "StoredMessage").objects
    for pk in list(conversations.using(db).order_by("pk").values_list("pk", flat=True)):
        messages = conversations.using(db).values_list("messages", flat=True).get(pk=pk)
        if not isinstance(messages, list):
            raise ValueError(
                f"StoredConversation {pk} holds {type(messages).__name__} in messages, not a "
                "list. Correct or delete that row, then run migrate again."
            )
        with transaction.atomic(using=db):
            rows.using(db).filter(conversation_id=pk).delete()
            rows.using(db).bulk_create(
                rows.model(
                    conversation_id=pk, position=position, body=message, digest=_digest(message)
                )
                for position, message in enumerate(messages)
            )


def copy_to_column(apps, schema_editor):
    """Rebuild each conversation's column from its rows."""
    db = schema_editor.connection.alias
    conversations = apps.get_model("django_spec_agents_store", "StoredConversation").objects
    rows = apps.get_model("django_spec_agents_store", "StoredMessage").objects
    for pk in list(conversations.using(db).order_by("pk").values_list("pk", flat=True)):
        bodies = rows.using(db).filter(conversation_id=pk).order_by("position")
        conversations.using(db).filter(pk=pk).update(
            messages=list(bodies.values_list("body", flat=True))
        )


class Migration(migrations.Migration):
    # PostgreSQL refuses to alter a table with pending foreign-key checks, and one
    # transaction over every transcript would be long: each conversation commits alone.
    atomic = False

    dependencies = [
        ("django_spec_agents_store", "0012_stored_message"),
    ]

    operations = [
        migrations.RunPython(copy_to_rows, copy_to_column),
    ]

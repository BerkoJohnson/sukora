from django.conf import settings
from django.db import migrations, models


def _actor_name_snapshot(actor):
    if actor is None:
        return "Unavailable (legacy record)"
    first_name = (getattr(actor, "first_name", "") or "").strip()
    last_name = (getattr(actor, "last_name", "") or "").strip()
    full_name = " ".join(part for part in (first_name, last_name) if part)
    return (
        full_name
        or (getattr(actor, "full_name", "") or "").strip()
        or getattr(actor, "username", "")
        or "Unavailable (legacy record)"
    )


def _backfill_actor_name(
    apps,
    database,
    model_name,
    actor_field,
    snapshot_field,
    missing_actor_is_expected,
):
    Model = apps.get_model("core", model_name)
    records = Model.objects.using(database).select_related(actor_field)
    for record in records.iterator():
        if getattr(record, snapshot_field):
            continue
        actor_id = getattr(record, f"{actor_field}_id")
        if not actor_id and not missing_actor_is_expected(record):
            continue
        actor = getattr(record, actor_field) if actor_id else None
        setattr(record, snapshot_field, _actor_name_snapshot(actor))
        record.save(using=database, update_fields=[snapshot_field])


def _backfill_actor_name_snapshots(apps, schema_editor):
    database = schema_editor.connection.alias
    _backfill_actor_name(
        apps,
        database,
        "DisciplinaryRecord",
        "logged_by",
        "logged_by_name_snapshot",
        lambda record: True,
    )
    _backfill_actor_name(
        apps,
        database,
        "DisciplinaryRecord",
        "corrected_by",
        "corrected_by_name_snapshot",
        lambda record: record.corrected_at is not None,
    )
    _backfill_actor_name(
        apps,
        database,
        "RollCallCorrection",
        "requested_by",
        "requested_by_name_snapshot",
        lambda record: True,
    )
    _backfill_actor_name(
        apps,
        database,
        "RollCallCorrection",
        "reviewed_by",
        "reviewed_by_name_snapshot",
        lambda record: (
            record.reviewed_at is not None
            or record.status in ("approved", "rejected")
        ),
    )
    _backfill_actor_name(
        apps,
        database,
        "RollCallAbsenceFollowUp",
        "resolved_by",
        "resolved_by_name_snapshot",
        lambda record: (
            record.resolved_at is not None or record.status != "Pending"
        ),
    )
    _backfill_actor_name(
        apps,
        database,
        "LateReturnIncident",
        "owner",
        "owner_name_snapshot",
        lambda record: True,
    )
    _backfill_actor_name(
        apps,
        database,
        "LateReturnIncident",
        "resolved_by",
        "resolved_by_name_snapshot",
        lambda record: (
            record.resolved_at is not None
            or record.status in ("resolved", "closed")
        ),
    )


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0053_alter_exeat_guardian_decision"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="disciplinaryrecord",
            name="logged_by_name_snapshot",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="disciplinaryrecord",
            name="corrected_by_name_snapshot",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="rollcallcorrection",
            name="requested_by_name_snapshot",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="rollcallcorrection",
            name="reviewed_by_name_snapshot",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="rollcallabsencefollowup",
            name="resolved_by_name_snapshot",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="latereturnincident",
            name="owner_name_snapshot",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="latereturnincident",
            name="resolved_by_name_snapshot",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.RunPython(
            _backfill_actor_name_snapshots,
            migrations.RunPython.noop,
        ),
    ]

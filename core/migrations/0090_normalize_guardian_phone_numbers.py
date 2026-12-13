from django.db import migrations

def normalize_guardians(apps, schema_editor):
    Guardian = apps.get_model("core", "Guardian")
    for guardian in Guardian.objects.all().iterator():
        def normalize(value):
            if not value:
                return ""
            digits = "".join(character for character in str(value) if character.isdigit())
            if digits.startswith("233"):
                return "+" + digits
            if digits.startswith("0") and len(digits) >= 9:
                return "+233" + digits.lstrip("0")
            return "+" + digits if digits else ""

        phone = normalize(guardian.phone_number)
        alt_phone = normalize(guardian.alt_phone_number)
        updates = []
        if phone and phone != guardian.phone_number:
            guardian.phone_number = phone
            updates.append("phone_number")
        if alt_phone != (guardian.alt_phone_number or ""):
            guardian.alt_phone_number = alt_phone or None
            updates.append("alt_phone_number")
        if updates:
            guardian.save(update_fields=updates)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0089_lesson_attendance_unique_constraints"),
    ]

    operations = [
        migrations.RunPython(normalize_guardians, migrations.RunPython.noop),
    ]

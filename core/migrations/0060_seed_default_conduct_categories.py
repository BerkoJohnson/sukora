# Generated for the tenant Configuration hub.

import uuid

from django.db import migrations


DEFAULT_CONDUCT_CATEGORIES = [
    ("lateness", "Lateness", "Minor", "Counsel the student and notify the house staff"),
    ("absenteeism", "Absenteeism", "Minor", "Check the reason and inform the house staff"),
    ("unpreparedness", "Failure to prepare for class or duties", "Minor", "Counsel and give a new deadline"),
    ("dress-code", "Improper school dress", "Minor", "Ask the student to correct the dress"),
    ("class-disruption", "Disrupting teaching or school activities", "Minor", "Warn the student and document the incident"),
    ("inappropriate-language", "Use of offensive or abusive language", "Major", "Counsel and involve the housemaster or tutor"),
    ("bullying", "Bullying or threatening another person", "Major", "Investigate immediately and involve guardians"),
    ("fighting", "Fighting or physical aggression", "Major", "Separate the students and investigate promptly"),
    ("truancy", "Leaving class, dormitory, or school grounds without permission", "Major", "Investigate and involve the guardian if needed"),
    ("theft", "Stealing or possession of stolen property", "Critical", "Report promptly and involve the appropriate school leaders"),
    ("exam-malpractice", "Examination malpractice or cheating", "Critical", "Refer the case through the school's examination process"),
    ("vandalism", "Damage or destruction of school property", "Major", "Assess damage and require restitution where appropriate"),
    ("drug-substance", "Possession or use of prohibited drugs or substances", "Critical", "Follow the school's safeguarding and reporting process"),
    ("sexual-misconduct", "Sexual harassment or inappropriate conduct", "Critical", "Report under the safeguarding policy and protect all students involved"),
    ("insubordination", "Refusal to follow a lawful school instruction", "Major", "Counsel and involve senior school staff"),
]


def seed_default_conduct_categories(apps, schema_editor):
    DisciplinaryCode = apps.get_model("core", "DisciplinaryCode")
    for code, name, severity, default_action in DEFAULT_CONDUCT_CATEGORIES:
        DisciplinaryCode.objects.get_or_create(
            code=code,
            defaults={
                "id": uuid.uuid4(),
                "name": name,
                "severity": severity,
                "default_action": default_action,
                "description": "",
                "is_active": True,
            },
        )


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0059_disciplinarycode_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_default_conduct_categories, migrations.RunPython.noop),
    ]

import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django_pgschemas.schema import activate_public

from platform_console.decorators import PLATFORM_ROLES
from tenancy.services.audit import record_platform_event


class Command(BaseCommand):
    help = "Create a platform console operator and assign a platform role."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--email", default="")
        parser.add_argument(
            "--role",
            choices=PLATFORM_ROLES,
            default="platform_owner",
        )

    def handle(self, *args, **options):
        activate_public()
        username = options["username"].strip()
        if not username:
            raise CommandError("A non-empty username is required.")

        user_model = get_user_model()
        if user_model.objects.filter(username__iexact=username).exists():
            raise CommandError(f"User {username!r} already exists.")

        password = getpass.getpass("Password: ")
        confirmation = getpass.getpass("Password (again): ")
        if password != confirmation:
            raise CommandError("The passwords did not match.")

        user = user_model(username=username, email=options["email"].strip())
        try:
            validate_password(password, user=user)
        except ValidationError as error:
            raise CommandError(str(error)) from error

        with transaction.atomic():
            user = user_model.objects.create_user(
                username=username,
                email=options["email"].strip(),
                password=password,
                is_staff=True,
            )
            group, _ = Group.objects.get_or_create(name=options["role"])
            user.groups.add(group)
            record_platform_event(
                action="platform_operator_create",
                tenant_schema="all",
                detail=f"Created platform operator {username!r}.",
                operator="cli",
                metadata={"username": username, "role": options["role"]},
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Created platform operator {username!r} with role "
                f"{options['role']!r}."
            )
        )

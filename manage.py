#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import sys


def main():
    """Run administrative tasks."""
    explicit_env_settings = os.environ.get("DJANGO_SETTINGS_MODULE", "").strip()
    from schoolsystem.settings.runtime import select_settings

    if not explicit_env_settings:
        # Importing schoolsystem triggers schoolsystem/__init__.py -> celery.py,
        # which calls os.environ.setdefault("DJANGO_SETTINGS_MODULE", ...).
        # Clear that side-effect so command-specific settings selection works.
        os.environ.pop("DJANGO_SETTINGS_MODULE", None)

    arguments = sys.argv[1:]
    command_index = 0
    while command_index < len(arguments):
        argument = arguments[command_index]
        if argument in {"--settings", "--pythonpath", "--verbosity", "-v"}:
            command_index += 2
        elif argument.startswith("-"):
            command_index += 1
        else:
            break
    command_name = (
        arguments[command_index] if command_index < len(arguments) else ""
    )
    is_migrate_neon = command_name == "migrate_neon"
    is_collectstatic = command_name == "collectstatic"
    has_settings_option = any(
        argument == "--settings" or argument.startswith("--settings=")
        for argument in arguments
    )
    if is_migrate_neon:
        # A database migration does not dispatch background tasks or need a broker.
        os.environ["BACKGROUND_JOBS_ENABLED"] = "false"
        if not has_settings_option:
            os.environ["DJANGO_SETTINGS_MODULE"] = (
                "schoolsystem.settings.production"
            )
    elif is_collectstatic and not has_settings_option:
        # Static collection must always write the hashed manifest and fingerprinted
        # assets rather than falling back to development's unhashed StaticFilesStorage.
        selected = explicit_env_settings or select_settings()
        if selected == "schoolsystem.settings.development":
            selected = "schoolsystem.settings.build"
        os.environ["DJANGO_SETTINGS_MODULE"] = selected
    else:
        os.environ.setdefault(
            "DJANGO_SETTINGS_MODULE",
            explicit_env_settings or select_settings(),
        )
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)


if       __name__ == '__main__':
    main()

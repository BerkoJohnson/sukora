"""Select default settings without inferring production from a bound port."""

import os
from pathlib import Path
from dotenv import dotenv_values

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_ENV_PATH = BASE_DIR / ".env"


def select_settings(environ=None, env_path=None):
    use_default_environ = environ is None
    active_environ = os.environ if use_default_environ else environ
    configured = active_environ.get("DJANGO_SETTINGS_MODULE", "").strip()
    if configured:
        return configured
    if active_environ.get("RENDER", "").strip().lower() == "true":
        return "schoolsystem.settings.production"
    if (
        (use_default_environ or env_path is not None)
        and "DJANGO_SETTINGS_MODULE" not in active_environ
    ):
        resolved_env_path = DEFAULT_ENV_PATH if env_path is None else Path(env_path)
        if resolved_env_path.is_file():
            dotenv_values_map = dotenv_values(dotenv_path=resolved_env_path)
            dotenv_configured = (
                dotenv_values_map.get("DJANGO_SETTINGS_MODULE") or ""
            ).strip()
            if dotenv_configured:
                return dotenv_configured
    return "schoolsystem.settings.development"

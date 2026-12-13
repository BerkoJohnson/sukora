"""
WSGI config for schoolsystem project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.1/howto/deployment/wsgi/
"""

import os

from django.core.wsgi import get_wsgi_application

from schoolsystem.settings.runtime import select_settings

os.environ.setdefault("DJANGO_SETTINGS_MODULE", select_settings())

application = get_wsgi_application()

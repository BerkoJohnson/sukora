import os
from .base import *


SECRET_KEY = os.getenv('DJANGO_SECRET_KEY', 'default-insecure-key-for-dev')
DEBUG = os.getenv('DEBUG', 'True') == 'True'
CELERY_ALLOW_LOOPBACK_BROKER = True
# Both modes share one local Redis. Tasks queued with tenancy off carry no school
# schema, so a multi-school worker must never receive them.
CELERY_TASK_DEFAULT_QUEUE = "celery" if TENANCY_ENABLED else "celery-single-school"

ALLOWED_HOSTS = (
    ["*"] if TENANCY_ENABLED else ["127.0.0.1", "localhost"]
)

DATABASES['default']['CONN_MAX_AGE'] = 0

INTERNAL_IPS = ['127.0.0.1']

# Keep the media backend selected in base settings while bypassing the
# manifest/collectstatic requirement for development static files.
STORAGES["staticfiles"] = {
    "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
}

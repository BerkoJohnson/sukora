import os
from contextvars import ContextVar

from celery import Celery
from celery.signals import task_postrun, task_prerun, worker_process_init


from schoolsystem.settings.runtime import select_settings

os.environ.setdefault("DJANGO_SETTINGS_MODULE", select_settings())

app = Celery("schoolsystem")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

_eager_previous_schemas: ContextVar[tuple] = ContextVar(
    "celery_eager_previous_schemas",
    default=(),
)


def _is_eager_task(kwargs) -> bool:
    task = kwargs.get("task") or kwargs.get("sender")
    return bool(getattr(getattr(task, "request", None), "is_eager", False))


@worker_process_init.connect
def close_db_connections_on_worker_init(**kwargs):
    """
    Close all database connections inherited from the parent process
    after a prefork worker process is spawned.

    Prevents worker child processes from sharing the same underlying
    socket descriptors to PostgreSQL.
    """
    from django.db import connections

    for conn in connections.all():
        conn.close()


@task_prerun.connect
def reset_connections_and_schema_on_task_prerun(**kwargs):
    """
    Clean up idle or stale connections before executing a task, and ensure
    the worker starts from a clean 'public' schema baseline.

    When a task runs eagerly inside an active tenant request or command,
    save the caller's active schema on a context stack so ``task_postrun``
    restores it instead of leaving the caller in 'public'.
    """
    from django.conf import settings
    from django.db import close_old_connections

    is_eager = _is_eager_task(kwargs)
    if not is_eager:
        close_old_connections()
    if getattr(settings, "TENANCY_ENABLED", False):
        try:
            from django_pgschemas.schema import activate_public, get_current_schema

            if is_eager:
                _eager_previous_schemas.set(
                    (*_eager_previous_schemas.get(), get_current_schema())
                )
            activate_public()
        except ImportError:
            pass


@task_postrun.connect
def reset_connections_and_schema_on_task_postrun(**kwargs):
    """
    Guarantee schema reset to 'public' and close expired connections after
    every task, preventing cross-tenant search_path contamination across
    long-running persistent worker processes.

    For eager tasks, restore the caller's prior schema instead of resetting
    to 'public', and leave connection lifecycle management to the caller.
    """
    from django.conf import settings
    from django.db import close_old_connections

    is_eager = _is_eager_task(kwargs)
    if getattr(settings, "TENANCY_ENABLED", False):
        try:
            from django_pgschemas.schema import activate, activate_public

            previous = None
            if is_eager:
                stack = _eager_previous_schemas.get()
                if stack:
                    previous = stack[-1]
                    _eager_previous_schemas.set(stack[:-1])

            if (
                previous is not None
                and getattr(previous, "schema_name", "public") != "public"
            ):
                activate(previous)
            else:
                activate_public()
        except ImportError:
            pass
    if not is_eager:
        close_old_connections()

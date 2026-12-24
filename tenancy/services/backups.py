import json
from datetime import datetime, timezone as datetime_timezone
from io import StringIO
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management import call_command

from tenancy.models import Tenant


class TenantBackupFailed(RuntimeError):
    """The backup command reported a failure."""


def run_tenant_backup(schema_name: str, *, operator: str) -> dict[str, Any]:
    """Back up one school with the same options as the automatic backup."""
    output = StringIO()
    call_command(
        "tenant_backup",
        schema=schema_name,
        include_media=True,
        allow_empty_media=True,
        verify=True,
        offsite=bool(settings.BACKUP_OFFSITE_BUCKET and settings.BACKUP_KMS_KEY_ID),
        operator=operator,
        json=True,
        verbosity=0,
        stdout=output,
    )
    result = json.loads(output.getvalue())["backups"][0]
    if result["status"] != "success":
        raise TenantBackupFailed(result.get("error") or "The backup did not finish.")
    return result


def tenant_backup_root() -> Path:
    return Path(settings.BASE_DIR) / ".private" / "backups" / "tenants"


def tenant_backup_directory(
    tenant: Tenant, *, base_directory: Path | None = None
) -> Path:
    root = Path(base_directory) if base_directory is not None else tenant_backup_root()
    return root / tenant.schema_name


def list_tenant_backups(
    tenant: Tenant, *, base_directory: Path | None = None
) -> list[dict[str, Any]]:
    root = Path(base_directory) if base_directory is not None else tenant_backup_root()
    tenant_directory = tenant_backup_directory(tenant, base_directory=root)
    resolved_root = root.resolve()
    resolved_directory = tenant_directory.resolve()
    if resolved_directory.parent != resolved_root:
        raise ValueError("Tenant backup path must be a direct child of the backup root.")
    if not resolved_directory.is_dir():
        return []

    artifacts = []
    for path in resolved_directory.iterdir():
        if not path.is_file() or path.suffix not in {".dump", ".sql", ".gz", ".sha256"}:
            continue
        stat = path.stat()
        artifacts.append(
            {
                "name": path.name,
                "size_bytes": stat.st_size,
                "modified_at": stat.st_mtime,
                "created_at": datetime.fromtimestamp(
                    stat.st_mtime, tz=datetime_timezone.utc
                ),
                "is_checksum": path.name.endswith(".sha256"),
            }
        )
    return sorted(artifacts, key=lambda item: item["modified_at"], reverse=True)

from pathlib import Path
from typing import Any

from django.conf import settings

from tenancy.models import Tenant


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
                "is_checksum": path.name.endswith(".sha256"),
            }
        )
    return sorted(artifacts, key=lambda item: item["modified_at"], reverse=True)

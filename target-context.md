# Target School and Deployment Context

## 1. Primary Target

The verified product target is Ghanaian Senior High Schools (SHS) and, by function, Senior High Technical Schools (SHTS). The application is designed around boarding and domestic operations, including houses, dormitories, exeat leave, evening roll call, gate movements, guardian notifications, discipline, student records, and school reports.

The repository does not establish a completed Basic School or Junior High School (JHS) product scope. Basic/JHS support should therefore be treated as a separate requirements decision, not an implied existing feature.

## 2. School Ownership and Scale

The school architecture is configurable, but ownership type and campus structure are not fully specified as completed product requirements:

- **Private versus assisted schools:** the platform can support per-school plans and entitlements, but Ghana private/assisted categorization is not documented as a certified functional requirement.
- **Single versus multi-campus schools:** the code supports separate tenants for separate schools and schema isolation, but it does not prove a complete in-school multi-campus hierarchy. A school network or multiple campuses should be modeled explicitly before rollout.
- **Single-school deployment:** the normal standalone option uses one PostgreSQL database and the `public` schema.
- **Multi-school deployment:** a platform deployment may isolate each school in its own PostgreSQL schema, routed by a verified domain.

The first documented use case is a Ghanaian pilot SHS with role-based boarding operations.

## 3. Deployment Options

### Render and Neon

- Django runs as a Render web service through Gunicorn.
- PostgreSQL is hosted on Neon.
- Schema-aware deployments must use the direct PostgreSQL endpoint, not a PgBouncer transaction-pooling endpoint containing `-pooler`.
- Optional media storage can use a private S3-compatible bucket.
- Optional Render workers and Beat services support Celery jobs.
- Render health checks use `/healthz`.
- The supplied staging Blueprint is web-only and sets background jobs disabled; Redis, worker, and Beat services must be configured explicitly for SMS or Celery scheduling.
- Neon direct PostgreSQL is required for schema-aware multi-tenancy. Transaction-pooler endpoints can break schema isolation.
- A live Render/Neon deployment is not claimed by this repository's documentation; each school should verify its own production environment.

### Ubuntu production VPS

- The documented VPS stack uses Ubuntu 24.04, PostgreSQL, Nginx, TLS, Gunicorn, and local or external media storage.
- Linux cron invokes `manage.py run_periodic_job` for scheduled work in the VPS deployment.
- Daily encrypted backups can combine schema dumps and full PostgreSQL dumps, retain recent local copies, and synchronize offsite.
- Spotty power or network availability should be covered at the school/network level with UPS for essential network and database equipment and planned backup testing.

### Operational constraints

- PostgreSQL is mandatory; SQLite is not supported.
- The production environment requires explicit secrets and Django administrator email settings.
- Scheduled jobs and SMS require Redis, workers, or cron to be confirmed operational.
- SMTP, offsite backups, credential rotation, support approval, and staging restore drills are required operational controls.
- Database and media restore authority requires the school and Eden Sys controls under the approved data-ownership policy.
- `/healthz` and `/live` bypass tenant resolution for readiness and liveness checks.
- Production settings require valid SMTP, explicit administrators, server email, PostgreSQL settings, and TLS/domain configuration.

## 4. Low-Bandwidth Handling

The implementation includes several low-bandwidth optimizations:

- Student portraits are normalized and downscaled to a maximum 800×800 size when uploaded.
- Lists and search results can request 160×160 thumbnails with lazy loading and caching.
- The PWA shell precaches core fingerprinted static assets.
- Server-rendered forms, HTMX indicators, and compact report views reduce some unnecessary full-page work.
- Static assets use compression and modern manifest storage.

Browser QA and PWA shell implementation are verified in the repository, while live network performance at a target school is not.

These optimizations improve load and interaction under slow or unstable connections, but they are not a claim of full application offline operation.

## 5. Offline and Connectivity Behavior

Current behavior includes:

- Gate, approval, and SMS pages display offline warnings.
- Submitted POST forms are locked to reduce accidental duplicate submissions.
- HTMX search controls expose request indicators.
- The PWA service worker caches the core application shell.
- `/healthz` performs a bounded PostgreSQL readiness check and returns 503 when the database is unavailable.
- Idempotency keys are documented for selected API mutations so clients can retry once connectivity returns.
- The PWA shell precaches core fingerprinted assets and does not itself provide an authoritative local database.

The repository does not contain a fully proven local data store or synchronization engine that queues and merges every workflow mutation offline. For boarding operations, staff should assume a hosted connection is required for authoritative submission, approval, gate status, and roll-call changes.

## 6. Spotty Power and Recovery

There is no dedicated on-device power-loss mode, but the approved recovery policy provides operational safeguards:

- Provisional RTO: 24 hours.
- Provisional RPO: 24 hours or better.
- Daily encrypted backups are approved, with offsite copy and staged restore testing.
- Restore and media recovery are subject to written school authorization and split-key custody.
- Remote support must be approved, scoped, logged, time-limited, and revocable.
- The system should be hosted on an internet connection and database service maintained with UPS or equivalent resilient power for local network/database equipment.
- Planned maintenance should occur outside academic hours; emergency downtime requires case-by-case agreement.
- Approved backup and restore practice includes daily encrypted backup copies, offsite storage, quarterly restore drills, and measured RTO/RPO. A staging restore has not been certified as complete in the repository notes.
- The school and vendor require split-key custody and written authorization for restores.

## 7. Recommended Rollout Profile

For a typical first deployment:

- Ghanaian SHS/SHTS boarding school
- Single school, one campus initially
- One primary verified school domain
- PostgreSQL and the Django application hosted on Render/Neon or a production Ubuntu VPS
- Background jobs enabled only after Redis/worker/cron delivery is tested
- SMS disabled until provider credentials, sender ID, worker, scheduler, and quota controls are verified
- Daily encrypted backups with offsite storage and restore testing
- Named accounts for all approvers and support staff
- Staff and network devices should have sufficient UPS coverage for power interruptions, with local-network and database equipment protected where the hosted deployment depends on them

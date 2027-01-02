# SUKORA School Management System

**A complete setup, operations and deployment guide.**
Written for new developers, system administrators and school administrators.

SUKORA is a complete school management system for Ghanaian KG, Primary, JHS, SHS and SHTS
schools. It manages student records, admissions, timetables, marks and report cards, school fees,
welfare and messages to parents. Schools with SHS or SHTS students also get houses and
dormitories, exeat (leave) passes, roll call, and gate control with QR codes. The same codebase can
run as a **single school** or as a **multi-school platform** where each school's data is kept in
its own PostgreSQL schema.

## Pilot user documentation

Role-based quick starts, the plain-language user manual, retention guidance,
and the accessibility/training checklists are in [`docs/`](docs/):

- [`docs/USER_MANUAL.md`](docs/USER_MANUAL.md)
- [`docs/QUICK_START_GATE_OFFICER.md`](docs/QUICK_START_GATE_OFFICER.md)
- [`docs/QUICK_START_HOUSEMASTER.md`](docs/QUICK_START_HOUSEMASTER.md)
- [`docs/QUICK_START_SENIOR_HOUSEMASTER.md`](docs/QUICK_START_SENIOR_HOUSEMASTER.md)
- [`docs/QUICK_START_MEDICAL_LEAD.md`](docs/QUICK_START_MEDICAL_LEAD.md)
- [`docs/QUICK_START_ADMINISTRATOR.md`](docs/QUICK_START_ADMINISTRATOR.md)
- [`docs/QUICK_START_HEADMASTER.md`](docs/QUICK_START_HEADMASTER.md)
- [`docs/QUICK_START_ACADEMIC_HEAD.md`](docs/QUICK_START_ACADEMIC_HEAD.md)
- [`docs/QUICK_START_DOMESTIC_HEAD.md`](docs/QUICK_START_DOMESTIC_HEAD.md)
- [`docs/QUICK_START_HOD.md`](docs/QUICK_START_HOD.md)
- [`docs/QUICK_START_FORM_MASTER.md`](docs/QUICK_START_FORM_MASTER.md)
- [`docs/QUICK_START_TEACHER.md`](docs/QUICK_START_TEACHER.md)
- [`docs/QUICK_START_HOUSE_TUTOR.md`](docs/QUICK_START_HOUSE_TUTOR.md)
- [`docs/QUICK_START_COUNSELLOR.md`](docs/QUICK_START_COUNSELLOR.md)
- [`docs/QUICK_START_BURSAR.md`](docs/QUICK_START_BURSAR.md)
- [`docs/QUICK_START_PTA.md`](docs/QUICK_START_PTA.md)
- [`docs/RETENTION_AND_DISPOSAL.md`](docs/RETENTION_AND_DISPOSAL.md)
- [`docs/TRAINING_AND_HANDOVER.md`](docs/TRAINING_AND_HANDOVER.md)
- [`docs/ACCESSIBILITY_CHECKLIST.md`](docs/ACCESSIBILITY_CHECKLIST.md)

---

## Table of Contents

1. [What This System Is](#1-what-this-system-is)
2. [Project Structure and Important Files](#2-project-structure-and-important-files)
3. [Prerequisites](#3-prerequisites)
4. [Local Installation](#4-local-installation)
5. [First Successful Run](#5-first-successful-run)
6. [Environment Variables Reference](#6-environment-variables-reference)
7. [Platform Commands and Administrative Operations](#7-platform-commands-and-administrative-operations)
8. [Background Services and Scheduled Tasks](#8-background-services-and-scheduled-tasks)
9. [Deploying Online: Render + Neon](#9-deploying-online-render--neon)
10. [Deploying & Operating on a Production VPS (Ubuntu 24.04)](#10-deploying--operating-on-a-production-vps-ubuntu-2404)
11. [Database Updates, Backups and Maintenance](#11-database-updates-backups-and-maintenance)
12. [Multi-School Tenancy Rollout](#12-multi-school-tenancy-rollout)
13. [Core Workflows and Access Control](#13-core-workflows-and-access-control)
14. [Troubleshooting](#14-troubleshooting)
15. [What Was Verified in This Audit](#15-what-was-verified-in-this-audit)

---

## 1. What This System Is

### 1.1 What it does

| Area | What the system does |
| :--- | :--- |
| **Houses & dormitories** | Records houses, dormitory blocks (male/female), rooms and capacities. |
| **Student records** | Admission number, index number (optional for KG, Primary and JHS), programme, class group, house, dormitory, room, guardian, photo. The registry and student record show each student's completion percentage for registration fields marked required. Imports from Excel/CSV. |
| **Exeat life cycle** | Staff request leave for a student, a housemaster approves or rejects it, the main gate records departure and return, and guardians receive SMS updates at each stage. |
| **Roll call** | Housemasters and house tutors start an attendance session, mark students present/absent/on-exeat, and follow up absences. Unfinished sessions expire automatically and are retained for review. |
| **Discipline** | Records disciplinary incidents against students. |
| **Student ID cards** | Generates printable CR80 ID cards with a portrait and a QR code. Scanning the QR code opens a privacy-safe public page that shows only whether the student is currently out and whether a gate departure was logged. |
| **Reports** | Boarding KPIs, demographics, SMS usage and configuration audit reports (screen and print). |
| **Public website** | A separate marketing/enquiry site for Eden Creative Systems (the vendor), plus a demonstration-request form. It is isolated from school data. |
| **Multi-school platform** | Optional: one deployment serving many schools, each isolated in its own database schema, with subscription plans, feature flags, quotas, billing invoices and backups. |

### 1.2 Who uses it

- **School administrators** configure terms, houses, staff roles, SMS and student records.
- **Senior housemasters** oversee all houses, or those of their own campus. A school may have several. **Housemasters** and **house tutors** work within their assigned house.
- **Gate officers** use the gate scanner to verify exeats and log departures/returns.
- **Platform operators** (the vendor) provision schools, manage plans and quotas, take backups, and use support tokens.

### 1.3 Technology stack (verified in this repository)

| Component | What is used | Version |
| :--- | :--- | :--- |
| Language | Python | 3.12 (`.python-version` = `3.12`; `pyproject.toml` requires `>=3.12`) |
| Web framework | Django | 6.0.9 |
| Database | PostgreSQL only (no SQLite) | 14+ (CI runs PostgreSQL 16) |
| Database driver | `psycopg` (binary) | 3.3.6 |
| Multi-tenancy | `django-pgschemas` (schema per school) | 1.3.2 |
| Task queue | Celery + `django-celery-beat` | 5.6.3 / 2.9.0 |
| Broker / cache | Redis | 6.0+ (`redis` client 6.4.0) |
| Frontend | Django templates + Tailwind CSS + HTMX (`django-htmx` 1.29.0) | Tailwind 3.4.19 |
| Static files | WhiteNoise (`CompressedManifestStaticFilesStorage`) | 6.12.0 |
| Uploaded media | Local filesystem **or** S3-compatible storage (`django-storages` + `boto3`) | 1.14.6 |
| Spreadsheets | `pandas` + `openpyxl` | 3.0.6 / 3.1.5 |
| Images / QR / PDF | `pillow`, `qrcode`, `reportlab` | 12.3.0 / 8.2 / 4.x |
| SMS gateway | SMSOnlineGH (REST API, Ghana) | via `requests` |
| WSGI server | Gunicorn | 23.0.0 |
| Package manager | `uv` (with `uv.lock`) **or** `pip` (`requirements.txt`) | — |

> **Important:** The database backend is PostgreSQL in every mode. The default Django
> `sqlite3` backend is not configured anywhere, and `django-pgschemas` schema isolation
> cannot work on SQLite. Do not try to run this project on SQLite.

### 1.4 Two operating modes

The system is controlled by the `TENANCY_ENABLED` setting.

1. **Single-school mode (`TENANCY_ENABLED=false`, default).**
   All tables live in the PostgreSQL `public` schema. Standard Django host handling applies.
   This is the normal choice for local development and for a single standalone school.

2. **Multi-school mode (`TENANCY_ENABLED=true`).**
   The `public` schema holds platform tables (`tenancy_tenant`, `tenancy_domain`,
   `django_celery_beat`, `website_*`, shared `django_content_type`). Each school gets its own
   PostgreSQL schema (for example `achimota_shs`) containing that school's users, students,
   exeats, dormitories and sessions. Requests are routed to a school by hostname, which must
   exist as a **verified domain row** in the database.

The two modes use different Django database engines:
`django.db.backends.postgresql` (single-school) and `django_pgschemas.postgresql` (multi-school).

---

## 2. Project Structure and Important Files

The project root used throughout this guide is:

```
C:\RebuildEden\project 1
```

Substitute your own path if you cloned the project somewhere else.

```
project 1/
├── manage.py                     Django's command-line entry point (auto-selects settings)
├── pyproject.toml                Python project metadata + dependency list (uv)
├── uv.lock                       Locked dependency versions (uv)
├── requirements.txt              Pip-installable dependency list (used by Render)
├── package.json                  npm scripts for building Tailwind CSS
├── Procfile                      Optional process definitions (web / worker / beat)
├── render.yaml                   Render Blueprint (staging web service + env var names)
├── .env.example                  Template for your local .env (safe placeholders only)
├── .env                          YOUR local secrets — created by you, git-ignored, never commit
├── .python-version               Pins Python 3.12
│
├── schoolsystem/                 The Django project package (settings + entry points)
│   ├── __init__.py               Loads the Celery app on Django start-up
│   ├── settings/
│   │   ├── base.py               Shared settings: database, apps, SMS, Celery, tenancy
│   │   ├── development.py        Local development (DEBUG, relaxed hosts)
│   │   ├── production.py         Production (forces DEBUG=False, Neon, security headers)
│   │   ├── test.py               Tests with tenancy OFF  (DB name test_schoolsystem_core)
│   │   └── tenancy_test.py       Tests with tenancy ON   (DB name test_schoolsystem_tenancy)
│   ├── urls.py                   School application URLconf (admin + core), mounts /site/ locally
│   ├── urls_public.py            Public marketing website URLconf (public host only)
│   ├── celery.py                 Celery app named "schoolsystem" + worker cleanup signals
│   ├── security.py               Report-only Content-Security-Policy middleware
│   ├── wsgi.py / asgi.py         Server entry points
│
├── core/                         The school application (models, views, tasks, services)
│   ├── models.py                 Students, houses, dormitories, exeats, roll call, SMS, etc.
│   ├── urls.py                   School routes (see section 12)
│   ├── views.py                  School views
│   ├── tasks.py                  Celery tasks (SMS dispatch, roll-call expiry, ID exports)
│   ├── admin.py / admin_site.py  Django admin registrations and site class
│   ├── services/                 Business logic (SMS, imports, ID card images)
│   ├── management/commands/      Custom commands: import_roster, seed_synthetic_pilot
│   ├── migrations/               Database migrations for the school app
│   └── templates/core/           School application templates
│
├── tenancy/                      Multi-school platform app
│   ├── models.py                 Tenant and Domain models
│   ├── middleware.py             Host routing + dynamic CSRF middleware
│   ├── entitlements.py           Plan feature flags and quota checks
│   ├── management/commands/      The 8 platform CLI commands + provisioning commands
│   └── migrations/               Platform migrations (public schema)
│
├── website/                      Public Eden Creative Systems marketing site (public schema)
│   ├── urls.py / views.py        Home, features, pricing, contact, request-a-demo
│   ├── models.py                 DemoRequest (enquiry) model
│   ├── pricing.py                APPROVED_PRICE_LIST (empty until prices are approved)
│   ├── management/commands/      demo_requests, build_brand_assets
│   └── tests/                    Public website tests
│
├── templates/                    Project-level templates (403/404/500 pages, base layout)
├── static/                       Source static assets (CSS, JS, images)
│   ├── src/input.css             Tailwind source for the school application
│   ├── src/site.css              Tailwind source for the public website
│   └── css/output.css, css/site.css   Built CSS (committed — see note below)
├── staticfiles/                  collectstatic output (generated, git-ignored)
├── media/                        Uploaded files in filesystem mode (git-ignored)
├── .private/                     Private student photos, ID exports, backups (git-ignored)
├── .github/workflows/            CI: tenant PostgreSQL integration test
└── *.md                          Additional design/audit notes (see "Other documents")
```

### 2.1 Files a beginner usually edits

- **`.env`** — the only file most people edit. Copy `.env.example` to `.env` and fill it in.
- School content such as houses, students, terms and SMS settings are changed **through the web
  interface or the Django admin**, not by editing code.

### 2.2 Files you should not edit without understanding them

| File | Why |
| :--- | :--- |
| `schoolsystem/settings/*.py` | Changing these affects database, security and deployment behaviour for every environment. |
| `schoolsystem/settings/production.py` | Enforces production safety (DEBUG off, Neon required, HTTPS cookies). Changing it can make a deployment insecure or fail. |
| `tenancy/middleware.py` | This is the host router. A wrong change can send a request to the wrong school or expose school data. |
| `core/models.py` and `*/migrations/*` | Changing models requires new migrations. Never delete migration files. |
| `static/css/output.css` and `static/css/site.css` | These are **built artefacts**. They are committed on purpose so deployments need no Node toolchain. Rebuild them with npm (section 7.5), do not hand-edit. |

### 2.3 Other documents in the repository

These planning and audit notes exist alongside this README and remain useful reference material:
`AI_REGENERATION_WORKFLOW.md`, `multi-tenancy-audit.md`, `platform-cli-commands-plan.md`,
`ux-ui fixes.md`, and the `report_gen_*.md` files. This README is the single entry point; where
any note disagrees with the code, the code is authoritative.

---

## 3. Prerequisites

Install these before you begin. Nothing here is optional except where marked.

| Requirement | Version | Why it is needed | Notes |
| :--- | :--- | :--- | :--- |
| **Python** | 3.12 (3.12.12 verified) | Runs the application. `pyproject.toml` requires `>=3.12`. | Windows installer from python.org; tick "Add Python to PATH". |
| **PostgreSQL** | 14 or newer (16 tested in CI) | The only supported database. | Must include the command-line client tools `psql`, `pg_dump`, `pg_restore` (needed by backup/restore commands). |
| **Git** | Any recent version | To clone/update the repository. | Skip if you received a zip archive. |
| **Node.js + npm** | Node 18+ | Only to rebuild Tailwind CSS when you change styles. | **Not** needed to run or deploy the app, because the built CSS is committed. |
| **Redis** | 6.0 or newer | Message broker for Celery. Required for SMS dispatch and scheduled tasks. | Optional if you never run Celery (see section 8). Redis 5.x will **not** work. |
| **`uv`** (optional) | Latest | Fast, locked dependency install using `uv.lock`. | Optional; plain `pip` works too. |
| **A Neon account** (optional) | — | Needed only for the online deployment described in section 9. | Free tier is available. |

> **Windows note:** For Redis, common choices are Docker Desktop, Memurai Developer, or WSL2.
> Redis 5.0.14 (commonly bundled on Windows) does not support the `HELLO` handshake that modern
> Celery clients send, and will fail with `unknown command 'HELLO'`.

---

## 4. Local Installation

This section installs and runs the application on your own computer. Section 9 covers deploying
it online. Follow **A (Windows)** **or** **B (Linux/macOS)**, then read section 5.

### A. Windows (PowerShell) — the primary example

Open **PowerShell** and change into the project folder:

```powershell
cd "C:\RebuildEden\project 1"
```

#### Step 1 — Check Python

```powershell
py -3.12 --version
```

You should see `Python 3.12.x`. If `py` is not recognised, install Python 3.12 and tick
"Add Python to PATH", then reopen PowerShell.

#### Step 2 — Create and activate a virtual environment

A virtual environment ("venv") keeps this project's packages separate from everything else.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Your prompt now starts with `(.venv)`. If activation is blocked by execution policy, run this
once in the same window and retry:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

> Every command below assumes the virtual environment is active **and** the working directory is
> the project root (`C:\RebuildEden\project 1`). You can also call the interpreter directly as
> `.\.venv\Scripts\python.exe` without activating, which is what this repository's brief
> commands do.

#### Step 3 — Install dependencies

Choose **one** of these two options.

**Option 1 — pip (simplest, no extra tools):**

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

**Option 2 — uv (faster, uses the lock file):**

```powershell
python -m pip install uv
uv sync --locked
```

Both install the same packages (Django, Celery, `psycopg`, Gunicorn, Pillow, pandas, qrcode,
reportlab, and so on).

#### Step 4 — Create your `.env` file

The repository ships a safe template. Copy it:

```powershell
Copy-Item .env.example .env
```

Open `.env` in a text editor and fill in at least the values shown in section 6. At minimum you
must set a `DJANGO_SECRET_KEY` and the PostgreSQL connection values.

> **PostgreSQL** — use the same `PG*` variables for local development and the VPS. Set `PGHOST`
> to the database host (for example `localhost` on the same machine) and use your PostgreSQL
> database name, user and password.

#### Step 5 — Create the local database

If you are using local PostgreSQL, create an empty database. Using `psql`:

```powershell
psql -U postgres -c "CREATE DATABASE schoolsystem_db;"
```

You will be prompted for the `postgres` password you set when installing PostgreSQL.

#### Step 6 — Run database migrations

```powershell
.\.venv\Scripts\python.exe .\manage.py migrate --settings=schoolsystem.settings.development
```

Migrations create all database tables. You should see a long list of `Applying ... OK` lines.

#### Step 7 — Create the first administrator

```powershell
.\.venv\Scripts\python.exe .\manage.py createsuperuser --settings=schoolsystem.settings.development
```

You will be asked for a username, email (optional) and password. **Choose your own credentials;
this project ships no default username or password.** This account is the Django superuser and is
also the first school administrator.

#### Step 8 — Run Django's system checks

```powershell
.\.venv\Scripts\python.exe .\manage.py check --settings=schoolsystem.settings.development
```

Expected output: `System check identified no issues (0 silenced).`

#### Step 9 — (Optional) Install frontend tooling

Only if you intend to change styling or the public website:

```powershell
npm ci
```

#### Step 10 — Start the development server

```powershell
.\.venv\Scripts\python.exe .\manage.py runserver 127.0.0.1:8000 --settings=schoolsystem.settings.development
```

Leave this window open. The application is now at <http://127.0.0.1:8000/>.

#### Step 11 — Start background services (separate windows)

SMS dispatch and scheduled tasks need Redis and Celery. Set `BACKGROUND_JOBS_ENABLED=True` in
`.env` first; the development settings allow loopback Redis. Run only one Beat scheduler at a time.
Then open a **new** PowerShell window, activate the venv, and:

**Celery worker** (Windows must use the `solo` pool):

```powershell
.\.venv\Scripts\celery.exe -A schoolsystem worker --pool=solo --concurrency=1 --loglevel=INFO
```

**Celery Beat scheduler** (a third window):

```powershell
.\.venv\Scripts\celery.exe -A schoolsystem beat --loglevel=INFO
```

See section 8 for details and for how to check they are working. If you are not testing SMS or
scheduled jobs yet, you can skip these.

---

### B. Linux and macOS

These instructions use a POSIX shell (bash/zsh). Replace the project path with wherever you
cloned the repository.

#### Step 1 — Check Python

```bash
python3.12 --version
```

If `python3.12` is missing, install it (for example `sudo apt install python3.12 python3.12-venv`
on Debian/Ubuntu, or `brew install python@3.12` on macOS).

#### Step 2 — Create and activate a virtual environment

```bash
cd /path/to/project-1
python3.12 -m venv .venv
source .venv/bin/activate
```

#### Step 3 — Install dependencies

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
# or, with uv:
# pip install uv && uv sync --locked
```

#### Step 4 — Create your `.env` file

```bash
cp .env.example .env
```

Edit `.env` and fill in the values from section 6. Use the `PG*` variables for your local
PostgreSQL connection.

#### Step 5 — Create the local database

```bash
sudo -u postgres psql -c "CREATE DATABASE schoolsystem_db;"
```

On macOS with Homebrew PostgreSQL, `psql -U $(whoami) -c "CREATE DATABASE schoolsystem_db;"` is
usually enough.

#### Step 6 — Run migrations and create the administrator

```bash
python manage.py migrate --settings=schoolsystem.settings.development
python manage.py createsuperuser --settings=schoolsystem.settings.development
```

#### Step 7 — Run the checks and start the server

```bash
python manage.py check --settings=schoolsystem.settings.development
python manage.py runserver 127.0.0.1:8000 --settings=schoolsystem.settings.development
```

#### Step 8 — Background services (separate terminals)

On Linux and macOS the default prefork pool works, so no `--pool=solo` is needed:

```bash
celery -A schoolsystem worker --loglevel=INFO
celery -A schoolsystem beat   --loglevel=INFO
```

#### Platform-specific limitations

- **Redis version.** Linux/macOS distributions ship Redis 6+ in current releases; verify with
  `redis-server --version`. On older systems you may need a newer package or Docker.
- **PostgreSQL client tools.** `pg_dump` and `pg_restore` must be on `PATH` for the
  `tenant_backup`/`tenant_restore` commands. Install `postgresql-client` if `pg_dump` is missing.
- **Windows-only Celery pool.** `--pool=solo --concurrency=1` is required on Windows only.

---

## 5. First Successful Run

When installation works, this is what you should see.

1. **The server starts.** `runserver` prints something like:
   `Starting development server at http://127.0.0.1:8000/` and `Quit the server with CTRL-BREAK`.

2. **Confirm the database is connected.** The server prints no connection errors, and opening the
   site works. To confirm from the command line:
   ```powershell
   .\.venv\Scripts\python.exe .\manage.py showmigrations --settings=schoolsystem.settings.development
   ```
   Every migration should show `[X]` (applied). If any show `[ ]`, run `migrate` again.

3. **Open the application.**
   - School application (and the login page): <http://127.0.0.1:8000/>
   - You are redirected to the login page at <http://127.0.0.1:8000/login/>.
   - Django admin, if you need it: <http://127.0.0.1:8000/admin/>
   - The public marketing website (only when tenancy is off locally): <http://127.0.0.1:8000/site/>

4. **Log in.** Use the superuser you created in step 7. You should land on the dashboard at `/`.

5. **Initial configuration after first login.**
   - Confirm the school name/short name on the configuration page
     (`/configuration/`). On a newly provisioned tenant the school name is seeded automatically;
     in single-school mode you set it here.
   - Create houses, dormitories, rooms, programmes and class groups.
   - Add an academic term and mark it active (`/configuration/`).
   - Set up SMS only when you are ready (keep `SMS_ENABLED=false` until then).
   - Create staff accounts and assign each a role (see sections 7.7 and 12.1). Use the
     tenant-aware `create_school_user` command or manage profiles in Django admin.

> The system deliberately ships **no default administrator account**. The first user is always the
> one you create with `createsuperuser`. Never create a production superuser with a weak or shared
> password.

---

## 6. Environment Variables Reference

All settings come from a single `.env` file in the project root, loaded by `python-dotenv` in
`schoolsystem/settings/base.py`. A safe, commented template is `.env.example`. The real `.env` is
listed in `.gitignore` and must never be committed.

Rules of thumb:

- **Development** values are convenient; **production** values must be secret and strict.
- Empty values fall back to the defaults shown below.
- Production requires `PGHOST`, `PGDATABASE`, `PGUSER` and `PGPASSWORD`. `PGSSLMODE` is optional
  for local PostgreSQL and validated when explicitly set.

### 6.1 Django core

| Variable | Required? | Controls | Safe example | If missing |
| :--- | :--- | :--- | :--- | :--- |
| `DJANGO_SECRET_KEY` | **Required in production** (dev has an insecure fallback) | Cryptographic signing. Production requires ≥ 50 characters and ≥ 5 unique characters, or start-up fails. | `replace-with-50-plus-random-characters` | Dev: insecure default used. Prod: `ImproperlyConfigured`, app will not start. |
| `DEBUG` | No | Debug mode. Only honoured by `development.py`; `production.py` always forces `False`. | `True` (dev) | Defaults to `True` in development. |
| `DJANGO_SETTINGS_MODULE` | No | Which settings module to load. Usually auto-detected (see below). | `schoolsystem.settings.development` | Auto-selected: `production` when `RENDER=true` or `PORT` is set, otherwise `development`. |
| `ALLOWED_HOSTS` | **Required in single-school production** | Comma-separated hostnames. In tenancy mode it is forced to `*` and ignored (the `Domain` table is the real gate). | `127.0.0.1,localhost` | Dev default `127.0.0.1,localhost`. Prod (single-school): `ImproperlyConfigured`. |
| `CSRF_TRUSTED_ORIGINS` | **Required in production** | Full HTTPS origins allowed to submit forms. | `https://your-app.onrender.com` | Empty; browsers may reject form posts with a 403 CSRF error. |

### 6.2 Database — PostgreSQL

The same PostgreSQL connection variables are used on a developer PC, a VPS, and hosted
PostgreSQL. Development and build settings default to a local `schoolsystem_db` database; production
requires explicit connection values and does not silently fall back to localhost.

| Variable | Required? | Default | Controls |
| :--- | :--- | :--- | :--- |
| `PGHOST` | **Required in production** | `localhost` | Database host |
| `PGDATABASE` | **Required in production** | `schoolsystem_db` | Database name |
| `PGUSER` | **Required in production** | `postgres` | Database user |
| `PGPASSWORD` | **Required in production** | `postgres` | Database password |
| `PGPORT` | No | `5432` | Database port |
| `PGSSLMODE` | No | *(empty)* | Optional PostgreSQL TLS mode; set `require` when the endpoint requires TLS |

### 6.3 Multi-tenancy

| Variable | Default | Controls |
| :--- | :--- | :--- |
| `TENANCY_ENABLED` | `false` | Turn schema-per-school isolation on/off. Accepts `true/1/yes/on`. |
| `PLATFORM_ADMIN_DOMAIN` | *(empty)* | Reserved hostname that serves the operator-only Platform Console (section 12). It must not be a school's hostname or listed in `PUBLIC_WEBSITE_DOMAIN`. Leave it empty to switch the console off. |

### 6.4 Static files and media

| Variable | Default | Controls |
| :--- | :--- | :--- |
| `MEDIA_ROOT` | `<project>/media` | Local folder for uploads (filesystem mode only). |
| `MEDIA_STORAGE_BACKEND` | `filesystem` | `filesystem` or `neon_s3`. Any other value aborts start-up. |
| `NEON_STORAGE_BUCKET` | *(empty)* | S3 bucket name (required when `neon_s3`). |
| `AWS_ENDPOINT_URL_S3` | *(empty)* | S3 endpoint (required when `neon_s3`). |
| `AWS_REGION` | *(empty)* | S3 region (required when `neon_s3`). |
| `AWS_ACCESS_KEY_ID` | *(empty)* | S3 access key (required when `neon_s3`). |
| `AWS_SECRET_ACCESS_KEY` | *(empty)* | S3 secret key (required when `neon_s3`). |

When `MEDIA_STORAGE_BACKEND=neon_s3`, **all five** `NEON_STORAGE_BUCKET`/`AWS_*` variables are
required or the app will not start. Static files (`STATIC_ROOT`, `STATICFILES_DIRS`) are configured
in code and are always served by WhiteNoise; they have no environment variables.

### 6.5 Celery, Redis, cache and rate limiting

| Variable | Default | Controls |
| :--- | :--- | :--- |
| `REDIS_URL` | `redis://127.0.0.1:6379/0` | Celery broker connection. |
| `CACHE_BACKEND` | `django.core.cache.backends.locmem.LocMemCache` locally; required shared backend in production | Cache used for rate limits. LocMem is per-process. |
| `CACHE_LOCATION` | `schoolsystem-cache` locally; required in production | Cache location/URL for the chosen backend. |

For production commands run from a workstation, configure these once in the project `.env` (or
export them in the shell). Use the Redis URL supplied by your hosting provider; do not use the
local `LocMemCache` backend or a localhost Redis URL for a multi-worker production deployment:

```dotenv
CACHE_BACKEND=django.core.cache.backends.redis.RedisCache
CACHE_LOCATION=redis://<your-shared-redis-host>:6379/1
```

| `TRUSTED_PROXY_COUNT` | `1` | Number of proxy hops used to read the client IP from `X-Forwarded-For`. Render adds one hop, so `1` is correct. |
| `LOGIN_RATE_LIMIT` / `LOGIN_RATE_WINDOW` | `10` / `300` | Max login attempts per IP + username per window (seconds). |
| `LOGIN_IP_RATE_LIMIT` | `200` | Max login attempts for everyone on one IP in the same window. A school often shares one IP. |
| `PUBLIC_REPORT_RATE_LIMIT` / `PUBLIC_REPORT_RATE_WINDOW` | `5` / `3600` | Max public "report a concern" submissions per IP per window. |
| `STUDENT_ID_PUBLIC_TOKEN_TTL_DAYS` | `0` | Lifetime of public student-ID QR links in days (`0` = never expire). |

### 6.6 SMS (SMSOnlineGH)

| Variable | Default | Controls |
| :--- | :--- | :--- |
| `SMS_ENABLED` | `false` | Master switch for sending SMS. Keep `false` while testing. |
| `SMS_ONLINE_GH_API_KEY` | *(empty)* | Your SMSOnlineGH API key. |
| `SMS_SENDER_ID` | `ATSEC` | Fallback sender ID when a school has not configured its own. |
| `SMS_TIME_ZONE` | `UTC` | Time zone for dispatch windows (also used as Celery time zone). |
| `EXEAT_TIME_ZONE` | `SMS_TIME_ZONE` | School-local time zone used for exeat schedule and gate-departure hours. |
| `EXEAT_ALLOWED_START_HOUR` / `EXEAT_ALLOWED_END_HOUR` | `5` / `18` | Default departure hours for a new school: start inclusive, end exclusive, in `EXEAT_TIME_ZONE` (end may be `24`). Each school can then change its own hours under School identity. |
| `GATE_DEPARTURE_GRACE_MINUTES` | `30` | Default minutes before the scheduled departure that the gate may log a student out (`0`–`1440`). Each school can then change its own value under School identity. |
| `SMS_HTTP_TIMEOUT` | `10` | Gateway HTTP timeout in seconds. |
| `SMS_MAX_ATTEMPTS` | `5` | Maximum delivery attempts before a message is marked failed. |

### 6.7 Email

| Variable | Default | Controls |
| :--- | :--- | :--- |
| `EMAIL_BACKEND` | `django.core.mail.backends.console.EmailBackend` | Mail transport. The default prints mail to the log and **never sends real email**. |
| `DEFAULT_FROM_EMAIL` | `no-reply@localhost` | `From:` address for outgoing mail. |
| `EMAIL_HOST` | `localhost` | SMTP host. Only used when `EMAIL_BACKEND` is the SMTP backend. |
| `EMAIL_PORT` | `25` | SMTP port (587 for STARTTLS, 465 for SSL). |
| `EMAIL_HOST_USER` | *(empty)* | SMTP username. Empty sends without authentication. |
| `EMAIL_HOST_PASSWORD` | *(empty)* | SMTP password. **Never commit.** |
| `EMAIL_USE_TLS` | `false` | Use STARTTLS. Mutually exclusive with `EMAIL_USE_SSL`. |
| `EMAIL_USE_SSL` | `false` | Use SSL. Mutually exclusive with `EMAIL_USE_TLS`. |
| `EMAIL_TIMEOUT` | `10` | Seconds before an SMTP conversation is abandoned, so an unreachable mail host cannot hold a request open. |
| `SERVER_EMAIL` | `DEFAULT_FROM_EMAIL` | `From:` address for error mail (e.g. to `ADMINS`). |

> These SMTP variables are mapped in `schoolsystem/settings/base.py` because Django does **not**
> read them from the environment on its own. They are ignored by the console and `locmem`
> backends, so a staging deployment can leave them blank.

### 6.8 Security hardening (production)

| Variable | Default | Controls |
| :--- | :--- | :--- |
| `SECURE_HSTS_SECONDS` | `31536000` in production | HSTS duration. Set `0` for a staging host you may need over plain HTTP. |
| `SECURE_HSTS_INCLUDE_SUBDOMAINS` | `false` | Apply HSTS to subdomains. Requires HSTS > 0. |
| `SECURE_HSTS_PRELOAD` | `false` | HSTS preload. Requires ≥ 1 year of HSTS and include-subdomains. |
| `CSP_REPORT_URI` | *(empty)* | A safe relative path or HTTPS URL appended as `report-uri` to the report-only CSP header. No collector is built in. |

### 6.9 Public marketing website (Eden Creative Systems)

These settings power the separate marketing site and demonstration requests. They do not affect
school routing.

The site is published at the main domain and links only to itself: canonical URLs, Open Graph tags,
the sitemap and robots.txt all name that domain, and nothing on the site points at a school's own
hostname. Staff sign in at the address their school provided, not from this site. `website/addressing.py`
is the single place that decides the site's own origin, and `website/checks.py` reports a
configuration that would break either rule.

| Variable | Default | Controls |
| :--- | :--- | :--- |
| `PUBLIC_WEBSITE_DOMAIN` | *(empty)* | Comma-separated **hostnames** that serve the marketing site (no scheme, no port). Empty disables the bypass. |
| `PUBLIC_WEBSITE_ENABLED` | `true` | Master switch for the public-host bypass. |
| `PUBLIC_WEBSITE_URLCONF` | `schoolsystem.urls_public` | URLconf used on the public host. Leaving it pointed here keeps school URLs off the marketing host. |
| `SITE_URL` | *(empty)* | The site's own absolute origin for canonical links, Open Graph tags, the sitemap and the robots.txt `Sitemap:` line. Falls back to `https://EDEN_SYS_DOMAIN`, then to the request hostname (local development only). |
| `EDEN_SYS_COMPANY` | `Eden Creative Systems` | Company name shown on the site. |
| `EDEN_SYS_SHORT_NAME` | `Edensys` | Short company name. |
| `EDEN_SYS_PRODUCT_NAME` | `SUKORA` | Product name. |
| `EDEN_SYS_PHONE` | `+233 24 816 0391` | Contact phone. |
| `EDEN_SYS_EMAIL` | `berkojohnson@gmail.com` | Contact email. |
| `EDEN_SYS_DOMAIN` | `ecreativesys.com` | Company domain. |
| `EDEN_SYS_ATTRIBUTION` | `Developed by Eden Creative Systems (Edensys)` | Site attribution line. |
| `EDEN_PORTAL_LOGIN_URL` | *(empty)* | Where the site's "Login" link points. Published only when it is on the site's own domain (`SITE_URL` / `EDEN_SYS_DOMAIN`); anything else is dropped and reported by the `website.W001` check. Empty hides the link. |
| `PRICING_PUBLIC_ENABLED` | `false` | Publish pricing. Has no effect while `website/pricing.py` `APPROVED_PRICE_LIST` is empty. |
| `DEMO_REQUEST_NOTIFY_EMAILS` | *(empty)* | Comma-separated recipients for demo enquiries. Empty falls back to `EDEN_SYS_EMAIL`, then `DEFAULT_FROM_EMAIL`. |
| `DEMO_REQUEST_SMS_TO` | *(empty)* | Comma-separated numbers that receive an SMS alert for each new enquiry. Empty disables the alert. Independent of `SMS_ENABLED`, but needs `SMS_ONLINE_GH_API_KEY`. |
| `DEMO_REQUEST_SMS_SENDER` | `SMS_SENDER_ID` | Sender ID for that alert. Use only an ID approved on your SMSOnlineGH account. |
| `DEMO_REQUEST_RATE_LIMIT` / `DEMO_REQUEST_RATE_WINDOW` | `5` / `3600` | Demo-request throttling per client IP per window. A limit of `0` disables throttling. |

### 6.10 Staging safety

| Variable | Default | Controls |
| :--- | :--- | :--- |
| `SYNTHETIC_PILOT_DATABASE` | *(empty)* | Guard for `seed_synthetic_pilot`. Must exactly equal the database name you are seeding. |

### 6.11 Mobile staff API

The mobile API is mounted at `/api/v1/` on every verified school hostname. It
uses opaque per-tenant bearer tokens; session cookies are never accepted. The
full endpoint, onboarding and QR-scan contract is in
[`docs/API.md`](docs/API.md).

| Variable | Default | Controls |
| :--- | :--- | :--- |
| `API_ENABLED` | `true` | Master switch. `false` returns `503 api_disabled` from every API endpoint. |
| `API_TOKEN_TTL_DAYS` | `30` | Bearer-token lifetime. Refresh rotates the token. |
| `API_TOKEN_MAX_PER_USER` | `8` | Maximum active device tokens per staff member. The oldest is revoked on login. |
| `API_TOKEN_TOUCH_INTERVAL` | `300` | Seconds between `last_used_at` writes on a busy token. |
| `API_LOGIN_RATE_LIMIT` / `API_LOGIN_RATE_WINDOW` | `10` / `300` | Login attempts per client IP + username. |
| `API_INVITE_RATE_LIMIT` | `60` | Invite validation/redemption per client IP, in the same window as API logins. |
| `API_PUBLIC_RATE_LIMIT` / `API_PUBLIC_RATE_WINDOW` | `60` / `60` | Public school-directory requests per client IP per window. |
| `API_PAGE_SIZE` / `API_MAX_PAGE_SIZE` | `25` / `100` | Default and maximum `?page_size=`. |
| `API_INVITE_TTL_DAYS` | `7` | Lifetime of a hashed, single-use staff onboarding invite, on the website and in the app. |
| `API_IDEMPOTENCY_TTL` | `86400` | Replay window for state-changing requests carrying an `Idempotency-Key`. |
| `API_MIN_APP_VERSION` | *(empty)* | Minimum mobile build. Older clients receive `426 upgrade_required`; empty disables the gate. |
| `API_MAX_UPLOAD_BYTES` | `10485760` | Upload ceiling for student photos and roster imports (10 MiB). |
| `API_SCHOOL_DIRECTORY_PAGE_SIZE` | `25` | Default page size for the public school directory; continue with `page` to enumerate all schools. Legacy `API_SCHOOL_DIRECTORY_LIMIT` remains a fallback. |

> **Tenant boundary:** a token issued by School A must never work on School B.
> The app pins the canonical origin returned at onboarding/login and must not
> accept a user-supplied API URL afterwards. See
> `tenancy/test_api_isolation.py` for the two-school regression test.

> **Never** commit a populated `.env`. Never paste real API keys, passwords or connection strings
> into this README, tickets or chat.

---

## 7. Platform Commands and Administrative Operations

All commands are run from the project root with the virtual environment active. On Windows the
examples use `.\.venv\Scripts\python.exe .\manage.py`; on Linux/macOS use `python manage.py`.

### 7.1 Discovering commands

```powershell
# Use the guided numbered menu instead of memorizing command options.
.\.venv\Scripts\python.exe .\manage.py tenant_wizard `
  --settings=schoolsystem.settings.production

# List every registered management command.
.\.venv\Scripts\python.exe .\manage.py help
```

This lists every registered management command, grouped by app (`core`, `tenancy`, `website`,
`django_pgschemas`, and Django's built-ins). It tells you **what exists**, but not how a custom
command is meant to be used — the per-command sections below do that. For a single command:

```powershell
.\.venv\Scripts\python.exe .\manage.py help provision_school
```

The commands in this repository, as reported by `manage.py help`, are:

- **core:** `import_roster`, `seed_synthetic_pilot`, `migrate_neon`
- **tenancy:** `add_school_domain`, `create_school_user`, `migrate_legacy_school`,
  `provision_school`, `set_school_status`, `support_access`, `tenant_backup`, `tenant_features`,
  `tenant_invoice`, `tenant_list`, `tenant_restore`, `tenant_subscription`, `tenant_usage`,
  `tenant_wizard`
- **website:** `build_brand_assets`, `demo_requests`
- **django_pgschemas** (third-party): `runschema`, `migrate` (extended), `migrateschema`,
  `whowill`, `cloneschema`, `createrefschema`

### 7.2 Standard Django commands

These are Django's own commands. They are always available.

| Command | Purpose | When to use | Changes data? |
| :--- | :--- | :--- | :--- |
| `manage.py check` | Run Django's system checks. | After installation and after pulling new code. | No |
| `manage.py check --deploy` | Extra checks for production safety. | Before deploying. **Warnings are expected for a non-HTTPS staging host.** | No |
| `manage.py migrate` | Apply pending migrations to the database. | Every install and every update. | **Yes** |
| `manage.py makemigrations` | Create new migration files from model changes. | Only when you have edited models. | No (writes files) |
| `manage.py showmigrations` | List migrations and whether they are applied. | To check for pending migrations. | No |
| `manage.py sqlmigrate <app> <migration>` | Print the SQL a migration will run. | To review a migration before applying it. | No |
| `manage.py createsuperuser` | Create an administrator account. | Once per install / per school schema. | **Yes** |
| `manage.py changepassword <user>` | Change a user's password. | When a password must be reset. | **Yes** |
| `manage.py collectstatic --noinput` | Copy static files into `STATIC_ROOT`. | Before/at production deploy. | Writes files |
| `manage.py runserver` | Start the development web server. | Local development only. | No |
| `manage.py shell` | Interactive Python shell with Django loaded. | Debugging, one-off queries. In multi-school mode use `runschema shell` (see 7.6). | Possible |
| `manage.py test` | Run the test suite. | Before merging/deploying. Needs PostgreSQL. | Temporarily |
| `manage.py sendtestemail` | Send a test email via the configured backend. | To verify email configuration. | Sends mail |
| `manage.py dbshell` | Open a database shell. | Advanced database inspection. | Possible |
| `manage.py dumpdata` / `loaddata` | Export/import model data as JSON. | Small data moves only. | `loaddata` writes |

**Examples:**

```powershell
# Health checks
.\.venv\Scripts\python.exe .\manage.py check --settings=schoolsystem.settings.development
.\.venv\Scripts\python.exe .\manage.py check --deploy --settings=schoolsystem.settings.production

# Migrations
.\.venv\Scripts\python.exe .\manage.py showmigrations --settings=schoolsystem.settings.development
.\.venv\Scripts\python.exe .\manage.py migrate --settings=schoolsystem.settings.development

# Accounts
.\.venv\Scripts\python.exe .\manage.py createsuperuser --settings=schoolsystem.settings.development
.\.venv\Scripts\python.exe .\manage.py changepassword admin --settings=schoolsystem.settings.development

# Static files (production)
.\.venv\Scripts\python.exe .\manage.py collectstatic --noinput --settings=schoolsystem.settings.build
```

#### Production Neon migrations: `migrate_neon`

Apply pending migrations using the production settings and Neon connection:

```powershell
.\.venv\Scripts\python.exe .\manage.py migrate_neon
```

`manage.py` selects production settings for this command unless `--settings` is explicitly supplied;
the command refuses to run with non-production settings. In multi-school mode it migrates the
`public` schema and then all dynamic tenant schemas; with tenancy disabled it runs the standard
migration command. This changes the production database. Run it only from an environment securely
configured with production credentials and the direct Neon endpoint (not a pooled endpoint).
The command disables background-job checks for its own process because migrations do not need
Celery or Redis; other management commands still validate the configured broker.

> **`makemigrations` vs `migrate`:** `makemigrations` writes new migration *files* from your model
> changes; `migrate` applies migration files to the *database*. On a server you normally run only
> `migrate`. Never delete migration files or reset a production database as routine troubleshooting.

### 7.3 Custom command: `import_roster` (core)

Imports a student roster from `.csv` or `.xlsx` with the same validation as the web importer.
**Changes the database.** Always pass the intended settings module: on a normal local machine
`manage.py` defaults to development settings, which may point to a different database than the
live service.

| Argument | Required | Meaning |
| :--- | :--- | :--- |
| `file_path` (positional) | Yes | Path to the roster file. |
| `--schema` | Only when `TENANCY_ENABLED=True` | Target school schema. Rejected when tenancy is off. |
| `--dry-run` | No | Validate and preview headers/sample rows without writing student records. |
| `--yes` | For non-interactive imports | Confirm a live import without an interactive prompt. |

```powershell
# Production, single-school
.\.venv\Scripts\python.exe .\manage.py import_roster roster.xlsx `
  --yes --settings=schoolsystem.settings.production
# Production, multi-school
.\.venv\Scripts\python.exe .\manage.py import_roster roster.xlsx `
  --schema achimota_shs --yes --settings=schoolsystem.settings.production
# Validate against production first; no student records are imported
.\.venv\Scripts\python.exe .\manage.py import_roster roster.xlsx `
  --schema achimota_shs --dry-run --settings=schoolsystem.settings.production
# Local development only
.\.venv\Scripts\python.exe .\manage.py import_roster roster.xlsx `
  --settings=schoolsystem.settings.development
```

For a live import, run from an environment securely configured for the production service. The
production settings require `PGHOST`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`, `DJANGO_SECRET_KEY`,
`CACHE_BACKEND`, `CACHE_LOCATION`, and a real `EMAIL_BACKEND`. `PGSSLMODE` is optional for local
PostgreSQL and must be a supported mode when set. Single-school mode also requires `ALLOWED_HOSTS`;
multi-school mode requires `TENANCY_ENABLED=true` and the matching `--schema`. A dry run still
connects to the live database and requires the same settings. Do not use
`schoolsystem.settings.build` for imports or copy production credentials into source control.
Interactive imports ask for confirmation; non-interactive imports require `--yes`. Operational
imports reject inactive tenant schemas.

Success prints `Roster import completed successfully: N student record(s) imported.` Validation
errors abort the **entire** batch and print the reasons (duplicate admission/index numbers, invalid
gender, boarder without a valid house, room capacity exceeded). The importer never silently
overwrites existing students. The CLI and web app share validation and provide row diagnostics;
the CLI reports progress when connected to an interactive terminal. See section 12.2 for the
expected columns.

#### Tenant-aware roster import: `tenant_roster_import`

`tenant_roster_import` (alias: `import_tenant_roster`) is the recommended roster command for
multi-school installations and for the guided school setup menu. It runs the same validation as
the web importer and `import_roster`, but always prints a preview before writing: mapped columns,
total/valid/invalid/duplicate/conflict row counts, sample rows, and every validation error. The
command writes nothing until you explicitly confirm the import.

| Argument | Required | Meaning |
| :--- | :--- | :--- |
| `file_path` (positional) | Yes | Path to the roster file. |
| `--schema` | Only when `TENANCY_ENABLED=True` | Target school schema. Rejected when tenancy is off. |
| `--dry-run` (or `--preview`) | No | Validate and print the preview without writing student records. |
| `--yes` | For non-interactive imports | Confirm the import without prompting. Required after reviewing a dry run. |

```powershell
# Review the preview without writing anything.
.\.venv\Scripts\python.exe .\manage.py tenant_roster_import roster.xlsx `
  --schema achimota_shs --dry-run --settings=schoolsystem.settings.production
# Import after the preview is clean.
.\.venv\Scripts\python.exe .\manage.py tenant_roster_import roster.xlsx `
  --schema achimota_shs --yes --settings=schoolsystem.settings.production
# Interactive terminal: omit --yes to confirm at the prompt.
.\.venv\Scripts\python.exe .\manage.py tenant_roster_import roster.xlsx `
  --schema achimota_shs --settings=schoolsystem.settings.production
```

The tenant is resolved before the file is opened, all validation and writes happen inside that
school's schema, and duplicate admission/index numbers are rejected before any record is created.
A non-interactive run without `--yes` refuses to import, so automation must review the preview and
pass `--yes` deliberately. `import_roster` remains available for single-school installations and
existing scripts; the two commands share the same validation service.

### 7.4 Custom command: `seed_synthetic_pilot` (core)

Creates a fictional dataset (100 students, 4 houses, 8 dormitories, 16 rooms, 3 programmes, 6 class
groups, and disabled test staff accounts) for rehearsing workflows. **Writes to the database and is
strictly guarded.**

Safety guards (all enforced by the code):

1. Without `--apply` it only prints a plan (dry run).
2. Requires `--confirm-empty-staging`.
3. Requires the environment variable `SYNTHETIC_PILOT_DATABASE` to exactly equal the configured
   database name.
4. Refuses to run if school tables already contain records.
5. Refuses to run if SMS is enabled.
6. Requires an active superuser to exist first.

```powershell
# 1) Dry run (safe, no arguments beyond defaults)
.\.venv\Scripts\python.exe .\manage.py seed_synthetic_pilot

# 2) Apply to a dedicated, empty staging database only
$env:SYNTHETIC_PILOT_DATABASE = "schoolsystem_staging"
.\.venv\Scripts\python.exe .\manage.py seed_synthetic_pilot `
  --schema achimota_shs --apply --confirm-empty-staging
```

> **Warning:** never run this against a database that holds real school data. It is designed to
> refuse, but the guard variable is a safety net, not a licence. Test accounts it creates are
> inactive with unusable passwords.

### 7.5 Custom commands: `demo_requests` and `build_brand_assets` (website)

**`demo_requests`** reviews demonstration enquiries from the public site. Because the `website` app
lives in the `public` schema (not visible on school hosts) there is no admin page for it — this
command is the intended tool. Run it against the database that holds the enquiries, in the `public`
schema (the default for management commands): locally against your PostgreSQL database,
or via the Render **Shell** in production. Enquiries contain confidential contact details, so run it
only on a machine and account authorised to hold them.

**Options**

| Option | Meaning |
| :--- | :--- |
| *(no option)* / `--list` | List recent enquiries with a status summary (the default action). |
| `--all` | Include closed/triaged enquiries in the list (hidden by default). |
| `--limit N` | Maximum rows to list (default 25; values below 1 are clamped to 1). |
| `--show ID` | Show one enquiry in full, including its message and internal notes. |
| `--mark ID --status S` | Change the triage status of one enquiry. Requires `--status`. |
| `--status S` | New status to apply with `--mark`. See the accepted values below. |
| `--note "..."` | Append a timestamped internal note when marking. |
| `--export PATH` | Write every enquiry (including closed ones) to a CSV file at PATH. |
| `--json` | Emit machine-readable JSON instead of formatted text. |

**Accepted `--status` values.** `--mark` requires exactly one of the following; any other value is
rejected. The values and their display labels come from `website.models.DemoRequestStatus`:

| Value | Display label | Meaning |
| :--- | :--- | :--- |
| `new` | New | Just received and not yet actioned. The default for a fresh enquiry. |
| `contacted` | Contacted | Someone has reached out to the school. |
| `scheduled` | Demo scheduled | A demonstration has been booked. |
| `onboarding` | Moved to onboarding | The school has progressed to onboarding. |
| `closed` | Closed / not proceeding | The enquiry is finished. Hidden from the default list until `--all`. |

**Usages**

```powershell
# Status summary + the 25 most recent open enquiries
.\.venv\Scripts\python.exe .\manage.py demo_requests

# Include closed enquiries too, and raise the row cap
.\.venv\Scripts\python.exe .\manage.py demo_requests --all --limit=100

# Full detail of one enquiry
.\.venv\Scripts\python.exe .\manage.py demo_requests --show=12

# Triage: move status and append a timestamped note
.\.venv\Scripts\python.exe .\manage.py demo_requests --mark=12 --status=contacted --note="Called 2026-10-18; demo Tuesday"

# Close an enquiry that will not proceed
.\.venv\Scripts\python.exe .\manage.py demo_requests --mark=12 --status=closed --note="Not proceeding this term."

# Export every enquiry to CSV for a follow-up sheet
.\.venv\Scripts\python.exe .\manage.py demo_requests --export=.private/demo-requests.csv

# Machine-readable output (whole list, or one enquiry)
.\.venv\Scripts\python.exe .\manage.py demo_requests --json
.\.venv\Scripts\python.exe .\manage.py demo_requests --show=12 --json
```

The listing looks like this, with the status summary printed first:

```
Status summary:
  New                        2
  Contacted                  1
  ...
  TOTAL                      3

  ID  RECEIVED          SCHOOL                        CONTACT                STATUS
--------------------------------------------------------------------------------------
  12  2026-10-18 09:14  Some Senior High School       Kojo Mensah (+23324..) New
```

> **Note:** `--export` writes confidential contact details to disk. Store the file securely
> (`.private/` is git-ignored) and delete it when it is no longer needed.

**`build_brand_assets`** regenerates the public website's favicons and Open Graph image from
`static/img/eden-creative-systems-mark.png`. Run it only when the supplied brand mark changes.

```powershell
.\.venv\Scripts\python.exe .\manage.py build_brand_assets           # write assets
.\.venv\Scripts\python.exe .\manage.py build_brand_assets --check   # report targets only
```

Use `--check` first. The website's stylesheet is built separately:

```powershell
npm ci
npm run build        # school application CSS  -> static/css/output.css
npm run build:site   # public website CSS      -> static/css/site.css
```

Both built CSS files are committed; rebuild and commit them after any style change.

### 7.6 Third-party wrapper commands (`django_pgschemas`)

In multi-school mode, `django-pgschemas` adds schema-aware versions of some commands:

```powershell
# Run any command inside one or more school schemas
.\.venv\Scripts\python.exe .\manage.py runschema shell --schema achimota_shs
.\.venv\Scripts\python.exe .\manage.py runschema createsuperuser --schema achimota_shs

# Migrations (schema-aware)
.\.venv\Scripts\python.exe .\manage.py migrate --schema public
.\.venv\Scripts\python.exe .\manage.py migrate --include-dynamic-schemas

# Show which schemas a set of schema selectors resolves to, without acting
.\.venv\Scripts\python.exe .\manage.py whowill --include-dynamic-schemas

# Apply migrations across every schema
.\.venv\Scripts\python.exe .\manage.py migrateschema --include-all-schemas

# Clone an existing schema into a new one (advanced)
.\.venv\Scripts\python.exe .\manage.py cloneschema <source> <destination>
```

`--schema` accepts more than one name. `runschema` is the recommended way to query a school's data
from the shell in multi-school mode.

### 7.7 User provisioning and school setup commands

#### Guided mode for each tenant command

The guided menu is available as `tenant_wizard`, and each tenant command that needs a school or
an operation can also start its matching guided workflow when launched without its required
options. You do not need to memorize the option list:

```powershell
# These commands open the matching guided prompts when run without required options.
.\.venv\Scripts\python.exe .\manage.py create_school_user --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py provision_school --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py add_school_domain --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py set_school_status --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py tenant_usage --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py tenant_subscription --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py tenant_features --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py tenant_invoice --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py tenant_backup --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py tenant_restore --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py support_access --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py migrate_legacy_school --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py create_house --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py create_dormitory --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py create_room --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py create_classroom --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py create_programme --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py create_academic_year --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py create_academic_term --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py tenant_roster_import --settings=schoolsystem.settings.production
```

In the guided workflow, choose a school from its numbered list, then select or enter the
requested action and confirm any consequential changes. `tenant_list` already lists schools when
run without options, so its normal no-argument behavior remains the quick inventory view.
Guided commands require an interactive terminal. If you omit required values in a non-interactive
run, the command explains that you must supply the options. Passing all required options continues
to run the command directly without opening the guide, preserving existing scripts and deployment
procedures. If you provide only some options, the command names them and asks you to either rerun
without options to enter the guide or provide the complete scripted command:

| Command with missing required options | Guided workflow |
| :--- | :--- |
| `create_school_user` | Choose school, role, and account details. |
| `provision_school` | Enter the new school's name, schema, and verified hostname. |
| `add_school_domain` | Choose a school, enter its hostname, and confirm verification. |
| `set_school_status` | Choose a school, then activate or deactivate it. |
| `migrate_legacy_school` | Enter new tenant details and confirm the migration. |
| `tenant_usage` | Choose one school or all active schools, then date range. |
| `tenant_subscription` | Choose a school, then inspect plan or edit subscription values. |
| `tenant_features` | Choose a school, then list or change features/limits. |
| `tenant_invoice` | Choose a school, then list/generate/show/pay/cancel invoices. |
| `tenant_backup` | Choose one or all active schools and backup options. |
| `tenant_restore` | Validate a backup as a dry run; actual restore remains an explicit command. |
| `support_access` | Choose a school, then inspect, generate, verify, or revoke access. |
| `create_house` | Choose a school, then enter the house name, display order, and motto. |
| `create_dormitory` | Choose a school and house, then enter the block name, gender, and capacity. |
| `create_room` | Choose a school, house, and dormitory, then enter the room name and capacity. |
| `create_classroom` | Choose a school, then create a single class group or a range of class groups by form, programme, and division. |
| `create_programme` | Choose a school, then enter the programme name and optional code. |
| `create_academic_year` | Choose a school, enter the start/end dates, and confirm the current year. |
| `create_academic_term` | Choose a school, academic year, term, level, and dates. |
| `tenant_roster_import` | Choose a school, enter the roster path, review the preview, and confirm. |
| `tenant_list` | Lists all schools immediately; use filters when needed. |

```powershell
.\.venv\Scripts\python.exe .\manage.py tenant_usage `
  --schema atebubu_shs --settings=schoolsystem.settings.production
```

#### `tenant_wizard` — guided platform administration

If you do not want to memorize command names or options, start the interactive menu:

```powershell
# Open the numbered menu; use 0 to cancel a selection or Exit to leave the menu.
.\.venv\Scripts\python.exe .\manage.py tenant_wizard `
  --settings=schoolsystem.settings.production
```

The menu walks through choosing a school and asks for only the details needed for each task.
It covers staff account creation, school setup (provisioning, hostname, status, and legacy
migration), a separate school facilities and roster menu (houses, dormitories, rooms, classrooms,
programmes, academic years/terms, and roster import), school inventory, usage, plans,
features/limits, invoices, verified backups, restore dry-runs, and time-limited support access. It
uses colored headings, numbered choices, warnings, and confirmation prompts where an action
changes data. The menu returns to its task list after each operation. It requires
`TENANCY_ENABLED=True` and an interactive terminal.

Classroom setup asks whether you are creating one class group or several. Both paths ask for the
form and programme; single creation then asks for one division, while multiple creation asks for
the first and last division and creates names such as `1A1` through `1A10`.

Restore is deliberately limited to a guided **dry run**; review the validation output before
running `tenant_restore` directly for an actual restore. Existing command-line forms remain
available for scripts and experienced operators; automation should keep using explicit flags
instead of the interactive menu.

#### `create_school_user` — create a staff account in the correct school

Creates a login account, sets its school role, and creates the linked `HouseMaster` record for
senior housemasters and housemasters. **In multi-school mode, select the target `--schema`**:
the guided flow lets you choose from the school list; for scripted use pass `--schema` explicitly.
The command performs all school-data writes inside that tenant's schema. In single-school mode,
omit `--schema`. The command does not create platform-operator accounts.
If you run `create_school_user` without required details in a terminal, it starts a guided flow:
in multi-school mode it lists schools and lets you choose one; in single-school mode it uses the
configured school database. It then asks for the role and account-specific details. The password
is entered securely at the end.

| Argument | Required | Meaning |
| :--- | :--- | :--- |
| `--username` | Required for non-interactive use | Login username; must be unique within the selected school. |
| `--role` | Required for non-interactive use | `superadmin`, `admin`, `senior-housemaster`, `housemaster`, `house-tutor`, `gate-officer`, `medical`, or `bursar`. |
| `--schema` | Required for non-interactive tenant use | School schema name. Rejected if tenancy is disabled. |
| `--email` | No | Email address. |
| `--first-name`, `--last-name` | No | User name fields. |
| `--house` | For `housemaster` | Existing house name. Senior housemasters may omit it for school-wide oversight. |
| `--staff-id`, `--phone-number` | For housemaster roles | Staff identifier and contact phone for the linked housemaster record. |
| `--full-name` | No | Housemaster display name; defaults to first/last name, then username. |
| `--unusable-password` | No | Skip interactive password entry and create an account that cannot sign in until a password is set separately. |

For interactive use, the command prompts for the password twice without echoing it and applies
Django's configured password validators. It never accepts a password on the command line, where
it could be retained in shell history or process listings. Every created account is active and
`is_staff=True`; only the `superadmin` role receives Django `is_superuser=True`. A school
superuser has elevated privileges **only inside that school's schema**; it is not a platform
operator and does not grant access to other tenants.

Examples (PowerShell):

```powershell
# Create the first school superuser in the selected tenant; enter a strong password at the prompts.
.\.venv\Scripts\python.exe .\manage.py create_school_user `
  --schema atebubu_shs --username school-admin --role superadmin `
  --email admin@example.org --settings=schoolsystem.settings.production

# Add the school-wide senior housemaster. This creates the linked HouseMaster record.
.\.venv\Scripts\python.exe .\manage.py create_school_user `
  --schema atebubu_shs --username senior-hm --role senior-housemaster `
  --staff-id SHM-001 --phone-number +233240000001 `
  --first-name Ama --last-name Mensah `
  --settings=schoolsystem.settings.production

# Add a housemaster assigned to an existing house.
.\.venv\Scripts\python.exe .\manage.py create_school_user `
  --schema atebubu_shs --username north-hm --role housemaster `
  --house "North House" --staff-id HM-001 --phone-number +233240000002 `
  --first-name Kojo --last-name Mensah `
  --settings=schoolsystem.settings.production

# Add a gate officer in the same tenant.
.\.venv\Scripts\python.exe .\manage.py create_school_user `
  --schema atebubu_shs --username gate-officer --role gate-officer `
  --settings=schoolsystem.settings.production

# Single-school mode: omit --schema.
.\.venv\Scripts\python.exe .\manage.py create_school_user `
  --username gate-officer --role gate-officer `
  --settings=schoolsystem.settings.production

# Guided mode: choose the school and role from numbered lists, then answer the prompts.
.\.venv\Scripts\python.exe .\manage.py create_school_user `
  --settings=schoolsystem.settings.production
```

In an automated/non-interactive environment, pass `--unusable-password`; set the user's password
separately before allowing sign-in. For a tenant account, run Django's schema-aware password
command, for example:

```powershell
.\.venv\Scripts\python.exe .\manage.py runschema changepassword gate-officer `
  --schema atebubu_shs --settings=schoolsystem.settings.production
```

The command refuses a missing or unknown tenant schema, mismatched passwords, invalid passwords,
duplicate usernames/staff IDs, invalid role-specific options, and house assignments that cannot
be resolved unambiguously. Housemaster account creation and its linked record are one transaction;
if either fails, neither record is kept.

#### School structure setup commands

These commands create the house, dormitory, room, classroom, programme, academic year, and academic
term records that a school needs before importing students. Each data command works in single-school
mode and, when `TENANCY_ENABLED=True`, inside the school selected with `--schema`. Commands reject
unknown relationships, duplicate names (case-insensitively), invalid dates, invalid genders/terms,
and invalid capacities; each record is validated and written in one transaction.

All commands support `--list` to print the records already configured in the selected school. In
multi-school mode, run a command without its required options in an interactive terminal to open
the same guided prompts used by `tenant_wizard`. In single-school mode, pass the required options
explicitly.

Class-group names are generated from the form (`1`–`3`), the programme's short `code`, and the
division number, with no separators: form 1 + code `A` + division 10 produces `1A10`. In
`tenant_wizard`, both the single and multiple classroom options ask for the form and programme
first. Single creation then asks for one division; multiple creation asks for the first and last
division and creates the whole range. Batch creation validates the full range before writing
anything and stops if any generated name already exists, so a duplicate never produces a partial
batch. Use `--name` when you need a free-form single classroom name instead.

Batch creation requires the selected programme to have a short code. Set it with
`create_programme --code ...` or in the guided programme flow; class-group creation does not invent
a code.

| Command | Required options | Optional options | Notes |
| :--- | :--- | :--- | :--- |
| `create_house` | `--name` | `--display-order`, `--motto` | Houses group dormitories and student boarding assignments. |
| `create_dormitory` | `--house`, `--name`, `--gender` | `--capacity` | `--house` accepts a house name or ID; `--gender` accepts `male`/`boys` or `female`/`girls`. Capacity defaults to 100. |
| `create_room` | `--dormitory`, `--name`, `--capacity` | `--house` | `--dormitory` accepts a dormitory name or ID; pass `--house` when dormitory names are not unique. |
| `create_classroom` | `--name`, or `--form`, `--programme`, `--start`, `--end` | `--programme` with `--name` | “Classroom” maps to the existing class-group model. Generated names combine the form, programme code, and division, so form 1 + code `A` + numbers 1–10 creates `1A1` through `1A10`. Use the same value for `--start` and `--end` to create one generated class group. |
| `create_programme` | `--name` | `--code` | Programme names and codes must be unique. The code is used in generated class names. |
| `create_academic_year` | `--start-date`, `--end-date` | `--current` | Dates use `YYYY-MM-DD`; the name is generated from the year range. |
| `create_academic_term` | `--academic-year`, `--term`, `--start-date`, `--end-date` | `--level`, `--current` | `--term` accepts `1`, `2`, `3`, `SEM1`, or `SEM2`; `--level` defaults to `ALL` and also accepts `SHS1`, `SHS2`, or `SHS3`. |

```powershell
# Multi-school setup: create the structure before importing a roster.
.\.venv\Scripts\python.exe .\manage.py create_house `
  --schema achimota_shs --name "Red House" --display-order 1 --motto "Courage" `
  --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py create_dormitory `
  --schema achimota_shs --house "Red House" --name "Block A" --gender boys --capacity 80 `
  --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py create_room `
  --schema achimota_shs --house "Red House" --dormitory "Block A" --name "Room 1" --capacity 4 `
  --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py create_programme `
  --schema achimota_shs --name "General Science" --code GSCI `
  --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py create_classroom `
  --schema achimota_shs --name "1A1" --programme GSCI `
  --settings=schoolsystem.settings.production
# Batch: General Arts (code A) Form 1 classes 1A1 through 1A10.
.\.venv\Scripts\python.exe .\manage.py create_classroom `
  --schema achimota_shs --form 1 --programme "General Arts" --start 1 --end 10 `
  --settings=schoolsystem.settings.production
# Single generated class group: Form 1, General Arts (code A), division 2 -> 1A2.
.\.venv\Scripts\python.exe .\manage.py create_classroom `
  --schema achimota_shs --form 1 --programme "General Arts" --start 2 --end 2 `
  --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py create_academic_year `
  --schema achimota_shs --start-date 2025-09-01 --end-date 2026-07-01 --current `
  --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py create_academic_term `
  --schema achimota_shs --academic-year "2025/2026 Academic Year" --term 1 `
  --level ALL --start-date 2025-09-01 --end-date 2025-12-20 --current `
  --settings=schoolsystem.settings.production
# Inspect what is already configured.
.\.venv\Scripts\python.exe .\manage.py create_dormitory `
  --schema achimota_shs --list --settings=schoolsystem.settings.production
```

In single-school mode, omit `--schema`. A command that is given only some required options stops
and explains how to open guided setup or supply the complete command; it does not create a partial
record.

#### School provisioning and status commands

The following four commands require `TENANCY_ENABLED=True` and manage school tenants. They change
the platform database and/or create PostgreSQL school schemas.

##### `provision_school` — create a brand-new school

Creates the tenant record, attaches a verified hostname, creates the PostgreSQL schema, runs tenant
migrations, seeds the school's `SchoolConfiguration`, and leaves the school **inactive**.

| Argument | Required | Meaning |
| :--- | :--- | :--- |
| `--name` | Yes | School display name. |
| `--schema` | Yes | Schema name (lower-cased; validated against PostgreSQL rules and reserved names). |
| `--domain` | Yes | Primary hostname. |
| `--confirm-domain-verified` | Yes | Confirms you control the hostname. Without it the command refuses. |

```powershell
.\.venv\Scripts\python.exe .\manage.py provision_school `
  --name "Achimota Senior High" `
  --schema "achimota_shs" `
  --domain "achimota.yoursystem.com" `
  --confirm-domain-verified `
  --settings=schoolsystem.settings.production
```

If migrations fail after the schema is created, the command tells you to retry with
`migrate --schema=<schema>`.

###### `add_school_domain` — attach extra hostnames

Adds another verified hostname/alias to an existing school. There are **no wildcards**: every
hostname needs its own row.

| Argument | Required | Meaning |
| :--- | :--- | :--- |
| `--schema` | Yes | Target school schema. |
| `--domain` | Yes | Hostname to add. |
| `--primary` | No | Make this the single primary domain (demotes the previous one). |
| `--confirm-domain-verified` | Yes | Confirms you control the hostname. |

```powershell
.\.venv\Scripts\python.exe .\manage.py add_school_domain `
  --schema achimota_shs --domain portal.achimota.edu.gh --confirm-domain-verified
```

###### `set_school_status` — activate or suspend a school

Refuses to activate unless a verified domain exists, the PostgreSQL schema exists, the
`core_schoolconfiguration` table exists, no tenant migrations are pending, and the school has an
active academic year with at least one active term. Configure the calendar in the inactive tenant
before activation; student registration, roster imports, student progression and exeat requests
also require an active year and term.

| Argument | Required | Meaning |
| :--- | :--- | :--- |
| `--schema` | Yes | Target school schema. |
| `--activate` **or** `--deactivate` | Yes (mutually exclusive) | Action to perform. |

```powershell
.\.venv\Scripts\python.exe .\manage.py set_school_status --schema achimota_shs --activate
.\.venv\Scripts\python.exe .\manage.py set_school_status --schema achimota_shs --deactivate
```

###### `migrate_legacy_school` — adopt an existing single-school database

Copies an existing `public`-schema school's rows and uploaded files into a **new, inactive** tenant
schema without destroying the source. It applies tenant migrations to the new schema first, then
copies tables in foreign-key-safe order (topological sort) and renames referenced uploads to
`tenants/<schema>/...`. It does **not** require superuser privileges, so it works on Neon, RDS and
Supabase. Arguments are the same as `provision_school` (`--name`, `--schema`, `--domain`,
`--confirm-domain-verified`).

> **Before running:** stop the web server and Celery workers, take a backup, and (in `neon_s3`
> mode) upload the existing `media/` tree to the S3 bucket first, because the copy reads source
> objects from the configured storage backend. The source `public` data is left untouched.

```powershell
.\.venv\Scripts\python.exe .\manage.py migrate --schema public --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py migrate_legacy_school `
  --name "Atebubu Senior High" --schema "atebubu_shs" `
  --domain "atebubu.yoursystem.com" --confirm-domain-verified `
  --settings=schoolsystem.settings.production
```

### 7.8 The platform CLI suite (tenancy) — administration, quotas, billing, backups

Eight commands provide day-to-day platform operations. All **require `TENANCY_ENABLED=True`**,
print human-friendly tables (with `--json` for automation), and record every change in an immutable
platform audit log. Unless stated otherwise, they affect only the database (not school data files).

Quick reference:

```powershell
.\.venv\Scripts\python.exe .\manage.py tenant_list --all
.\.venv\Scripts\python.exe .\manage.py tenant_backup --schema=<schema> --verify
.\.venv\Scripts\python.exe .\manage.py tenant_usage --schema=<schema>
.\.venv\Scripts\python.exe .\manage.py tenant_invoice --schema=<schema> --generate-pdf
.\.venv\Scripts\python.exe .\manage.py tenant_features --schema=<schema> --list
.\.venv\Scripts\python.exe .\manage.py support_access --schema=<schema> --status
.\.venv\Scripts\python.exe .\manage.py tenant_subscription --schema=<schema> --show
# The restore target name must match the schema inside the dump.
.\.venv\Scripts\python.exe .\manage.py tenant_restore --schema=<schema> --dump=<archive> --dry-run
```

#### 1. `tenant_list` — school inventory

Lists schools with status, plan, student counts and primary domain.

| Option | Meaning |
| :--- | :--- |
| `--all` / `--active` / `--inactive` | Filter by status (default `--all`). |
| `--plan {free,starter,growth,standard,premium,pilot,enterprise}` | Filter by plan tier. |
| `--json` | Raw JSON output. |
| `--operator NAME` | Identifier recorded in the audit log (default `cli`). |

```powershell
.\.venv\Scripts\python.exe .\manage.py tenant_list --active
.\.venv\Scripts\python.exe .\manage.py tenant_list --active --json
```

#### 2. `tenant_backup` — schema-isolated backup

Exports one schema (or all active schools) with `pg_dump`, writes a SHA-256 checksum, can archive
media, and can verify the dump. **Reads the database; writes backup files to disk.**
`pg_dump` must be on `PATH`.

| Option | Meaning |
| :--- | :--- |
| `--schema NAME` **or** `--all` | Target one schema or every active school (required, mutually exclusive). |
| `--output-dir PATH` | Destination (default `.private/backups/tenants/`). |
| `--format {custom,sql}` | `custom` (default, recommended) or plain SQL. |
| `--include-media` | Also archive tenant media (photos, crests, ID exports) as `.tar.gz`. |
| `--allow-empty-media` | Permit an empty media archive (only with `--include-media`). |
| `--verify` | Run `pg_restore -l` to prove the dump is readable. |
| `--json` | Machine-readable summary. |
| `--operator NAME` | Audit identifier. |

```powershell
.\.venv\Scripts\python.exe .\manage.py tenant_backup --schema=atebubu_shs --include-media --verify
.\.venv\Scripts\python.exe .\manage.py tenant_backup --all
```

#### 3. `tenant_usage` — capacity and consumption

Aggregates students, staff, dormitories, SMS sent/failed, exeats and ID exports, and compares them
to plan quotas. Status badges: `[OK]` (<80%), `[WARNING]` (80–99%), `[EXCEEDED]` (≥100%).

| Option | Meaning |
| :--- | :--- |
| `--schema NAME` **or** `--all` | Target one school or all active schools. |
| `--start-date YYYY-MM-DD` / `--end-date YYYY-MM-DD` | Usage window (defaults: 30 days ago → today). |
| `--json`, `--operator NAME` | As above. |

```powershell
.\.venv\Scripts\python.exe .\manage.py tenant_usage --schema=atebubu_shs
.\.venv\Scripts\python.exe .\manage.py tenant_usage --all
```

#### 4. `tenant_invoice` — termly billing and PDF

Calculates the three-pillar invoice (software subscription + cloud infrastructure + SMS
deliverability) and manages invoice records. `--generate-pdf` uses ReportLab and writes to
`.private/invoices/`.

| Option | Meaning |
| :--- | :--- |
| `--schema NAME` | Required. |
| `--billing-start` / `--billing-end YYYY-MM-DD` | Billing window. |
| `--generate-pdf` | Render a PDF invoice. |
| `--output PATH` | PDF output directory (default `.private/invoices/`). |
| `--list` | List invoices for the school. |
| `--show INVOICE_NO` | Print one invoice's line items. |
| `--mark-paid INVOICE_NO` | Mark an invoice paid. `--payment-ref "..."` records the reference. |
| `--cancel INVOICE_NO` | Cancel an unpaid invoice. |
| `--json`, `--operator NAME` | As above. |

```powershell
.\.venv\Scripts\python.exe .\manage.py tenant_invoice --schema=atebubu_shs --generate-pdf
.\.venv\Scripts\python.exe .\manage.py tenant_invoice --schema=atebubu_shs --list
.\.venv\Scripts\python.exe .\manage.py tenant_invoice --schema=atebubu_shs --mark-paid=INV-ATEBUBU_SHS-202610-001 --payment-ref="MTN-MOMO-9482019"
```

#### 5. `tenant_features` — feature flags and quotas

**Changes the database.** Enforced by tenant views and services.

| Option | Meaning |
| :--- | :--- |
| `--schema NAME` | Required. |
| `--list` | Show features and limits (default action). |
| `--enable NAME` / `--disable NAME` | Toggle a feature: `roll_call`, `exeat_gate`, `student_id_cards`, `sms_dispatch`, `roster_import`, `advanced_reports`, `priority_support`. |
| `--set-limit key=value` | Set a quota: `max_students`, `max_staff`, `max_dormitories`, `max_sms_monthly`. |
| `--reset-to-plan` | Restore the plan tier's defaults. |
| `--json`, `--operator NAME` | As above. |

```powershell
.\.venv\Scripts\python.exe .\manage.py tenant_features --schema=atebubu_shs --enable=exeat_gate
.\.venv\Scripts\python.exe .\manage.py tenant_features --schema=atebubu_shs --set-limit=max_students=2000
```

SMS requires **both** the platform `sms_dispatch` entitlement and the school's own SMS switch.
Monthly SMS quotas count sent messages plus outstanding queued/processing deliveries.

#### 6. `support_access` — time-bound support approval tokens

Generates/verifies/revokes 256-bit support approval tokens (hashed with bcrypt, cost 12). The
plaintext is shown once and never stored. **Writes audit records.**

> **Current limitation:** this is a CLI-only audit/approval utility. It does **not** create a remote
> support session or grant access to the application. Do not rely on it as a remote-access mechanism
> until an application-side support-session workflow is implemented and tested.

| Option | Meaning |
| :--- | :--- |
| `--schema NAME` | Required. |
| `--generate` | Create a token. |
| `--ttl-hours N` | Validity in hours (1–168, default 4). |
| `--verify TOKEN` | Check a candidate token. |
| `--revoke` | Invalidate the active token. |
| `--status` | Show token state and history (default action). |
| `--reason "..."` | Compliance note (logged). |
| `--json`, `--operator NAME` | As above. |

```powershell
.\.venv\Scripts\python.exe .\manage.py support_access --schema=atebubu_shs --generate --ttl-hours=4 --reason="Investigating SMS sync"
.\.venv\Scripts\python.exe .\manage.py support_access --schema=atebubu_shs --revoke --reason="Completed"
```

#### 7. `tenant_subscription` — contract and pricing

Configures plan tier, base fee, per-student rate, infrastructure cost/margin, SMS packages and
currency. **Changes the database.**

| Option | Meaning |
| :--- | :--- |
| `--schema NAME` | Required. |
| `--show` | Current contract terms (default action). |
| `--set-plan {free,starter,growth,standard,premium,pilot,enterprise}` | Set plan tier. |
| `--set-base-fee`, `--set-rate-per-student` | Termly base fee / monthly per-student rate. |
| `--set-infra-cost`, `--set-infra-margin` | Cloud cost basis / markup %. |
| `--include-hosting` / `--exclude-hosting` | Itemise or omit hosting on invoices. |
| `--set-sms-package {10,20,50,100,200,500,1000,2000,3000,5000}` | SMS package preset. |
| `--set-sms-cost-basis`, `--set-sms-margin`, `--set-rate-per-sms` | SMS pricing controls. |
| `--set-currency CODE` | ISO 4217 code (default `GHS`). |
| `--apply-plan-defaults` | Also reset features/quotas to the new tier's defaults. |
| `--json`, `--operator NAME` | As above. |

```powershell
.\.venv\Scripts\python.exe .\manage.py tenant_subscription --schema=atebubu_shs --set-plan=pilot --apply-plan-defaults
.\.venv\Scripts\python.exe .\manage.py tenant_subscription --schema=amanten_shs --set-sms-package=500 --set-sms-margin=15.0
```

Standard tiers referenced in the code: Free/Trial (GH₵0), Starter (GH₵900/term, 500 students),
Growth (GH₵1,800/term, 1,000 students), Standard (GH₵2,500/term, 1,500 students),
Premium (GH₵4,500/term, 2,500 students),
Pilot (flat GH₵2,500/term), Enterprise (custom). Confirm current pricing with the vendor.

#### 8. `tenant_restore` — verified restore into a new schema

Restores a schema from a `tenant_backup` archive. It verifies the SHA-256 checksum and the dump's
table of contents, refuses reserved/registered/existing schemas and schema-name mismatches, and
never issues `DROP`, `--clean` or `--if-exists`.

The command therefore restores into a **new, empty, unregistered schema whose name matches the
dump**. It is not an in-place live-tenant restore and cannot rename a dump to a different schema.
For a live school, use the full-database procedure in `RESTORE_RUNBOOK.md`; restoring one school in a
shared database requires the documented decommission/reprovision process.

| Option | Meaning |
| :--- | :--- |
| `--schema NAME` | Required target schema. |
| `--dump PATH` | Archive to restore (default: newest under the backup dir). |
| `--checksum PATH` | `.sha256` file (default `<dump>.sha256`). |
| `--media-archive PATH` | Companion media `.tar.gz` from `tenant_backup --include-media`. |
| `--backup-dir PATH` | Approved backup directory. |
| `--dry-run` | Run all checks without restoring. |
| `--json`, `--operator NAME` | As above. |

```powershell
# The dump was taken from 'atebubu_shs', so the target name must also be 'atebubu_shs'.
# Use a fresh database with the public schema migrated and no Tenant row for that schema.
.\.venv\Scripts\python.exe .\manage.py tenant_restore `
  --schema=atebubu_shs `
  --dump="C:\approved-backups\atebubu_shs\atebubu_shs_20261020_071218.dump" `
  --backup-dir="C:\approved-backups" `
  --dry-run
# Then restore into that empty schema
.\.venv\Scripts\python.exe .\manage.py tenant_restore `
  --schema=atebubu_shs `
  --dump="C:\approved-backups\atebubu_shs\atebubu_shs_20261020_071218.dump" `
  --backup-dir="C:\approved-backups"
```

> **Warning:** restoring creates data in the target schema; it does not overwrite an existing
> schema, cannot rename the dump, and cannot restore into a registered live school. Validating with
> `--dry-run` first is strongly recommended. Existing media files are never overwritten. See
> `RESTORE_RUNBOOK.md` for the complete recovery procedure.

### 7.9 Which commands to run when

| Situation | Commands |
| :--- | :--- |
| **First local install** | `migrate`, `createsuperuser`, `check` |
| **Every code update** | `pip install -r requirements.txt` (or `uv sync`), `migrate`, `collectstatic` (production only), restart services |
| **New school (multi-school)** | `provision_school`, `add_school_domain` (optional), `runschema createsuperuser`, `set_school_status --activate` |
| **Recurring operations** | `tenant_list`, `tenant_usage`, `tenant_invoice`, `tenant_backup` |
| **Suspicious/emergency** | Follow the incident process, preserve logs and rotate credentials. `support_access` records a time-bound approval token only; it does not open remote access. |

---

## 8. Background Services and Scheduled Tasks

### 8.1 What actually needs Celery

The application uses **Celery** with **Celery Beat** and **Redis** for:

- **SMS delivery** to guardians (`send_sms_delivery_task`).
- **Scheduled jobs** defined in `CELERY_BEAT_SCHEDULE` (see the table below).
- **Student ID card export generation** (`generate_student_id_export`).

Redis is the **broker** (`REDIS_URL`). Celery Beat uses the **database scheduler**
(`django-celery-beat`), so periodic schedules are stored in the `django_celery_beat` tables in the
`public` schema.

**Is Celery mandatory?** For a basic local look at the application, no — you can start only the web
server. But **SMS will not be sent** and the scheduled tasks below will not run. To use SMS or any
scheduled job, you must run both a worker and Beat, plus Redis.

**Explicit deployment switch.** `BACKGROUND_JOBS_ENABLED` (default `false`) records whether the
deployment actually runs those processes. When it is `false`:

- `manage.py check` emits warning **`core.W003`** listing the dormant features.
- If `SMS_ENABLED=True` at the same time, it emits error **`core.E004`** because SMS deliveries
  would queue forever unless `CELERY_TASK_ALWAYS_EAGER=True`. The Render build command runs
  `manage.py check`, so this aborts the deploy.
- Celery Beat uses `schoolsystem.beat.DisabledScheduler`, which loads **no** periodic tasks —
  including rows left in `django_celery_beat`.
- The web application still works. Without eager mode, task submissions wait for a worker; with
  eager mode, request-triggered tasks run synchronously in the web process. Periodic jobs remain
  paused until run manually or Beat is deployed.

The supplied Render **staging** blueprint sets `BACKGROUND_JOBS_ENABLED=False` and
`CELERY_TASK_ALWAYS_EAGER=True`. Task submissions run inline in the web process for testing,
which can make requests slow; scheduled jobs still need to be run manually. This mode is for
staging only. Set eager mode to `false` and enable background jobs only after adding worker and
Beat services (section 9.4).
Local development may use a loopback Redis broker; non-development settings require a
reachable non-loopback broker.

### 8.2 The Celery app

The Celery app is defined in `schoolsystem/celery.py` and named **`schoolsystem`**, and it is loaded
automatically from `schoolsystem/__init__.py`. That is why every command uses `-A schoolsystem`.

### 8.3 Scheduled periodic tasks

Defined in `schoolsystem/settings/base.py` (`CELERY_BEAT_SCHEDULE`). In multi-school mode each task
fans out to every active tenant, except `platform-jobs` and `reconcile-subscription-lifecycle`, which
run once for the whole platform. The system defines 12 scheduled background jobs. Celery Beat runs
most of them at an interval, so a "24 h" job runs a day after its last run, not at a fixed time. The
morning digest and the backup run at a fixed time in the school's time zone (`SMS_TIME_ZONE`). The
Linux Cron setup in section 10.5 uses fixed times for every daily job.

| Scheduler key | Task | Interval | What it does |
| :--- | :--- | :--- | :--- |
| `platform-jobs` | `core.tasks.process_platform_jobs` | 60 s | Runs queued Platform Console jobs, such as creating a new school's schema. |
| `reconcile-subscription-lifecycle` | `core.tasks.reconcile_subscription_lifecycle` | 1 hour | Moves ended subscriptions into their grace period or suspension and marks unpaid invoices overdue. |
| `dispatch-queued-sms-deliveries` | `core.tasks.dispatch_queued_sms_deliveries` | 60 s | Recovers stale deliveries and sends queued SMS. Also sends waiting staff invitation emails. |
| `dispatch-queued-whatsapp-deliveries` | `core.tasks.dispatch_queued_whatsapp_deliveries` | 60 s | Sends queued WhatsApp notifications. |
| `expire-unfinished-roll-calls` | `core.tasks.expire_unfinished_roll_calls` | 60 s | Closes and marks roll-call sessions left in progress past the cutoff as `Expired`. |
| `check-overdue-exeats-for-sms` | `core.tasks.enqueue_overdue_exeat_reminders` | 15 min | Queues daily overdue-return reminders for students still off-campus past curfew. |
| `send-scheduled-report-emails` | `core.tasks.send_scheduled_report_emails` | 15 min | Dispatches recurring boarding and attendance reports to subscribed staff. |
| `check-sms-quota-low` | `core.tasks.check_sms_quota_low` | 1 hour | Alerts administrators when a school's monthly SMS quota is running low. |
| `send-daily-boarding-digest` | `core.tasks.send_daily_boarding_digest` | Daily at 05:30 | Compiles morning boarding metrics (unplaced students, active exeats) for housemasters. |
| `backup-active-tenants` | `core.tasks.backup_active_tenants` | Daily at 02:00 | Triggers automated schema-isolated backups across all active school tenants. |
| `cleanup-expired-student-id-exports` | `core.tasks.cleanup_expired_student_id_exports` | 24 h | Deletes expired temporary student ID card export archives and QR ZIP artifacts. |
| `phase-out-shs3-students-after-academic-year` | `core.tasks.phase_out_shs3_students` | 24 h | Marks enrolled final-year students completed after an academic year's configured end date. |

The final year is the last one the school teaches the student, such as JHS 3, SHS 3, or SHTS 3. Primary 6 counts only when the school has no JHS. The task keeps its original `shs3` name because deployed schedules use it.

**Final-year completion depends on Celery Beat running.** If Beat is stopped, students remain enrolled until it runs again; after restart, due academic years are processed safely. Historical ended years are marked as already processed during migration so deployment does not phase out old cohorts retroactively. With `BACKGROUND_JOBS_ENABLED=False`, the phase-out does not run at all until the switch is turned on and Beat is deployed.

### 8.4 How to run them

**Local (Windows, separate windows, venv active):**

```powershell
# worker (Windows requires the solo pool)
.\.venv\Scripts\celery.exe -A schoolsystem worker --pool=solo --concurrency=1 --loglevel=INFO
# scheduler
.\.venv\Scripts\celery.exe -A schoolsystem beat --loglevel=INFO
```

**Local (Linux/macOS):**

```bash
celery -A schoolsystem worker --loglevel=INFO --concurrency=4
celery -A schoolsystem beat   --loglevel=INFO
```

**Staging (Render, no worker service):** web-triggered Celery tasks run inline because
`CELERY_TASK_ALWAYS_EAGER=True`. They are not backgrounded, so a slow task can delay its web
request. Run periodic tasks manually from the Render shell with:

```shell
python manage.py run_periodic_job platform-jobs
python manage.py run_periodic_job reconcile-subscription-lifecycle
python manage.py run_periodic_job dispatch-queued-sms-deliveries
python manage.py run_periodic_job check-sms-quota-low
python manage.py run_periodic_job check-overdue-exeats-for-sms
python manage.py run_periodic_job expire-unfinished-roll-calls
python manage.py run_periodic_job cleanup-expired-student-id-exports
python manage.py run_periodic_job send-scheduled-report-emails
python manage.py run_periodic_job phase-out-shs3-students-after-academic-year
```

Run only the job you intend to test; some jobs send messages or change student status.
Keep `SMS_ENABLED=False` unless real, chargeable SMS are explicitly intended.

**Production (Render):** add the paid worker and Beat services described in section 9.4, set
`REDIS_URL` on all services, then set `BACKGROUND_JOBS_ENABLED=True` and
`CELERY_TASK_ALWAYS_EAGER=False`. The production task path remains asynchronous.

**Direct maintenance examples:** for Render staging, prefer `run_periodic_job` above because it
checks eager mode, reports failures, and fans out to active tenants:

```powershell
# Roll-call expiry
.\.venv\Scripts\python.exe .\manage.py shell -c "from core.tasks import expire_unfinished_roll_calls; print(expire_unfinished_roll_calls())"
# Expired student ID export cleanup
.\.venv\Scripts\python.exe .\manage.py shell -c "from core.tasks import cleanup_expired_student_id_exports; print(cleanup_expired_student_id_exports())"
# Final-year completion for due academic years
.\.venv\Scripts\python.exe .\manage.py shell -c "from core.tasks import phase_out_shs3_students; print(phase_out_shs3_students())"
```

Run manual jobs only when intended; overdue-exeat reminders and SMS dispatch otherwise remain
dormant. Eager mode can send real SMS synchronously if `SMS_ENABLED=True`.

Worker connection hygiene (already implemented in `celery.py`): child processes close inherited
database sockets on start, and every task resets the PostgreSQL `search_path` to `public` before
and after running, so one school's schema cannot leak into another's over a long-lived connection.

### 8.5 How to check they are working

- The worker log prints `celery@<host> ready` and lists discovered tasks including
  `core.tasks.dispatch_queued_sms_deliveries`.
- Beat logs print `Scheduler: Sending due task ...` at the intervals above.
- To verify SMS end-to-end **without sending real messages**: keep `SMS_ENABLED=false`. Queued
  deliveries will remain in `SMSDelivery` and the dispatch task logs
  `remains queued because SMS is disabled`. This proves the plumbing without cost.

### 8.6 Common failure symptoms

| Symptom | Likely cause |
| :--- | :--- |
| Worker exits immediately with `unknown command 'HELLO'` | Redis older than 6.0. Upgrade Redis. |
| Worker crashes with `PermissionError [WinError 5]` on Windows | Missing `--pool=solo --concurrency=1`. |
| Worker starts but tasks never run | Beat not running, or `REDIS_URL` mismatch between services. |
| SMS stays `QUEUED` forever | SMS disabled, no worker/Beat, or quota reached. |
| Scheduled jobs never run | `BACKGROUND_JOBS_ENABLED=False`, Beat not running, or `REDIS_URL` mismatch. |
| `Connection refused` to Redis | Redis not running, or wrong `REDIS_URL`. |

### 8.7 SMS and email — safe testing

- **SMS (SMSOnlineGH).** Configure `SMS_ENABLED`, `SMS_ONLINE_GH_API_KEY` and `SMS_SENDER_ID`.
  **Keep `SMS_ENABLED=false` during every test** to avoid real messages and charges. To test the
  pipeline safely, leave SMS off and confirm deliveries queue but do not dispatch. Only enable SMS
  when you intend to send. There is no sandbox mode in the code.
- **Email.** The default `EMAIL_BACKEND` is the **console** backend: messages are printed to the
  log and never sent. This is deliberate and safe for staging. To send real mail, set
  `EMAIL_BACKEND` to `django.core.mail.backends.smtp.EmailBackend` and fill in the transport
  (`EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS` or
  `EMAIL_USE_SSL`). Those variables **are** read from the environment by this project's settings,
  so no code change is needed. Verify with `manage.py sendtestemail you@example.com`.
- **SMS alert for demonstration requests.** `DEMO_REQUEST_SMS_TO` is deliberately separate from
  `SMS_ENABLED`: it is a platform alert to the business and never touches the school pipeline. A
  non-empty value sends a **real, chargeable SMS on every submission**, so leave it empty while
  testing and rely on `website.tests.test_demo_request` (which mocks the gateway) instead.

### 8.8 Where demonstration enquiries go, and how you are notified

Every submission from the public marketing site is stored in the PostgreSQL **`public` schema**,
table `website_demorequest`. It is never written to a school's tenant schema — the `website` app is
in `PUBLIC_APPS` — and there is deliberately no Django admin for it, so enquiries are read and
triaged with the `demo_requests` management command:

```powershell
.\.venv\Scripts\python.exe .\manage.py demo_requests --list
.\.venv\Scripts\python.exe .\manage.py demo_requests --show=<id>
.\.venv\Scripts\python.exe .\manage.py demo_requests --mark=<id> --status=contacted --note="Called 2026-10-18"
```

See **section 7.5** for the full option list, the accepted `--status` values (`new`, `contacted`,
`scheduled`, `onboarding`, `closed`) and CSV/JSON export examples.

Two best-effort notifications are attempted after the record is committed. Each outcome is recorded
on the row so you can see whether it actually went out:

| Column | Meaning |
| :--- | :--- |
| `notification_sent` | The email alert was accepted by the configured `EMAIL_BACKEND`. |
| `notification_sms_sent` | The SMS alert was accepted by SMSOnlineGH. Only attempted when `DEMO_REQUEST_SMS_TO` is set. |

A failure in either path is logged and never changes the response the visitor sees, because the
enquiry is already stored. Note that with the default **console** `EMAIL_BACKEND` the email counts
as accepted without leaving the server, so `notification_sent=True` on its own does not prove a
message was delivered — confirm the backend is SMTP (or that mail actually arrives) first.

---

## 9. Deploying Online: Render + Neon

This section describes the architecture the repository is actually built for: a **Render Web
Service** running Gunicorn, an external **Neon PostgreSQL** database, optional **Render Background
Workers** for Celery, and optional **Neon object storage** for media. The repository ships a
`render.yaml` Blueprint and a `Procfile` for this setup.

### 9.1 Prepare the codebase

1. **Check your working tree.** Preserve any uncommitted work before deploying.
   ```powershell
   git status
   git add -A
   git commit -m "Prepare production deploy"
   ```
2. **Confirm dependencies are complete.** `requirements.txt` is the file Render installs. If you
   changed `pyproject.toml`, regenerate it:
   ```powershell
   uv export --format requirements-txt --no-hashes --locked --output-file requirements.txt
   ```
3. **Verify the production settings** load (this also validates the PostgreSQL connection,
   optional `PGSSLMODE`, `DJANGO_SECRET_KEY`, and the S3 variables if used):
   ```powershell
   .\.venv\Scripts\python.exe .\manage.py check --deploy --settings=schoolsystem.settings.production
   ```
   > A `security.W004` (HSTS) warning is expected if `SECURE_HSTS_SECONDS=0`. That is normal for a
   > staging host you may still reach over HTTP. Do **not** disable security checks to silence it.
4. **Confirm migrations are committed** (`core/migrations`, `tenancy/migrations`,
   `website/migrations`).
5. **Never commit** `.env`, `media/`, `.private/`, `staticfiles/` or `.dump` files — all are
   git-ignored already.

### 9.2 Configure Neon PostgreSQL

1. Sign in at <https://console.neon.tech/> and create (or select) a project, choosing the region
   nearest your users.
2. Open **Dashboard → Connection Details** and copy the **direct** connection parameters
   (host, database, user, password, port).
   > **Use the direct host, not the `-pooler` host.** Multi-school isolation depends on a
   > session-level `search_path`. Neon's pooled endpoint runs PgBouncer in transaction mode, which
   > does not preserve that state between statements, so a request could resolve against the wrong
   > school's schema. Never point `PGHOST` at a host containing `-pooler` — not for the web
   > service, and not for migrations.
3. Map the values to `PGHOST`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`, `PGPORT`, `PGSSLMODE`. Use
   `PGSSLMODE=require` (or `verify-full` for stricter validation).
4. Store the connection details as **secret environment variables in Render** (section 9.5). Never
   commit them.
5. **Verify connectivity without exposing the secret** by running a migration from your machine
   once the variables are available in your environment:
   ```powershell
   .\.venv\Scripts\python.exe .\manage.py migrate --schema public --settings=schoolsystem.settings.production
   ```
6. **Do not copy a local SQLite database into Neon** — this project does not use SQLite. To move
   data between PostgreSQL databases, use `pg_dump`/`pg_restore` or the `tenant_backup`/
   `tenant_restore` commands.

### 9.3 Configure Neon object storage for media (only if needed)

If `MEDIA_STORAGE_BACKEND=neon_s3`:

1. In the Neon dashboard open **Storage**, create a private bucket (for example `uploads`).
2. Generate S3 credentials with read and write scopes.
3. Record the endpoint URL, region, Access Key ID and Secret Key and map them to
   `NEON_STORAGE_BUCKET`, `AWS_ENDPOINT_URL_S3`, `AWS_REGION`, `AWS_ACCESS_KEY_ID`,
   `AWS_SECRET_ACCESS_KEY`.

All five are required together; the app refuses to start if any is missing. For a filesystem-only
staging deploy, leave `MEDIA_STORAGE_BACKEND=filesystem` — but note that on Render the local disk is
ephemeral, so uploaded files (student photos, crests) are **lost on every redeploy**. Use S3 for
anything you care about.

### 9.4 Configure Render

You can apply the included Blueprint or configure services by hand.

**Option A — Blueprint (`render.yaml`).** In the Render dashboard choose **New → Blueprint**, select
this repository, and apply. The Blueprint defines one web service (`shs-boarding-staging`) with the
build command, start command, health-check path, and environment-variable **names** (secrets are
`sync: false` and must be entered by you). It deliberately does **not** declare a Render database,
because Neon is external.

**Option B — Manual configuration.**

Web Service:

| Setting | Value |
| :--- | :--- |
| Type | Web Service (Python) |
| Root directory | repository root (contains `manage.py`) |
| Build command | `pip install -r requirements.txt && python manage.py check --settings=schoolsystem.settings.build && python manage.py collectstatic --noinput --settings=schoolsystem.settings.build` |
| Start command | `gunicorn schoolsystem.wsgi:application --bind 0.0.0.0:$PORT --workers 3 --threads 2 --timeout 60` |
| Health check path | `/healthz` |
| Python version | `3.12` (set `PYTHON_VERSION=3.12`) |

The health path `/healthz` (and `/live`) is served directly by the tenant-routing middleware and
bypasses tenant resolution, so it works before any school is configured.

Optional Background Workers (required for SMS and scheduled jobs):

| Service | Start command |
| :--- | :--- |
| Worker | `celery -A schoolsystem worker --loglevel=INFO` |
| Beat | `celery -A schoolsystem beat --loglevel=INFO` |

Give both the same environment variables as the web service, plus `REDIS_URL`. Provision a Render
Key Value (Redis) instance, or an external Redis 6+ instance, and put its URL in `REDIS_URL` for all
three services. Set `BACKGROUND_JOBS_ENABLED=True` on all three; the supplied staging blueprint
instead sets it to `False` and runs web-only. The `Procfile` in the repository defines equivalent
`web`, `worker` and `beat` processes if your platform uses it.

### 9.5 Production environment variables (Render dashboard)

Set these on **every** service that needs them (web, and worker/beat if used). All are secrets or
host-specific; use the exact names.

```env
DJANGO_SETTINGS_MODULE=schoolsystem.settings.production
PYTHON_VERSION=3.12
DATABASE_CONNECTION_OPTIONS=-c statement_timeout=30000ms
TENANCY_ENABLED=True
PGHOST=<reachable-postgresql-host>
PGDATABASE=your_database_name
PGUSER=your_postgresql_user
PGPASSWORD=your_postgresql_password
PGPORT=5432
PGSSLMODE=require                                # only when the server requires TLS
DJANGO_SECRET_KEY=at-least-50-random-characters-kept-secret
DJANGO_ADMINS=Operations Team <ops@example.com>
SERVER_EMAIL=server-errors@example.com
CSRF_TRUSTED_ORIGINS=https://your-app.onrender.com,https://school.example.com
REDIS_URL=redis://<host>:6379
BACKGROUND_JOBS_ENABLED=False   # True only after worker + Beat services exist
MEDIA_STORAGE_BACKEND=neon_s3
NEON_STORAGE_BUCKET=uploads
AWS_ENDPOINT_URL_S3=https://<bucket>.storage.<region>.neon.tech
AWS_REGION=<region>
AWS_ACCESS_KEY_ID=<access-key>
AWS_SECRET_ACCESS_KEY=<secret-key>
SMS_ENABLED=False                # keep False until you are ready to send real SMS
SMS_ONLINE_GH_API_KEY=<key>
SMS_SENDER_ID=<sender id>
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.example.com
EMAIL_PORT=587
EMAIL_HOST_USER=<smtp-user>
EMAIL_HOST_PASSWORD=<smtp-password>
EMAIL_USE_TLS=True
DEFAULT_FROM_EMAIL=server-errors@example.com
CACHE_BACKEND=django.core.cache.backends.redis.RedisCache
CACHE_LOCATION=redis://<host>:6379/1
TRUSTED_PROXY_COUNT=1
SECURE_HSTS_SECONDS=0            # raise to 31536000 once HTTPS is confirmed
PUBLIC_WEBSITE_DOMAIN=           # e.g. ecreativesys.com,www.ecreativesys.com
PUBLIC_WEBSITE_ENABLED=True
SITE_URL=                        # e.g. https://ecreativesys.com
EDEN_PORTAL_LOGIN_URL=
PRICING_PUBLIC_ENABLED=False
DEMO_REQUEST_NOTIFY_EMAILS=
DEMO_REQUEST_SMS_TO=             # empty while staging; a real SMS costs money
```

Notes:

- **`ALLOWED_HOSTS` is ignored while `TENANCY_ENABLED=True`** (forced to `*`); tenant hostnames
  come from the `Domain` table. In single-school production you must set `ALLOWED_HOSTS` to your
  explicit hostnames.
- `CACHE_BACKEND` defaults to a per-process `LocMemCache` for development. Production refuses
  to start unless an explicit non-local cache backend and location are configured. Rate-limited
  requests return HTTP 503 if that cache is unavailable, rather than silently bypassing limits.
- Production requires an SMTP email backend, `DJANGO_ADMINS`, and `SERVER_EMAIL`; the console
  backend is only for local development.
- Do not add the public marketing hostname (for example `ecreativesys.com`) to the `Domain` table;
  it is served by the public-host bypass and registering it as a tenant would show a school
  dashboard at the marketing address.

### 9.6 Production security (what the code already enforces)

`schoolsystem/settings/production.py` and `base.py` already:

- Force `DEBUG=False`.
- Require complete PostgreSQL connection values and a strong `DJANGO_SECRET_KEY`; validate
  `PGSSLMODE` when it is set.
- Set `SECURE_SSL_REDIRECT=True`, secure session/CSRF cookies, `SECURE_PROXY_SSL_HEADER`, secure
  referrer policy, and `SECURE_CONTENT_TYPE_NOSNIFF`.
- Set HSTS (default one year) and enforce that preload/subdomain options require HSTS first.
- Add a **report-only** Content-Security-Policy with a per-request nonce.
- Replace Django's CSRF middleware with `DynamicCsrfMiddleware`, which trusts verified tenant
  domains and rejects protocol-downgrade origins.
- Send `django.request` errors to the configured admin email addresses and structured console
  logs. Set `DJANGO_ADMINS` (comma-separated `Name <email>` entries) and `SERVER_EMAIL` to receive
  production error notifications.

You generally should **not** change these. Do not disable them to make a deployment succeed.

### 9.7 First deployment: migrations and the first administrator

Migrations must run once against the new database. On a **paid** Render instance you can enable the
`preDeployCommand` in `render.yaml` (it is commented out because it requires a paid instance type)
so migrations run automatically before traffic is accepted. On the **free** tier, run them once from
the Render Shell after the first deploy:

```bash
python manage.py migrate --schema public --settings=schoolsystem.settings.production
python manage.py migrate --include-dynamic-schemas --settings=schoolsystem.settings.production
```

Create the first administrator:

- **Single-school production:** `python manage.py createsuperuser --settings=schoolsystem.settings.production`
- **Multi-school production:** provision a school, then create its administrator inside its schema:
  ```bash
  python manage.py provision_school --name "School Name" --schema school_schema \
    --domain school.example.com --confirm-domain-verified --settings=schoolsystem.settings.production
  python manage.py runschema createsuperuser --schema school_schema --settings=schoolsystem.settings.production
  python manage.py set_school_status --schema school_schema --activate --settings=schoolsystem.settings.production
  ```

Never create a production superuser with a default, guessable password.

### 9.8 Post-deployment verification checklist

Test with **synthetic or appropriately protected data only.**

| Check | How |
| :--- | :--- |
| Web service healthy | Render shows the service live; `https://your-app.onrender.com/healthz` returns `{"status": "ok"}`. |
| Home page and login | Open a school hostname; you are redirected to `/login/`. |
| Database connectivity | Log in; make a small change (e.g. save configuration) and reload. Check deploy logs for database errors. |
| Authentication and roles | Log in as each role and confirm accessible pages. |
| School/tenant isolation | With tenancy on, confirm host A shows only school A's data; an unregistered host returns 404. |
| Static files | Pages load with styling (WhiteNoise serving `output.css`). |
| Uploaded media | Upload a school crest/student photo; confirm it appears (and persists after a redeploy if using S3). |
| Student records and dormitories | Create a house, dormitory, room and student. |
| Roll call, exeats, gate | Start a roll call; request and approve an exeat; record gate departure/return. |
| QR ID cards | Export ID cards; scan a card's QR and confirm the public page loads (requires `student_id_cards`). |
| SMS | Keep `SMS_ENABLED=false`. Confirm deliveries queue without sending. |
| Email | `manage.py sendtestemail` with a real backend. |
| Background tasks | Worker/Beat logs show tasks being received and sent. |
| Error logs | Review Render logs for tracebacks. |

**Diagnosing which layer failed:**

- **Code** → a Python traceback in the logs, reproducible locally.
- **Database** → `OperationalError`, timeouts, `relation "..." does not exist` (often pending
  migrations or wrong schema).
- **Environment variables** → `ImproperlyConfigured` at start-up naming the missing setting.
- **Network** → connection refused/timeouts to Redis or Neon.
- **External service** → SMS/gateway errors logged against `SMSDelivery.last_error`.

---

## 10. Deploying & Operating on a Production VPS (Ubuntu 24.04)

This section documents the verified, self-contained production architecture running on a Linux KVM VPS
(such as RackNerd, Hetzner, DigitalOcean, or Linode). This setup hosts the Django application, local
PostgreSQL 16, local Redis, Nginx, Gunicorn, all 12 scheduled background tasks via Linux Cron, and automated
offsite database backups to Google Drive.

### 10.1 Production Architecture Overview

| Layer | Technology | Configuration & Role |
| :--- | :--- | :--- |
| **Operating System** | Ubuntu 24.04 LTS (64-bit) | 2 vCPU, 2 GB RAM + 2 GB Swap (comfortably hosts 5+ Senior High Schools with 2,000+ students each). |
| **Database** | Local PostgreSQL 16 | Tuned with 256 MB shared buffers and 8 MB work memory. Provides sub-millisecond query latency (<1 ms) on local SSD. |
| **Cache & Session** | Local Redis 7 (`redis-server`) | Listens on `127.0.0.1:6379/1`. Lightweight (~10 MB RAM) cache for rate limits, session tokens, and header counts. |
| **Package Manager** | `uv` (by Astral) | Fast, deterministic Python package manager; installs the virtual environment and locked dependencies in seconds. |
| **Application Server** | Gunicorn 23.0 | 3 sync workers listening on unix socket `/run/schoolsystem.sock`, managed as an auto-restarting `systemd` service. |
| **Web Server & SSL** | Nginx 1.24 + Certbot | Reverse proxy with HTTP/2, static file caching, and free auto-renewing Let's Encrypt TLS certificates. |
| **DNS Resolution** | Spaceship (or any registrar) | Wildcard A-record (`*`), root (`@`), and `www` all pointing to the VPS public IPv4 address. |
| **Scheduled Tasks** | Linux Cron (`/etc/cron.d/`) | Runs all 12 scheduled jobs via `manage.py run_periodic_job` with zero Celery Beat worker overhead. |
| **Offsite Backups** | `rclone` + Google Drive | Daily at 02:00 AM: exports schema dumps, SHA-256 hashes, media tarballs, and full cluster dumps to Google Drive (`SHS_Database_Backups`). |

---

### 10.2 Initial Server Provisioning (One-Time Setup)

Connect to your fresh Ubuntu 24.04 VPS as `root`:

```bash
ssh root@<YOUR_VPS_IP>
```

#### Step 1 — System updates, 2 GB Swap, Redis & Nginx

```bash
# 1. Update system packages
apt update && apt upgrade -y

# 2. Install essential build tools, Nginx, Certbot, Redis, and rclone
apt install -y git curl wget nginx certbot python3-certbot-nginx redis-server postgresql postgresql-contrib libpq-dev build-essential rclone

# 3. Create a 2 GB Swapfile (prevents out-of-memory kills during asset collection or traffic spikes)
fallocate -l 2G /swapfile
chmod 600 /swapfile
mkswap /swapfile
swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab

# 4. Enable and start Redis
systemctl enable redis-server && systemctl restart redis-server

# 5. Install uv
curl -LsSf https://astral.sh/uv/install.sh | sh
source $HOME/.cargo/env 2>/dev/null || source $HOME/.local/bin/env 2>/dev/null || export PATH="$HOME/.local/bin:$PATH"
```

#### Step 2 — Configure Local PostgreSQL 16 & Performance Tuning

```bash
systemctl enable postgresql && systemctl start postgresql

# Create dedicated database user and production database
sudo -u postgres psql << 'EOF'
CREATE USER eden_db_admin WITH PASSWORD '<STRONG_LOCAL_PASSWORD>' SUPERUSER CREATEDB;
CREATE DATABASE eden_dorm_system_db OWNER eden_db_admin;
EOF

# Tune PostgreSQL for a 2 GB RAM server
cat << 'EOF' > /etc/postgresql/16/main/conf.d/tuning.conf
shared_buffers = 256MB
effective_cache_size = 1GB
maintenance_work_mem = 64MB
work_mem = 8MB
max_connections = 60
EOF

systemctl restart postgresql
```

#### Step 3 — Configure DNS on Spaceship (or your domain registrar)

In your domain registrar's **Advanced DNS** settings for your domain (e.g. `ecreativesys.com`), add:

| Type | Host | Value / Target | TTL | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `A Record` | `*` | `<YOUR_VPS_IP>` | Automatic / 1 min | Wildcard routing: routes all school subdomains (`atebubushs`, `amantinshs`, etc.) to the VPS. |
| `A Record` | `@` | `<YOUR_VPS_IP>` | Automatic / 1 min | Root domain: points `ecreativesys.com` to the public marketing site on the VPS. |
| `A Record` | `www` | `<YOUR_VPS_IP>` | Automatic / 1 min | Subdomain: points `www.ecreativesys.com` to the VPS. |

---

### 10.3 GitHub Deploy Key & Repository Setup

To allow the server to securely clone and pull from your private GitHub repository without requiring passwords or personal access tokens:

#### Step 1 — Generate an SSH Deploy Key on the VPS

```bash
ssh-keygen -t ed25519 -C "vps-deploy-key" -f ~/.ssh/id_ed25519 -N ""
cat ~/.ssh/id_ed25519.pub
```

Copy the printed `ssh-ed25519 ...` line.

#### Step 2 — Add Deploy Key to GitHub

1. Open your GitHub repository in your browser: `https://github.com/<owner>/<repo>/settings/keys`
2. Click **Add deploy key**.
3. Title: `Production VPS`
4. Key: Paste the copied `ssh-ed25519 ...` line.
5. Click **Add key** (read-only access is sufficient).

#### Step 3 — Clone & Install Dependencies with `uv`

```bash
mkdir -p /var/www
cd /var/www
git clone -b sukora-main git@github.com:<owner>/sukora.git schoolsystem
cd /var/www/schoolsystem

# Create Python 3.12 virtual environment and install packages
~/.local/bin/uv venv .venv --python 3.12
~/.local/bin/uv pip install -r requirements.txt --python .venv
```

#### Step 4 — Create the Production `.env` File

Create `/var/www/schoolsystem/.env` with your production settings:

```bash
cat << 'EOF' > /var/www/schoolsystem/.env
DJANGO_SETTINGS_MODULE=schoolsystem.settings.production
DJANGO_SECRET_KEY=<AT_LEAST_50_RANDOM_CHARACTERS_KEPT_SECRET>
PGHOST=127.0.0.1
PGDATABASE=eden_dorm_system_db
PGUSER=eden_db_admin
PGPASSWORD=<STRONG_LOCAL_PASSWORD>
PGPORT=5432
PGSSLMODE=disable
# Cuts DB round-trips ~50% by skipping redundant SET search_path per query.
# Safe ONLY for direct PostgreSQL (local VPS or Neon direct); set False if behind PgBouncer transaction pooling.
PGSCHEMAS_LIMIT_SET_CALLS=True
DATABASE_CONN_HEALTH_CHECKS=False

TENANCY_ENABLED=True
# Optional: the reserved hostname for the Platform Console (section 12).
# PLATFORM_ADMIN_DOMAIN=console.ecreativesys.com
ALLOWED_HOSTS=*
PUBLIC_WEBSITE_DOMAIN=ecreativesys.com,www.ecreativesys.com
CSRF_TRUSTED_ORIGINS=https://*.ecreativesys.com,https://ecreativesys.com,https://www.ecreativesys.com

# Local Redis for session caching and rate-limiting.
# When CACHE_BACKEND uses RedisCache, SESSION_ENGINE automatically defaults
# to django.contrib.sessions.backends.cache (zero PostgreSQL session writes).
CACHE_BACKEND=django.core.cache.backends.redis.RedisCache
CACHE_LOCATION=redis://127.0.0.1:6379/1
REDIS_URL=redis://127.0.0.1:6379/1

# Single-VPS Task Mode: Cron executes scheduled jobs via run_periodic_job.
# SMS_DEFER_DISPATCH_IN_EAGER_MODE=True prevents web requests from blocking on
# outbound SMSOnlineGH or WhatsApp Cloud API HTTP calls; cron dispatches queued messages every 1-2 mins.
BACKGROUND_JOBS_ENABLED=False
CELERY_TASK_ALWAYS_EAGER=True
CELERY_ALLOW_LOOPBACK_BROKER=True
SMS_DEFER_DISPATCH_IN_EAGER_MODE=True

# Media / Storage (Filesystem or S3)
MEDIA_STORAGE_BACKEND=filesystem
# If using S3/Neon object storage instead:
# MEDIA_STORAGE_BACKEND=neon_s3
# NEON_STORAGE_BUCKET=schools
# AWS_ACCESS_KEY_ID=<key>
# AWS_SECRET_ACCESS_KEY=<secret>
# AWS_REGION=us-east-2
# AWS_ENDPOINT_URL_S3=https://...

# Outbound Email (Port 465 SSL avoids STARTTLS timeouts on locked-down networks)
DEFAULT_FROM_EMAIL=ops@ecreativesys.com
SERVER_EMAIL=server-errors@ecreativesys.com
DJANGO_ADMINS=Operations <ops@ecreativesys.com>
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.gmail.com
EMAIL_PORT=465
EMAIL_HOST_USER=your-email@gmail.com
EMAIL_HOST_PASSWORD=your-app-password
EMAIL_USE_TLS=False
EMAIL_USE_SSL=True

# SMS Gateway (SMSOnlineGH)
SMS_ENABLED=True
SMS_ONLINE_GH_API_KEY=<your_api_key>
SMS_SENDER_ID=EDENSYS
DEMO_REQUEST_SMS_SENDER=EDENSYS
DEMO_REQUEST_SMS_TO=+233...

SECURE_HSTS_SECONDS=31536000
EOF
chmod 600 /var/www/schoolsystem/.env
```

---

### 10.4 Web Service Configuration (Gunicorn & Nginx)

#### Step 1 — Collect Static Files

```bash
cd /var/www/schoolsystem
DJANGO_SETTINGS_MODULE=schoolsystem.settings.production .venv/bin/python manage.py collectstatic --noinput
```

#### Step 2 — Configure Gunicorn as a `systemd` Service

Create `/etc/systemd/system/schoolsystem.service`:

```bash
cat << 'EOF' > /etc/systemd/system/schoolsystem.service
[Unit]
Description=Gunicorn daemon for SUKORA
After=network.target postgresql.service redis-server.service

[Service]
User=root
Group=www-data
WorkingDirectory=/var/www/schoolsystem
EnvironmentFile=/var/www/schoolsystem/.env
ExecStart=/var/www/schoolsystem/.venv/bin/gunicorn \
          --workers 3 \
          --threads 4 \
          --worker-class gthread \
          --bind unix:/run/schoolsystem.sock \
          --timeout 120 \
          --access-logfile /var/log/gunicorn-access.log \
          --error-logfile /var/log/gunicorn-error.log \
          schoolsystem.wsgi:application

Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable schoolsystem
systemctl restart schoolsystem
```

#### Step 3 — Configure Nginx Reverse Proxy

Create `/etc/nginx/sites-available/schoolsystem` (notice that `include proxy_params;` is used without duplicate `proxy_set_header` lines to prevent Nginx header hash warnings):

```bash
cat << 'EOF' > /etc/nginx/sites-available/schoolsystem
server {
    server_name atebubushs.ecreativesys.com *.ecreativesys.com ecreativesys.com;

    client_max_body_size 50M;
    keepalive_timeout 65;

    gzip on;
    gzip_vary on;
    gzip_proxied any;
    gzip_comp_level 5;
    gzip_min_length 256;
    gzip_types text/plain text/css application/json application/javascript text/xml application/xml text/javascript image/svg+xml;

    location /static/ {
        alias /var/www/schoolsystem/staticfiles/;
        expires 1y;
        add_header Cache-Control "public, max-age=31536000, immutable";
    }

    location / {
        include proxy_params;
        proxy_buffering on;
        proxy_pass http://unix:/run/schoolsystem.sock;
    }

    listen 80;
}
EOF

ln -sf /etc/nginx/sites-available/schoolsystem /etc/nginx/sites-enabled/
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx
```

#### Step 4 — Enable Let's Encrypt SSL

```bash
certbot --nginx -d atebubushs.ecreativesys.com -d ecreativesys.com -d www.ecreativesys.com --non-interactive --agree-tos -m ops@ecreativesys.com --redirect
```

> **HTTP/2 & TLS reuse note:** After Certbot generates the TLS `server` block, ensure `http2 on;` is present inside the `listen 443 ssl` block so mobile browsers multiplex requests over a single connection on high-latency links.

#### Step 5 — Optional PostgreSQL 16 VPS Performance Tuning

On SSD-backed KVM VPS hosts, lower random-I/O cost hints and optional trigram indexes speed up multi-thousand-student `icontains` searches:

```sql
-- Run as postgres superuser on the database:
ALTER SYSTEM SET random_page_cost = 1.1;
SELECT pg_reload_conf();

-- Optional: install pg_trgm in public and add GIN indexes per tenant schema
CREATE EXTENSION IF NOT EXISTS pg_trgm SCHEMA public;
-- Example per tenant schema (replace <schema_name>):
-- CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_<schema_name>_student_name_trgm
--   ON <schema_name>.core_student USING gin (full_name public.gin_trgm_ops);
-- CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_<schema_name>_student_adm_trgm
--   ON <schema_name>.core_student USING gin (admission_no public.gin_trgm_ops);
```

---

### 10.5 All 12 Background Tasks Scheduled via Linux Cron

In single-VPS deployment, background jobs run through Linux Cron with `manage.py run_periodic_job` and
`CELERY_TASK_ALWAYS_EAGER=True`. This delivers **100% reliable execution** with **zero memory overhead**
from dedicated Celery worker/Beat background daemons.

Create `/etc/cron.d/schoolsystem-tasks`:

```bash
cat << 'EOF' > /etc/cron.d/schoolsystem-tasks
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin
DJANGO_SETTINGS_MODULE=schoolsystem.settings.production
CELERY_TASK_ALWAYS_EAGER=True

# 1. Outbound SMS Queue Dispatch (Every 2 minutes)
*/2 * * * * root cd /var/www/schoolsystem && .venv/bin/python manage.py run_periodic_job dispatch-queued-sms-deliveries >> /var/log/sms-queue.log 2>&1

# 2. Outbound WhatsApp Queue Dispatch (Every 2 minutes, paired with SMS_DEFER_DISPATCH_IN_EAGER_MODE=True)
*/2 * * * * root cd /var/www/schoolsystem && .venv/bin/python manage.py run_periodic_job dispatch-queued-whatsapp-deliveries >> /var/log/whatsapp-queue.log 2>&1

# 3. Expire Abandoned Roll-Call Sessions (Every 5 minutes)
*/5 * * * * root cd /var/www/schoolsystem && .venv/bin/python manage.py run_periodic_job expire-unfinished-roll-calls >> /var/log/rollcall-expiry.log 2>&1

# 4. Check Overdue Exeat Returns for Guardian SMS (Every 15 minutes)
*/15 * * * * root cd /var/www/schoolsystem && .venv/bin/python manage.py run_periodic_job check-overdue-exeats-for-sms >> /var/log/overdue-exeats.log 2>&1

# 5. Send Scheduled Operational Report Emails (Every 15 minutes)
*/15 * * * * root cd /var/www/schoolsystem && .venv/bin/python manage.py run_periodic_job send-scheduled-report-emails >> /var/log/report-emails.log 2>&1

# 6. Check Monthly SMS Quota Low Warning (Hourly)
0 * * * * root cd /var/www/schoolsystem && .venv/bin/python manage.py run_periodic_job check-sms-quota-low >> /var/log/sms-quota.log 2>&1

# 7. Daily Morning Boarding Digest for Housemasters (Daily at 05:30 AM)
30 5 * * * root cd /var/www/schoolsystem && .venv/bin/python manage.py run_periodic_job send-daily-boarding-digest >> /var/log/boarding-digest.log 2>&1

# 8. Automated Tenant & Full Database Backup to Google Drive (Daily at 02:00 AM)
0 2 * * * root /usr/local/bin/backup-to-gdrive.sh >> /var/log/db-backup.log 2>&1

# 9. Clean Up Expired Student ID Card Exports (Daily at 03:00 AM)
0 3 * * * root cd /var/www/schoolsystem && .venv/bin/python manage.py run_periodic_job cleanup-expired-student-id-exports >> /var/log/cleanup.log 2>&1

# 10. Complete Final-Year Students After Academic Year (Daily at 04:00 AM)
0 4 * * * root cd /var/www/schoolsystem && .venv/bin/python manage.py run_periodic_job phase-out-shs3-students-after-academic-year >> /var/log/shs3-phaseout.log 2>&1

# 11. Platform Console Jobs, such as creating a new school (Every minute)
* * * * * root cd /var/www/schoolsystem && .venv/bin/python manage.py run_periodic_job platform-jobs >> /var/log/platform-jobs.log 2>&1

# 12. Subscription Grace/Suspension and Overdue Invoices (Hourly)
10 * * * * root cd /var/www/schoolsystem && .venv/bin/python manage.py run_periodic_job reconcile-subscription-lifecycle >> /var/log/subscriptions.log 2>&1
EOF

chmod 644 /etc/cron.d/schoolsystem-tasks
```

---

### 10.6 Automated Offsite Backups to Google Drive via `rclone`

#### Step 1 — Authorize `rclone` with Google Drive

On your local development machine (Windows PowerShell):
```powershell
rclone.exe authorize "drive"
```
A browser window opens to log into your Google Drive account (e.g. your 2 TB Google Workspace account). Once authorized, copy the generated JSON token.

On your VPS, save `/root/.config/rclone/rclone.conf`:
```ini
[gdrive]
type = drive
scope = drive
token = {"access_token":"...","token_type":"Bearer","refresh_token":"...","expiry":"..."}
team_drive = 
```
Verify connectivity: `rclone about gdrive:`.

#### Step 2 — Create `/usr/local/bin/backup-to-gdrive.sh`

```bash
cat << 'EOF' > /usr/local/bin/backup-to-gdrive.sh
#!/bin/bash
set -e

TIMESTAMP=$(date +"%Y-%m-%d_%H-%M-%S")
BACKUP_ROOT="/var/www/schoolsystem/.private/backups"
FULL_DIR="$BACKUP_ROOT/full_cluster"
mkdir -p "$FULL_DIR"

echo "[$TIMESTAMP] 1. Running tenant schema & integrity backups..."
cd /var/www/schoolsystem
DJANGO_SETTINGS_MODULE=schoolsystem.settings.production \
  .venv/bin/python manage.py tenant_backup --all --include-media --allow-empty-media --verify

echo "[$TIMESTAMP] 2. Creating full PostgreSQL cluster dump..."
PGPASSWORD="<STRONG_LOCAL_PASSWORD>" pg_dump \
  -h 127.0.0.1 \
  -U eden_db_admin \
  -d eden_dorm_system_db \
  -Fc -f "$FULL_DIR/eden_full_${TIMESTAMP}.dump"

echo "[$TIMESTAMP] 3. Pruning local backups older than 14 days..."
find "$BACKUP_ROOT" -type f -mtime +14 -delete

echo "[$TIMESTAMP] 4. Uploading backups to Google Drive (SHS_Database_Backups)..."
if rclone listremotes | grep -q "^gdrive:"; then
    rclone copy "$BACKUP_ROOT" gdrive:SHS_Database_Backups --create-empty-src-dirs
    echo "[$TIMESTAMP] ✅ Google Drive backup upload complete!"
else
    echo "[$TIMESTAMP] ⚠️ 'gdrive' remote not configured yet. Local backup saved to $BACKUP_ROOT."
fi
EOF

chmod +x /usr/local/bin/backup-to-gdrive.sh
```

Test an immediate backup anytime by running `/usr/local/bin/backup-to-gdrive.sh`.

---

### 10.7 Day-to-Day Code Deployment Workflow (Syncing from GitHub)

Whenever you push code fixes, template improvements, or new migrations from your local computer to GitHub:

```powershell
# On your local development machine:
git add -A
git commit -m "feat: your new feature"
git push sukora sukora-main   # "sukora" is the remote for the sukora repository
```

Then SSH into your VPS and run this **5-step deployment command**:

```bash
cd /var/www/schoolsystem
git pull
~/.local/bin/uv pip install -r requirements.txt --python .venv
.venv/bin/python manage.py migrate_neon
DJANGO_SETTINGS_MODULE=schoolsystem.settings.production .venv/bin/python manage.py collectstatic --noinput
systemctl restart schoolsystem
git rev-parse --short HEAD   # must match the commit you pushed
```

The app updates in under 10 seconds without downtime.

#### Moving an existing server to the `sukora` repository (once)

A server cloned from the older repository runs `staging/render-preview`. That branch shares no
history with `sukora-main`, so `git pull` cannot bring in the current code. Do this once, during a
quiet period, and rehearse it on staging first.

**1. Prepare, while the site is still running.** GitHub does not accept the same deploy key on two
repositories, so create a second one and add it under **Deploy keys** in the `sukora` repository:

```bash
ssh-keygen -t ed25519 -C "vps-sukora-deploy-key" -f ~/.ssh/id_ed25519_sukora -N ""
cat >> ~/.ssh/config << 'EOF'
Host github-sukora
  HostName github.com
  User git
  IdentityFile ~/.ssh/id_ed25519_sukora
  IdentitiesOnly yes
EOF
cat ~/.ssh/id_ed25519_sukora.pub
```

After adding the key on GitHub:

```bash
cd /var/www/schoolsystem
git status --short                                          # stop here if this lists changed files
git branch --show-current | tee ~/schoolsystem-old-branch   # needed to go back
git remote add sukora git@github-sukora:<owner>/sukora.git
git fetch sukora
```

**2. Stop the site and its scheduled jobs, then back up.** Nothing written after the backup would
survive going back to it:

```bash
mv /etc/cron.d/schoolsystem-tasks ~/schoolsystem-tasks.paused
systemctl stop schoolsystem
/usr/local/bin/backup-to-gdrive.sh
ls -lh .private/backups/full_cluster | tail -1              # confirm a new, non-empty dump
```

**3. Switch, migrate and restart:**

```bash
git switch -c sukora-main --track sukora/sukora-main
~/.local/bin/uv pip install -r requirements.txt --python .venv
export DJANGO_SETTINGS_MODULE=schoolsystem.settings.production
DATABASE_CONNECTION_OPTIONS="-c statement_timeout=0" .venv/bin/python manage.py migrate_neon
.venv/bin/python manage.py collectstatic --noinput
.venv/bin/python manage.py check --deploy --fail-level ERROR
systemctl start schoolsystem
```

**4. Check it, then turn the scheduled jobs back on.** Compare the commit with GitHub, sign in to a
school, and recreate `/etc/cron.d/schoolsystem-tasks` from section 10.5, which has two new jobs:

```bash
git rev-parse --short HEAD
curl -fsS https://<a-school-hostname>/healthz
```

**Going back.** The older code does not match the migrated database, so restore the backup as well.
Restore into a new database and keep the migrated one until you are sure:

```bash
systemctl stop schoolsystem
sudo -u postgres createdb -O eden_db_admin eden_dorm_system_rollback
pg_restore -h 127.0.0.1 -U eden_db_admin --no-owner -d eden_dorm_system_rollback <full-dump-file>
git switch "$(cat ~/schoolsystem-old-branch)"
~/.local/bin/uv pip install -r requirements.txt --python .venv
# Set PGDATABASE=eden_dorm_system_rollback in .env, then:
DJANGO_SETTINGS_MODULE=schoolsystem.settings.production .venv/bin/python manage.py collectstatic --noinput
systemctl start schoolsystem
mv ~/schoolsystem-tasks.paused /etc/cron.d/schoolsystem-tasks
```

---

### 10.8 Onboarding a New School Tenant (Step-by-Step Runbook)

Because wildcard DNS (`*`) is already pointed to your VPS on Spaceship, you can onboard a brand-new
Senior High School (e.g. **Amantin Senior High School**, subdomain `amantinshs.ecreativesys.com`) in under 2 minutes:

```bash
cd /var/www/schoolsystem

# 1. Provision the school tenant (creates isolated schema, tables, default permissions, and seeds config)
.venv/bin/python manage.py provision_school \
  --name "Amantin Senior High" \
  --schema amantin_shs \
  --domain amantinshs.ecreativesys.com \
  --confirm-domain-verified

# 2. Create the current academic year
.venv/bin/python manage.py create_academic_year \
  --schema amantin_shs \
  --start-date 2026-09-01 \
  --end-date 2027-08-31 \
  --current

# 3. Create the current academic term
.venv/bin/python manage.py create_academic_term \
  --schema amantin_shs \
  --academic-year "2026/2027 Academic Year" \
  --term 1 \
  --level ALL \
  --start-date 2026-09-01 \
  --end-date 2026-12-20 \
  --current

# 4. Create the School Administrator account inside the tenant schema
.venv/bin/python manage.py runschema createsuperuser --schema amantin_shs

# 5. Assign the subscription plan (e.g. Standard tier) and apply default feature flags
.venv/bin/python manage.py tenant_subscription --schema amantin_shs --set-plan=standard --apply-plan-defaults

# 6. Activate the school
.venv/bin/python manage.py set_school_status --schema amantin_shs --activate

# 7. Expand Let's Encrypt SSL to cover the new school's subdomain
certbot --nginx -d atebubushs.ecreativesys.com -d ecreativesys.com -d www.ecreativesys.com -d amantinshs.ecreativesys.com --expand
```

The new school portal is immediately live at **`https://amantinshs.ecreativesys.com/`** with full HTTPS!

---

### 10.9 Live Server Monitoring, Logs & Troubleshooting Cheat Sheet

#### Viewing Live Server Logs

| Log File / Target | Command | What to look for |
| :--- | :--- | :--- |
| **Gunicorn Request Log** | `tail -f /var/log/gunicorn-access.log` | Incoming HTTP requests, status codes (`200`, `302`, `404`). |
| **Django Tracebacks & Errors** | `tail -f /var/log/gunicorn-error.log` | Unhandled Python exceptions, 500 internal server errors. |
| **Nginx Web Server Errors** | `tail -f /var/log/nginx/error.log` | Upstream connection refused, duplicate proxy header warnings. |
| **Google Drive Backup Log** | `tail -f /var/log/db-backup.log` | Nightly 02:00 AM backup progress and `rclone` Google Drive upload status. |
| **SMS Queue Dispatch Log** | `tail -f /var/log/sms-queue.log` | Outbound SMS deliveries dispatched every 2 minutes. |
| **System Service Logs** | `journalctl -u schoolsystem -f` | `systemd` daemon start/stop and Gunicorn worker boot events. |

#### Service Management

```bash
# Restart the Django web application
systemctl restart schoolsystem

# Reload Nginx web server after config changes
nginx -t && systemctl reload nginx

# Check status of core services
systemctl status schoolsystem --no-pager
systemctl status postgresql --no-pager
systemctl status redis-server --no-pager
```

#### Diagnostic Commands

```bash
# Test Gunicorn socket directly
curl --unix-socket /run/schoolsystem.sock -H "Host: atebubushs.ecreativesys.com" -I http://localhost/login/

# Measure network vs backend TTFB timing on the live domain
curl -sS -o /dev/null -w "dns:%{time_namelookup} tcp:%{time_connect} tls:%{time_appconnect} ttfb:%{time_starttransfer} total:%{time_total}\n" https://atebubushs.ecreativesys.com/login/

# Confirm the live VPS uses local PostgreSQL (not a remote Neon endpoint) and threaded Gunicorn workers
grep -E "^PGHOST=" /var/www/schoolsystem/.env
systemctl cat schoolsystem | grep -E "worker-class|threads"

# Check database counts across all schools
cd /var/www/schoolsystem
.venv/bin/python manage.py shell -c "
from django_pgschemas.schema import activate
from tenancy.models import Tenant
from core.models import Student, Exeat, House
for t in Tenant.objects.all():
    activate(t)
    print(f'{t.name}: {Student.objects.count()} students, {Exeat.objects.count()} exeats')
"

# Trigger an immediate on-demand backup to Google Drive
/usr/local/bin/backup-to-gdrive.sh

# List backup files stored in Google Drive
rclone ls gdrive:SHS_Database_Backups
```

---

## 11. Database Updates, Backups and Maintenance

### 10.1 Updating an installed application

1. **Back up first** (section 10.2).
2. **Pull the new code:**
   ```powershell
   git pull
   ```
3. **Install any new dependencies:**
   ```powershell
   pip install -r requirements.txt      # or: uv sync --locked
   ```
4. **Look for new migrations** before applying them:
   ```powershell
   .\.venv\Scripts\python.exe .\manage.py showmigrations --settings=schoolsystem.settings.development
   ```
5. **Apply migrations** (you normally do **not** run `makemigrations` on a server):
   ```powershell
   .\.venv\Scripts\python.exe .\manage.py migrate --settings=schoolsystem.settings.development
   ```
   In multi-school mode also apply to tenant schemas:
   ```powershell
   .\.venv\Scripts\python.exe .\manage.py migrate --include-dynamic-schemas --settings=schoolsystem.settings.production
   ```
6. **Rebuild static assets if CSS changed:**
   ```powershell
   npm run build
   npm run build:site
   .\.venv\Scripts\python.exe .\manage.py collectstatic --noinput --settings=schoolsystem.settings.build
   ```
7. **Restart / redeploy** (Render redeploys automatically on push).
8. **Verify:** run `manage.py check`, open the site, log in, load a school page.
9. **If it fails:** Render keeps the previous deploy — use **Rollback**. Reverting code does not
   undo applied migrations, so review the migration before rolling back.

`makemigrations` **creates** migration files; `migrate` **applies** them. Never delete migrations,
drop production tables, or reset the production database as routine troubleshooting.

### 10.2 Backing up

**Preferred (per-school):** `tenant_backup` (section 7.8) with `--include-media --verify`.

**Manual, whole database (PostgreSQL):**

```powershell
# Full database
pg_dump -h <host> -U <user> -d <db_name> -F c -f "backup_full.dump"
# One tenant schema
pg_dump -h <host> -U <user> -d <db_name> -n <schema> -F c -f "backup_<schema>.dump"
# Platform/public schema (tenant registry, domains, beat schedules)
pg_dump -h <host> -U <user> -d <db_name> -n public -F c -f "backup_public.dump"
```

Type your password at the prompt, or set `PGPASSWORD` in the environment for the command only.
Never paste the password into a script that is committed.

**Media files:**

- **Filesystem mode:** back up `media/`, `.private/student_photos/`, `.private/student_id_exports/`
  (and, per school, the `tenants/<schema>/` subfolders).
- **S3 mode:** sync the bucket prefix, e.g.
  ```powershell
  aws s3 sync s3://<bucket>/tenants/<schema>/ ./backup_<schema>_files/ --endpoint-url <endpoint>
  ```

### 10.3 Restoring

See **[`RESTORE_RUNBOOK.md`](RESTORE_RUNBOOK.md)** for the full, drilled procedure, validation
queries, media notes, and the local drill evidence from 2026-10-20.

- **Per-school:** `tenant_restore --schema=<schema> --dry-run` first, then without `--dry-run`.
  The target must be an **empty, unregistered schema whose name matches the dump**. It is not an
  in-place live-tenant restore and cannot rename a dump to a different schema.
- **Whole database / public schema:** use `pg_restore` into a fresh database. For the public schema
  in multi-school mode this is dangerous — the schema registry (`tenancy_tenant`, `tenancy_domain`)
  is what prevents a hostname resolving to the wrong school.
  > **Warning:** restoring can overwrite newer data and, for the public schema, change which school
  > a hostname points to. Production restores need careful verification and authorisation. Prefer
  > restoring into a fresh database first, verifying it, and only then switching.

### 10.4 Resetting or decommissioning a school (multi-school)

- **Reset school data while keeping the schema:** truncate the school's tables except
  `django_migrations` (advanced SQL; back up first), then re-seed `SchoolConfiguration`.
- **Decommission a school:** `set_school_status --deactivate`, drop the schema
  (`DROP SCHEMA <name> CASCADE`), delete the `Tenant` record (this also removes its `Domain` rows),
  and remove that school's media folder or S3 prefix. **This is irreversible — back up first.**

---

## 12. Multi-School Tenancy Rollout

Follow this runbook to onboard and verify a school. Each step is also documented with its command
options in section 7.

```
Step 1  Set TENANCY_ENABLED=true
Step 2  migrate --schema public
Step 3  provision_school            (creates schema, migrates apps, seeds config; still inactive)
Step 4  add_school_domain           (optional: extra hostnames/aliases)
Step 5  seed_synthetic_pilot        (optional: rehearsal data on a dedicated staging DB)
Step 6  runschema createsuperuser --schema <name>
Step 7  create_academic_year        (make the year current)
Step 8  create_academic_term        (make at least one term current)
Step 9  create school reference data and assign staff roles
Step 10 set_school_status --activate (checks verified domain, migrations, calendar and administrator)
        -> School is live at https://<its-hostname>/
```

```powershell
# 2) public/schema migrations
.\.venv\Scripts\python.exe .\manage.py migrate --schema public --settings=schoolsystem.settings.production
# 3) provision
.\.venv\Scripts\python.exe .\manage.py provision_school --name "Achimota Senior High" `
  --schema achimota_shs --domain achimota.yoursystem.com --confirm-domain-verified `
  --settings=schoolsystem.settings.production
# 6) administrator inside the schema
.\.venv\Scripts\python.exe .\manage.py runschema createsuperuser --schema achimota_shs `
  --settings=schoolsystem.settings.production
# 7) create the active academic year and at least one active term before student/exeat setup
.\.venv\Scripts\python.exe .\manage.py create_academic_year --schema achimota_shs `
  --start-date 2026-09-01 --end-date 2027-08-31 --current `
  --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py create_academic_term --schema achimota_shs `
  --academic-year "2026/2027 Academic Year" --term 1 --level ALL `
  --start-date 2026-09-01 --end-date 2026-12-20 --current `
  --settings=schoolsystem.settings.production
# 9) create required reference data before activation:
#    create_programme, create_classroom, create_house, create_dormitory,
#    and create_room (or use the school admin UI); assign an active ADMIN
#    profile or keep the active Django superuser created above.
# 10) activate after the calendar and administrator are configured
.\.venv\Scripts\python.exe .\manage.py set_school_status --schema achimota_shs --activate `
  --settings=schoolsystem.settings.production
```

If provisioning creates the inactive tenant but its migrations fail, resolve the reported
migration problem and rerun the same `provision_school` command with the same school name,
schema, and verified domain. It resumes migrations only for that matching inactive tenant;
it refuses to reuse an active schema or a different domain/name.

**Isolation guarantees:** every school's data lives in its own PostgreSQL schema; schema names are
validated and cannot collide with reserved names; at most one primary domain per school; and any
request to an unknown, unverified or inactive hostname receives a **404**. Remember there are no
wildcards — every hostname (including each subdomain) needs its own verified `Domain` row.

### Platform Console (Phase 0)

The operator console is served only from the reserved `PLATFORM_ADMIN_DOMAIN` host. Configure it
to a hostname distinct from both every school domain and `PUBLIC_WEBSITE_DOMAIN`; the marketing
host remains stateless and tenant hosts continue to use only the school URLconf. Set
`PLATFORM_CONSOLE_URLCONF=schoolsystem.urls_platform` and run the public-schema migrations before
creating an operator:

```powershell
.\.venv\Scripts\python.exe .\manage.py migrate --schema public --settings=schoolsystem.settings.production
.\.venv\Scripts\python.exe .\manage.py create_platform_operator operator-name `
  --email operator@example.com --role platform_owner `
  --settings=schoolsystem.settings.production
```

The command prompts for a password and assigns one of `platform_owner`,
`platform_billing`, or `platform_support`. Auth and session tables are stored in the public schema
for operators; school users and their sessions remain in each tenant schema. Phase 0 provides the
operator sign-in, role guard, overview dashboard and audit-event service. Tenant management,
onboarding jobs and billing workflows are delivered by the later console phases.

The Support section provides operator-managed tickets, internal notes and response timestamps,
time-limited support-access tokens, and help articles. `platform_support` and `platform_owner`
operators can create and update support records; `platform_billing` remains read-only for the
console. Support tokens are bcrypt-hashed and shown once, and they authorize an approval record
only—they do not create live remote tenant access.

**Adding a school from the console.** Open **Onboarding**, start a new school and complete the steps.
Step 5 queues the work that creates the school, and the `platform-jobs` scheduled job runs it within
about a minute (sections 8.3 and 10.5). If that job is not scheduled, the school stays queued; run
`manage.py run_periodic_job platform-jobs` to process it by hand. The administrator created in step 6
has no password yet. After the school is active, open it under **Schools** and choose **Send
administrator sign-in link**. The link goes to the administrator's email address, works once and
expires after `PASSWORD_RESET_TIMEOUT` (24 hours by default). You can send it again until they have
chosen a password.

Authenticated school staff can submit Help & Support tickets, reply to their own tickets, and
read published help articles. Ticket records are scoped by tenant and submitting username;
operator internal notes are excluded from tenant pages. Operator assignment, status changes,
internal notes, and article publishing remain in the Platform Console.

To convert an existing single-school install, use `migrate_legacy_school` (section 7.7).

---

## 13. Core Workflows and Access Control

### 12.1 Staff roles

Roles are assigned through staff user profiles. The table describes the main school-platform
permissions; a user's house assignment and the specific record also determine what they can see or
change.

Schools with only KG, Primary, or JHS levels cannot use the housemaster, house tutor, gate, or
domestic-head roles, and see no programmes, exeats, houses, or roll call. See `D24` in
`DECISIONS.md`.

| Role | Scope | Can do | Cannot do / important limits |
| :--- | :--- | :--- | :--- |
| **Administrator (`ADMIN`)** | Whole school | Manage school configuration, academic setup, staff and student records, SMS settings and audit history; view reports; create and approve exeats; use roll call and gate operations. | Actions that require an enabled subscription feature are unavailable when that feature is disabled. |
| **Senior Housemaster (`SENIOR_HOUSEMASTER`)** | All houses | School-wide student and exeat oversight; create and approve exeats across houses, including general emergency overrides; run/reconcile roll calls, manage discipline, review reports and student ID cards; decide roll-call correction requests. | Does not receive Gate Officer controls solely by holding this role. Feature-gated areas require the corresponding subscription feature. |
| **Housemaster / Housemistress (`HOUSEMASTER`)** | Assigned house | View house student records and exeats; create requests and approve, reject, cancel or reschedule exeats for their house; run roll calls; handle house discipline and disputes; view house-scoped reports; request and review roll-call corrections. | Cannot authorize a general emergency override or decide a roll-call correction. Cannot use gate controls or see other houses' restricted records. |
| **House Tutor (`HOUSE_TUTOR`)** | Assigned house; roll call is further limited to assigned dormitories | View house students and exeats; submit exeat requests; run assigned-house roll calls; request corrections to closed roll-call sessions; record conduct incidents. | Cannot approve, reject or authorize exeats; decide roll-call corrections; use gate controls; access the school-wide student registry or restricted reports. |
| **Medical / Infirmary Lead (`MEDICAL`)** | Medical exeats | View medical exeats and confirm required medical information; approve or use the medical override path for medical exeats. | Cannot create exeat requests, approve non-medical exeats, authorize general emergency exeats, or use gate controls. |
| **Bursar (`BURSAR`)** | School fees; one campus if assigned to it | Bill classes, record payments, print receipts and statements, see who owes, close the day's cash, and ask for discounts, scholarships, reversals, bill cancellations and refunds. | Cannot set prices, approve requests, or open student, exeat, medical or conduct records. |
| **Teacher (`TEACHER`)** | Exeats they created or that require their confirmation | View those exeats and confirm or decline a confirmation assigned to the Teacher role. | Cannot create or approve exeat requests, access unrelated exeats, or use gate controls. |
| **Gate Officer (`GATE_OFFICER`)** | Main gate | Verify exeats and record student departures and returns. | Cannot create, approve or manage exeat requests, or access house/student-management functions solely by holding this role. |
| **Unassigned (`UNASSIGNED`)** | No school operational scope | Sign in where an account is active. | Has no role-granted access to the staff workflows above; an administrator must assign an appropriate role. |

An authenticated Django **superuser** is a separate platform-level account and bypasses ordinary
staff-role checks; access to Django Admin is reserved for superusers.

These restrictions are enforced on the server for web and API requests, including record-level
house and exeat-type scopes. The interface may hide links or actions the role cannot use, but that
is for usability and is not the security boundary. Subscription features can further restrict
access (`exeat_gate`, `roll_call`, `student_id_cards`, `roster_import`, `advanced_reports`); a
school with no subscription falls back to Free-plan defaults, which disable `exeat_gate`,
`student_id_cards` and `sms_dispatch` — see section 13.7.

### 12.2 Student roster import

Via the web (`/students/import/`), the tenant-aware CLI `tenant_roster_import` (alias
`import_tenant_roster`), or the single-school `import_roster` command. Excel `.xlsx` or UTF-8 CSV,
up to 10 MB and 2,000 rows. Header names are matched case-insensitively with common aliases.

The web importer first previews mapped headers, sample rows, and all validation errors. Confirming
the import revalidates the same selected file before writing, so changes to student identifiers,
configuration, or capacity since the preview are caught. `tenant_roster_import` provides the
equivalent command-line preview and asks for confirmation before writing; use
`tenant_roster_import ... --dry-run` for a no-write review and add `--yes` only when a
non-interactive import should proceed. `import_roster ... --dry-run` remains available for
single-school installations.

- **Required:** Admission No, Full Name, Gender (`Male`/`Female`), and for SHS and SHTS students
  Index No and Programme.
- **Optional:** Date of Birth (`YYYY-MM-DD` or `DD/MM/YYYY`), Class, Residency (`Boarder`/`Day`),
  House, Dormitory, Room, Status, Guardian Name, Guardian Phone, Guardian Alt Phone,
  Second Parent Name, Second Parent Contact. When a
  boarding student's Dormitory is blank, the importer automatically selects a gender-compatible
  dormitory in the chosen house. If multiple matching dormitories exist, it chooses from the
  least-occupied blocks and randomizes ties; an explicitly provided dormitory is retained and
  validated.
- **Rules:** duplicate admission/index numbers reject the whole batch; boarders need a valid,
  gender-compatible house/dormitory; room capacity is enforced; existing students are never
  silently overwritten.
- **Configuration:** programmes, classes, houses, dormitories, and rooms must already exist. Add
  missing records in the school’s configuration/admin screens, ensure boarding houses have
  compatible dormitory blocks and capacity, then review the roster again. Unknown references are
  reported rather than created automatically.

Student class changes are performed from **Student Registry → Promote cohort**. An administrator
previews the enrolled class roster, then confirms promotion by one level for the academic year the
students are entering. Promotion history records the previous and new class, effective date, year,
and acting administrator. Enrolled final-year students carry an expected completion year and are
automatically marked **Completed** after that year's configured end date. The task preserves their
student and movement history and removes them from current boarding workflows. Celery Beat must be
running for this automatic phase-out; the task is safe to retry if it runs late.

### 12.3 Exeat life cycle and SMS

```
Request -> Housemaster review -> (Approved) -> SMS: Approved -> Gate departure -> SMS: Left campus
                              -> (Rejected) -> SMS: Rejected                    -> Gate return -> SMS: Safe return
```
Submitting a request queues an "awaiting approval" SMS. If an approved student is not back by the
expected time, the overdue task queues daily reminders until they return. A student may hold only
one **Approved and unreturned** pass; approval is refused while another active pass exists. Pending
requests do not block by themselves.

### 12.4 Roll call

Sessions start with students Unmarked; active gate departures set a student to On Exeat; sessions
left in progress expire after one hour and are retained as **Expired** with their entries for review;
unexcused absences enter the follow-up queue. Expired sessions are locked; use the attendance
correction process when it is available (F-12).

### 12.5 Student ID cards and public QR checks

Print CR80 cards with a portrait and a QR code pointing to `/verify/student/<token>/`. Scanning
shows only whether an active approved movement is recorded and whether a departure was logged — it
**never** shows the student's name, photo, admission number or exeat details. The public page also
accepts a movement concern, stored for admin review. Administrators can invalidate and reissue a
token if a card is lost. The public verification page requires the `student_id_cards` feature.

### 12.6 Key URL routes

| Path | Purpose |
| :--- | :--- |
| `/login/`, `/logout/`, `/` | Staff login, logout, dashboard |
| `/students/`, `/students/new/`, `/students/import/` | Student registry, registration, import |
| `/students/<uuid>/id-card/` | Student ID card |
| `/verify/student/<uuid>/` | Public QR verification |
| `/exeats/`, `/exeats/new/`, approvals, review | Exeat workflow |
| `/operations/roll-call/`, `/operations/gate/` | Roll call, gate |
| `/conduct/`, `/reports/`, `/configuration/` | Discipline, reports, configuration |
| `/admin/` | Django admin |
| `/site/` | Public marketing site (local preview when tenancy is off) |
| `/healthz` | Health probe (served by middleware) |

---

## 14. Troubleshooting

> Diagnoses below distinguish **confirmed** behaviour (verified in the code) from **likely** causes.
> Sources of truth: `schoolsystem/settings/*`, `tenancy/middleware.py`, `schoolsystem/celery.py`,
> and the management-command sources.

### 13.1 Virtual environment / Python errors

- **Observed:** `python: command not found`, or `Couldn't import Django`.
- **Cause:** Python not on PATH, or the virtual environment is not activated.
- **Check/fix:** run `py -3.12 --version` (Windows) or `python3.12 --version`; activate the venv;
  or call `.\.venv\Scripts\python.exe` directly. Confirm Django with
  `.\.venv\Scripts\python.exe -c "import django; print(django.get_version())"` (expect `6.0.9`).

### 13.2 Dependency installation failures

- **Observed:** `pip install` errors building `psycopg`, `pillow`, `pandas` or `numpy`.
- **Cause:** missing build tools or a wrong Python version.
- **Fix:** ensure Python 3.12; prefer the pinned `psycopg[binary]` (already in `pyproject.toml`); on
  Windows install "Desktop development with C++" if a wheel is unavailable. `uv sync --locked` is
  the most reproducible option.

### 13.3 Missing environment variables / settings will not load

- **Observed:** `ImproperlyConfigured` reporting missing PostgreSQL connection values.
- **Cause:** a required variable is unset.
- **Check/fix:** confirm `.env` exists and is complete (section 6). Production checks the secret
  key length/entropy, validates `PGSSLMODE` when set, and checks (for S3) all five storage variables.

### 13.4 Database connection failures

- **Observed:** `connection refused` / `password authentication failed` / `could not connect`.
- **Cause:** wrong PostgreSQL credentials/host in `.env` or PostgreSQL is not running.
- **Check/fix:** verify `PGHOST`, `PGDATABASE`, `PGUSER` and `PGPASSWORD`; confirm the server is
  running (`Test-NetConnection localhost -Port 5432` on Windows) and check credentials with `psql`.

### 13.5 Pending migrations / missing tables

- **Observed:** `relation "core_schoolconfiguration" does not exist`, or unapplied-migration
  warnings.
- **Check:** `manage.py showmigrations`.
- **Fix:** `manage.py migrate`. In multi-school mode also
  `migrate --include-dynamic-schemas`, and per school `migrate --schema <name>`.

### 13.6 Allowed hosts / CSRF / HTTPS errors

- **Observed (single-school prod):** `DisallowedHost`, or
  `Origin checking failed - ... does not match any trusted origins`.
- **Cause:** missing `ALLOWED_HOSTS` / `CSRF_TRUSTED_ORIGINS`, or an `http://` origin posted to an
  `https://` endpoint (rejected on purpose).
- **Fix:** set the explicit hostnames/origins; for a tenant hostname, register and verify it
  (`add_school_domain`). `DynamicCsrfMiddleware` caches verified domains for 5 minutes, so a new
  domain may need a short wait or a service restart.

### 13.7 HTTP 403 on exeat / gate / roll-call / ID-card pages

- **Cause (confirmed):** the school's subscription does not entitle the feature. With no
  subscription the Free-plan defaults disable `exeat_gate`, `student_id_cards` and `sms_dispatch`.
- **Fix:**
  ```powershell
  .\.venv\Scripts\python.exe .\manage.py tenant_features --schema=<schema> --enable=exeat_gate
  .\.venv\Scripts\python.exe .\manage.py tenant_subscription --schema=<schema> --set-plan=standard --apply-plan-defaults
  ```

### 13.8 Celery / Redis

- **`unknown command 'HELLO'`** → Redis older than 6.0. Upgrade.
- **`PermissionError [WinError 5]` (Windows)** → start the worker with `--pool=solo --concurrency=1`.
- **Tasks not processed** → Beat not running, or `REDIS_URL` differs between services.
- **SMS stuck `QUEUED`** → SMS disabled, no worker/Beat, or monthly quota reached.

### 13.9 SMS and email

- **Nothing sent** → `SMS_ENABLED=false`, missing/incorrect `SMS_ONLINE_GH_API_KEY`, no credit, or
  `student_id_cards`/`sms_dispatch` feature disabled.
- **Email "sent" but nothing arrives** → the console backend is active (by design). Configure a real
  SMTP backend and test with `sendtestemail`.

### 13.10 Multi-school routing

- **404 "No active school is configured for this hostname."** → the host has no verified `Domain`
  row, or its tenant is inactive. Add the domain (`add_school_domain`) and activate the school.
- **`UndefinedTable: relation "auth_user" does not exist` in the shell** → you are querying the
  `public` schema, which has no school tables. Use `runschema shell --schema <name>`.
- **Neon statement timeout** (`canceling statement due to statement timeout`) → the 30-second
  `statement_timeout` was exceeded. For a one-off large operation in the shell, run
  `SET statement_timeout = 0;` (some commands do this automatically).

### 13.11 Render deploy and start-up problems

- **Build fails** → usually a dependency error (`pip install`) or a settings import error. Read the
  build log; run `check --deploy --settings=schoolsystem.settings.production` locally first.
- **Deploy healthy but 500s** → likely missing env vars, unapplied migrations, or the `-pooler`
  host being used (breaks schema isolation).
- **Health check failing** → confirm the Health Check Path is exactly `/healthz` and that the start
  command binds to `0.0.0.0:$PORT`.

### 13.12 Tests

- **`relation "auth_user" does not exist`** when running the standard suite in tenancy mode → run
  the single-school suite under `schoolsystem.settings.test` and the multi-tenant suite under
  `schoolsystem.settings.tenancy_test`:
  ```powershell
  .\.venv\Scripts\python.exe .\manage.py test core website schoolsystem tenancy.test_create_school_user tenancy.test_roster_import_command tenancy.test_school_setup_commands tenancy.test_tenant_wizard --settings=schoolsystem.settings.test --noinput
  .\.venv\Scripts\python.exe .\manage.py test tenancy platform_console core.test_tenant_support --settings=schoolsystem.settings.tenancy_test --noinput
  ```
  When also verifying multi-tenant admissions isolation explicitly, run
  `core.test_admissions.AdmissionApplicationTenantIsolationTests` under
  `schoolsystem.settings.tenancy_test`.
  `test.py` uses `test_schoolsystem_core` (`LOCMEM` cache `sukora-core-test-cache`) and
  `tenancy_test.py` uses `test_schoolsystem_tenancy` (`LOCMEM` cache
  `sukora-tenancy-test-cache`), with `MD5PasswordHasher` and database-backed sessions so test
  runs do not collide with each other or with a local Redis dev server. CI enforces this same split
  across the `core-regression`, `tenant-provisioning`, and `frontend` jobs in
  `.github/workflows/tenant-postgres-integration.yml`. **Tests need PostgreSQL and use the
  configured `PG*` connection values.** Point those values at a local PostgreSQL test instance
  before running them; do not run tests against a production database. For scratch isolation on a
  shared workstation without touching `test_schoolsystem_*`, point `DJANGO_SETTINGS_MODULE` and
  `PYTHONPATH` at a tiny wrapper module inheriting `schoolsystem.settings.test` or `tenancy_test`
  with its own `DATABASES["default"]["TEST"]["NAME"]`.

---

## 15. What Was Verified in This Audit

**Performed on this repository (Windows, Python 3.12.12, Django 6.0.9):**

| Check | Result |
| :--- | :--- |
| `manage.py check --settings=schoolsystem.settings.development` | `System check identified no issues (0 silenced).` |
| `manage.py check --deploy --settings=schoolsystem.settings.production` | Loaded successfully; reported `security.W004` (HSTS) because the local `.env` sets `SECURE_HSTS_SECONDS=0`; 1 issue, 1 silenced. **Expected for a staging/HTTPS-pending host.** |
| `manage.py help` | Confirmed the full command list in section 7.1. |
| Per-command option lists | Verified against source for the platform CLI, provisioning, and website commands. |
| Environment variables | Verified against `schoolsystem/settings/base.py` and `production.py`. |
| Deployment start command | Verified against `render.yaml` and `Procfile`. |
| Celery app name and schedule | Verified in `schoolsystem/celery.py` and `settings/base.py`. |

**Could not be executed during this audit (documented honestly):**

- **The database-backed test suite** was **not run**, because the local PostgreSQL instance did not
  accept the available credentials and the environment selected a remote Neon database — running
  the suite there would create test databases on it. This is a historical audit note; current
  settings use `PG*` variables for both local and hosted PostgreSQL. Run tests against a local
  PostgreSQL configured through those variables.
- **A live Render/Neon deployment** was not performed here; section 9 is based on the repository's
  own `render.yaml`, `Procfile`, and settings, which are internally consistent, but the deployment
  itself should be validated in your own Render account.

**Gaps and cautions found:**

1. **At the time of this audit, `.env` was configured for a remote Neon database.** Current
   settings use the `PG*` variables directly; a leftover profile entry no longer selects the
   database. Configure `PGHOST`, `PGDATABASE`, `PGUSER` and `PGPASSWORD` for the intended database.
   (`.env` is git-ignored — never commit it.)
2. **The repository currently has uncommitted work** in progress, including a new `website/`
   application, `schoolsystem/urls_public.py`, and template changes. Commit or review these before
   deploying.
3. **Filesystem media on Render is ephemeral.** Use `MEDIA_STORAGE_BACKEND=neon_s3` for any deploy
   where uploaded photos/crests must survive redeploys.
4. **The `website` app's migrations must be applied** (`website/migrations/0001_initial.py`) — this
   happens with the normal `migrate`/`migrate --schema public` steps.
5. **`build_brand_assets` requires Pillow** (a normal dependency) and only writes files; it does not
   touch the database.

**No code or configuration was changed as part of this documentation task.** Only `README.md`
was rewritten. If you later want a machine-readable environment template, `.env.example` already
exists and was left as found.

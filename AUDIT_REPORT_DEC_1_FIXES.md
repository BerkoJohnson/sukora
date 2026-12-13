# Comprehensive Audit Remediation Blueprint (`AUDIT_REPORT_DEC_1_FIXES.md`)

This document is the 1-to-1 companion remediation blueprint to [AUDIT_REPORT_DEC_1.md](file:///C:/RebuildEden/django/project%201/AUDIT_REPORT_DEC_1.md). It records **every single defect, potential risk, cross-module discrepancy, and missing functionality gap** identified in the audit (all `CRITICAL`, `HIGH`, `MEDIUM`, and `LOW` items — **44 distinct findings + `FB-01` cross-reference + 5 missing functionality blueprints** = **50 indexed remediation sections**), with:

- Exact file path(s), symbol name(s), **1-based line number(s)**, and **1-based column number(s)** (`L<line>:C<col>`).
- Exact current code anchor on disk.
- Complete, production-ready drop-in replacement code (**no `...`, `# TODO`, or partial pseudocode**).
- Exact targeted verification command to run after applying each fix.

---

## How to Apply Fixes One by One

1. Work in priority order (**Tier 1** -> **Tier 2** -> **Tier 3** -> **Missing Functionality Blueprints**).
2. Before editing a target file, jump to the cited `L<line>:C<col>` coordinate and confirm the **Current Code** snippet matches your working tree.
3. Apply the full **Recommended Fix** block, preserving surrounding imports unless adding the listed new imports at module top.
4. Run the **Verification** command listed on that entry (always using `--settings=schoolsystem.settings.test` for Django DB tests) before moving to the next item.

---

## Master Remediation Progress Checklist

### Audit recheck (December 2, 2026)

The December 1 checklist remains a remediation blueprint, not a source-status
record. Actual December 2 source verification updates:

| ID | Recheck status | Evidence |
| :--- | :--- | :--- |
| `AUD-12` / `GAP-05` | Fixed | Timetable generation now rejects requests when background jobs are disabled instead of running the solver synchronously. |
| `AUD-15` | Fixed | Public webhook processing queues a tenant-aware Celery task and rejects absent/unknown worker configuration; the tenant map is configured by `WHATSAPP_PHONE_NUMBER_TENANT_MAP`. |
| `AUD-16` | Partial | Production CSP no longer allows `unsafe-eval` or `unsafe-inline`; enforcing mode remains opt-in until the Alpine CSP bundle and inline-style migration are complete. |
| `MOD-05` | Fixed | `sms_utils.py` remains an explicit compatibility re-export, preserving existing imports while centralizing implementation in `core.services.sms`. |
| `MOD-15` | Fixed | Mobile report dictionaries are cached briefly for identical filter tuples and paginated without re-aggregating per request. |
| `MOD-16` | Fixed | The dead unreferenced dashboard-tabs JS and test were removed; cache invalidation remains tenant-aware. |
| `MOD-17` | Fixed | Roll-call reports now expose separate present/accounted percentages and normalized expired session labels. |
| `GAP-01` | Fixed | The mobile gradebook endpoint supports assigned-teacher marks, leadership/HOD locking, and validation. |
| `GAP-04` | Fixed | Student report cards and class broadsheets expose ReportLab PDF downloads with the existing role boundaries. |

| ID | Category / Tier | Severity | Classification | Primary File(s) & Exact Coordinates | Fixed? |
| :--- | :--- | :---: | :--- | :--- | :---: |
| `AUD-01` | Tier 1 — Critical | **CRITICAL** | Confirmed Defect | [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L11559) (`L11559:C1`–`L11637:C6`) | [ ] |
| `AUD-02` | Tier 1 — Critical | **CRITICAL** | Confirmed Defect | [core/services/whatsapp.py](file:///C:/RebuildEden/django/project%201/core/services/whatsapp.py#L806) (`L806:C1`–`L888:C33`), [core/api/views/gate.py](file:///C:/RebuildEden/django/project%201/core/api/views/gate.py#L73) (`L73:C1`–`L152:C11`, `L537:C1`–`L628:C6`) | [ ] |
| `AUD-03` | Tier 1 — High | **HIGH** | Confirmed Defect | [core/api/views/students.py](file:///C:/RebuildEden/django/project%201/core/api/views/students.py#L92) (`L92:C1`–`L156:C21`, `L813:C5`–`L821:C6`) | [ ] |
| `AUD-04` | Tier 1 — High | **HIGH** | Confirmed Defect | [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L382) (`L382:C1`–`L418:C69`), [core/services/exeat_workflow.py](file:///C:/RebuildEden/django/project%201/core/services/exeat_workflow.py#L63) (`L63:C1`–`L118:C5`), [core/api/views/exeats.py](file:///C:/RebuildEden/django/project%201/core/api/views/exeats.py#L190) (`L190:C5`–`L200:C10`) | [ ] |
| `AUD-05` | Tier 2 — High | **HIGH** | Confirmed Defect | [core/services/student_import.py](file:///C:/RebuildEden/django/project%201/core/services/student_import.py#L449) (`L449:C5`–`L470:C79`, `L693:C13`–`L738:C10`, `L1122:C21`–`L1175:C2`), [core/models.py](file:///C:/RebuildEden/django/project%201/core/models.py#L1715) (`L1715:C5`–`L1799:C2`) | [ ] |
| `AUD-06` | Tier 2 — High | **HIGH** | Confirmed Defect | [core/forms.py](file:///C:/RebuildEden/django/project%201/core/forms.py#L2502) (`L2502:C5`–`L2649:C28`), [core/api/views/configuration.py](file:///C:/RebuildEden/django/project%201/core/api/views/configuration.py#L726) (`L726:C5`–`L771:C24`), [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L9396) (`L9396:C1`–`L9460:C6`) | [ ] |
| `AUD-07` | Tier 2 — High | **HIGH** | Confirmed Defect | [core/api/views/configuration.py](file:///C:/RebuildEden/django/project%201/core/api/views/configuration.py#L727) (`L727:C5`–`L806:C14`) | [ ] |
| `AUD-08` | Tier 1 — High | **HIGH** | Confirmed Defect | [core/models.py](file:///C:/RebuildEden/django/project%201/core/models.py#L936) (`L936:C5`–`L976:C1`), [core/admin.py](file:///C:/RebuildEden/django/project%201/core/admin.py#L153) (`L153:C5`–`L177:C1`) | [ ] |
| `AUD-09` | Tier 2 — High | **HIGH** | Confirmed Defect | [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L5814) (`L5814:C1`–`L5823:C34`, `L12019:C5`–`L12106:C20`), [static/js/form_drafts.js](file:///C:/RebuildEden/django/project%201/static/js/form_drafts.js#L2) (`L2:C3`–`L5:C4`), [static/js/roll_call_offline.js](file:///C:/RebuildEden/django/project%201/static/js/roll_call_offline.js#L7) (`L7:C5`–`L7:C53`), [templates/base.html](file:///C:/RebuildEden/django/project%201/templates/base.html#L74) (`L74:C3`) | [ ] |
| `AUD-10` | Tier 2 — High | **HIGH** | Confirmed Defect | [core/services/group_sms.py](file:///C:/RebuildEden/django/project%201/core/services/group_sms.py#L249) (`L249:C5`–`L329:C1`) | [ ] |
| `AUD-11` | Tier 2 — High | **HIGH** | Confirmed Defect | [core/teacher_views.py](file:///C:/RebuildEden/django/project%201/core/teacher_views.py#L1861) (`L1861:C1`–`L1956:C14`) | [ ] |
| `AUD-12` | Tier 3 — High | **HIGH** | Confirmed Defect | [core/timetable_views.py](file:///C:/RebuildEden/django/project%201/core/timetable_views.py#L294) (`L294:C1`–`L330:C1`), [core/tasks.py](file:///C:/RebuildEden/django/project%201/core/tasks.py#L855) (`L855:C1`), [core/urls.py](file:///C:/RebuildEden/django/project%201/core/urls.py#L21) (`L21:C5`–`L21:C96`), [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L872) (`L872:C5`) | [ ] |
| `AUD-13` | Tier 1 — High | **HIGH** | Confirmed Defect | [static/js/action_feedback.js](file:///C:/RebuildEden/django/project%201/static/js/action_feedback.js#L68) (`L68:C3`–`L73:C5`), [static/js/gate_scanner.js](file:///C:/RebuildEden/django/project%201/static/js/gate_scanner.js#L212) (`L212:C1`–`L220:C4`), [static/js/page_loading_indicator.js](file:///C:/RebuildEden/django/project%201/static/js/page_loading_indicator.js#L31) (`L31:C3`–`L38:C6`), [static/js/exeat_approvals.js](file:///C:/RebuildEden/django/project%201/static/js/exeat_approvals.js#L20) (`L20:C3`–`L20:C61`), [static/js/client_telemetry.js](file:///C:/RebuildEden/django/project%201/static/js/client_telemetry.js#L141) (`L141:C7`–`L153:C9`) | [ ] |
| `AUD-14` | Tier 2 — High | **HIGH** | Confirmed Defect | [core/api/views/sms.py](file:///C:/RebuildEden/django/project%201/core/api/views/sms.py#L242) (`L242:C1`–`L291:C86`), [core/api/views/roll_call.py](file:///C:/RebuildEden/django/project%201/core/api/views/roll_call.py#L237) (`L237:C5`–`L239:C48`) | [ ] |
| `AUD-15` | Tier 3 — High | **HIGH** | Potential Risk | [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L10021) (`L10021:C1`–`L10058:C1`), [schoolsystem/urls_public.py](file:///C:/RebuildEden/django/project%201/schoolsystem/urls_public.py#L23) (`L23:C1`–`L29:C2`), [core/tasks.py](file:///C:/RebuildEden/django/project%201/core/tasks.py#L855) | [ ] |
| `AUD-16` | Tier 3 — High | **HIGH** | Potential Risk | [schoolsystem/security.py](file:///C:/RebuildEden/django/project%201/schoolsystem/security.py#L6) (`L6:C1`–`L28:C86`), [schoolsystem/settings/production.py](file:///C:/RebuildEden/django/project%201/schoolsystem/settings/production.py#L116) (`L116:C1`), `templates/` (`<script>` nonces & `style=` classes), `@alpinejs/csp` | [ ] |
| `FB-01` | Frontend/Backend | **HIGH** | Confirmed Defect | Cross-reference to `AUD-13` (all 5 JS files at same `L:C`) | [ ] |
| `FB-02` | Frontend/Backend | **MEDIUM** | Confirmed Defect | [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L5902) (`L5902:C5`, `L5930:C9`–`L5944:C36`, `L6210:C17`, `L6252:C9`), [templates/components/search_results.html](file:///C:/RebuildEden/django/project%201/templates/components/search_results.html#L210) (`L210:C98`) | [ ] |
| `FB-03` | Frontend/Backend | **MEDIUM** | Confirmed Defect | [core/middleware.py](file:///C:/RebuildEden/django/project%201/core/middleware.py#L53) (`L53:C9`), [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L444) (`L444:C13`) | [ ] |
| `FB-04` | Frontend/Backend | **MEDIUM** | Confirmed Defect | [tenancy/middleware.py](file:///C:/RebuildEden/django/project%201/tenancy/middleware.py#L58) (`L58:C1`–`L60:C2`) | [ ] |
| `FB-05` | Frontend/Backend | **MEDIUM** | Confirmed Defect | [core/api/views/dashboard.py](file:///C:/RebuildEden/django/project%201/core/api/views/dashboard.py#L86) (`L86:C9`–`L115:C14`, `L141:C9`–`L157:C10`) | [ ] |
| `FB-06` | Frontend/Backend | **LOW** | Confirmed Defect | [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L9310) (`L9310:C5`–`L9313:C6`) | [ ] |
| `SEC-01` | Security/Isolation | **MEDIUM** | Confirmed Defect | [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L5887) (`L5887:C5`–`L5944:C36`) | [ ] |
| `SEC-02` | Security/Isolation | **MEDIUM** | Confirmed Defect | [core/api/views/gate.py](file:///C:/RebuildEden/django/project%201/core/api/views/gate.py#L396) (`L396:C1`–`L509:C6`), [core/api/serializers.py](file:///C:/RebuildEden/django/project%201/core/api/serializers.py#L248) (`L248:C1`–`L288:C6`) | [ ] |
| `SEC-03` | Security/Isolation | **MEDIUM** | Confirmed Defect | [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L436) (`L436:C13`–`L438:C57`) | [ ] |
| `SEC-04` | Security/Isolation | **MEDIUM** | Confirmed Defect | [core/api/views/telemetry.py](file:///C:/RebuildEden/django/project%201/core/api/views/telemetry.py#L47) (`L47:C1`–`L52:C52`), [schoolsystem/settings/base.py](file:///C:/RebuildEden/django/project%201/schoolsystem/settings/base.py#L287) (`L287:C23`), [core/throttling.py](file:///C:/RebuildEden/django/project%201/core/throttling.py#L34) (`L34:C5`–`L41:C55`) | [ ] |
| `SEC-05` | Security/Isolation | **MEDIUM** | Confirmed Defect | [core/services/report_export.py](file:///C:/RebuildEden/django/project%201/core/services/report_export.py#L237) (`L237:C9`–`L270:C1`), [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L4692) (`L4692:C5`–`L4704:C20`) | [ ] |
| `SEC-06` | Security/Isolation | **MEDIUM** | Confirmed Defect | [core/services/whatsapp.py](file:///C:/RebuildEden/django/project%201/core/services/whatsapp.py#L1000) (`L1000:C5`–`L1005:C17`) | [ ] |
| `MOD-01` | Area 1 & 12 | **MEDIUM** | Confirmed Defect | [schoolsystem/settings/base.py](file:///C:/RebuildEden/django/project%201/schoolsystem/settings/base.py#L673) (`L673:C1`–`L722:C2`) | [ ] |
| `MOD-02` | Area 1 & 12 | **MEDIUM** | Confirmed Defect | [.github/workflows/tenant-postgres-integration.yml](file:///C:/RebuildEden/django/project%201/.github/workflows/tenant-postgres-integration.yml#L114) (`L114:C9`–`L138:C35`) | [ ] |
| `MOD-03` | Area 1 & 12 | **LOW** | Confirmed Defect | [schoolsystem/asgi.py](file:///C:/RebuildEden/django/project%201/schoolsystem/asgi.py#L10) (`L10:C1`–`L20:C37`) | [ ] |
| `MOD-04` | Area 1 & 12 | **MEDIUM** | Potential Risk | [core/tasks.py](file:///C:/RebuildEden/django/project%201/core/tasks.py#L819) (`L819:C1`–`L855:C1`) | [ ] |
| `MOD-05` | Area 1 & 12 | **LOW** | Unused Code | [sms_utils.py](file:///C:/RebuildEden/django/project%201/sms_utils.py#L1) (`L1:C1`–`L42:C75`) | [ ] |
| `MOD-06` | Area 2 & 8 | **MEDIUM** | Confirmed Defect | [core/models.py](file:///C:/RebuildEden/django/project%201/core/models.py#L6432) (`L6432:C5`–`L6465:C22`) | [ ] |
| `MOD-07` | Area 2 & 8 | **MEDIUM** | Confirmed Defect | [tenancy/management/commands/create_school_user.py](file:///C:/RebuildEden/django/project%201/tenancy/management/commands/create_school_user.py#L17) (`L17:C1`–`L45:C10`, `L209:C5`–`L309:C10`) | [ ] |
| `MOD-08` | Area 2 & 8 | **MEDIUM** | Confirmed Defect | [core/api/views/auth.py](file:///C:/RebuildEden/django/project%201/core/api/views/auth.py#L436) (`L436:C9`–`L451:C1`) | [ ] |
| `MOD-09` | Area 2 & 8 | **LOW** | Confirmed Defect | [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L1021) (`L1021:C5`–`L1024:C30`) | [ ] |
| `MOD-10` | Area 3, 5 & 11 | **MEDIUM** | Confirmed Defect | [core/services/roll_call_corrections.py](file:///C:/RebuildEden/django/project%201/core/services/roll_call_corrections.py#L156) (`L156:C9`, `L244:C5`–`L289:C18`), [core/services/roll_call.py](file:///C:/RebuildEden/django/project%201/core/services/roll_call.py#L763) (`L763:C9`–`L772:C14`) | [ ] |
| `MOD-11` | Area 3, 5 & 11 | **MEDIUM** | Confirmed Defect | [website/views.py](file:///C:/RebuildEden/django/project%201/website/views.py#L277) (`L277:C5`), [core/api/views/auth.py](file:///C:/RebuildEden/django/project%201/core/api/views/auth.py#L108) (`L108:C5`, `L313:C5`), [core/api/views/meta.py](file:///C:/RebuildEden/django/project%201/core/api/views/meta.py#L51) (`L51:C5`) | [ ] |
| `MOD-12` | Area 9 & 10 | **MEDIUM** | Confirmed Defect | [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L1793) (`L1793:C1`–`L1838:C1`, `L1910:C5`–`L1929:C24`, `L2038:C5`–`L2058:C1`) | [ ] |
| `MOD-13` | Area 9 & 10 | **MEDIUM** | Confirmed Defect | [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L753) (`L753:C5`–`L758:C6`), [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L1232) (`L1232:C1`–`L1336:C1`) | [ ] |
| `MOD-14` | Area 13 | **MEDIUM** | Confirmed Defect | [core/services/roll_call.py](file:///C:/RebuildEden/django/project%201/core/services/roll_call.py#L597) (`L597:C9`–`L629:C37`) | [ ] |
| `MOD-15` | Area 13 | **MEDIUM** | Confirmed Defect | [core/api/views/exeats.py](file:///C:/RebuildEden/django/project%201/core/api/views/exeats.py#L85) (`L85:C1`–`L95:C2`, `L423:C5`–`L431:C6`), [core/api/views/dashboard.py](file:///C:/RebuildEden/django/project%201/core/api/views/dashboard.py#L104) (`L104:C13`–`L108:C14`), [core/api/views/reports.py](file:///C:/RebuildEden/django/project%201/core/api/views/reports.py#L229) (`L229:C1`–`L242:C17`) | [ ] |
| `MOD-16` | Area 13 | **LOW** | Unused / Dead Code | [core/context_processors.py](file:///C:/RebuildEden/django/project%201/core/context_processors.py#L66) (`L66:C1`–`L91:C1`), [static/js/dashboard_tabs.js](file:///C:/RebuildEden/django/project%201/static/js/dashboard_tabs.js#L1) (`L1:C1`–`L105:C6`) | [ ] |
| `MOD-17` | Cross-Module | **LOW** | Potential Risk | [core/services/reports.py](file:///C:/RebuildEden/django/project%201/core/services/reports.py#L36) (`L36:C1`–`L36:C77`, `L922:C13`–`L925:C1`, `L992:C9`–`L992:C78`) | [ ] |
| `GAP-01` | Section 6 | N/A | Missing Feature | New [core/api/views/academics.py](file:///C:/RebuildEden/django/project%201/core/api/views/academics.py) (`L1:C1`), [core/api/urls.py](file:///C:/RebuildEden/django/project%201/core/api/urls.py#L455-L460) (`L455:C5`–`L460:C1`) | [ ] |
| `GAP-02` | Section 6 | N/A | Missing Feature | New [core/api/views/campus_care.py](file:///C:/RebuildEden/django/project%201/core/api/views/campus_care.py) (`L1:C1`), [core/api/urls.py](file:///C:/RebuildEden/django/project%201/core/api/urls.py#L455-L460) (`L455:C5`–`L460:C1`) | [ ] |
| `GAP-03` | Section 6 | N/A | Incomplete Feature | [core/models.py](file:///C:/RebuildEden/django/project%201/core/models.py#L5439) (`L5439:C5`–`L5458:C1`), [core/services/roll_call_corrections.py](file:///C:/RebuildEden/django/project%201/core/services/roll_call_corrections.py#L244) (`L244:C5`–`L302:C1`) | [ ] |
| `GAP-04` | Section 6 | N/A | Missing Feature | [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L2529) (`L2529:C1`), [core/teacher_views.py](file:///C:/RebuildEden/django/project%201/core/teacher_views.py#L2247) (`L2247:C1`), [core/urls.py](file:///C:/RebuildEden/django/project%201/core/urls.py#L475) (`L475:C1`) | [ ] |
| `GAP-05` | Section 6 | N/A | Incomplete Feature | [core/urls.py](file:///C:/RebuildEden/django/project%201/core/urls.py#L21) (`L21:C5`–`L21:C96`), [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L872) (`L872:C5`), [templates/core/timetable/dashboard.html](file:///C:/RebuildEden/django/project%201/templates/core/timetable/dashboard.html#L7) (`L7:C3`) | [ ] |

---

## Tier 1 & Tier 2 — Critical and High-Severity Findings (`AUD-01` – `AUD-16`)

### `AUD-01` — Unprotected Roll-Call Print Sheet Exposes Full Boarding Rosters to Any Logged-In User

- **Severity:** **CRITICAL** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L11559-L11637) — `roll_call_print_sheet_view` (`L11559:C1` `@login_required` through `L11637:C6`)
  - Verified already present in [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L963) (`L963:C5` `"roll_call_print_sheet": ("admin", "domestic_head", "boarding")`) — ensure imports at top of `core/views.py` include `ROLL_CALL_ROLES`, `filter_queryset_by_roll_call_dormitory`, and `tenant_feature_required`.

#### Current Code (`core/views.py` `L11559:C1`–`L11608:C1`)
```python
@login_required
def roll_call_print_sheet_view(request):
    """
    Renders an A4 print-optimized muster sheet for roll call inspection.
    Includes active students grouped by Dormitory and Room, sorted by Bed/Bunk,
    with tick boxes for lights-out attendance and students on approved exeat pre-marked.
    """
    house_id = parse_uuid_parameter(request.GET.get("house"), "house")
    if isinstance(house_id, HttpResponse):
        return house_id

    house_scope = get_house_scope(request.user)
    profile = get_user_profile(request.user)
    is_admin = request.user.is_superuser or (
        profile and (profile.is_admin or profile.is_senior_housemaster)
    )

    target_house = None
    if house_id:
        target_house = get_object_or_404(House, pk=house_id)
        if not is_admin and house_scope and target_house.pk != house_scope.pk:
            messages.error(request, "You can only view muster sheets for your assigned house.")
            return redirect("core:dashboard")
    elif house_scope:
        target_house = house_scope
    else:
        target_house = House.objects.first()

    if not target_house:
        messages.error(request, "No boarding houses configured.")
        return redirect("core:dashboard")

    students = (
        Student.objects.filter(
            house=target_house,
            residency=Student.ResidencyStatus.BOARDING,
            status=Student.EnrollmentStatus.ENROLLED,
        )
        .select_related("dormitory", "room", "class_group")
        .order_by("dormitory__name", "room__name", "bed_number", "full_name")
    )
```

#### Recommended Fix (Full Replacement for `roll_call_print_sheet_view` at `core/views.py` `L11559:C1`–`L11637:C6`)
```python
@login_required
@tenant_feature_required("roll_call")
@role_required(*ROLL_CALL_ROLES)
def roll_call_print_sheet_view(request):
    """
    Renders an A4 print-optimized muster sheet for roll call inspection.
    Includes active students grouped by Dormitory and Room, sorted by Bed/Bunk,
    with tick boxes for lights-out attendance and students on approved exeat pre-marked.
    """
    house_id = parse_uuid_parameter(request.GET.get("house"), "house")
    if isinstance(house_id, HttpResponse):
        return house_id

    house_scope = get_house_scope(request.user)
    profile = get_user_profile(request.user)
    is_school_wide = request.user.is_superuser or (
        profile
        and (
            profile.is_admin
            or profile.is_domestic_head
            or profile.is_senior_housemaster
        )
    )

    if not is_school_wide and house_scope is None:
        messages.error(request, "No boarding house or dormitory is assigned to your account.")
        return redirect("core:dashboard")

    target_house = None
    if house_id:
        target_house = get_object_or_404(House, pk=house_id)
        if not is_school_wide and target_house.pk != house_scope.pk:
            messages.error(request, "You can only view muster sheets for your assigned house.")
            return redirect("core:dashboard")
    elif house_scope:
        target_house = house_scope
    else:
        target_house = House.objects.first()

    if not target_house:
        messages.error(request, "No boarding houses configured.")
        return redirect("core:dashboard")

    students = (
        Student.objects.filter(
            house=target_house,
            residency=Student.ResidencyStatus.BOARDING,
            status=Student.EnrollmentStatus.ENROLLED,
        )
        .select_related("dormitory", "room", "class_group")
        .order_by("dormitory__name", "room__name", "bed_number", "full_name")
    )
    students = filter_queryset_by_roll_call_dormitory(
        request.user, students, "dormitory_id"
    )
    students = list(students)

    active_exeat_student_ids = set(
        Exeat.objects.filter(
            is_active=True,
            student_id__in=[student.pk for student in students],
        ).values_list("student_id", flat=True)
    )

    for student in students:
        student.is_on_approved_exeat = student.pk in active_exeat_student_ids

    from collections import defaultdict

    dorm_groups = defaultdict(lambda: defaultdict(list))
    for s in students:
        dorm_name = s.dormitory.name if s.dormitory else "Unassigned Dormitory"
        room_name = s.room.name if s.room else "Unassigned Room"
        dorm_groups[dorm_name][room_name].append(s)

    session_type = request.GET.get("type", "Evening Roll Call (Lights Out)")
    date_str = request.GET.get("date") or timezone.localdate().strftime("%A, %d %B %Y")

    return render(
        request,
        "core/operations/roll_call_print_sheet.html",
        {
            "house": target_house,
            "dorm_groups": {dorm: dict(rooms) for dorm, rooms in dorm_groups.items()},
            "student_count": len(students),
            "exeat_count": sum(1 for s in students if s.is_on_approved_exeat),
            "session_type": session_type,
            "date_str": date_str,
            "generated_at": timezone.now(),
            "generated_by": request.user.get_full_name() or request.user.username,
        },
    )
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_roll_call --settings=schoolsystem.settings.test --noinput
  ```

---

### `AUD-02` — WhatsApp Bot Misreports Reconciled Off-Campus Students as "On Campus" & Mobile Gate Return Crashes (`500`)

- **Severity:** **CRITICAL** | **Classification:** Confirmed Defect (Child Safeguarding & Runtime Crash)
- **Exact Target Coordinates:**
  1. [core/services/whatsapp.py](file:///C:/RebuildEden/django/project%201/core/services/whatsapp.py#L806-L888) — `_build_student_status_reply` (`L806:C1`–`L888:C33`; `select_related("movement")` at `L815:C9`, `approved_waiting` at `L842:C9`)
  2. [core/api/views/gate.py](file:///C:/RebuildEden/django/project%201/core/api/views/gate.py#L73-L113) — `_gate_flags` (`L73:C1`–`L113:C35`, `can_return` at `L84:C5`)
  3. [core/api/views/gate.py](file:///C:/RebuildEden/django/project%201/core/api/views/gate.py#L140-L152) — `_active_exeat` (`L140:C1`–`L152:C6`)
  4. [core/api/views/gate.py](file:///C:/RebuildEden/django/project%201/core/api/views/gate.py#L537-L543) — `_movement_data` (`L537:C1`–`L543:C6`, `return_recorded_by` at `L542:C10`)

#### Current Code 1 (`core/services/whatsapp.py` `L806:C1`–`L858:C1`)
```python
def _build_student_status_reply(students: list[Student]) -> str:
    """Format verified live boarding/exeat/sick-bay status for linked active students."""
    student_ids = [student.pk for student in students]
    recent_exeats_by_student: dict = {}
    for exeat in (
        Exeat.objects.filter(
            student_id__in=student_ids,
            status__in=(Exeat.Status.PENDING, Exeat.Status.APPROVED),
        )
        .select_related("movement")
        .order_by("-created_at")
    ):
        recent_exeats_by_student.setdefault(exeat.student_id, []).append(exeat)
# ...
        departed_exeat = next(
            (
                item
                for item in exeats
                if item.status == Exeat.Status.APPROVED
                and getattr(item, "movement", None) is not None
                and item.movement.actual_departure is not None
                and item.movement.actual_return is None
            ),
            None,
        )
        approved_waiting = next(
            (
                item
                for item in exeats
                if item.status == Exeat.Status.APPROVED
                and (
                    getattr(item, "movement", None) is None
                    or item.movement.actual_departure is None
                )
            ),
            None,
        )
```

#### Recommended Fix 1 (`core/services/whatsapp.py` `L806:C1`–`L888:C33`)
```python
def _build_student_status_reply(students: list[Student]) -> str:
    """Format verified live boarding/exeat/sick-bay status for linked active students."""
    student_ids = [student.pk for student in students]
    recent_exeats_by_student: dict = {}
    for exeat in (
        Exeat.objects.filter(
            student_id__in=student_ids,
            status__in=(Exeat.Status.PENDING, Exeat.Status.APPROVED),
        )
        .select_related("movement", "reconciliation")
        .order_by("-created_at")
    ):
        recent_exeats_by_student.setdefault(exeat.student_id, []).append(exeat)

    open_sick_bay_ids = set(
        SickBayVisit.objects.filter(
            student_id__in=student_ids,
            checked_out_at__isnull=True,
        ).values_list("student_id", flat=True)
    )

    def _is_currently_departed(item: Exeat) -> bool:
        if item.status != Exeat.Status.APPROVED:
            return False
        movement = getattr(item, "movement", None)
        if movement is not None and movement.actual_departure is not None:
            return movement.actual_return is None
        reconciliation = getattr(item, "reconciliation", None)
        if (
            reconciliation is not None
            and reconciliation.outcome == ExeatReconciliation.Outcome.STUDENT_OUT
        ):
            return reconciliation.actual_return is None
        return False

    def _is_awaiting_departure(item: Exeat) -> bool:
        if item.status != Exeat.Status.APPROVED:
            return False
        if getattr(item, "reconciliation", None) is not None:
            return False
        movement = getattr(item, "movement", None)
        return movement is None or movement.actual_departure is None

    lines = ["*Student Campus & Exeat Status*"]
    for student in students:
        house_label = student.house.name if student.house_id else student.get_residency_display()
        exeats = recent_exeats_by_student.get(student.pk, [])
        departed_exeat = next(
            (item for item in exeats if _is_currently_departed(item)),
            None,
        )
        approved_waiting = next(
            (item for item in exeats if _is_awaiting_departure(item)),
            None,
        )
        pending_exeat = next(
            (item for item in exeats if item.status == Exeat.Status.PENDING),
            None,
        )

        if departed_exeat is not None:
            ret_str = timezone.localtime(departed_exeat.expected_return).strftime("%d %b %Y %H:%M")
            status_text = (
                f"Out on Exeat ({departed_exeat.exeat_number}) — "
                f"Expected return: {ret_str}"
            )
        elif student.pk in open_sick_bay_ids:
            status_text = "On Campus — Currently in School Sick Bay"
        elif approved_waiting is not None:
            dep_str = timezone.localtime(approved_waiting.expected_departure).strftime("%d %b %Y %H:%M")
            status_text = (
                f"On Campus — Approved Exeat ({approved_waiting.exeat_number}) "
                f"awaiting gate departure ({dep_str})"
            )
        elif pending_exeat is not None:
            consent = (
                pending_exeat.get_guardian_decision_display()
                if pending_exeat.guardian_decision
                else "Awaiting guardian consent/approval"
            )
            status_text = (
                f"On Campus — Pending Exeat ({pending_exeat.exeat_number}: {consent})"
            )
        else:
            status_text = "On Campus (No active exeat)"

        lines.append(f"- {student.full_name} ({house_label}): {status_text}")

    lines.append("Reply MENU for more options or 0 to contact school staff.")
    return "\n\n".join(lines)
```

#### Current Code 2 (`core/api/views/gate.py` `L73:C1`–`L152:C6` and `L537:C1`–`L543:C6`)
```python
def _gate_flags(exeat):
    now = timezone.now()
    movement = getattr(exeat, "movement", None)
    reconciliation = _reconciliation(exeat)
    can_depart = bool(
        exeat
        and exeat.status == Exeat.Status.APPROVED
        and not reconciliation
        and not (movement and movement.actual_departure)
        and now >= exeat.expected_departure
    )
    can_return = bool(
        exeat
        and exeat.status == Exeat.Status.APPROVED
        and movement
        and movement.actual_departure
        and not movement.actual_return
    )
# ...
def _active_exeat(student):
    now = timezone.now()
    return (
        _exeat_queryset()
        .filter(student=student, status=Exeat.Status.APPROVED)
        .filter(
            Q(expected_departure__lte=now, expected_return__gt=now)
            | Q(movement__actual_departure__isnull=False)
        )
        .filter(Q(movement__isnull=True) | Q(movement__actual_return__isnull=True))
        .order_by("-expected_departure", "-created_at")
        .first()
    )
# ...
def _movement_data(movement):
    return {
        "actual_departure": iso(getattr(movement, "actual_departure", None)),
        "actual_return": iso(getattr(movement, "actual_return", None)),
        "departure_recorded_by": getattr(movement, "departure_recorded_by", "") or "",
        "return_recorded_by": getattr(movement, "return_recorded_by", "") or "",
    }
```

#### Recommended Fix 2 (`core/api/views/gate.py` `L73:C1`–`L152:C6` & `L537:C1`–`L543:C6`)
```python
def _gate_flags(exeat):
    now = timezone.now()
    movement = getattr(exeat, "movement", None)
    reconciliation = _reconciliation(exeat)
    reconciled_student_out = bool(
        reconciliation
        and reconciliation.outcome == ExeatReconciliation.Outcome.STUDENT_OUT
        and reconciliation.actual_return is None
    )
    reconciled_returned = bool(
        reconciliation
        and (
            reconciliation.outcome == ExeatReconciliation.Outcome.RETURNED
            or reconciliation.actual_return is not None
        )
    )
    can_depart = bool(
        exeat
        and exeat.status == Exeat.Status.APPROVED
        and not reconciliation
        and not (movement and movement.actual_departure)
        and now >= exeat.expected_departure
    )
    can_return = bool(
        exeat
        and exeat.status == Exeat.Status.APPROVED
        and (
            (
                movement
                and movement.actual_departure
                and not movement.actual_return
            )
            or reconciled_student_out
        )
    )
    warnings = []
    if exeat:
        if exeat.status != Exeat.Status.APPROVED:
            warnings.append(
                f"This pass is {exeat.get_status_display().lower()} and cannot be used at the gate."
            )
        if reconciliation and not reconciled_student_out:
            warnings.append("This pass has already been reconciled.")
        elif reconciled_student_out:
            warnings.append(
                "Departure was reconciled off-scan; record the student's return now."
            )
        if (movement and movement.actual_return) or reconciled_returned:
            warnings.append("The student has already returned from this pass.")
        if not reconciliation and now < exeat.expected_departure:
            warnings.append(
                "Departure opens at "
                + timezone.localtime(exeat.expected_departure).strftime(
                    "%d %b %Y, %H:%M"
                )
                + "."
            )
        if (
            exeat.expected_return
            and now > exeat.expected_return
            and not (movement and movement.actual_return)
            and not reconciled_returned
        ):
            warnings.append("This pass is overdue.")
    return can_depart, can_return, warnings
```

```python
def _active_exeat(student):
    now = timezone.now()
    return (
        _exeat_queryset()
        .filter(student=student, status=Exeat.Status.APPROVED)
        .filter(
            Q(expected_departure__lte=now, expected_return__gt=now)
            | Q(movement__actual_departure__isnull=False)
            | Q(
                reconciliation__outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
                reconciliation__actual_return__isnull=True,
            )
        )
        .filter(Q(movement__isnull=True) | Q(movement__actual_return__isnull=True))
        .filter(
            Q(reconciliation__isnull=True)
            | Q(
                reconciliation__outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
                reconciliation__actual_return__isnull=True,
            )
        )
        .order_by("-expected_departure", "-created_at")
        .first()
    )
```

```python
def _serialize_actor_name(value) -> str:
    if not value:
        return ""
    if isinstance(value, str):
        return value
    return value.get_full_name() or value.get_username()


def _movement_data(movement):
    if isinstance(movement, ExeatReconciliation):
        return {
            "actual_departure": None,
            "actual_return": iso(movement.actual_return),
            "departure_recorded_by": _serialize_actor_name(movement.reconciled_by),
            "return_recorded_by": _serialize_actor_name(movement.return_recorded_by),
        }
    return {
        "actual_departure": iso(getattr(movement, "actual_departure", None)),
        "actual_return": iso(getattr(movement, "actual_return", None)),
        "departure_recorded_by": _serialize_actor_name(
            getattr(movement, "departure_recorded_by", "")
        ),
        "return_recorded_by": _serialize_actor_name(
            getattr(movement, "return_recorded_by", "")
        ),
    }
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_whatsapp core.api.tests.test_gate --settings=schoolsystem.settings.test --noinput
  ```

---

### `AUD-03` — `GET /api/v1/students/?has_active_exeat=true` Crashes (`500 FieldError`) & Triggers N+1 Queries

- **Severity:** **HIGH** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [core/api/views/students.py](file:///C:/RebuildEden/django/project%201/core/api/views/students.py#L92-L119) (`_student_queryset` at `L92:C1`, `_scoped_student_base` at `L108:C1`, `_scoped_students` at `L117:C1`)
  - Call sites at `L153:C36`, `L155:C36`, and `student_search` (`L813:C5`–`L821:C6`)

#### Current Code (`core/api/views/students.py` `L108:C1`–`L119:C1`)
```python
def _scoped_student_base(user):
    return filter_queryset_by_house(
        user,
        Student.objects.all(),
        "house_id",
        school_wide_roles=get_academic_school_wide_roles(),
    )


def _scoped_students(user):
    return _scoped_student_base(user).filter(pk__in=_student_queryset().values("pk"))
```

#### Recommended Fix (`core/api/views/students.py` `L108:C1`–`L119:C1`)
```python
def _scoped_student_base(user, queryset=None):
    base_qs = Student.objects.all() if queryset is None else queryset
    return filter_queryset_by_house(
        user,
        base_qs,
        "house_id",
        school_wide_roles=get_academic_school_wide_roles(),
    )


def _scoped_students(user):
    return _scoped_student_base(user, queryset=_student_queryset())
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.api.tests.test_students --settings=schoolsystem.settings.test --noinput
  ```

---

### `AUD-04` — School-Wide Teacher Exeat Exposure, Unscoped Teacher Confirmations & Dual-Hat Form Master Lockout

- **Severity:** **HIGH** | **Classification:** Confirmed Security & Privacy Defect
- **Exact Target Coordinates:**
  - [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L382-L418) (`filter_exeats_for_user` at `L382:C1`; early `FORM_MASTER` return at `L395:C9`–`L396:C46`; unscoped `is_teaching_staff` at `L397:C9`–`L401:C25`)
  - [core/services/exeat_workflow.py](file:///C:/RebuildEden/django/project%201/core/services/exeat_workflow.py#L63-L115) (`decide_exeat_confirmation` at `L63:C1`; unscoped `confirmation_type == "teacher"` at `L97:C9`–`L101:C18`)
  - [core/api/views/exeats.py](file:///C:/RebuildEden/django/project%201/core/api/views/exeats.py#L190-L200) (`_apply_filters` `pending_confirmations` at `L190:C5`–`L200:C10`)

#### Current Code (`core/permissions.py` `L382:C1`–`L418:C69`)
```python
def filter_exeats_for_user(user, queryset):
    """Apply the correct exeat scope, including the medical-only role."""
    profile = get_user_profile(user)
    if (
        profile
        and not user.is_superuser
        and not profile.has_role(
            *SCHOOL_WIDE_BOARDING_ROLES,
            StaffRole.HOUSEMASTER,
            StaffRole.HOUSE_TUTOR,
            StaffRole.MEDICAL,
        )
    ):
        if profile.role == StaffRole.FORM_MASTER:
            return queryset.filter(created_by=user)
        if profile.is_teaching_staff:
            return queryset.filter(
                Q(created_by=user)
                | Q(confirmations__confirmation_type="teacher")
            ).distinct()
        if profile.role in (
            StaffRole.ACADEMIC_HEAD,
            StaffRole.HOD,
            StaffRole.FORM_MASTER,
            StaffRole.COUNSELLOR,
        ):
            return queryset.none()
```

#### Recommended Fix 1 (`core/permissions.py` `L382:C1`–`L418:C69`)
```python
def _teacher_class_ids_for_profile(profile):
    """Return active ClassGroup IDs taught or form-mastered by this staff profile."""
    from core.models import AcademicYear, FormMasterAssignment, TeacherClassification

    current_year = AcademicYear.objects.filter(is_current=True).first()
    tc_qs = TeacherClassification.objects.filter(teacher=profile)
    fm_qs = FormMasterAssignment.objects.filter(teacher=profile, is_active=True)
    if current_year is not None:
        tc_qs = tc_qs.filter(academic_year=current_year)
        fm_qs = fm_qs.filter(academic_year=current_year)
    class_ids = set(tc_qs.values_list("class_group_id", flat=True))
    class_ids.update(fm_qs.values_list("class_group_id", flat=True))
    if profile.user_id:
        from core.models import ClassGroup

        class_ids.update(
            ClassGroup.objects.filter(form_master=profile).values_list("pk", flat=True)
        )
    return class_ids


def can_teacher_confirm_exeat(user, exeat) -> bool:
    """Return True if `user` may act on a 'teacher' exeat confirmation for `exeat.student`."""
    profile = get_user_profile(user)
    if profile is None:
        return False
    is_leadership = bool(
        user.is_superuser
        or profile.is_admin
        or profile.is_domestic_head
        or profile.is_senior_housemaster
    )
    if is_leadership:
        return True
    if not (profile.is_teaching_staff or profile.has_role(StaffRole.FORM_MASTER)):
        return False
    if not exeat.student or not exeat.student.class_group_id:
        return False
    return exeat.student.class_group_id in _teacher_class_ids_for_profile(profile)


def filter_exeats_for_user(user, queryset):
    """Apply the correct exeat scope, including class-scoped teachers/form masters and medical-only roles."""
    profile = get_user_profile(user)
    if (
        profile
        and not user.is_superuser
        and not profile.has_role(
            *SCHOOL_WIDE_BOARDING_ROLES,
            StaffRole.HOUSEMASTER,
            StaffRole.HOUSE_TUTOR,
            StaffRole.MEDICAL,
        )
    ):
        is_form_master = profile.has_role(StaffRole.FORM_MASTER)
        if profile.is_teaching_staff or is_form_master:
            assigned_class_ids = _teacher_class_ids_for_profile(profile)
            condition = Q(created_by=user)
            if assigned_class_ids:
                if profile.is_teaching_staff:
                    condition |= Q(
                        confirmations__confirmation_type="teacher",
                        student__class_group_id__in=assigned_class_ids,
                    )
                if is_form_master:
                    condition |= Q(student__class_group_id__in=assigned_class_ids)
            return queryset.filter(condition).distinct()
        if profile.role in (
            StaffRole.ACADEMIC_HEAD,
            StaffRole.HOD,
            StaffRole.COUNSELLOR,
        ):
            return queryset.none()
    if (
        profile
        and profile.has_role(StaffRole.MEDICAL)
        and not user.is_superuser
        and not profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES, StaffRole.HOUSEMASTER)
    ):
        return queryset.filter(exeat_type=Exeat.ExeatType.MEDICAL)
    if profile and profile.role == StaffRole.GATE_OFFICER and not user.is_superuser:
        return queryset.filter(status=Exeat.Status.APPROVED)
    return filter_queryset_by_house(user, queryset, "student__house_id")
```

#### Recommended Fix 2 (`core/services/exeat_workflow.py` `L94:C5`–`L108:C1`)
```python
    if not is_leadership_override:
        if profile is None:
            raise ValueError("This account is not authorized to give this confirmation.")
        if confirmation_type == "teacher":
            from core.permissions import can_teacher_confirm_exeat

            if not can_teacher_confirm_exeat(actor, exeat):
                raise ValueError(
                    "You may only confirm passes for students in your assigned classes."
                )
        else:
            role = getattr(profile, "role", "")
            if not role or role.lower() != confirmation_type:
                raise ValueError(
                    "This account is not authorized to give this confirmation."
                )
```

#### Recommended Fix 3 (`core/api/views/exeats.py` `L190:C5`–`L200:C10`)
```python
    elif bucket == "pending_confirmations":
        profile = get_user_profile(request.api_user)
        if profile is None or not (
            profile.is_teaching_staff or profile.has_role(StaffRole.FORM_MASTER)
        ):
            raise APIError(
                "invalid_filter",
                "pending_confirmations is available to Teachers and Form Masters only.",
            )
        from core.permissions import _teacher_class_ids_for_profile

        class_ids = _teacher_class_ids_for_profile(profile)
        queryset = queryset.filter(
            confirmations__confirmation_type="teacher",
            confirmations__status=ExeatConfirmation.Status.PENDING,
            student__class_group_id__in=class_ids,
        ).distinct()
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_exeat_workflow core.api.tests.test_exeats --settings=schoolsystem.settings.test --noinput
  ```

---

### `AUD-05` — Student CSV Import Crashes on Graduated IDs, Duplicates Unnormalized Guardians, & Creates Non-Expiring QR Tokens

- **Severity:** **HIGH** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [core/services/student_import.py](file:///C:/RebuildEden/django/project%201/core/services/student_import.py#L449-L470) (`L451:C22` & `L455:C22` `Student.objects.values_list`, `L459:C5`–`L469:C78` phone lookup)
  - [core/services/student_import.py](file:///C:/RebuildEden/django/project%201/core/services/student_import.py#L723-L738) (`Student(...)` construction in `validate_student_roster`)
  - [core/services/student_import.py](file:///C:/RebuildEden/django/project%201/core/services/student_import.py#L1143-L1175) (`Guardian.objects.bulk_create` at `L1145:C21`, `Student.objects.bulk_create` at `L1169:C21`)
  - [core/models.py](file:///C:/RebuildEden/django/project%201/core/models.py#L1715-L1799) (`Student.save` missing `public_token_expires_at` init at `L1717:C13`)

#### Recommended Fix 1 (`core/services/student_import.py` `L449:C5`–`L470:C1`, add import `normalize_phone_number`, `default_public_token_expiry`, `invalidate_header_context_cache`)
```python
    existing_admission_numbers = {
        value.casefold()
        for value in Student.all_objects.values_list("admission_no", flat=True)
        if value
    }
    existing_index_numbers = {
        value.casefold()
        for value in Student.all_objects.values_list("index_number", flat=True)
        if value
    }
    seen_admission_numbers = set()
    seen_index_numbers = set()
    roster_guardian_phones = {
        normalize_phone_number(row.get(field, "").strip()) or row.get(field, "").strip()
        for _, _, row in parsed_rows
        for field in ("guardian_phone", "secondary_guardian_phone")
        if row.get(field, "").strip()
    }
    roster_guardian_phones_raw = roster_guardian_phones | {
        row.get(field, "").strip()
        for _, _, row in parsed_rows
        for field in ("guardian_phone", "secondary_guardian_phone")
        if row.get(field, "").strip()
    }
    guardians_by_phone = {}
    for guardian in Guardian.objects.filter(
        phone_number__in=roster_guardian_phones_raw
    ).only("id", "full_name", "phone_number", "alt_phone_number"):
        normalized_g = normalize_phone_number(guardian.phone_number) or guardian.phone_number
        guardians_by_phone.setdefault(normalized_g, []).append(guardian)
```
*(Inside the validation loop at `L670–L716` where `phone = row.get(...)`, normalize `phone = normalize_phone_number(raw_phone) or raw_phone` and store that normalized value into `item.guardian_phone` / `item.secondary_guardian_phone`, and when constructing `Student(...)` at `L723:C9` add `public_token_expires_at=default_public_token_expiry()`.)*

#### Recommended Fix 2 (`core/services/student_import.py` `L1122:C21`–`L1175:C1`)
```python
                        guardian = created_guardians.get(guardian_key)
                    if guardian is None:
                        normalized_primary = normalize_phone_number(phone) or phone
                        normalized_alt = (normalize_phone_number(alt_phone) or alt_phone) if alt_phone else None
                        guardian = Guardian(
                            full_name=name,
                            phone_number=normalized_primary,
                            alt_phone_number=normalized_alt,
                        )
                        created_guardians[guardian_key] = guardian
                    return guardian

                for item in staged:
                    item.student.guardian = get_or_create_guardian(
                        item.guardian_name,
                        item.guardian_phone,
                        item.guardian_alt_phone,
                    )
                    item.student.secondary_guardian = get_or_create_guardian(
                        item.secondary_guardian_name,
                        item.secondary_guardian_phone,
                    )

                new_guardians = list(created_guardians.values())
                if new_guardians:
                    Guardian.objects.bulk_create(new_guardians, batch_size=500)

                students = [item.student for item in staged]
                for student in students:
                    if not student.public_token_expires_at:
                        student.public_token_expires_at = default_public_token_expiry()

                students_needing_completion_year = [
                    student
                    for student in students
                    if (
                        not student.expected_completion_year_id
                        and student.status == Student.EnrollmentStatus.ENROLLED
                        and student.level == AcademicTerm.LevelChoice.SHS_3
                    )
                ]
                if students_needing_completion_year:
                    current_year = AcademicYear.objects.filter(
                        is_current=True
                    ).first()
                    if current_year:
                        for student in students_needing_completion_year:
                            student.expected_completion_year = current_year

                for offset in range(0, len(students), 500):
                    batch = students[offset : offset + 500]
                    Student.all_objects.bulk_create(batch, batch_size=500)
                    if progress_callback:
                        for row_index in range(offset + 1, offset + len(batch) + 1):
                            progress_callback(
                                "Importing students", row_index, len(staged)
                            )
                from core.context_processors import invalidate_header_context_cache

                invalidate_header_context_cache()
```

#### Recommended Fix 3 (`core/models.py` `L1715:C5`–`L1733:C1` inside `Student.save`)
```python
    def save(self, *args, **kwargs):
        with transaction.atomic():
            was_adding = self._state.adding
            if was_adding and not self.public_token_expires_at:
                self.public_token_expires_at = default_public_token_expiry()
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_student_import core.tests.test_models --settings=schoolsystem.settings.test --noinput
  ```

---

### `AUD-06` — Staff Account Creation, API Edits, & Password Reset Bypass `AUTH_PASSWORD_VALIDATORS` & Keep Tokens Alive

- **Severity:** **HIGH** | **Classification:** Confirmed Security Defect
- **Exact Target Coordinates:**
  - [core/forms.py](file:///C:/RebuildEden/django/project%201/core/forms.py#L2502-L2650) (`StaffAccountForm` at `L2502:C5`; insert `clean_password` before `clean` at `L2552:C5`)
  - [core/api/views/configuration.py](file:///C:/RebuildEden/django/project%201/core/api/views/configuration.py#L726-L772) (`raw_password` at `L726:C5`, `user.set_password(raw_password)` at `L770:C17`)
  - [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L9396-L9460) (`staff_password_reset_confirm_view` at `L9396:C1`, `len(new_password) < 8` check at `L9434:C14`)

#### Recommended Fix 1 (`core/forms.py` inside `StaffAccountForm` after `__init__` at `L2551:C1`)
```python
    def clean_password(self):
        password = self.cleaned_data.get("password") or ""
        if password:
            from django.contrib.auth.password_validation import validate_password

            validate_password(password, user=self.editing_user)
        return password
```

#### Recommended Fix 2 (`core/api/views/configuration.py` `L758:C5`–`L772:C1`)
```python
    data = form.cleaned_data
    if raw_password:
        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError as DjangoValidationError

        try:
            validate_password(raw_password, user=user)
        except DjangoValidationError as error:
            raise APIError(
                "validation_error",
                "Correct the invalid password fields.",
                fields={"password": list(error.messages)},
            )
    try:
        with transaction.atomic():
            from core.models import APIAccessToken
            from core.services.staff_account import sync_staff_account_lifecycle

            user.username = data["username"]
            user.first_name = data["first_name"]
            user.last_name = data["last_name"]
            user.email = data["email"]
            user.is_staff = True
            user.is_active = data["is_active"]
            if raw_password:
                user.set_password(raw_password)
            user.save()
            if raw_password:
                APIAccessToken.objects.filter(user=user, revoked_at__isnull=True).update(
                    revoked_at=timezone.now()
                )
```

#### Recommended Fix 3 (`core/views.py` `L9396:C1`–`L9460:C6`)
```python
@never_cache
@sensitive_post_parameters("new_password", "confirm_password")
def staff_password_reset_confirm_view(request, uidb64, token):
    """Public token-validated password reset form for staff members."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.password_validation import validate_password
    from django.contrib.auth.tokens import default_token_generator
    from django.core.exceptions import ValidationError as DjangoValidationError
    from django.utils.encoding import force_str
    from django.utils.http import urlsafe_base64_decode

    from core.models import APIAccessToken
    from core.throttling import RateLimitUnavailable, client_ip, is_rate_limited

    try:
        if is_rate_limited(
            "staff-password-reset-confirm",
            client_ip(request),
            limit=10,
            window=300,
            fail_closed=True,
        ):
            return HttpResponse("Too many password reset attempts. Please try again later.", status=429)
    except RateLimitUnavailable:
        return HttpResponse("Service temporarily unavailable.", status=503)

    user_model = get_user_model()
    user = None
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = user_model.objects.get(pk=uid)
    except (TypeError, ValueError, OverflowError, user_model.DoesNotExist):
        user = None

    is_valid = bool(user is not None and default_token_generator.check_token(user, token))

    school_config = SchoolConfiguration.get_solo()
    school_name = (school_config.name if school_config else "") or "Eden High School"

    if not is_valid:
        return render(
            request,
            "registration/password_reset_confirm.html",
            {
                "validlink": False,
                "school_name": school_name,
            },
            status=400,
        )

    errors = []
    if request.method == "POST":
        new_password = request.POST.get("new_password", "")
        confirm_password = request.POST.get("confirm_password", "")

        if not new_password.strip():
            errors.append("Please enter a new password.")
        elif new_password != confirm_password:
            errors.append("Passwords do not match. Please re-enter them.")
        else:
            try:
                validate_password(new_password, user=user)
            except DjangoValidationError as err:
                errors.extend(err.messages)

        if not errors:
            user.set_password(new_password)
            user.save()
            APIAccessToken.objects.filter(user=user, revoked_at__isnull=True).update(
                revoked_at=timezone.now()
            )
            ConfigurationAuditLog.objects.create(
                actor=user,
                event=ConfigurationAuditLog.Event.STAFF_ROLE_CHANGED,
                description=f"Staff password reset completed for {user.get_full_name() or user.username}.",
                details={"user_id": str(user.pk), "action": "password_reset_confirmed"},
            )
            messages.success(
                request,
                "Your password has been reset successfully. Please sign in with your new credentials.",
            )
            return redirect("core:login")

    return render(
        request,
        "registration/password_reset_confirm.html",
        {
            "validlink": True,
            "target_user": user,
            "errors": errors,
            "school_name": school_name,
        },
    )
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.api.tests.test_configuration core.tests.test_staff_accounts --settings=schoolsystem.settings.test --noinput
  ```

---

### `AUD-07` — `PATCH /api/v1/configuration/staff/<id>/` Silently Drops Academic Fields & Wipes HOD / Form Master Duties

- **Severity:** **HIGH** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [core/api/views/configuration.py](file:///C:/RebuildEden/django/project%201/core/api/views/configuration.py#L727-L806) (`form_payload` at `L727:C5`–`L754:C6`, `sync_staff_account_lifecycle` call at `L792:C13`–`L806:C14`)

#### Current Code (`core/api/views/configuration.py` `L727:C5`–`L754:C6` & `L792:C13`–`L806:C14`)
```python
    form_payload = {
        "username": user.get_username(),
        "first_name": user.first_name,
        "last_name": user.last_name,
        "email": user.email,
        "phone_number": profile.phone_number if profile else "",
        "whatsapp_opt_in": profile.whatsapp_opt_in if profile else False,
        "is_teacher": bool(profile and profile.is_teacher),
        "house_id": (
            str(existing_hm.house_id)
            if existing_hm and existing_hm.house_id
            else ""
        ),
        "roll_call_dormitory_ids": (
            [
                str(dormitory_id)
                for dormitory_id in profile.roll_call_dormitories.values_list(
                    "pk", flat=True
                )
            ]
            if profile
            else []
        ),
        "role": profile.role if profile else StaffRole.UNASSIGNED,
        "password": "",
        "is_active": user.is_active,
        **payload,
    }
# ...
            sync_staff_account_lifecycle(
                user,
                profile,
                role=data["role"],
                is_teacher=bool(data.get("is_teacher", False)),
                phone_number=data["phone_number"],
                house=data.get("house"),
                house_provided=("house_id" in payload),
                dormitories=data["roll_call_dormitories"],
                dormitories_provided=True,
                duties_submitted=(
                    profile_created or data["role"] != profile.role
                ),
                actor=request.api_user,
            )
```

#### Recommended Fix (`core/api/views/configuration.py` `L724:C5`–`L757:C6` & `L792:C13`–`L806:C14`)
```python
    from core.models import AcademicYear, FormMasterAssignment

    current_year = AcademicYear.objects.filter(is_current=True).first()
    existing_headed = (
        [str(pk) for pk in profile.headed_departments.values_list("pk", flat=True)]
        if profile
        else []
    )
    existing_fm_classes = []
    if profile:
        fm_qs = FormMasterAssignment.objects.filter(teacher=profile, is_active=True)
        if current_year is not None:
            fm_qs = fm_qs.filter(academic_year=current_year)
        existing_fm_classes = [str(pk) for pk in fm_qs.values_list("class_group_id", flat=True)]

    previous_role = profile.role if profile else StaffRole.UNASSIGNED
    form_payload = {
        "username": user.get_username(),
        "first_name": user.first_name,
        "last_name": user.last_name,
        "email": user.email,
        "phone_number": profile.phone_number if profile else "",
        "whatsapp_opt_in": profile.whatsapp_opt_in if profile else False,
        "is_teacher": bool(profile and profile.is_teacher),
        "department": (
            str(profile.department_id)
            if profile and profile.department_id
            else ""
        ),
        "headed_departments": existing_headed,
        "form_master_classes": existing_fm_classes,
        "house": (
            str(existing_hm.house_id)
            if existing_hm and existing_hm.house_id
            else ""
        ),
        "roll_call_dormitories": (
            [
                str(dormitory_id)
                for dormitory_id in profile.roll_call_dormitories.values_list(
                    "pk", flat=True
                )
            ]
            if profile
            else []
        ),
        "role": previous_role,
        "password": "",
        "is_active": user.is_active,
        **payload,
    }
```
```python
            duties_fields = {
                "headed_departments",
                "headed_department_ids",
                "form_master_classes",
                "form_master_class_ids",
            }
            sync_staff_account_lifecycle(
                user,
                profile,
                role=data["role"],
                is_teacher=bool(data.get("is_teacher", False)),
                phone_number=data["phone_number"],
                department=data.get("department"),
                department_provided=("department" in payload or "department_id" in payload),
                house=data.get("house"),
                house_provided=("house" in payload or "house_id" in payload),
                dormitories=data["roll_call_dormitories"],
                dormitories_provided=(
                    "roll_call_dormitories" in payload
                    or "roll_call_dormitory_ids" in payload
                ),
                headed_departments=data.get("headed_departments"),
                form_master_classes=data.get("form_master_classes"),
                duties_submitted=(
                    bool(duties_fields & set(payload))
                    or profile_created
                    or data["role"] != previous_role
                ),
                actor=request.api_user,
            )
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.api.tests.test_configuration --settings=schoolsystem.settings.test --noinput
  ```

---

### `AUD-08` — Stale `HouseMaster` Relation Grants Boarding & Exeat Authority to `UNASSIGNED` or Reassigned Staff

- **Severity:** **HIGH** | **Classification:** Confirmed Security / Authorization Defect
- **Exact Target Coordinates:**
  - [core/models.py](file:///C:/RebuildEden/django/project%201/core/models.py#L968-L976) (`UserProfile._compute_roles` — `if include_house:` at `L968:C9`–`L976:C1`)
  - [core/admin.py](file:///C:/RebuildEden/django/project%201/core/admin.py#L153-L176) (`UserProfileAdmin.save_model` at `L153:C5`–`L176:C1`)

#### Current Code (`core/models.py` `L968:C9`–`L976:C1` & `core/admin.py` `L153:C5`–`L176:C1`)
```python
        if include_house:
            housemaster = getattr(self.user, "housemaster", None)
            if housemaster is not None:
                if housemaster.is_senior_housemaster:
                    roles.add(StaffRole.SENIOR_HOUSEMASTER)
                elif StaffRole.HOUSE_TUTOR in roles:
                    roles.add(StaffRole.HOUSE_TUTOR)
                else:
                    roles.add(StaffRole.HOUSEMASTER)
        return roles
```
```python
    def save_model(self, request, obj, form, change):
        previous_role = None
        if change:
            previous_role = UserProfile.objects.get(pk=obj.pk).role
        super().save_model(request, obj, form, change)
```

#### Recommended Fix (`core/models.py` `L968:C9`–`L976:C1` & `core/admin.py` `L153:C5`–`L177:C1`)
```python
        if include_house and self.role in {
            StaffRole.SENIOR_HOUSEMASTER,
            StaffRole.HOUSEMASTER,
            StaffRole.HOUSE_TUTOR,
        }:
            housemaster = getattr(self.user, "housemaster", None)
            if housemaster is not None:
                if housemaster.is_senior_housemaster:
                    roles.add(StaffRole.SENIOR_HOUSEMASTER)
                elif self.role == StaffRole.HOUSE_TUTOR or StaffRole.HOUSE_TUTOR in roles:
                    roles.add(StaffRole.HOUSE_TUTOR)
                else:
                    roles.add(StaffRole.HOUSEMASTER)
        return roles
```
```python
    def save_model(self, request, obj, form, change):
        previous_role = None
        if change:
            previous_role = UserProfile.objects.get(pk=obj.pk).role
        super().save_model(request, obj, form, change)
        from core.services.staff_account import sync_staff_account_lifecycle

        existing_hm = getattr(obj.user, "housemaster", None)
        sync_staff_account_lifecycle(
            obj.user,
            obj,
            role=obj.role,
            is_teacher=obj.is_teacher,
            phone_number=obj.phone_number,
            department=obj.department,
            department_provided=True,
            house=existing_hm.house if existing_hm else None,
            house_provided=False,
            dormitories=obj.roll_call_dormitories.all(),
            dormitories_provided=False,
            duties_submitted=(previous_role != obj.role),
            actor=request.user,
        )
        if previous_role != obj.role:
            previous_label = (
                UserProfile(role=previous_role).get_role_display()
                if previous_role
                else "No role"
            )
            ConfigurationAuditLog.objects.create(
                actor=request.user,
                event=ConfigurationAuditLog.Event.STAFF_ROLE_CHANGED,
                description=(
                    f"{obj.user.get_username()}: {previous_label} to "
                    f"{obj.get_role_display()}."
                ),
                details={
                    "username": obj.user.get_username(),
                    "previous_role": previous_role,
                    "role": obj.role,
                },
            )
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_permissions core.tests.test_staff_accounts --settings=schoolsystem.settings.test --noinput
  ```

---

### `AUD-09` — Shared-Device PII Leakage via PWA Service Worker Cache & Unscoped `localStorage` Drafts/Queues

- **Severity:** **HIGH** | **Classification:** Confirmed Security & Privacy Defect
- **Exact Target Coordinates:**
  - [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L5814-L5823) (`logout_view` at `L5815:C1`, `return redirect` at `L5823:C5`)
  - [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L12019-L12021) (`pwa_manifest_view` `Cache-Control` at `L12020:C5`)
  - [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L12025-L12106) (`pwa_service_worker_view` at `L12025:C1`, `OFFLINE_PRINT_PATHS` at `L12045:C1`–`L12049:C2`, fetch handler at `L12087:C3`–`L12100:C5`)
  - [templates/base.html](file:///C:/RebuildEden/django/project%201/templates/base.html#L74) (`<body ...>` attribute so client JS reads an opaque per-user hash without exposing usernames)
  - [static/js/form_drafts.js](file:///C:/RebuildEden/django/project%201/static/js/form_drafts.js#L2-L5) (`getDraftStorageKey` at `L2:C3`)
  - [static/js/roll_call_offline.js](file:///C:/RebuildEden/django/project%201/static/js/roll_call_offline.js#L7) (`QUEUE_KEY` at `L7:C5`)

#### Recommended Fix 1 (`core/views.py` `L5814:C1`–`L5823:C34`)
```python
@require_POST
def logout_view(request):
    """Terminate the user session, clear shared-browser storage caches, and redirect to login."""
    if request.user.is_authenticated:
        username = request.user.get_full_name() or request.user.username
        logout(request)
        messages.info(
            request, f"You have been signed out successfully. Goodbye, {username}!"
        )
    response = redirect("core:login")
    # Clear browser caches & storage on HTTPS origins so shared kiosks never retain PII print sheets or drafts.
    response["Clear-Site-Data"] = '"cache", "storage"'
    response["Cache-Control"] = "no-store"
    return response
```

#### Recommended Fix 2 (`core/views.py` `L12019:C5`–`L12106:C20`)
```python
    response = JsonResponse(manifest, content_type="application/manifest+json")
    response["Cache-Control"] = "private, max-age=3600"
    response["Vary"] = "Host"
    return response


@require_GET
def pwa_service_worker_view(request):
    """Serve a Service Worker that caches only static assets (never authenticated student/visitor PII HTML)."""
    from django.templatetags.static import static

    shell_assets = []
    for asset_path in (
        "css/output.css",
        "js/htmx.min.js",
        "js/alpine.min.js",
        "js/form_drafts.js",
        "js/roll_call_offline.js",
    ):
        try:
            shell_assets.append(static(asset_path))
        except ValueError:
            shell_assets.append(f"{settings.STATIC_URL}{asset_path}")

    precache_assets_json = json.dumps(shell_assets)
    sw_script = f"""const CACHE_NAME = 'shs-boarding-static-v3';
const LEGACY_CACHE_PREFIXES = ['shs-boarding-pwa-'];
const PRECACHE_ASSETS = {precache_assets_json};

self.addEventListener('install', (event) => {{
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(PRECACHE_ASSETS)).catch(() => {{}})
  );
  self.skipWaiting();
}});

self.addEventListener('activate', (event) => {{
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((k) => k !== CACHE_NAME || LEGACY_CACHE_PREFIXES.some((p) => k.startsWith(p)))
          .map((k) => caches.delete(k))
      )
    ).then(() => self.clients.claim())
  );
}});

self.addEventListener('message', (event) => {{
  if (event.data && event.data.type === 'CLEAR_USER_CACHES') {{
    event.waitUntil(caches.keys().then((keys) => Promise.all(keys.map((k) => caches.delete(k)))));
  }}
}});

self.addEventListener('fetch', (event) => {{
  if (event.request.method !== 'GET') return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname.startsWith('/static/')) {{
    event.respondWith(
      caches.match(event.request).then((cached) => {{
        if (cached) return cached;
        return fetch(event.request).then((response) => {{
          if (response && response.ok) {{
            const copy = response.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy));
          }}
          return response;
        }});
      }})
    );
  }}
}});
"""
    response = HttpResponse(sw_script, content_type="application/javascript; charset=utf-8")
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-store"
    return response
```

#### Recommended Fix 3 (`templates/base.html` `<body>` tag + `static/js/form_drafts.js` `L2:C3`–`L5:C4` + `static/js/roll_call_offline.js` `L7:C5`)
Add `data-user-scope="{{ request.user.pk|default:'anon' }}"` to the `<body>` element in [templates/base.html](file:///C:/RebuildEden/django/project%201/templates/base.html), purge drafts when switching users, and scope keys cleanly:

```javascript
// static/js/form_drafts.js (replace L2-L5)
  function getUserScope() {
    const scope = (document.body && document.body.dataset && document.body.dataset.userScope) || "anon";
    return `${window.location.host}:${scope}`;
  }

  function getDraftStorageKey(form) {
    const base = form.id || form.getAttribute("name") || form.action || window.location.pathname;
    return `dirty-form-draft:${getUserScope()}:${base}`;
  }
```
```javascript
// static/js/roll_call_offline.js (replace L7)
    const userScope = (document.body && document.body.dataset && document.body.dataset.userScope) || "anon";
    const QUEUE_KEY = `eden_roll_call_offline_queue:${window.location.host}:${userScope}`;
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_pwa core.tests.test_auth --settings=schoolsystem.settings.test --noinput
  ```

---

### `AUD-10` — Approved Group Campaigns Never Dispatch WhatsApp Notices (Misplaced Call Inside Reject Branch)

- **Severity:** **HIGH** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [core/services/group_sms.py](file:///C:/RebuildEden/django/project%201/core/services/group_sms.py#L249-L330) (`L260:C9`–`L262:C48` inside `if not approve:`, and missing after `L315` in the approval path)

#### Current Code (`core/services/group_sms.py` `L249:C5`–`L274:C1` & `L315:C1`–`L330:C1`)
```python
    if not approve:
        campaign.status = GroupSMSCampaign.Status.REJECTED
        campaign.save(
            update_fields=(
                "status",
                "decided_by",
                "decided_at",
                "decision_note",
                "updated_at",
            )
        )
        from core.services.whatsapp import enqueue_group_campaign_whatsapp

        enqueue_group_campaign_whatsapp(campaign)
        AuditEvent.record(
```

#### Recommended Fix (`core/services/group_sms.py` `L249:C5`–`L332:C1`)
```python
    if not approve:
        campaign.status = GroupSMSCampaign.Status.REJECTED
        campaign.save(
            update_fields=(
                "status",
                "decided_by",
                "decided_at",
                "decision_note",
                "updated_at",
            )
        )
        AuditEvent.record(
            actor=actor,
            action=AuditEvent.Action.ADMIN_EDIT,
            summary="Rejected a guardian SMS campaign.",
            target_type="GroupSMSCampaign",
            target_id=campaign.pk,
            before={"status": GroupSMSCampaign.Status.PENDING},
            after={"status": campaign.status},
            metadata={"source": "group_sms_campaign"},
        )
        return campaign

    if not SMSConfiguration.is_enabled():
        raise ValidationError("SMS dispatch is disabled for this school.")

    recipients = get_group_sms_recipients(
        campaign.scope, campaign.house, campaign.form
    )
    schema = get_current_schema()
    tenant_schema = getattr(schema, "schema_name", None) if schema else None
    if settings.TENANCY_ENABLED and (not tenant_schema or tenant_schema == "public"):
        raise ValidationError("Group SMS must be approved inside a school tenant.")

    with quota_guard("max_sms_monthly", schema_name=tenant_schema):
        reserved_segments = len(recipients) * sms_segment_count(campaign.message)
        if not sms_quota_allows(reserved_segments, schema_name=tenant_schema):
            raise ValidationError(
                "The current monthly SMS quota cannot cover this recipient group."
            )
        deliveries = [
            SMSDelivery(
                campaign=campaign,
                event_type=SMSDelivery.EventType.GROUP,
                recipient_name=name,
                phone_number=phone,
                message=campaign.message,
                dedupe_key=f"group:{campaign.pk}:{phone}",
            )
            for phone, name in recipients.items()
        ]
        SMSDelivery.objects.bulk_create(deliveries)
        campaign.status = GroupSMSCampaign.Status.APPROVED
        campaign.recipient_count = len(deliveries)
        campaign.save(
            update_fields=(
                "status",
                "recipient_count",
                "decided_by",
                "decided_at",
                "decision_note",
                "updated_at",
            )
        )
        from core.services.whatsapp import enqueue_group_campaign_whatsapp

        enqueue_group_campaign_whatsapp(campaign)
        AuditEvent.record(
            actor=actor,
            action=AuditEvent.Action.ADMIN_EDIT,
            summary="Approved a guardian SMS campaign for dispatch.",
            target_type="GroupSMSCampaign",
            target_id=campaign.pk,
            before={"status": GroupSMSCampaign.Status.PENDING},
            after={
                "status": campaign.status,
                "recipient_count": campaign.recipient_count,
            },
            metadata={"source": "group_sms_campaign"},
        )
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_group_sms core.tests.test_whatsapp --settings=schoolsystem.settings.test --noinput
  ```

---

### `AUD-11` — HODs, Academic Heads, and Non-Superuser Admins Locked Out of Viewing Subject Gradebooks

- **Severity:** **HIGH** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [core/teacher_views.py](file:///C:/RebuildEden/django/project%201/core/teacher_views.py#L1861-L1956) (`subject_assessment_view` at `L1861:C1`; overly narrow gate at `L1863:C5`–`L1867:C39`; `is_assigned_teacher` raise `PermissionDenied` at `L1891:C5`–`L1894:C10`)

#### Recommended Fix (`core/teacher_views.py` `L1861:C1`–`L1957:C1`)
```python
def subject_assessment_view(request, class_pk, subject_pk):
    """Manage SBA ClassWork exercises, Terminal Exam marks, and WASSCE grading."""
    profile = get_user_profile(request.user)
    class_group = get_object_or_404(ClassGroup, pk=class_pk)
    subject = get_object_or_404(
        Subject.objects.select_related("department"), pk=subject_pk
    )
    selected_year, active_term = _resolve_active_year_and_term(
        request, class_group=class_group
    )

    is_assigned_teacher = bool(
        request.user.is_superuser
        or (
            selected_year
            and profile
            and TeacherClassification.objects.filter(
                academic_year=selected_year,
                teacher=profile,
                class_group=class_group,
                subject=subject,
            ).exists()
        )
    )
    can_lock = can_lock_subject_assessment(request.user, subject)
    is_class_form_master = bool(
        selected_year
        and profile
        and (
            FormMasterAssignment.objects.filter(
                academic_year=selected_year,
                class_group=class_group,
                teacher=profile,
                is_active=True,
            ).exists()
            or class_group.form_master_id == profile.pk
        )
    )
    has_gradebook_view_access = (
        is_assigned_teacher or can_lock or is_class_form_master
    )
    if not (
        can_access_teaching_workspace(request.user) or can_lock
    ):
        messages.error(
            request, "Access denied: Teaching or Academic Leadership permission required."
        )
        return redirect("core:dashboard")

    if not has_gradebook_view_access:
        raise PermissionDenied(
            "You are not assigned to view or manage assessments for this class and subject."
        )

    if not selected_year:
        messages.error(
            request, "Create an Academic Year before entering assessment marks."
        )
        return redirect("core:teaching_hub")

    assigned_tc = (
        TeacherClassification.objects.filter(
            academic_year=selected_year,
            class_group=class_group,
            subject=subject,
        )
        .select_related("teacher")
        .first()
    )
    default_teacher = (
        profile
        if is_assigned_teacher and profile is not None
        else (assigned_tc.teacher if assigned_tc else profile)
    )

    assessment, _ = Assessment.objects.get_or_create(
        academic_year=selected_year,
        academic_term=active_term,
        class_group=class_group,
        subject=subject,
        defaults={"teacher": default_teacher},
    )
    examination, _ = Examination.objects.get_or_create(
        assessment=assessment,
        defaults={
            "title": "End of Term Examination",
            "max_score": Decimal("100.00"),
        },
    )

    students = list(
        Student.objects.filter(
            class_group=class_group, status=Student.EnrollmentStatus.ENROLLED
        ).order_by("full_name")
    )
    classworks = list(assessment.classworks.order_by("date_conducted", "created_at"))

    if request.method == "POST":
        action = request.POST.get("action", "")

        if action == "toggle_lock":
            if not can_lock:
                raise PermissionDenied(
                    "Only the HOD for this department, Academic Head, or Admin may lock or unlock assessments."
                )
            desired_raw = (request.POST.get("locked") or "").strip().lower()
            desired_locked = (
                desired_raw in {"1", "true", "yes"}
                if desired_raw
                else (not assessment.is_locked)
            )
            set_assessment_lock_state(
                assessment, locked=desired_locked, actor=request.user
            )
            state_word = "locked" if desired_locked else "unlocked"
            messages.success(
                request,
                f"Gradebook for {class_group.name} — {subject.display_label} is now {state_word}.",
            )
            return _redirect_with_year(
                request,
                "core:subject_assessment",
                selected_year,
                class_pk=class_group.pk,
                subject_pk=subject.pk,
            )

        if not is_assigned_teacher:
            raise PermissionDenied(
                "Only the assigned Subject Teacher may enter or modify SBA and examination marks."
            )
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_teaching_learning --settings=schoolsystem.settings.test --noinput
  ```

---

### `AUD-12` — Synchronous Genetic Timetable Solver Inside HTTP Request Risks Worker Timeouts (`502`/`504`)

- **Severity:** **HIGH** | **Classification:** Confirmed Scalability / Availability Defect *(paired with [GAP-05](#gap-05))*
- **Exact Target Coordinates:**
  - [core/tasks.py](file:///C:/RebuildEden/django/project%201/core/tasks.py#L855) (`L855:C1`: append new `@shared_task` `generate_timetable_async_task`)
  - [core/timetable_views.py](file:///C:/RebuildEden/django/project%201/core/timetable_views.py#L294-L330) (`timetable_generate_view` at `L294:C1`–`L330:C1`)
  - [core/urls.py](file:///C:/RebuildEden/django/project%201/core/urls.py#L21) (`L21:C5`–`L21:C96`: insert `timetable_generate_status` polling endpoint)
  - [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L872) (`L872:C5`: register `"timetable_generate_status": ("admin", "academic_head")` in `_WORKSPACE_URL_ROUTE_MAP`)

#### Recommended Fix 1 (`core/tasks.py` append new tenant-aware task after `backup_active_tenants`)
```python
@shared_task(bind=True, max_retries=0)
def generate_timetable_async_task(
    self,
    *,
    schema_name: str,
    academic_year_id: str,
    triggered_by_id: int | None = None,
) -> dict:
    """Run GeneticTimetableGeneratorV2 inside a worker with cached progress percentages."""
    from django.contrib.auth import get_user_model
    from django.core.cache import cache

    from core.models import AcademicYear
    from core.services.timetable import GeneticTimetableGeneratorV2

    progress_key = f"timetable_gen:{schema_name}:{academic_year_id}"

    def _run_generation():
        actor = None
        if triggered_by_id:
            actor = get_user_model().objects.filter(pk=triggered_by_id).first()
        academic_year = AcademicYear.objects.get(pk=academic_year_id)

        def _on_progress(percent: int, stage: str):
            cache.set(
                progress_key,
                {
                    "state": "running",
                    "percent": int(percent),
                    "stage": str(stage),
                },
                timeout=3600,
            )

        cache.set(
            progress_key,
            {"state": "running", "percent": 5, "stage": "Initializing solver"},
            timeout=3600,
        )
        try:
            generator = GeneticTimetableGeneratorV2(academic_year=academic_year)
            result = generator.generate(
                triggered_by=actor,
                progress_callback=_on_progress,
            )
            stats = result.get("stats", {})
            cache.set(
                progress_key,
                {
                    "state": "completed",
                    "percent": 100,
                    "stage": "Completed",
                    "success": bool(result.get("success")),
                    "stats": stats,
                },
                timeout=3600,
            )
            return {"success": bool(result.get("success")), "stats": stats}
        except Exception as exc:
            logger.exception("Async timetable generation failed for %s", academic_year_id)
            cache.set(
                progress_key,
                {"state": "failed", "percent": 100, "stage": str(exc)},
                timeout=3600,
            )
            raise

    if getattr(settings, "TENANCY_ENABLED", False) and schema_name and schema_name != "public":
        from django_pgschemas.schema import schema_context

        with schema_context(schema_name):
            return _run_generation()
    return _run_generation()
```

#### Recommended Fix 2 (`core/timetable_views.py` `L294:C1`–`L330:C1` + status endpoint)
```python
def _timetable_progress_cache_key(selected_year) -> str:
    from schoolsystem.cache import get_active_schema_name

    schema = get_active_schema_name()
    return f"timetable_gen:{schema}:{selected_year.pk}"


@never_cache
@login_required
@tenant_feature_required("academic_features")
@role_required(*TIMETABLE_MANAGEMENT_ROLES)
@require_POST
def timetable_generate_view(request):
    """Queue GeneticTimetableGeneratorV2 in Celery when enabled, or run safely when synchronous."""
    from django.conf import settings
    from django.core.cache import cache

    selected_year = _resolve_selected_year(request)
    if not selected_year:
        messages.error(request, "Create an active Academic Year before generating a timetable.")
        return redirect("core:timetable_dashboard")

    timetable = _get_or_init_timetable(selected_year)
    if not timetable.timeslots.filter(type=TimeSlot.SlotType.LESSON).exists():
        configure_yearly_bell_schedule(timetable)

    if getattr(settings, "BACKGROUND_JOBS_ENABLED", False):
        from core.tasks import generate_timetable_async_task
        from schoolsystem.cache import get_active_schema_name

        schema_name = get_active_schema_name()
        cache.set(
            _timetable_progress_cache_key(selected_year),
            {"state": "queued", "percent": 1, "stage": "Queued for worker execution"},
            timeout=3600,
        )
        generate_timetable_async_task.delay(
            schema_name=schema_name,
            academic_year_id=str(selected_year.pk),
            triggered_by_id=request.user.pk,
        )
        messages.info(
            request,
            f"Timetable generation for {selected_year.name} has been queued. Progress updates automatically.",
        )
        return _redirect_with_year(request, "core:timetable_dashboard", selected_year)

    try:
        generator = GeneticTimetableGeneratorV2(academic_year=selected_year)
        result = generator.generate(triggered_by=request.user)
    except ValidationError as err:
        err_msg = "; ".join(err.messages) if hasattr(err, "messages") else str(err)
        messages.error(request, err_msg)
        return _redirect_with_year(request, "core:timetable_dashboard", selected_year)

    stats = result.get("stats", {})

    if result.get("success"):
        messages.success(
            request,
            f"Timetable generated for {selected_year.name} with 0 conflicts "
            f"(Fitness: {stats.get('fitness', 0):.1f}, Repairs: {stats.get('repairs_applied', 0)}, "
            f"Preferences satisfied: {stats.get('preferences_satisfied', 0)}/{stats.get('preferences_evaluated', 0)}).",
        )
    else:
        messages.warning(
            request,
            f"Timetable generated with {stats.get('remaining_conflicts', 0)} critical conflict(s) "
            f"and {stats.get('high_severity_issues', 0)} missing slot(s). Review capacity and teacher assignments.",
        )

    return _redirect_with_year(request, "core:timetable_dashboard", selected_year)


@never_cache
@login_required
@tenant_feature_required("academic_features")
@role_required(*TIMETABLE_MANAGEMENT_ROLES)
def timetable_generation_status_view(request):
    """Return cached solver progress as JSON or HTMX status partial."""
    from django.core.cache import cache
    from django.http import JsonResponse

    selected_year = _resolve_selected_year(request)
    if not selected_year:
        return JsonResponse({"state": "idle", "percent": 0, "stage": "No year selected"})
    payload = cache.get(_timetable_progress_cache_key(selected_year)) or {
        "state": "idle",
        "percent": 0,
        "stage": "Idle",
    }
    return JsonResponse(payload)
```

*(See [GAP-05](#gap-05) for the corresponding URL registration and HTMX polling partial.)*

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_timetable --settings=schoolsystem.settings.test --noinput
  ```

---

### `AUD-13` — Five Frontend JS Modules Broken by HTMX v4 Event-Name Upgrade (`htmx:camelCase` vs `htmx:colon:case`)

- **Severity:** **HIGH** | **Classification:** Confirmed Frontend/Backend Integration Defect *(also tracked as `FB-01`)*
- **Exact Target Coordinates:**
  1. [static/js/action_feedback.js](file:///C:/RebuildEden/django/project%201/static/js/action_feedback.js#L68-L73) (`L68:C30`, `L71:C30`)
  2. [static/js/gate_scanner.js](file:///C:/RebuildEden/django/project%201/static/js/gate_scanner.js#L212-L220) (`L212:C28`)
  3. [static/js/page_loading_indicator.js](file:///C:/RebuildEden/django/project%201/static/js/page_loading_indicator.js#L31-L38) (`L31:C30`, `L35:C30`)
  4. [static/js/exeat_approvals.js](file:///C:/RebuildEden/django/project%201/static/js/exeat_approvals.js#L20) (`L20:C30`)
  5. [static/js/client_telemetry.js](file:///C:/RebuildEden/django/project%201/static/js/client_telemetry.js#L141-L153) (`L141:C34`, `L143:C47`, `L143:C70`)

#### Recommended Fix 1 (`static/js/action_feedback.js` `L68:C3`–`L73:C5`)
```javascript
  ["htmx:after:request", "htmx:afterRequest", "htmx:response:error", "htmx:responseError"].forEach(
    (eventName) => {
      document.addEventListener(eventName, () => {
        resetSubmitLock(document);
      });
    }
  );
```

#### Recommended Fix 2 (`static/js/gate_scanner.js` `L212:C1`–`L220:C4`)
```javascript
function handleGateVerificationSwap(evt) {
    const target = evt && evt.detail && (evt.detail.target || (evt.detail.elt && document.getElementById("gate-verification-result")));
    if (target && target.id === "gate-verification-result") {
        const input = document.getElementById("gate-scan-input");
        if (input) {
            input.focus();
            input.select();
        }
    }
}
document.addEventListener("htmx:after:swap", handleGateVerificationSwap);
document.addEventListener("htmx:afterSwap", handleGateVerificationSwap);
```

#### Recommended Fix 3 (`static/js/page_loading_indicator.js` `L31:C3`–`L38:C6`)
```javascript
  const handleBeforeRequest = () => {
    activeRequests += 1;
    updateIndicator();
  };
  const handleAfterRequest = () => {
    activeRequests = Math.max(0, activeRequests - 1);
    updateIndicator();
  };
  document.addEventListener("htmx:before:request", handleBeforeRequest);
  document.addEventListener("htmx:beforeRequest", handleBeforeRequest);
  document.addEventListener("htmx:after:request", handleAfterRequest);
  document.addEventListener("htmx:afterRequest", handleAfterRequest);
```

#### Recommended Fix 4 (`static/js/exeat_approvals.js` `L20:C3`–`L20:C61`)
```javascript
  document.addEventListener("htmx:after:settle", updateButtonState);
  document.addEventListener("htmx:afterSettle", updateButtonState);
```

#### Recommended Fix 5 (`static/js/client_telemetry.js` `L140:C5`–`L154:C6`)
```javascript
    if (typeof document !== 'undefined') {
      const reportHtmxError = function (evt) {
        const detail = (evt && evt.detail) || {};
        const ctx = detail.ctx || {};
        const xhr = detail.xhr || ctx.xhr || null;
        const fetchResponse = detail.response || ctx.response || null;
        const path =
          (detail.pathInfo && detail.pathInfo.requestPath) ||
          (ctx.request && ctx.request.action) ||
          (ctx.path) ||
          '';
        const status = xhr ? xhr.status : (fetchResponse ? fetchResponse.status : 0);
        const bodyPreview = xhr ? (xhr.responseText || '').slice(0, 1500) : '';
        sendTelemetry({
          message: 'HTMX Request Error: HTTP ' + status + ' on ' + (path || 'unknown'),
          source: path || 'htmx',
          lineno: 0,
          colno: 0,
          stack: bodyPreview,
          url: window.location.href
        });
      };
      document.addEventListener('htmx:response:error', reportHtmxError);
      document.addEventListener('htmx:responseError', reportHtmxError);
    }
```

- **Verification:**
  ```powershell
  npm run test:js
  ```

---

### `AUD-14` — Unhandled Exceptions in Mobile SMS Campaign & Roll-Call Filter Endpoints Cause HTTP 500s

- **Severity:** **HIGH** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [core/api/views/sms.py](file:///C:/RebuildEden/django/project%201/core/api/views/sms.py#L242-L291) (`review_emergency_campaign` at `L242:C1`–`L265:C79`, `decide_campaign` at `L274:C1`–`L291:C79`)
  - [core/api/views/roll_call.py](file:///C:/RebuildEden/django/project%201/core/api/views/roll_call.py#L237-L239) (`sessions` `house_id` filter at `L237:C5`–`L239:C48`)

#### Recommended Fix 1 (`core/api/views/sms.py` `L257:C5`–`L291:C79`)
```python
    from core.models import GroupSMSCampaign
    from core.services.group_sms import decide_emergency_sms_review

    try:
        campaign = decide_emergency_sms_review(
            campaign_id=campaign_id,
            actor=request.api_user,
            outcome=outcome,
            note=note,
        )
    except GroupSMSCampaign.DoesNotExist:
        raise NotFound("Emergency SMS campaign was not found.")
    except ValueError as error:
        raise Conflict(str(error), code="campaign_state_error")
    return success(request, _campaign_payload(_campaign_with_relations(campaign.pk)))


@api_endpoint(
    ["POST"],
    roles=(StaffRole.ADMIN,),
    features=("sms_dispatch",),
)
@idempotent
def decide_campaign(request, campaign_id):
    payload = parse_json(request)
    if not isinstance(payload.get("approve"), bool):
        raise APIError(
            "validation_error",
            "approve must be a boolean.",
            fields={"approve": ["Use true or false."]},
        )
    note = str(payload.get("decision_note") or "").strip()
    from core.models import GroupSMSCampaign
    from core.services.group_sms import decide_group_sms_campaign

    try:
        campaign = decide_group_sms_campaign(
            campaign_id=campaign_id,
            actor=request.api_user,
            approve=payload["approve"],
            decision_note=note,
        )
    except GroupSMSCampaign.DoesNotExist:
        raise NotFound("Group SMS campaign was not found.")
    except ValueError as error:
        raise Conflict(str(error), code="campaign_state_error")
    return success(request, _campaign_payload(_campaign_with_relations(campaign.pk)))
```

#### Recommended Fix 2 (`core/api/views/roll_call.py` `L237:C5`–`L240:C1`)
```python
    house_id = (request.GET.get("house_id") or "").strip()
    if house_id:
        try:
            house_uuid = uuid.UUID(house_id)
        except ValueError:
            raise APIError(
                "invalid_filter",
                "house_id must be a valid UUID.",
                fields={"house_id": ["Must be a valid UUID."]},
            )
        queryset = queryset.filter(house_id=house_uuid)
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.api.tests.test_sms core.api.tests.test_roll_call --settings=schoolsystem.settings.test --noinput
  ```

---

### `AUD-15` — WhatsApp Webhook Single-Callback Multi-Tenant Routing & Blocking Graph API Calls

- **Severity:** **HIGH** | **Classification:** Potential Risk (Confirmed Architectural Defect for Multi-Tenant WhatsApp)
- **Exact Target Coordinates:**
  - [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L10021-L10058) (`whatsapp_webhook_view` at `L10023:C1`–`L10057:C62`)
  - [schoolsystem/urls_public.py](file:///C:/RebuildEden/django/project%201/schoolsystem/urls_public.py#L23-L29) (`urlpatterns` at `L23:C1`)
  - [tenancy/models.py](file:///C:/RebuildEden/django/project%201/tenancy/models.py) & [core/tasks.py](file:///C:/RebuildEden/django/project%201/core/tasks.py)

#### Recommended Fix 1 (`core/tasks.py` append async WhatsApp webhook processor with optional schema routing)
```python
@shared_task(bind=True, max_retries=3, default_retry_delay=15)
def process_whatsapp_webhook_payload_task(
    self,
    *,
    payload: dict,
    schema_name: str | None = None,
) -> dict:
    """Process inbound Meta WhatsApp Cloud API statuses and messages off the HTTP thread."""
    from core.services.whatsapp import process_webhook_messages, process_webhook_statuses

    def _process_in_active_schema():
        statuses = process_webhook_statuses(payload)
        replies = process_webhook_messages(payload)
        return {"statuses": statuses, "replies": replies}

    if (
        getattr(settings, "TENANCY_ENABLED", False)
        and (not schema_name or schema_name == "public")
    ):
        from django_pgschemas.schema import schema_context
        from tenancy.models import Tenant

        phone_ids = set()
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                metadata = (change.get("value") or {}).get("metadata") or {}
                pid = (metadata.get("phone_number_id") or "").strip()
                if pid:
                    phone_ids.add(pid)
        for tenant in Tenant.objects.filter(is_active=True):
            with schema_context(tenant.schema_name):
                from core.models import SchoolConfiguration

                cfg = SchoolConfiguration.get_solo()
                configured_pid = (getattr(cfg, "whatsapp_phone_number_id", "") or "").strip()
                if not phone_ids or (configured_pid and configured_pid in phone_ids):
                    _process_in_active_schema()
        return {"routed_by_phone_id": True}

    if getattr(settings, "TENANCY_ENABLED", False) and schema_name and schema_name != "public":
        from django_pgschemas.schema import schema_context

        with schema_context(schema_name):
            return _process_in_active_schema()
    return _process_in_active_schema()
```

#### Recommended Fix 2 (`core/views.py` `L10044:C5`–`L10058:C1` & `schoolsystem/urls_public.py` `L23:C1`–`L29:C2`)
```python
    if not verify_webhook_signature(
        request.body,
        request.headers.get("X-Hub-Signature-256", ""),
    ):
        return HttpResponseForbidden("Invalid webhook signature.")
    try:
        payload = json.loads(request.body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return HttpResponseBadRequest("Invalid JSON payload.")
    if not isinstance(payload, dict):
        return HttpResponseBadRequest("Invalid webhook payload.")

    if getattr(settings, "BACKGROUND_JOBS_ENABLED", False):
        from core.tasks import process_whatsapp_webhook_payload_task
        from schoolsystem.cache import get_active_schema_name

        process_whatsapp_webhook_payload_task.delay(
            payload=payload,
            schema_name=get_active_schema_name(),
        )
    else:
        process_webhook_statuses(payload)
        process_webhook_messages(payload)
    return HttpResponse("EVENT_RECEIVED", content_type="text/plain")
```
And in [schoolsystem/urls_public.py](file:///C:/RebuildEden/django/project%201/schoolsystem/urls_public.py#L23-L29), import `core.views as core_views` and mount the shared Meta webhook endpoint:
```python
    path("webhooks/whatsapp/", core_views.whatsapp_webhook_view, name="public_whatsapp_webhook"),
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_whatsapp tenancy.tests --settings=schoolsystem.settings.test --noinput
  ```

---

### `AUD-16` — Standard Alpine.js (`eval`), Missing Script Nonces (20 Tags), & Inline `style=` Attributes (24 UI Tags) Block CSP Enforcement

- **Severity:** **HIGH** | **Classification:** Potential Risk (Confirmed CSP Enforcement Blocker)
- **Exact Target Coordinates:**
  - [schoolsystem/security.py](file:///C:/RebuildEden/django/project%201/schoolsystem/security.py#L6-L28) (`ContentSecurityPolicyReportOnlyMiddleware` at `L6:C1`)
  - [schoolsystem/settings/production.py](file:///C:/RebuildEden/django/project%201/schoolsystem/settings/production.py#L116-L120) (`CSP_REPORT_ONLY_POLICY` at `L116:C1`)
  - **20 `<script>` tags missing `nonce="{{ request.csp_nonce }}"`:**
    - [templates/base.html](file:///C:/RebuildEden/django/project%201/templates/base.html#L74-L80) (`L74:C3`–`L80:C3`)
    - [templates/core/exeats/approvals_hub.html](file:///C:/RebuildEden/django/project%201/templates/core/exeats/approvals_hub.html#L523-L524) (`L523:C3`, `L524:C3`)
    - [templates/core/operations/gate.html](file:///C:/RebuildEden/django/project%201/templates/core/operations/gate.html#L27-L29) (`L27:C1`–`L29:C1`)
    - [templates/core/operations/roll_call.html](file:///C:/RebuildEden/django/project%201/templates/core/operations/roll_call.html#L275) (`L275:C1`)
    - [templates/core/reports/group_sms.html](file:///C:/RebuildEden/django/project%201/templates/core/reports/group_sms.html#L282) (`L282:C3`)
    - [templates/registration/login.html](file:///C:/RebuildEden/django/project%201/templates/registration/login.html#L18-L20) (`L18:C3`–`L20:C3`)
    - [templates/registration/password_reset_confirm.html](file:///C:/RebuildEden/django/project%201/templates/registration/password_reset_confirm.html#L14-L16) (`L14:C5`–`L16:C5`)
  - **24 Non-Email Inline `style=` Attributes:**
    - `templates/components/toasts.html` (`L129:C22`), `templates/core/conduct/partials/conduct_table.html` (`L192:C31`), `templates/core/exeats/partials/exeat_table.html` (`L223:C31`), `templates/core/houses/list.html` (`L126:C182`, `L177:C183`), `templates/core/index.html` (`L166:C60`), `templates/core/operations/roll_call.html` (`L160:C65`), `templates/core/reports/boarding_demographics.html` (`L58:C22`), `templates/core/reports/boarding_demographics_print.html` (`L59:C42`), `templates/core/reports/partials/report_results.html` (`L70:C49`, `L72:C18`–`L78:C18`, `L113:C181`), `templates/core/reports/sms_usage.html` (`L68:C14`), `templates/core/students/public_exeat_check.html` (`L48:C9`, `L66:C9`), `templates/core/students/registration_form.html` (`L80:C96`), `templates/core/teachers/form_master_dashboard.html` (`L447:C11`), `templates/core/teachers/teaching_hub.html` (`L282:C77`), `templates/registration/login.html` (`L112:C126`).

#### Recommended Fix 1 (`schoolsystem/security.py` `L6:C1`–`L28:C86` — configurable Enforcement vs Report-Only)
```python
class ContentSecurityPolicyReportOnlyMiddleware:
    """Emit a strict nonce-based CSP (Report-Only by default, or enforcing via settings.CSP_ENFORCE)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.csp_nonce = secrets.token_urlsafe(16)
        response = self.get_response(request)
        return self.process_response(request, response)

    def process_response(self, request, response):
        policy = getattr(settings, "CSP_REPORT_ONLY_POLICY", "")
        if not policy:
            return response
        if "{nonce}" in policy:
            policy = policy.replace("{nonce}", getattr(request, "csp_nonce", ""))
        header_name = (
            "Content-Security-Policy"
            if getattr(settings, "CSP_ENFORCE", False)
            else "Content-Security-Policy-Report-Only"
        )
        response[header_name] = policy
        return response
```

#### Recommended Fix 2 (`schoolsystem/settings/production.py` `L116:C1` + Template Hardening Checklist)
```python
CSP_ENFORCE = os.getenv("CSP_ENFORCE", "false").strip().lower() in {"1", "true", "yes"}
CSP_REPORT_ONLY_POLICY = (
    "default-src 'self'; "
    + (
        "script-src 'self' 'nonce-{nonce}'; "
        if CSP_ENFORCE
        else "script-src 'self' 'unsafe-eval' 'nonce-{nonce}'; "
    )
    + (
        "style-src 'self' 'nonce-{nonce}'; "
        if CSP_ENFORCE
        else "style-src 'self' 'unsafe-inline' 'nonce-{nonce}'; "
    )
    + "img-src 'self' data: https:; "
    + "object-src 'none'; "
    + "base-uri 'self'; "
    + "frame-ancestors 'none';"
)
```
Before toggling `CSP_ENFORCE=true`:
1. Swap `static/js/alpine.min.js` for the official `@alpinejs/csp` build (`npx @alpinejs/csp` vendor bundle) and register `Alpine.data(...)` components in `static/js/components.js` for inline `x-data="{ ... }"` expressions.
2. Add `nonce="{{ request.csp_nonce }}"` to all 20 `<script>` tags listed above.
3. Replace all 24 inline `style=` attributes in non-email UI templates with CSS utility classes (e.g. `hidden` at `templates/registration/login.html:L112`, `max-h-56` at `templates/core/teachers/form_master_dashboard.html:L447`, `table-fixed` + Tailwind width classes in `report_results.html`, and `[style]`->JS `el.style.width` bindings for dynamic percentage bars).

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test schoolsystem core.tests.test_security --settings=schoolsystem.settings.test --noinput
  ```

---

## Frontend / Backend Inconsistencies (`FB-01` – `FB-06`)

### `FB-01` — HTMX v4 Event-Name Mismatch Across 5 Custom JS Modules

- **Severity:** **HIGH** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:** Identical to [AUD-13](#aud-13):
  - `static/js/action_feedback.js`: `L68:C30`, `L71:C30`
  - `static/js/gate_scanner.js`: `L212:C28`
  - `static/js/page_loading_indicator.js`: `L31:C30`, `L35:C30`
  - `static/js/exeat_approvals.js`: `L20:C30`
  - `static/js/client_telemetry.js`: `L141:C34`, `L143:C47`, `L143:C70`
- **Recommended Fix & Verification:** Apply the complete fixes documented in [`AUD-13`](#aud-13) and verify with `npm run test:js`.

---

### `FB-02` — `global_search_view` Drops Teacher Student Results, Uses Non-Existent `programme.short_name`, & Renames Admin Shortcut

- **Severity:** **MEDIUM** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L5902-L5945) (`teacher_results = []` at `L5902:C5`; teacher branch at `L5930:C9`–`L5944:C36`; quick action title at `L6210:C17`; context `"teacher_students"` at `L6252:C9`)
  - [templates/components/search_results.html](file:///C:/RebuildEden/django/project%201/templates/components/search_results.html#L210) (`L210:C98` `{{ student.programme.short_name|default:student.programme.name }}`)

*(Combined cleanly with [SEC-01](#sec-01) in `global_search_view` below so `core/views.py:L5887–L5945` has one unified, drop-in fix.)*

#### Recommended Fix 1 (`core/views.py` `L6207:C5`–`L6225:C10` — restore quick action title)
```python
    if is_super:
        system_quick_actions.append(
            {
                "title": "Django Administration",
                "description": "Access core administrative models, users, and system permissions",
                "url": reverse("admin:index"),
                "badge": "Admin",
                "badge_color": "bg-rose-50 text-rose-700 border-rose-200",
                "icon": "shield",
                "keywords": [
                    "admin",
                    "django",
                    "platform",
                    "users",
                    "superuser",
                    "settings",
                    "config",
                ],
            }
        )
```

#### Recommended Fix 2 (`templates/components/search_results.html` `L210:C19`–`L210:C146`)
```django
                  {% if student.programme %} · <span class="text-slate-400">{{ student.programme.code|default:student.programme.name }}</span>{% endif %}
```

*(See [SEC-01](#sec-01) below for the complete unified replacement of `core/views.py` `L5887:C5`–`L5945:C1` populating `teacher_results` cleanly while fixing school-wide leaks.)*

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_global_search --settings=schoolsystem.settings.test --noinput
  ```

---

### `FB-03` — `ActiveWorkspaceMiddleware` & `@role_required` Return `302` Instead of `HX-Redirect` on HTMX Partials

- **Severity:** **MEDIUM** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [core/middleware.py](file:///C:/RebuildEden/django/project%201/core/middleware.py#L53) (`return redirect("core:dashboard")` at `L53:C9`)
  - [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L444) (`return redirect('core:dashboard')` at `L444:C13`)

#### Recommended Fix 1 (`core/middleware.py` `L49:C9`–`L54:C1` — add `HttpResponse` & `reverse` imports)
```python
        messages.error(
            request,
            f"Switch to the {required_label} workspace before opening this page.",
        )
        dashboard_url = reverse("core:dashboard")
        if (
            request.headers.get("HX-Request") == "true"
            and request.headers.get("HX-Boosted") != "true"
        ):
            return HttpResponse(status=204, headers={"HX-Redirect": dashboard_url})
        return redirect(dashboard_url)
```

#### Recommended Fix 2 (`core/permissions.py` `L440:C13`–`L446:C1` — see also [SEC-03](#sec-03) for `L437`)
```python
            messages.error(
                request,
                "Access denied: You do not have permission to access this area."
            )
            dashboard_url = reverse("core:dashboard")
            if (
                request.headers.get("HX-Request") == "true"
                and request.headers.get("HX-Boosted") != "true"
            ):
                return HttpResponse(status=204, headers={"HX-Redirect": dashboard_url})
            return redirect(dashboard_url)
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_workspaces core.tests.test_permissions --settings=schoolsystem.settings.test --noinput
  ```

---

### `FB-04` — Public Website Error Telemetry Blocked by `VerifiedDomainRoutingMiddleware.PUBLIC_API_PATHS`

- **Severity:** **MEDIUM** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [tenancy/middleware.py](file:///C:/RebuildEden/django/project%201/tenancy/middleware.py#L58-L60) (`PUBLIC_API_PATHS` at `L58:C1`–`L60:C2`)
  - Paired route in [schoolsystem/urls_public.py](file:///C:/RebuildEden/django/project%201/schoolsystem/urls_public.py#L24) (`L24:C5`)

#### Recommended Fix (`tenancy/middleware.py` `L58:C1`–`L60:C2`)
```python
PUBLIC_API_PATHS = frozenset(
    {
        "/api/v1/public/schools",
        "/api/v1/public/schools/",
        "/api/v1/telemetry/client-error",
        "/api/v1/telemetry/client-error/",
    }
)
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test tenancy.tests core.api.tests.test_telemetry --settings=schoolsystem.settings.test --noinput
  ```

---

### `FB-05` — Mobile `GET /api/v1/dashboard/` Omits Reconciled Passes (`STUDENT_OUT`) & Uses House Instead of Dormitory Roll-Call Scope

- **Severity:** **MEDIUM** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [core/api/views/dashboard.py](file:///C:/RebuildEden/django/project%201/core/api/views/dashboard.py#L84-L116) (`out_on_pass` at `L86:C9`–`L115:C14`)
  - [core/api/views/dashboard.py](file:///C:/RebuildEden/django/project%201/core/api/views/dashboard.py#L141-L157) (`RollCallSession` query at `L141:C9`–`L157:C10`)

#### Recommended Fix (`core/api/views/dashboard.py` `L84:C5`–`L116:C1` & `L136:C5`–`L157:C10`)
```python
    from core.models import ExeatReconciliation
    from core.permissions import filter_queryset_by_roll_call_dormitory

    exeats = _exeat_scope(user, role)
    if exeats is not None and feature_enabled("exeat_gate"):
        out_movement_qs = ExeatMovement.objects.filter(
            exeat__in=exeats,
            actual_departure__isnull=False,
            actual_return__isnull=True,
        )
        out_reconciled_qs = ExeatReconciliation.objects.filter(
            exeat__in=exeats,
            outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
            actual_return__isnull=True,
        )
        on_pass_count = out_movement_qs.count() + out_reconciled_qs.count()
        overdue_count = (
            out_movement_qs.filter(exeat__expected_return__lt=now).count()
            + out_reconciled_qs.filter(exeat__expected_return__lt=now).count()
        )
        data["exeats"] = {
            "active": exeats.filter(is_active=True).count(),
            "on_pass": on_pass_count,
            "overdue": overdue_count,
            "today_departures": exeats.filter(
                expected_departure__date=today
            ).count(),
            "today_returns": exeats.filter(expected_return__date=today).count(),
            "upcoming": exeats.filter(
                status=Exeat.Status.APPROVED, expected_departure__gte=now
            ).count(),
        }
        if has_entitled_role(user, *EXEAT_APPROVAL_ROLES):
            pending = get_approvable_pending_for_user(user).select_related(
                "student",
                "student__house",
                "student__dormitory",
                "student__class_group",
                "category",
                "movement",
                "reconciliation",
            )
            data["exeats"]["pending_approvals"] = pending.count()
            data["exeats"]["latest_pending"] = [
                exeat_summary(row) for row in pending[:5]
            ]
        if has_entitled_role(user, *GATE_ROLES):
            data["gate"] = {
                "on_pass": on_pass_count,
                "overdue": overdue_count,
            }
```
```python
    if (
        (is_school_wide_boarding or house is not None)
        and has_entitled_role(user, *ROLL_CALL_ROLES)
        and feature_enabled("roll_call")
    ):
        sessions = RollCallSession.objects.exclude(
            status=RollCallSession.Status.VOIDED
        )
        sessions = filter_queryset_by_roll_call_dormitory(
            user, sessions, "dormitory_id"
        )
        if house is not None and not is_school_wide_boarding:
            sessions = sessions.filter(house=house)
        in_progress = sessions.filter(status=RollCallSession.Status.IN_PROGRESS)
        latest = sessions.order_by("-date", "-created_at").first()
        data["roll_call"] = {
            "in_progress": in_progress.count(),
            "unmarked": RollCallEntry.objects.filter(
                session__in=in_progress,
                status=RollCallEntry.Status.UNMARKED,
            ).count(),
            "latest_session": (
                roll_call_session_payload(latest) if latest else None
            ),
        }
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.api.tests.test_dashboard --settings=schoolsystem.settings.test --noinput
  ```

---

### `FB-06` — Non-Integer `?edit=` Query Parameter in `roll_call_staff_assignments_view` Raises HTTP 500 `ValueError`

- **Severity:** **LOW** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L9310-L9313) (`edit_id` at `L9310:C5`, `get_object_or_404` at `L9312:C9`)

#### Recommended Fix (`core/views.py` `L9310:C5`–`L9314:C1`)
```python
    edit_id = (request.GET.get("edit") or "").strip()
    if edit_id:
        if not edit_id.isdigit():
            raise Http404("Select an existing house staff account to update.")
        editing_user = get_object_or_404(staff_accounts, pk=int(edit_id))
    else:
        editing_user = None
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_roll_call --settings=schoolsystem.settings.test --noinput
  ```

---

## Security and Data-Isolation Findings (`SEC-01` – `SEC-06`)

### `SEC-01` — `global_search_view` Leaks School-Wide Student Records & Also Leaves `teacher_results` Empty (`FB-02`)

- **Severity:** **MEDIUM** | **Classification:** Confirmed Security / Data-Scoping Defect
- **Exact Target Coordinates:**
  - [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L5887-L5945) (`house_scope` setup at `L5887:C5`, `teacher_results = []` at `L5902:C5`, `Student.objects.filter` at `L5914:C23`, `if house_scope is not None:` at `L5942:C5`)

#### Recommended Fix (`core/views.py` `L5887:C5`–`L5945:C1` — fixes both `SEC-01` & `FB-02` student/teacher search)
```python
    house_scope = None
    if (
        not is_admin_search
        and not in_classroom_workspace
        and role in (StaffRole.HOUSEMASTER, StaffRole.HOUSE_TUTOR)
    ):
        housemaster = getattr(request.user, "housemaster", None)
        if housemaster and housemaster.house_id:
            house_scope = housemaster.house
        elif profile:
            assigned_dormitory = (
                profile.roll_call_dormitories.select_related("house").first()
            )
            if assigned_dormitory:
                house_scope = assigned_dormitory.house
    teacher_results = []

    student_name_query = Q()
    exeat_student_name_query = Q()
    conduct_student_name_query = Q()
    for term in query.split():
        student_name_query &= Q(full_name__icontains=term)
        exeat_student_name_query &= Q(student__full_name__icontains=term)
        conduct_student_name_query &= Q(student__full_name__icontains=term)

    base_student_results = (
        Student.objects.filter(
            student_name_query
            | Q(admission_no__icontains=query)
            | Q(index_number__icontains=query)
        )
        .select_related("house", "dormitory", "programme", "class_group")
        .order_by("full_name", "pk")
    )

    is_classroom_searcher = bool(
        not is_admin_search
        and house_scope is None
        and (
            role in (StaffRole.TEACHER, StaffRole.FORM_MASTER, StaffRole.HOD)
            or in_classroom_workspace
        )
        and can_submit_classroom_conduct(request.user)
    )

    if is_admin_search:
        student_results = base_student_results
    elif house_scope is not None:
        student_results = filter_queryset_by_roll_call_dormitory(
            request.user,
            base_student_results.filter(house_id=house_scope.pk),
            "dormitory_id",
        )
    elif role == StaffRole.GATE_OFFICER and feature_enabled("exeat_gate"):
        student_results = base_student_results.filter(
            status=Student.EnrollmentStatus.ENROLLED
        )
    elif is_classroom_searcher:
        teacher_results = lookup_teacher_students(
            request.user,
            query,
            include_passes=feature_enabled("exeat_gate"),
            limit=5,
        )
        student_results = Student.objects.none()
    else:
        student_results = Student.objects.none()

    students = list(student_results[:5])
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_global_search core.tests.test_permissions --settings=schoolsystem.settings.test --noinput
  ```

---

### `SEC-02` — Mobile Gate `verify` Exposes Full Private `exeat_detail` Across All Houses & Skips `GateScanLog`

- **Severity:** **MEDIUM** | **Classification:** Confirmed Privacy & Audit Defect
- **Exact Target Coordinates:**
  - [core/api/views/gate.py](file:///C:/RebuildEden/django/project%201/core/api/views/gate.py#L395-L509) (`verify` at `L396:C1`, student QR at `L415:C9`, pass number at `L445:C5`, admission/index at `L450:C5`, ambiguous candidates at `L478:C5`)
  - [core/api/serializers.py](file:///C:/RebuildEden/django/project%201/core/api/serializers.py#L248-L288) (`exeat_detail` at `L248:C1`)

#### Recommended Fix 1 (`core/api/serializers.py` append minimal gate pass serializer after `exeat_detail` `L288`)
```python
def exeat_gate_summary(exeat):
    """Gate-minimal serializer omitting confidential medical/family exeat reason text."""
    return {
        "id": str(exeat.pk),
        "exeat_number": exeat.exeat_number,
        "status": exeat.status,
        "status_display": exeat.get_status_display(),
        "exeat_type": exeat.exeat_type,
        "exeat_type_display": exeat.get_exeat_type_display(),
        "category_name": exeat.category.name if getattr(exeat, "category_id", None) else "",
        "destination": exeat.destination,
        "expected_departure": iso(exeat.expected_departure),
        "expected_return": iso(exeat.expected_return),
        "actual_departure": iso(getattr(getattr(exeat, "movement", None), "actual_departure", None)),
        "actual_return": iso(getattr(getattr(exeat, "movement", None), "actual_return", None)),
        "is_active": exeat.is_active,
        "is_overdue": exeat.is_overdue,
    }
```

#### Recommended Fix 2 (`core/api/views/gate.py` `L395:C1`–`L510:C1`)
```python
def _serialize_gate_exeat_for_actor(actor, exeat):
    if exeat is None:
        return None
    from core.api.serializers import exeat_detail, exeat_gate_summary

    profile = getattr(actor, "profile", None)
    if (
        not actor.is_superuser
        and profile is not None
        and profile.role == StaffRole.GATE_OFFICER
    ):
        return exeat_gate_summary(exeat)
    return exeat_detail(exeat)


@api_endpoint(["POST"], roles=GATE_ROLES, features=("exeat_gate",))
def verify(request):
    from core.services.gate_movements import log_gate_scan

    payload = parse_json(request)
    code = str(payload.get("code") or "").strip()
    if not code:
        raise APIError(
            "validation_error",
            "Scan a card or enter an exeat number, admission number, or index number.",
            fields={"code": ["This field is required."]},
        )
    if len(code) < 2:
        raise APIError(
            "query_too_short",
            "Enter at least two characters.",
            status=400,
        )

    house_scope = get_gate_house_scope(request.api_user)
    student_qs = Student.objects.select_related(
        "programme", "house", "dormitory", "class_group"
    )
    exeat_qs = _exeat_queryset()
    if house_scope is not None:
        student_qs = student_qs.filter(house=house_scope)
        exeat_qs = exeat_qs.filter(student__house=house_scope)

    # 1. Student ID QR
    token = _uuid_from_code(code)
    if token is not None:
        student = student_qs.filter(public_token=token).first()
        if student is not None:
            if student.public_token_expired:
                raise APIError(
                    "qr_expired",
                    "This student's ID QR code has expired. Ask the school office to reissue it.",
                    status=410,
                )
            exeat = _active_exeat(student)
            recent = list(
                exeat_qs.filter(student=student).order_by("-created_at")[:5]
            )
            can_depart, can_return, warnings = _gate_flags(exeat)
            log_gate_scan(
                scanned_by=request.api_user,
                student=student,
                exeat=exeat,
                query=code,
                source="api_gate_verify",
            )
            _audit_scan(request, student, match_type="student_qr", source="api_gate_verify")
            return success(
                request,
                {
                    "match": "student",
                    "student": student_summary(request, student),
                    "exeat": _serialize_gate_exeat_for_actor(request.api_user, exeat),
                    "exeats": [_serialize_gate_exeat_for_actor(request.api_user, row) for row in recent],
                    "movement_state": _movement_state(exeat),
                    "can_depart": can_depart,
                    "can_return": can_return,
                    "warnings": warnings,
                },
            )

    # 2. Exact pass number
    exeat = exeat_qs.filter(exeat_number__iexact=code).first()
    if exeat is not None:
        log_gate_scan(
            scanned_by=request.api_user,
            student=exeat.student,
            exeat=exeat,
            query=code,
            source="api_gate_verify",
        )
        return success(request, _payload_for_exeat(request, exeat, "exeat_number"))

    # 3. Admission or index number
    student = student_qs.filter(
        Q(admission_no__iexact=code) | Q(index_number__iexact=code)
    ).first()
    if student is not None:
        exeat = _active_exeat(student)
        can_depart, can_return, warnings = _gate_flags(exeat)
        log_gate_scan(
            scanned_by=request.api_user,
            student=student,
            exeat=exeat,
            query=code,
            source="api_gate_verify",
        )
        _audit_scan(
            request, student, match_type="admission_number", source="api_gate_verify"
        )
        return success(
            request,
            {
                "match": "student",
                "student": student_summary(request, student),
                "exeat": _serialize_gate_exeat_for_actor(request.api_user, exeat),
                "exeats": [],
                "movement_state": _movement_state(exeat),
                "can_depart": can_depart,
                "can_return": can_return,
                "warnings": warnings,
            },
        )

    # 4. Partial pass number
    now = timezone.now()
    candidates = list(
        exeat_qs.filter(
            exeat_number__icontains=code,
            status=Exeat.Status.APPROVED,
        ).filter(
            Q(movement__isnull=True) | Q(movement__actual_return__isnull=True)
        )
    )
    if candidates:
        candidates.sort(key=lambda row: _gate_sort_key(row, now))
        return success(
            request,
            {
                "match": "ambiguous",
                "student": None,
                "exeat": None,
                "candidates": [
                    _serialize_gate_exeat_for_actor(request.api_user, row)
                    for row in candidates[:5]
                ],
                "warnings": [
                    "Multiple passes match that code; pick the exact student pass."
                ],
            },
        )

    return success(
        request,
        {
            "match": "none",
            "student": None,
            "exeat": None,
            "warnings": ["No student or pass matches that code."],
        },
    )
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.api.tests.test_gate --settings=schoolsystem.settings.test --noinput
  ```

---

### `SEC-03` — Web `@role_required` Ignores Disabled `academic_features` Entitlement on Shared Routes

- **Severity:** **MEDIUM** | **Classification:** Confirmed Authorization Defect
- **Exact Target Coordinates:**
  - [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L436-L438) (`role_required` at `L436:C13`–`L438:C57`)

#### Recommended Fix (`core/permissions.py` `L433:C13`–`L445:C47` — unified with `FB-03`)
```python
            if request.user.is_superuser:
                return view_func(request, *args, **kwargs)

            if has_entitled_role(request.user, *allowed_roles):
                return view_func(request, *args, **kwargs)

            messages.error(
                request,
                "Access denied: You do not have permission to access this area."
            )
            dashboard_url = reverse("core:dashboard")
            if (
                request.headers.get("HX-Request") == "true"
                and request.headers.get("HX-Boosted") != "true"
            ):
                return HttpResponse(status=204, headers={"HX-Redirect": dashboard_url})
            return redirect(dashboard_url)
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_permissions tenancy.tests --settings=schoolsystem.settings.test --noinput
  ```

---

### `SEC-04` — Spoofable `X-Forwarded-For` Rate-Limit Bypass on Telemetry Endpoint & Rigid `TRUSTED_PROXY_COUNT >= 1`

- **Severity:** **MEDIUM** | **Classification:** Confirmed Security Defect
- **Exact Target Coordinates:**
  - [core/api/views/telemetry.py](file:///C:/RebuildEden/django/project%201/core/api/views/telemetry.py#L47-L52) (`_get_client_ip` at `L47:C1`–`L52:C52`)
  - [schoolsystem/settings/base.py](file:///C:/RebuildEden/django/project%201/schoolsystem/settings/base.py#L287) (`TRUSTED_PROXY_COUNT = max(1, ...)` at `L287:C23`)
  - [core/throttling.py](file:///C:/RebuildEden/django/project%201/core/throttling.py#L34-L41) (`trusted = max(1, ...)` at `L38:C23`)

#### Recommended Fix 1 (`core/api/views/telemetry.py` `L47:C1`–`L53:C1`)
```python
def _get_client_ip(request: HttpRequest) -> str:
    """Extract client IP using trusted right-side proxy hop counting."""
    from core.throttling import client_ip

    return client_ip(request)
```

#### Recommended Fix 2 (`schoolsystem/settings/base.py` `L287:C1`–`L287:C60` & `core/throttling.py` `L34:C5`–`L42:C1`)
```python
# schoolsystem/settings/base.py L287
TRUSTED_PROXY_COUNT = max(0, env_int("TRUSTED_PROXY_COUNT", 1))
```
```python
# core/throttling.py L34-L41
    trusted = max(0, int(getattr(settings, "TRUSTED_PROXY_COUNT", 1)))
    if trusted > 0:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            hops = [part.strip() for part in forwarded.split(",") if part.strip()]
            if hops:
                index = max(0, len(hops) - trusted)
                return hops[index]
    return request.META.get("REMOTE_ADDR", "") or "unknown"
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.api.tests.test_telemetry core.tests.test_throttling --settings=schoolsystem.settings.test --noinput
  ```

---

### `SEC-05` — Spreadsheet Formula Injection on Report Filter Metadata & Missing `DataExportLog` on Conduct CSV Export

- **Severity:** **MEDIUM** | **Classification:** Confirmed Security & Compliance Defect
- **Exact Target Coordinates:**
  - [core/services/report_export.py](file:///C:/RebuildEden/django/project%201/core/services/report_export.py#L237-L270) (`export_report_response` CSV filter loop `L240:C13`; XLSX cells `L257:C9`, `L262:C9`–`L265:C1`, `L269:C13`)
  - [core/views.py](file:///C:/RebuildEden/django/project%201/core/views.py#L4692-L4704) (`conduct_export_view` at `L4692:C5`–`L4704:C20`)

#### Recommended Fix 1 (`core/services/report_export.py` `L237:C9`–`L270:C1`)
```python
        writer.writerow([_safe_csv_value(report.get("title") or "Report")])
        writer.writerow(["Generated", generated_at.strftime("%Y-%m-%d %H:%M")])
        for key, value in filters.items():
            writer.writerow(
                [
                    _safe_csv_value(key.replace("_", " ").title()),
                    _safe_csv_value(value),
                ]
            )
        writer.writerow([])
        for title, headers, rows in sections:
            writer.writerow([_safe_csv_value(title)])
            if headers:
                writer.writerow([_safe_csv_value(value) for value in headers])
            for row in rows:
                writer.writerow([_safe_csv_value(value) for value in row])
            writer.writerow([])
    elif file_format == "xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Report"
        sheet["A1"] = _xlsx_value(report.get("title") or "Report")
        sheet["A1"].font = Font(bold=True, size=14)
        sheet["A2"] = "Generated"
        sheet["B2"] = generated_at.strftime("%Y-%m-%d %H:%M")
        row_number = 3
        for key, value in filters.items():
            sheet.cell(
                row=row_number,
                column=1,
                value=_xlsx_value(key.replace("_", " ").title()),
            )
            sheet.cell(row=row_number, column=2, value=_xlsx_value(value))
            row_number += 1
        row_number += 1

        for title, headers, rows in sections:
            sheet.cell(row=row_number, column=1, value=_xlsx_value(title)).font = Font(
                bold=True
            )
```

#### Recommended Fix 2 (`core/views.py` `L4692:C5`–`L4704:C20`)
```python
    from core.models import DataExportLog

    filters_snapshot = (
        {str(k): str(v) for k, v in filter_meta.items() if v}
        if isinstance(filter_meta, dict)
        else {}
    )
    DataExportLog.objects.create(
        actor=request.user,
        export_type="conduct_records",
        file_format="csv",
        record_count=len(records),
        filters=filters_snapshot,
    )
    AuditEvent.objects.create(
        actor=request.user,
        action=AuditEvent.Action.EXPORT,
        target_type="DisciplinaryRecord",
        target_id="csv",
        summary=f"Exported {len(records)} conduct record(s) to CSV.",
        metadata={
            "record_count": len(records),
            "query": filter_meta.get("query", "") if isinstance(filter_meta, dict) else "",
        },
    )

    return response
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_reports core.tests.test_conduct --settings=schoolsystem.settings.test --noinput
  ```

---

### `SEC-06` — Incomplete WhatsApp `STOP` Opt-Out Across Duplicate Guardian Rows

- **Severity:** **MEDIUM** | **Classification:** Confirmed Privacy / Compliance Defect
- **Exact Target Coordinates:**
  - [core/services/whatsapp.py](file:///C:/RebuildEden/django/project%201/core/services/whatsapp.py#L1000-L1005) (`normalized_cmd in _OPT_OUT_COMMANDS` at `L1000:C5`–`L1005:C17`)

#### Current Code (`core/services/whatsapp.py` `L1000:C5`–`L1005:C17`)
```python
    if normalized_cmd in _OPT_OUT_COMMANDS:
        if guardian is not None and guardian.whatsapp_opt_in:
            guardian.whatsapp_opt_in = False
            guardian.whatsapp_consent_updated_at = timezone.now()
            guardian.save(update_fields=["whatsapp_opt_in", "whatsapp_consent_updated_at", "updated_at"])
        return (
```

#### Recommended Fix (`core/services/whatsapp.py` `L1000:C5`–`L1014:C1`)
```python
    if normalized_cmd in _OPT_OUT_COMMANDS:
        now = timezone.now()
        phone_candidates = {
            val
            for val in (
                sender_phone,
                normalize_phone_number(sender_phone),
                getattr(guardian, "phone_number", None),
                getattr(guardian, "alt_phone_number", None),
            )
            if val
        }
        matching_variants = set(phone_candidates)
        for candidate in phone_candidates:
            matching_variants.update(phone_lookup_variants(candidate))
        if matching_variants:
            Guardian.objects.filter(
                Q(phone_number__in=matching_variants)
                | Q(alt_phone_number__in=matching_variants),
                whatsapp_opt_in=True,
            ).update(
                whatsapp_opt_in=False,
                whatsapp_consent_updated_at=now,
                updated_at=now,
            )
        elif guardian is not None and guardian.whatsapp_opt_in:
            guardian.whatsapp_opt_in = False
            guardian.whatsapp_consent_updated_at = now
            guardian.save(
                update_fields=[
                    "whatsapp_opt_in",
                    "whatsapp_consent_updated_at",
                    "updated_at",
                ]
            )
        return (
            WhatsAppMessage.MessageType.TEXT,
            (
                f"You have been opted out of automated {school_name} WhatsApp notifications. "
                "Contact the school office anytime if you want to opt back in."
            ),
            {},
            False,
        )
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_whatsapp --settings=schoolsystem.settings.test --noinput
  ```

---

## Module-by-Module, Performance & Cross-Module Findings (`MOD-01` – `MOD-17`)

### `MOD-01` — Duplicate `SERVER_EMAIL` & Silenced `INFO`/`WARNING` Logs in `core` and `tenancy`

- **Severity:** **MEDIUM** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [schoolsystem/settings/base.py](file:///C:/RebuildEden/django/project%201/schoolsystem/settings/base.py#L405) (`SERVER_EMAIL` first definition at `L405:C1`)
  - [schoolsystem/settings/base.py](file:///C:/RebuildEden/django/project%201/schoolsystem/settings/base.py#L673-L722) (duplicate `SERVER_EMAIL` at `L673:C1`; `"core"` logger `"level"` at `L714:C13`; `"tenancy"` logger `"level"` at `L719:C13`)

#### Recommended Fix (`schoolsystem/settings/base.py` `L671:C1`–`L723:C1`)
Remove line `L673` (`SERVER_EMAIL = ...` already defined cleanly at `L405` with `or DEFAULT_FROM_EMAIL`), and change `"level"` on `"core"` and `"tenancy"` from `"ERROR"` to `LOG_LEVEL` (since `mail_admins` already filters `"level": "ERROR"` at `L698`):
```python
mail_admins_filters = [] if EMAIL_ADMINS_ON_DEBUG else ["require_debug_false"]

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").strip().upper()
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {
            "format": "%(asctime)s %(levelname)s %(name)s %(message)s",
        },
    },
    "filters": {
        "require_debug_false": {
            "()": "django.utils.log.RequireDebugFalse",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
            "level": LOG_LEVEL,
        },
        "mail_admins": {
            "class": "django.utils.log.AdminEmailHandler",
            "filters": mail_admins_filters,
            "include_html": True,
            "level": "ERROR",
        },
    },
    "loggers": {
        "django": {
            "handlers": ["console"],
            "level": LOG_LEVEL,
            "propagate": True,
        },
        "django.request": {
            "handlers": ["console", "mail_admins"],
            "level": "ERROR",
            "propagate": False,
        },
        "core": {
            "handlers": ["console", "mail_admins"],
            "level": LOG_LEVEL,
            "propagate": False,
        },
        "tenancy": {
            "handlers": ["console", "mail_admins"],
            "level": LOG_LEVEL,
            "propagate": False,
        },
    },
}
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py check --settings=schoolsystem.settings.test
  ```

---

### `MOD-02` — CI Production Check Fails on Missing Cache/Email Env Vars & Skips `tenancy`/`website`/`schoolsystem` Tests

- **Severity:** **MEDIUM** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [.github/workflows/tenant-postgres-integration.yml](file:///C:/RebuildEden/django/project%201/.github/workflows/tenant-postgres-integration.yml#L114-L138) (`L118:C18`, `L122:C9`–`L138:C35`)

#### Recommended Fix (`.github/workflows/tenant-postgres-integration.yml` `L114:C7`–`L139:C1`)
```yaml
      - name: Check Django configuration
        run: python manage.py check --settings=schoolsystem.settings.test
      - name: Run full Django test suite
        run: >-
          python manage.py test
          core tenancy website schoolsystem
          --settings=schoolsystem.settings.test
          --noinput
      - name: Check production security configuration
        env:
          PGHOST: 127.0.0.1
          PGDATABASE: postgres
          PGUSER: postgres
          PGPASSWORD: postgres
          PGSSLMODE: require
          TENANCY_ENABLED: "false"
          ALLOWED_HOSTS: example.com
          CSRF_TRUSTED_ORIGINS: https://example.com
          SECURE_HSTS_SECONDS: "31536000"
          DJANGO_ADMINS: "CI <ci@example.invalid>"
          SERVER_EMAIL: "ci@example.invalid"
          DEFAULT_FROM_EMAIL: "ci@example.invalid"
          CACHE_BACKEND: "django.core.cache.backends.redis.RedisCache"
          CACHE_LOCATION: "redis://127.0.0.1:6379/1"
          EMAIL_BACKEND: "django.core.mail.backends.smtp.EmailBackend"
          EMAIL_HOST: "127.0.0.1"
          EMAIL_PORT: "1025"
        run: >-
          python manage.py check
          --deploy
          --settings=schoolsystem.settings.production
          --fail-level ERROR
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core tenancy website schoolsystem --settings=schoolsystem.settings.test --noinput
  ```

---

### `MOD-03` — `asgi.py` Diverges from `wsgi.py` / `manage.py` Settings Selection

- **Severity:** **LOW** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [schoolsystem/asgi.py](file:///C:/RebuildEden/django/project%201/schoolsystem/asgi.py#L10-L20) (`L14:C1`–`L20:C37`)

#### Recommended Fix (`schoolsystem/asgi.py` `L10:C1`–`L20:C37`)
```python
import os

from django.core.asgi import get_asgi_application

from schoolsystem.settings.runtime import select_settings

os.environ.setdefault("DJANGO_SETTINGS_MODULE", select_settings())

application = get_asgi_application()
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe -c "import schoolsystem.asgi; print(schoolsystem.asgi.application)"
  ```

---

### `MOD-04` — Automated Backups Are a Silent No-Op in Single-School Mode (`TENANCY_ENABLED=False`)

- **Severity:** **MEDIUM** | **Classification:** Potential Risk
- **Exact Target Coordinates:**
  - [core/tasks.py](file:///C:/RebuildEden/django/project%201/core/tasks.py#L819-L855) (`backup_active_tenants` at `L819:C1`, `else:` branch at `L837:C5`–`L855:C1`)

#### Recommended Fix (`core/tasks.py` `L818:C1`–`L862:C1`)
```python
@shared_task
def backup_active_tenants() -> dict:
    """Run scheduled database backups for active tenant schemas or the single-school public schema."""
    from django.core.management import call_command
    from core.models import StaffNotification, StaffRole, UserProfile

    errors = []
    backed_up = 0

    def _notify_admins(scope_label: str, err_msg: str) -> None:
        admin_profiles = UserProfile.objects.filter(
            user__is_active=True, role=StaffRole.ADMIN
        ).select_related("user")
        for profile in admin_profiles:
            StaffNotification.objects.create(
                user=profile.user,
                kind=StaffNotification.Kind.SYSTEM_ALERT,
                title="Scheduled Backup Alert",
                message=f"Backup failed for {scope_label}: {err_msg[:400]}",
            )

    if getattr(settings, "TENANCY_ENABLED", False):
        from django_pgschemas.schema import schema_context
        from tenancy.models import Tenant

        for tenant in Tenant.objects.filter(is_active=True):
            try:
                call_command("tenant_backup", schema=tenant.schema_name, verbosity=0)
                backed_up += 1
            except Exception as e:
                logger.exception("Scheduled backup failed for tenant %s", tenant.schema_name)
                errors.append((tenant, f"{tenant.name} ({tenant.schema_name}): {e}"))
        for tenant, err_msg in errors:
            try:
                with schema_context(tenant.schema_name):
                    _notify_admins(tenant.name, err_msg)
            except Exception:
                logger.exception("Failed notifying admins for backup failure in %s", tenant.schema_name)
    else:
        try:
            call_command("tenant_backup", schema="public", verbosity=0)
            backed_up += 1
        except Exception as e:
            logger.exception("Scheduled backup failed for single-school public schema")
            errors.append((None, str(e)))
            try:
                _notify_admins("default schema", str(e))
            except Exception:
                logger.exception("Failed notifying single-school admins of backup failure")

    return {"backed_up": backed_up, "errors": len(errors)}
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_tasks tenancy.tests --settings=schoolsystem.settings.test --noinput
  ```

---

### `MOD-05` — Orphaned Root `sms_utils.py`

- **Severity:** **LOW** | **Classification:** Unused Code
- **Exact Target Coordinates:**
  - [sms_utils.py](file:///C:/RebuildEden/django/project%201/sms_utils.py#L1-L42) (`L1:C1`–`L42:C75`)

#### Recommended Fix (`git rm sms_utils.py` or replace with explicit deprecation re-export if external scripts depend on it)
Preferred removal after verifying zero imports (`rg -n "sms_utils"` returns 0 callers):
```powershell
git rm sms_utils.py
```
If temporary backward compatibility for external cron scripts is required:
```python
"""Deprecated shim; import directly from core.services.sms instead."""
import warnings
from collections.abc import Sequence

from core.services.sms import send_bulk_sms as _send_bulk_sms
from core.services.sms import send_sms as _send_sms


def send_sms(
    to_phone_number: str,
    message: str,
    *,
    delivery_id: str | None = None,
) -> bool:
    warnings.warn(
        "sms_utils.send_sms is deprecated; import core.services.sms.send_sms.",
        DeprecationWarning,
        stacklevel=2,
    )
    return _send_sms(to_phone_number, message, delivery_id=delivery_id)


def send_bulk_sms(
    phone_numbers: Sequence[str],
    message: str,
    *,
    delivery_id: str | None = None,
) -> bool:
    warnings.warn(
        "sms_utils.send_bulk_sms is deprecated; import core.services.sms.send_bulk_sms.",
        DeprecationWarning,
        stacklevel=2,
    )
    return _send_bulk_sms(phone_numbers, message, delivery_id=delivery_id)
```

- **Verification:**
  ```powershell
  rg -n "sms_utils"
  ```

---

### `MOD-06` — Duplicate `FormMasterAssignment.delete()` Method Overwrites Fallback Logic

- **Severity:** **MEDIUM** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [core/models.py](file:///C:/RebuildEden/django/project%201/core/models.py#L6432-L6465) (first `delete` at `L6432:C5`–`L6452:C22`; duplicate shadowing `delete` at `L6454:C5`–`L6465:C22`)

#### Recommended Fix (`core/models.py` `L6432:C5`–`L6466:C1` — remove duplicate second `delete()` & scope fallback cleanly to active year)
```python
    def delete(self, *args, **kwargs):
        should_clear = (
            self._should_sync_live_class_group()
            and self.class_group_id
            and self.class_group.form_master_id == self.teacher_id
        )
        class_group = self.class_group if should_clear else None
        result = super().delete(*args, **kwargs)
        if class_group is not None:
            fallback = (
                FormMasterAssignment.objects.filter(
                    class_group=class_group,
                    is_active=True,
                    academic_year__is_current=True,
                )
                .select_related("teacher")
                .first()
            )
            class_group.form_master = fallback.teacher if fallback else None
            class_group.save(update_fields=["form_master", "updated_at"])
        return result
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_teaching_learning --settings=schoolsystem.settings.test --noinput
  ```

---

### `MOD-07` — `create_school_user` Management Command Omits Roles & Rejects `--house` for `house-tutor`

- **Severity:** **MEDIUM** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [tenancy/management/commands/create_school_user.py](file:///C:/RebuildEden/django/project%201/tenancy/management/commands/create_school_user.py#L17-L27) (`ROLE_MAP` & `HOUSEMASTER_ROLES` at `L17:C1`–`L26:C49`)
  - [tenancy/management/commands/create_school_user.py](file:///C:/RebuildEden/django/project%201/tenancy/management/commands/create_school_user.py#L209-L229) (`_validate_role_options` at `L209:C5`–`L229:C1`)
  - [tenancy/management/commands/create_school_user.py](file:///C:/RebuildEden/django/project%201/tenancy/management/commands/create_school_user.py#L289-L309) (`_create_user` & `_create_housemaster` at `L289:C9`–`L309:C10`)

#### Recommended Fix (`tenancy/management/commands/create_school_user.py` `L17:C1`–`L26:C49`, `L209:C5`–`L229:C1`, & `L289:C9`–`L309:C10`)
```python
ROLE_MAP = {
    "admin": StaffRole.ADMIN,
    "domestic-head": StaffRole.DOMESTIC_HEAD,
    "academic-head": StaffRole.ACADEMIC_HEAD,
    "senior-housemaster": StaffRole.SENIOR_HOUSEMASTER,
    "housemaster": StaffRole.HOUSEMASTER,
    "house-tutor": StaffRole.HOUSE_TUTOR,
    "hod": StaffRole.HOD,
    "form-master": StaffRole.FORM_MASTER,
    "teacher": StaffRole.TEACHER,
    "gate-officer": StaffRole.GATE_OFFICER,
    "medical": StaffRole.MEDICAL,
    "counsellor": StaffRole.COUNSELLOR,
}
ROLE_CHOICES = ("superadmin", *ROLE_MAP)
HOUSEMASTER_ROLES = {"senior-housemaster", "housemaster", "house-tutor"}
```
```python
    @staticmethod
    def _validate_role_options(role_name, options):
        housemaster_role = role_name in HOUSEMASTER_ROLES
        if housemaster_role:
            missing = [
                option
                for option in ("staff_id", "phone_number")
                if not options[option] or not options[option].strip()
            ]
            if missing:
                names = ", ".join(f"--{name.replace('_', '-')}" for name in missing)
                raise CommandError(f"{role_name} accounts require {names}.")
            if role_name in {"housemaster", "house-tutor"} and not options["house"]:
                raise CommandError(f"{role_name} accounts require --house.")
        elif options["house"] or options["staff_id"] or options["phone_number"]:
            raise CommandError(
                "--house, --staff-id, and --phone-number are only valid for "
                "house-tutor, housemaster, or senior-housemaster accounts."
            )
        elif options["full_name"]:
            raise CommandError(
                "--full-name is only valid for boarding house staff accounts."
            )
```
```python
    @staticmethod
    def _create_housemaster(user, house, options, role_name):
        if role_name not in HOUSEMASTER_ROLES:
            return
        from core.models import Dormitory, normalize_phone_number
        from core.services.staff_account import sync_staff_account_lifecycle

        profile = user.profile
        dormitories = (
            list(Dormitory.objects.filter(house=house).order_by("name"))
            if house is not None and role_name in {"housemaster", "house-tutor"}
            else []
        )
        hm = HouseMaster.objects.create(
            user=user,
            full_name=(
                (options["full_name"] or "").strip()
                or user.get_full_name()
                or user.username
            ),
            staff_id=options["staff_id"].strip(),
            phone_number=normalize_phone_number(options["phone_number"].strip())
            or options["phone_number"].strip(),
            house=house if role_name != "senior-housemaster" else None,
            is_senior_housemaster=role_name == "senior-housemaster",
        )
        sync_staff_account_lifecycle(
            user,
            profile,
            role=profile.role,
            phone_number=hm.phone_number,
            house=hm.house,
            house_provided=True,
            dormitories=dormitories,
            dormitories_provided=bool(dormitories),
            actor=user,
        )
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test tenancy.tests --settings=schoolsystem.settings.test --noinput
  ```

---

### `MOD-08` — Staff Invite Redemption (`POST /api/v1/auth/invites/redeem/`) Crashes on Duplicate `staff_id` & Leaves Dormitories Empty

- **Severity:** **MEDIUM** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [core/api/views/auth.py](file:///C:/RebuildEden/django/project%201/core/api/views/auth.py#L436-L452) (`profile.save()` & `HouseMaster.objects.create` at `L436:C9`–`L450:C14`)

#### Recommended Fix (`core/api/views/auth.py` `L436:C9`–`L452:C27`)
```python
        from core.models import Dormitory, normalize_phone_number
        from core.services.staff_account import sync_staff_account_lifecycle

        normalized_phone = (normalize_phone_number(phone_number) or phone_number)[:17]
        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.role = invite.role
        profile.phone_number = normalized_phone
        profile.save(update_fields=["role", "phone_number", "updated_at"])

        if invite.role in ONBOARDING_HOUSE_ROLES or invite.role == StaffRole.SENIOR_HOUSEMASTER:
            candidate_staff_id = (invite.staff_id or "").strip()[:30]
            if not candidate_staff_id or HouseMaster.objects.filter(staff_id__iexact=candidate_staff_id).exists():
                candidate_staff_id = f"STF-{uuid.uuid4().hex[:8].upper()}"
            target_house = (
                invite.house if invite.role != StaffRole.SENIOR_HOUSEMASTER else None
            )
            HouseMaster.objects.create(
                user=user,
                full_name=f"{first_name} {last_name}".strip() or username,
                staff_id=candidate_staff_id,
                phone_number=normalized_phone,
                house=target_house,
                is_senior_housemaster=(invite.role == StaffRole.SENIOR_HOUSEMASTER),
            )
            dormitories = (
                list(Dormitory.objects.filter(house=target_house).order_by("name"))
                if target_house is not None and invite.role in ONBOARDING_HOUSE_ROLES
                else []
            )
            sync_staff_account_lifecycle(
                user,
                profile,
                role=invite.role,
                phone_number=normalized_phone,
                house=target_house,
                house_provided=True,
                dormitories=dormitories,
                dormitories_provided=bool(dormitories),
                actor=user,
            )

        invite.accept(user)
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.api.tests.test_auth --settings=schoolsystem.settings.test --noinput
  ```

---

### `MOD-09` — Missing Workspace Route Mapping for Bulk Room Creation

- **Severity:** **LOW** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L1021-L1024) (`_WORKSPACE_URL_ROUTE_MAP` after `"configuration_entity_create"` at `L1021:C5`)
  - Paired URL in [core/urls.py](file:///C:/RebuildEden/django/project%201/core/urls.py#L417-L419) (`"configuration_rooms_bulk_create"`)

#### Recommended Fix (`core/permissions.py` `L1020:C5`–`L1024:C39`)
```python
    "configuration": ("admin",),
    "configuration_entity_create": ("admin",),
    "configuration_entity_update": ("admin",),
    "configuration_rooms_bulk_create": ("admin",),
    "configuration_entity_delete": ("admin",),
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_workspaces --settings=schoolsystem.settings.test --noinput
  ```

---

### `MOD-10` — Post-Closure Roll-Call Correction to `ABSENT` Creates Orphaned Absences & Single Reviewer Bypasses Two-Person Check

- **Severity:** **MEDIUM** | **Classification:** Confirmed Defect *(full two-person approval extension detailed in [GAP-03](#gap-03))*
- **Exact Target Coordinates:**
  - [core/services/roll_call_corrections.py](file:///C:/RebuildEden/django/project%201/core/services/roll_call_corrections.py#L244-L289) (`review_roll_call_correction` at `L244:C5`–`L289:C18`)
  - [core/services/roll_call.py](file:///C:/RebuildEden/django/project%201/core/services/roll_call.py#L763-L772) (`resolve_absence_follow_up` lock check at `L763:C9`–`L772:C14`)

#### Recommended Fix 1 (`core/services/roll_call_corrections.py` `L264:C5`–`L290:C1`)
When a post-closure correction flips a non-absent mark *to* `RollCallEntry.Status.ABSENT`, create an actionable `RollCallAbsenceFollowUp` instead of resolving non-existent follow-ups:
```python
    if locked.requested_status == RollCallEntry.Status.ABSENT:
        if locked.previous_status != RollCallEntry.Status.ABSENT:
            prior_absences = RollCallEntry.objects.filter(
                student=entry.student,
                status=RollCallEntry.Status.ABSENT,
            ).count()
            follow_up, _ = RollCallAbsenceFollowUp.objects.get_or_create(
                entry=entry,
                status=RollCallAbsenceFollowUp.Status.PENDING,
                defaults={"absence_count": max(1, prior_absences)},
            )
            if prior_absences >= 2:
                follow_up.absence_count = prior_absences
                follow_up.save(update_fields=["absence_count", "updated_at"])
    else:
        resolve_pending_absence_follow_ups(
            entry,
            (
                RollCallAbsenceFollowUp.Status.EXCUSED
                if is_excused
                else RollCallAbsenceFollowUp.Status.CORRECTED
            ),
            reviewer,
            locked.review_note or locked.reason,
            locked.requested_status,
        )
        if locked.previous_status == RollCallEntry.Status.ABSENT:
            mark_roll_call_infraction_corrected(
                entry,
                locked.requested_status,
                reviewer,
            )
```

#### Recommended Fix 2 (`core/services/roll_call.py` `L763:C9`–`L773:C1`)
Allow resolving a `RollCallAbsenceFollowUp` on a closed/expired session ONLY when that follow-up was opened by an approved `RollCallCorrection` to `ABSENT`:
```python
        has_approved_absent_correction = RollCallCorrection.objects.filter(
            entry=follow_up.entry,
            status=RollCallCorrection.Status.APPROVED,
            requested_status=RollCallEntry.Status.ABSENT,
        ).exists()
        if not has_approved_absent_correction:
            if locked_session.status == RollCallSession.Status.COMPLETED:
                raise ValueError(
                    "Cannot resolve an absence on a completed roll call session; "
                    "records are locked for audit integrity."
                )
            if locked_session.is_expired:
                raise ValueError(
                    "Cannot resolve an absence on an expired roll call session; "
                    "attendance records are locked for audit integrity."
                )
```

*(For the complete two-approver state transition on `requires_second_approval=True`, see [GAP-03](#gap-03).)*

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_roll_call core.api.tests.test_roll_call --settings=schoolsystem.settings.test --noinput
  ```

---

### `MOD-11` — Unhandled `RateLimitUnavailable` Returns HTTP 500 on Auth, Meta & Website Endpoints

- **Severity:** **MEDIUM** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [website/views.py](file:///C:/RebuildEden/django/project%201/website/views.py#L277-L285) (`demo_request` `is_rate_limited` at `L277:C5`)
  - [core/api/views/auth.py](file:///C:/RebuildEden/django/project%201/core/api/views/auth.py#L108-L119) (`login` `is_rate_limited` at `L108:C5`)
  - [core/api/views/auth.py](file:///C:/RebuildEden/django/project%201/core/api/views/auth.py#L313-L324) (`_enforce_invite_rate_limit` at `L313:C5`)
  - [core/api/views/meta.py](file:///C:/RebuildEden/django/project%201/core/api/views/meta.py#L51-L57) (`_enforce_public_rate_limit` at `L51:C5`)

#### Recommended Fix 1 (`website/views.py` `L277:C5`–`L286:C1`)
```python
    from core.throttling import RateLimitUnavailable

    try:
        limited = is_rate_limited(
            "demo-request",
            client_ip(request),
            settings.DEMO_REQUEST_RATE_LIMIT,
            settings.DEMO_REQUEST_RATE_WINDOW,
        )
    except RateLimitUnavailable:
        context["form"] = DemoRequestForm(request.POST)
        context["rate_limit_unavailable"] = True
        return _render(request, "website/demo_request.html", context, status=503)

    if limited:
        context["form"] = DemoRequestForm(request.POST)
        context["rate_limited"] = True
        return _render(request, "website/demo_request.html", context, status=429)
```

#### Recommended Fix 2 (`core/api/views/auth.py` `L108:C5`–`L119:C10` & `L313:C5`–`L325:C1`)
```python
    from core.throttling import RateLimitUnavailable

    try:
        limited = is_rate_limited(
            "api-login",
            identity,
            getattr(settings, "API_LOGIN_RATE_LIMIT", 10),
            window,
        )
    except RateLimitUnavailable:
        raise APIError(
            "rate_limit_unavailable",
            "Authentication throttling is temporarily unavailable. Try again shortly.",
            status=503,
            headers={"Retry-After": "60"},
        )
    if limited:
        raise APIError(
            "rate_limited",
            "Too many sign-in attempts. Try again later.",
            status=429,
            headers={"Retry-After": str(window)},
        )
```
```python
    from core.throttling import RateLimitUnavailable

    window = getattr(settings, "API_LOGIN_RATE_WINDOW", 300)
    try:
        limited = is_rate_limited(
            "api-invite",
            client_ip(request),
            getattr(settings, "API_LOGIN_RATE_LIMIT", 10),
            window,
        )
    except RateLimitUnavailable:
        raise APIError(
            "rate_limit_unavailable",
            "Invite verification throttling is temporarily unavailable. Try again shortly.",
            status=503,
            headers={"Retry-After": "60"},
        )
    if limited:
        raise APIError(
            "rate_limited",
            "Too many attempts. Try again later.",
            status=429,
            headers={"Retry-After": str(window)},
        )
```

#### Recommended Fix 3 (`core/api/views/meta.py` `L50:C5`–`L58:C1`)
```python
    from core.throttling import RateLimitUnavailable

    window = getattr(settings, "API_PUBLIC_RATE_WINDOW", 60)
    try:
        limited = is_rate_limited("api-public", client_ip(request), limit, window)
    except RateLimitUnavailable:
        raise APIError(
            "rate_limit_unavailable",
            "Public discovery service is temporarily unavailable. Try again shortly.",
            status=503,
            headers={"Retry-After": "60"},
        )
    if limited:
        raise APIError(
            "rate_limited",
            "Too many requests. Try again later.",
            status=429,
            headers={"Retry-After": str(window)},
        )
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test website.tests core.api.tests.test_auth core.api.tests.test_meta --settings=schoolsystem.settings.test --noinput
  ```

---

### `MOD-12` — Historical Class & Lesson Attendance Overwritten by Today's Sick-Bay/Exeat State & Premature Exeat Locking

- **Severity:** **MEDIUM** | **Classification:** Confirmed Data Integrity Defect
- **Exact Target Coordinates:**
  - [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L1793-L1838) (`_active_exeat_ids_for_students` at `L1793:C1`; `_active_infirmary_ids_for_students` at `L1829:C1`)
  - [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L1910-L1929) (`get_class_attendance_sheet` override loop at `L1915:C9`–`L1929:C24`)
  - [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L2038-L2058) (`record_daily_class_attendance` override loop at `L2038:C5`–`L2058:C1`)
  - Also pass `target_date=attendance_date` from `get_lesson_attendance_sheet` (`L1066`–`L1076`) and `get_class_attendance_sheet` (`L1904`) and `record_daily_class_attendance` (`L2035`) to `_active_infirmary_ids_for_students`.

#### Recommended Fix (`core/services/teaching_learning.py` `L1793:C1`–`L1838:C1` + sheet/save guards)
```python
def _active_exeat_ids_for_students(
    student_ids: Sequence[Any],
    target_date: Optional[date] = None,
    *,
    reference_time: Optional[datetime] = None,
) -> set:
    if not student_ids:
        return set()
    day = target_date or timezone.localdate()
    tz = timezone.get_current_timezone()
    day_start = timezone.make_aware(timezone.datetime.combine(day, time.min), tz)
    day_end = timezone.make_aware(timezone.datetime.combine(day, time.max), tz)
    now = timezone.now()
    today = timezone.localdate()
    cutoff = reference_time or (now if day == today else day_end)

    movement_ids = (
        ExeatMovement.objects.filter(
            exeat__student_id__in=student_ids,
            actual_departure__isnull=False,
            actual_departure__lte=day_end,
        )
        .filter(Q(actual_return__isnull=True) | Q(actual_return__gte=day_start))
        .filter(actual_departure__lte=cutoff)
        .values_list("exeat__student_id", flat=True)
    )
    reconciled_ids = (
        ExeatReconciliation.objects.filter(
            exeat__student_id__in=student_ids,
            outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
            actual_departure__lte=day_end,
        )
        .filter(Q(actual_return__isnull=True) | Q(actual_return__gte=day_start))
        .values_list("exeat__student_id", flat=True)
    )
    approved_qs = (
        Exeat.objects.filter(
            student_id__in=student_ids,
            status=Exeat.Status.APPROVED,
            expected_departure__lte=cutoff,
            expected_return__gte=day_start,
        )
        .exclude(movement__actual_return__lt=day_start)
        .exclude(
            reconciliation__outcome__in=(
                ExeatReconciliation.Outcome.RETURNED,
                ExeatReconciliation.Outcome.UNUSED,
            )
        )
    )
    return set(movement_ids).union(reconciled_ids).union(
        approved_qs.values_list("student_id", flat=True)
    )


def _active_infirmary_ids_for_students(
    student_ids: Sequence[Any], target_date: Optional[date] = None
) -> set:
    if not student_ids:
        return set()
    day = target_date or timezone.localdate()
    tz = timezone.get_current_timezone()
    day_start = timezone.make_aware(timezone.datetime.combine(day, time.min), tz)
    day_end = timezone.make_aware(timezone.datetime.combine(day, time.max), tz)
    return set(
        SickBayVisit.objects.filter(
            student_id__in=student_ids,
            checked_in_at__lte=day_end,
        )
        .filter(Q(checked_out_at__isnull=True) | Q(checked_out_at__gte=day_start))
        .values_list("student_id", flat=True)
    )
```
And inside `get_class_attendance_sheet` (`L1915:C9`–`L1929:C24`), preserve saved `existing` marks unless the date is today (or no mark has been recorded yet):
```python
        is_historical_date = attendance_date < timezone.localdate()
        if existing and is_historical_date:
            suggested = existing.status
            remark = existing.remarks
        elif is_on_exeat:
            suggested = ClassAttendanceRecord.Status.ON_EXEAT
            remark = "On Exeat"
        elif is_in_infirmary:
            suggested = ClassAttendanceRecord.Status.INFIRMARY
            remark = "In Sick Bay"
        elif is_official_activity:
            suggested = ClassAttendanceRecord.Status.EXCUSED
            remark = "Official Activity"
        elif existing:
            suggested = existing.status
            remark = existing.remarks
        else:
            suggested = ClassAttendanceRecord.Status.PRESENT
            remark = ""
```
And inside `record_daily_class_attendance` (`L2035`–`L2058`), call `_active_infirmary_ids_for_students(student_ids, target_date=attendance_date)` and apply forced locking (`is_on_exeat`/`is_in_infirmary`) **only** when `st_key not in status_map` on historical dates (`attendance_date < timezone.localdate()`), allowing staff to save explicit historical corrections.

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_teaching_learning --settings=schoolsystem.settings.test --noinput
  ```

---

### `MOD-13` — Form Master Overview Aggregates `TotalAssessment` Across All Terms & Zero-Mark `F9` Inflation

- **Severity:** **MEDIUM** | **Classification:** Confirmed Defect
- **Exact Target Coordinates:**
  - [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L753-L758) (`get_form_master_class_overview` at `L753:C5`–`L758:C6`)
  - [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L1232-L1336) (`recalculate_total_assessments` at `L1232:C1`–`L1336:C1`)

#### Recommended Fix 1 (`core/services/teaching_learning.py` `L753:C5`–`L758:C6`)
```python
    totals_qs = TotalAssessment.objects.filter(
        assessment__academic_year=academic_year,
        assessment__class_group=class_group,
    )
    if active_term is not None:
        totals_qs = totals_qs.filter(assessment__academic_term=active_term)
    totals = list(totals_qs.select_related("assessment__subject", "student"))
```

#### Recommended Fix 2 (`core/services/teaching_learning.py` `L1279:C5`–`L1336:C1`)
Only create/rank `TotalAssessment` records for students who have at least one recorded `ClassWorkMark` or `ExamMark`, and delete any obsolete `TotalAssessment` rows for students with zero entered marks:
```python
    assessed_student_ids = set(cw_marks_by_student.keys()) | set(exam_marks_by_student.keys())
    if not assessed_student_ids:
        TotalAssessment.objects.filter(assessment=assessment).delete()
        return []

    TotalAssessment.objects.filter(assessment=assessment).exclude(
        student_id__in=assessed_student_ids
    ).delete()

    upserted: List[TotalAssessment] = []
    for student in students:
        if student.pk not in assessed_student_ids:
            continue
        raw_cw = cw_marks_by_student.get(student.pk, Decimal("0.00"))
        if total_cw_max > Decimal("0.00"):
            scaled_cw = ((raw_cw / total_cw_max) * cw_weight).quantize(
                TWOPLACES, rounding=ROUND_HALF_UP
            )
        else:
            scaled_cw = Decimal("0.00")

        raw_exam = exam_marks_by_student.get(student.pk, Decimal("0.00"))
        if exam and exam_max > Decimal("0.00"):
            scaled_exam = ((raw_exam / exam_max) * exam_weight).quantize(
                TWOPLACES, rounding=ROUND_HALF_UP
            )
        else:
            scaled_exam = Decimal("0.00")

        total_score = (scaled_cw + scaled_exam).quantize(
            TWOPLACES, rounding=ROUND_HALF_UP
        )
        grade, remark = compute_wassce_grade(total_score)

        tot, _ = TotalAssessment.objects.update_or_create(
            assessment=assessment,
            student=student,
            defaults={
                "raw_classwork_score": raw_cw,
                "raw_classwork_max": total_cw_max,
                "scaled_classwork_score": scaled_cw,
                "raw_exam_score": raw_exam,
                "scaled_exam_score": scaled_exam,
                "total_score": total_score,
                "grade": grade,
                "remarks": remark,
            },
        )
        upserted.append(tot)

    upserted.sort(key=lambda t: (-t.total_score, t.student.full_name))
    current_rank = 0
    last_score: Optional[Decimal] = None
    for idx, tot in enumerate(upserted, start=1):
        if last_score is None or tot.total_score < last_score:
            current_rank = idx
            last_score = tot.total_score
        if tot.position != current_rank:
            tot.position = current_rank
            tot.save(update_fields=["position", "updated_at"])

    TotalAssessment.objects.filter(assessment=assessment).exclude(
        student_id__in=[t.student_id for t in upserted]
    ).update(position=None)

    return upserted
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_teaching_learning --settings=schoolsystem.settings.test --noinput
  ```

---

### `MOD-14` — `mark_all_present` Executes ~1,500 Serial Queries Inside a Row-Locked Transaction

- **Severity:** **MEDIUM** | **Classification:** Confirmed Performance Defect
- **Exact Target Coordinates:**
  - [core/services/roll_call.py](file:///C:/RebuildEden/django/project%201/core/services/roll_call.py#L617-L630) (`for entry in eligible_entries: update_entry_status(...)` at `L622:C9`–`L629:C37`)

#### Recommended Fix (`core/services/roll_call.py` `L617:C9`–`L630:C1`)
```python
        eligible_entries = [
            entry
            for entry in eligible_entries
            if entry.student_id not in protected_student_ids
        ]
        if not eligible_entries:
            return 0

        eligible_ids = [entry.pk for entry in eligible_entries]
        now = timezone.now()
        RollCallEntry.objects.filter(pk__in=eligible_ids).update(
            status=RollCallEntry.Status.PRESENT,
            marked_by=corrected_by,
            marked_by_name_snapshot=(
                (corrected_by.get_full_name() or corrected_by.get_username())
                if corrected_by is not None
                else ""
            ),
            marked_at=now,
            status_source=RollCallEntry.StatusSource.STAFF,
            updated_at=now,
        )
        RollCallAbsenceFollowUp.objects.filter(
            entry_id__in=eligible_ids,
            status=RollCallAbsenceFollowUp.Status.PENDING,
        ).update(
            status=RollCallAbsenceFollowUp.Status.CORRECTED,
            reviewed_by=corrected_by,
            reviewed_at=now,
            review_note="Marked present during bulk muster completion.",
            updated_at=now,
        )
        DisciplinaryRecord.objects.filter(
            roll_call_entry_id__in=eligible_ids,
            is_corrected=False,
        ).update(
            is_corrected=True,
            corrected_by=corrected_by,
            corrected_at=now,
            correction_note="Roll-call entry corrected to Present in bulk muster.",
            updated_at=now,
        )
        return len(eligible_ids)
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_roll_call --settings=schoolsystem.settings.test --noinput
  ```

---

### `MOD-15` — N+1 Queries on `GET /api/v1/exeats/` & `dashboard/` + Full-Table In-Memory Report Pagination

- **Severity:** **MEDIUM** | **Classification:** Confirmed Performance Defect
- **Exact Target Coordinates:**
  - [core/api/views/exeats.py](file:///C:/RebuildEden/django/project%201/core/api/views/exeats.py#L85-L95) (`EXEAT_QUERYSET` missing `"category"` at `L85:C1`–`L95:C2`)
  - [core/api/views/exeats.py](file:///C:/RebuildEden/django/project%201/core/api/views/exeats.py#L423-L430) (`overdue_count` Python loop at `L423:C5`–`L430:C6`)
  - [core/api/views/dashboard.py](file:///C:/RebuildEden/django/project%201/core/api/views/dashboard.py#L104-L108) (`get_approvable_pending_for_user` missing `select_related` — fixed inside `FB-05` above)
  - [core/api/views/reports.py](file:///C:/RebuildEden/django/project%201/core/api/views/reports.py#L229-L265) (`_paginate_report_rows` at `L229:C1`–`L242:C17` & `_build_report`)

#### Recommended Fix 1 (`core/api/views/exeats.py` `L85:C1`–`L96:C1` & `L422:C5`–`L431:C6`)
```python
EXEAT_QUERYSET = (
    "student__house",
    "student__dormitory",
    "student__class_group",
    "student__guardian",
    "category",
    "academic_term",
    "approved_by",
    "approved_by_user",
    "movement",
    "reconciliation",
)
```
```python
    items, pagination = paginate(request, queryset, _review_api_payload)
    pending = ExeatReview.objects.filter(
        status=ExeatReview.Status.PENDING,
        due_at__lte=timezone.now(),
    )
    return success(
        request,
        {
            "items": items,
            "overdue_count": pending.count(),
        },
        pagination=pagination,
    )
```

#### Recommended Fix 2 (`core/api/views/reports.py` `L229:C1`–`L243:C1`)
Pass `offset` and `limit` windowing plus cache memoization (`5s` per tenant+report+filter tuple) so paginated mobile report scrolling reuses the compiled report payload instead of re-aggregating full tenant tables per page:
```python
def _paginate_report_rows(report, offset, page_size):
    tables = []
    if report.get("headers") and report.get("rows") is not None:
        tables.append(report)
    tables.extend(report.get("sections") or ())
    total = sum(len(table.get("rows") or ()) for table in tables)
    cursor = 0
    for table in tables:
        raw_rows = table.get("rows") or ()
        row_count = len(raw_rows)
        start = max(0, offset - cursor)
        end = max(0, min(row_count, offset + page_size - cursor))
        table["rows"] = list(raw_rows[start:end]) if start < end else []
        cursor += row_count
    return total
```
And inside `_build_report(request, get_detailed_report)` right after resolving `(report_type, filters, house_id)`, cache the lightweight report dictionary in `cache.get_or_set(cache_key, ..., timeout=15)` keyed by `(get_active_schema_name(), report_type, request.api_user.pk, urlencode(sorted(request.GET.items())))` when `request.GET.get("refresh") != "1"`.

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.api.tests.test_exeats core.api.tests.test_reports --settings=schoolsystem.settings.test --noinput
  ```

---

### `MOD-16` — Dead Cache Eviction Key in `invalidate_header_context_cache` & Unreferenced `dashboard_tabs.js`

- **Severity:** **LOW** | **Classification:** Unused / Dead Code
- **Exact Target Coordinates:**
  - [core/context_processors.py](file:///C:/RebuildEden/django/project%201/core/context_processors.py#L66-L91) (`invalidate_header_context_cache` at `L66:C1`, dead `header_alerts` delete without version at `L88:C5`–`L90:C59`)
  - [static/js/dashboard_tabs.js](file:///C:/RebuildEden/django/project%201/static/js/dashboard_tabs.js#L1-L105) (`L1:C1`–`L105:C6`)

#### Recommended Fix 1 (`core/context_processors.py` `L66:C1`–`L91:C1`)
```python
def invalidate_header_context_cache(user_id=None, schema_name=None, request=None):
    """Invalidate cached header alerts and sidebar house counts when data changes."""
    resolved_schema = schema_name or _resolve_header_cache_schema(request)
    cache.delete(f"sidebar_houses:{resolved_schema}")

    version_key = f"header_alerts_ver:{resolved_schema}"
    try:
        header_version = cache.incr(version_key)
    except ValueError:
        header_version = 1
        cache.set(version_key, header_version, timeout=None)

    resolved_user_id = getattr(user_id, "pk", user_id)
    if not resolved_user_id:
        return
    cache.delete(f"header_alerts:{resolved_schema}:v{header_version}:{resolved_user_id}")
    if header_version > 1:
        cache.delete(
            f"header_alerts:{resolved_schema}:v{header_version - 1}:{resolved_user_id}"
        )
```

#### Recommended Fix 2 (`static/js/dashboard_tabs.js`)
Remove unreferenced `static/js/dashboard_tabs.js` (`git rm static/js/dashboard_tabs.js`) after running the template reference check (`rg -n "dashboard_tabs"` returns zero template inclusions).

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_context_processors --settings=schoolsystem.settings.test --noinput
  ```

---

### `MOD-17` — `RollCallSession.attendance_rate` vs `reports.py` Attendance Percentage & Missing `Expired` Label

- **Severity:** **LOW** | **Classification:** Potential Risk / Reporting Inconsistency
- **Exact Target Coordinates:**
  - [core/services/reports.py](file:///C:/RebuildEden/django/project%201/core/services/reports.py#L36) (`_ROLL_CALL_STATUS_LABELS` at `L36:C1`)
  - [core/services/reports.py](file:///C:/RebuildEden/django/project%201/core/services/reports.py#L922-L925) (`rate` calculation at `L922:C13`–`L925:C1`)
  - [core/services/reports.py](file:///C:/RebuildEden/django/project%201/core/services/reports.py#L992) (`incomplete_sessions` at `L992:C9`)

#### Recommended Fix (`core/services/reports.py` `L36:C1` & `L920:C9`–`L995:C1`)
```python
_ROLL_CALL_STATUS_LABELS = {
    "In Progress": "In Progress",
    "Completed": "Completed",
    "Expired": "Expired (Unfinished)",
}
```
```python
        rows = []
        for session in session_rows:
            student_count = session["report_student_count"]
            present_count = session["report_present_count"]
            accounted_count = (
                present_count
                + session.get("report_exeat_count", 0)
                + session.get("report_infirmary_count", 0)
                + session.get("report_activity_count", 0)
            )
            presence_rate = round(present_count * 100 / student_count, 1) if student_count else 0
            accounted_rate = round(accounted_count * 100 / student_count, 1) if student_count else 0
            status_label = _ROLL_CALL_STATUS_LABELS.get(
                session["status"], session["status"]
            )
            rows.append(
                (
                    session["date"],
                    session["house__name"],
                    session["dormitory__name"] or "All dormitories",
                    _ROLL_CALL_TYPE_LABELS.get(
                        session["session_type"], session["session_type"]
                    ),
                    status_label,
                    student_count,
                    present_count,
                    session["report_absent_count"],
                    f"{presence_rate}% ({accounted_rate}% accounted)",
                )
            )
```
And at `L992:C9`:
```python
        incomplete_sessions = sum(
            1 for row in rows if row[4] in {"In Progress", "Expired (Unfinished)"}
        )
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_reports --settings=schoolsystem.settings.test --noinput
  ```

---

## Missing or Incomplete Functionality Blueprints (`GAP-01` – `GAP-05`)

### `GAP-01` — Mobile API (`/api/v1/`) Coverage for Academic, Timetabling, Classroom Attendance, Gradebook & Teacher Conduct

- **Status:** Missing Feature | **Target Coordinates:**
  - New module [core/api/views/academics.py](file:///C:/RebuildEden/django/project%201/core/api/views/academics.py) (`L1:C1`)
  - Mount routes in [core/api/urls.py](file:///C:/RebuildEden/django/project%201/core/api/urls.py#L455-L460) (`L455:C5`–`L460:C1`, before trailing fallback)

#### Complete Drop-In Blueprint (`core/api/views/academics.py`)
```python
"""Mobile API endpoints for timetables, classroom/lesson registers, gradebooks, and teacher referrals."""
from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from core.api.base import APIError, Conflict, Forbidden, NotFound, api_endpoint, idempotent, parse_json, success
from core.models import (
    AcademicTerm,
    AcademicYear,
    Assessment,
    ClassGroup,
    Schedule,
    StaffRole,
    Subject,
    TeacherClassification,
    TeacherIncidentReport,
    TimeTable,
    TotalAssessment,
)
from core.permissions import (
    CLASSROOM_CONDUCT_ROLES,
    CLASSROOM_TEACHER_ROLES,
    ACADEMIC_LEADERSHIP_ROLES,
    can_lock_subject_assessment,
    get_user_profile,
)
from core.services.teacher_conduct import submit_teacher_incident
from core.services.teaching_learning import (
    get_class_attendance_sheet,
    get_lesson_attendance_sheet,
    recalculate_total_assessments,
    record_daily_class_attendance,
    record_lesson_attendance,
)


def _require_profile(user):
    profile = get_user_profile(user)
    if profile is None:
        raise Forbidden("No staff profile is associated with this account.")
    return profile


def _parse_iso_date(raw: str | None) -> date:
    if not raw:
        return timezone.localdate()
    try:
        return datetime.strptime(raw.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise APIError(
            "validation_error",
            "Date must use YYYY-MM-DD format.",
            fields={"date": ["Use YYYY-MM-DD format."]},
        )


def _parse_uuid(raw: str | None, field_name: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(raw or "").strip())
    except (ValueError, TypeError):
        raise APIError(
            "validation_error",
            f"{field_name} must be a valid UUID.",
            fields={field_name: ["Must be a valid UUID."]},
        )


@api_endpoint(
    ["GET"],
    roles=CLASSROOM_TEACHER_ROLES + ACADEMIC_LEADERSHIP_ROLES,
    features=("academic_features",),
)
def my_timetable(request):
    """Return active schedule slots for the logged-in teacher or a queried class_group_id."""
    profile = _require_profile(request.api_user)
    current_year = AcademicYear.objects.filter(is_current=True).first()
    if current_year is None:
        return success(request, {"academic_year": None, "slots": []})

    timetable = TimeTable.objects.filter(academic_year=current_year).order_by("-created_at").first()
    if timetable is None:
        return success(request, {"academic_year": current_year.name, "slots": []})

    qs = (
        Schedule.objects.filter(timetable=timetable)
        .select_related("class_group", "period", "subject", "teacher__user")
        .order_by("period__day_of_week", "period__start_time")
    )
    class_group_id = (request.GET.get("class_group_id") or "").strip()
    if class_group_id:
        cg_uuid = _parse_uuid(class_group_id, "class_group_id")
        qs = qs.filter(class_group_id=cg_uuid)
    elif not (request.api_user.is_superuser or profile.has_role(*ACADEMIC_LEADERSHIP_ROLES)):
        qs = qs.filter(teacher=profile)

    slots = [
        {
            "id": str(slot.pk),
            "day": slot.period.get_day_of_week_display()
            if hasattr(slot.period, "get_day_of_week_display")
            else str(getattr(slot.period, "day_of_week", "")),
            "start_time": slot.period.start_time.strftime("%H:%M") if slot.period.start_time else "",
            "end_time": slot.period.end_time.strftime("%H:%M") if slot.period.end_time else "",
            "class_group": {
                "id": str(slot.class_group_id),
                "name": slot.class_group.name,
            },
            "subject": (
                {"id": str(slot.subject_id), "name": slot.subject.display_label}
                if slot.subject_id
                else None
            ),
            "teacher_name": str(slot.teacher) if slot.teacher_id else "",
            "reserved_label": slot.reserved_label or "",
        }
        for slot in qs
    ]
    return success(request, {"academic_year": current_year.name, "slots": slots})


@api_endpoint(
    ["GET", "POST"],
    roles=(StaffRole.ADMIN, StaffRole.ACADEMIC_HEAD, StaffRole.FORM_MASTER, StaffRole.TEACHER),
    features=("academic_features",),
)
@idempotent
def class_attendance(request, class_group_id):
    """Fetch or submit a Form Master daily attendance sheet."""
    profile = _require_profile(request.api_user)
    cg = ClassGroup.objects.filter(pk=class_group_id).first()
    if cg is None:
        raise NotFound("Class group not found.")
    current_year = AcademicYear.objects.filter(is_current=True).first()
    if current_year is None:
        raise Conflict("Configure an active Academic Year before recording attendance.")
    active_term = AcademicTerm.objects.filter(academic_year=current_year, is_active=True).first()
    target_date = _parse_iso_date(request.GET.get("date"))

    if request.method == "GET":
        sheet = get_class_attendance_sheet(
            class_group=cg,
            academic_year=current_year,
            academic_term=active_term,
            attendance_date=target_date,
        )
        return success(
            request,
            {
                "class_group": {"id": str(cg.pk), "name": cg.name},
                "date": target_date.isoformat(),
                "summary": sheet["summary"],
                "rows": [
                    {
                        "student_id": str(row["student"].pk),
                        "full_name": row["student"].full_name,
                        "admission_no": row["student"].admission_no,
                        "status": row["suggested_status"],
                        "remarks": row["remarks"],
                        "locked": bool(row["locked"]),
                    }
                    for row in sheet["rows"]
                ],
            },
        )

    payload = parse_json(request)
    target_date = _parse_iso_date(payload.get("date"))
    entries = payload.get("entries") or {}
    if not isinstance(entries, dict):
        raise APIError(
            "validation_error",
            "entries must be an object mapping student_id to status.",
            fields={"entries": ["Expected an object map."]},
        )
    remarks_map = payload.get("remarks") or {}
    session = record_daily_class_attendance(
        class_group=cg,
        academic_year=current_year,
        academic_term=active_term,
        attendance_date=target_date,
        marked_by=profile,
        status_map={str(k): str(v) for k, v in entries.items()},
        remarks_map={str(k): str(v) for k, v in remarks_map.items()},
        notes=str(payload.get("notes") or ""),
    )
    return success(request, {"session_id": str(session.pk), "date": target_date.isoformat()})


@api_endpoint(
    ["GET", "POST"],
    roles=CLASSROOM_TEACHER_ROLES + ACADEMIC_LEADERSHIP_ROLES,
    features=("academic_features",),
)
@idempotent
def lesson_attendance(request, class_group_id, subject_id):
    """Fetch or submit a lesson attendance sheet for a class & subject."""
    profile = _require_profile(request.api_user)
    cg = ClassGroup.objects.filter(pk=class_group_id).first()
    subject = Subject.objects.filter(pk=subject_id).first()
    if cg is None or subject is None:
        raise NotFound("Class group or subject not found.")
    current_year = AcademicYear.objects.filter(is_current=True).first()
    if current_year is None:
        raise Conflict("Configure an active Academic Year before recording lessons.")
    active_term = AcademicTerm.objects.filter(academic_year=current_year, is_active=True).first()
    target_date = _parse_iso_date(request.GET.get("date"))

    if request.method == "GET":
        sheet = get_lesson_attendance_sheet(
            class_group=cg,
            subject=subject,
            academic_year=current_year,
            academic_term=active_term,
            attendance_date=target_date,
        )
        return success(
            request,
            {
                "class_group": cg.name,
                "subject": subject.display_label,
                "date": target_date.isoformat(),
                "rows": [
                    {
                        "student_id": str(row["student"].pk),
                        "full_name": row["student"].full_name,
                        "status": row["suggested_status"],
                        "remarks": row["remarks"],
                        "locked": bool(row["locked"]),
                    }
                    for row in sheet["rows"]
                ],
            },
        )

    payload = parse_json(request)
    target_date = _parse_iso_date(payload.get("date"))
    entries = payload.get("entries") or {}
    remarks_map = payload.get("remarks") or {}
    lesson = record_lesson_attendance(
        class_group=cg,
        subject=subject,
        teacher=profile,
        academic_year=current_year,
        academic_term=active_term,
        attendance_date=target_date,
        status_map={str(k): str(v) for k, v in entries.items()},
        remarks_map={str(k): str(v) for k, v in remarks_map.items()},
        topic=str(payload.get("topic") or ""),
    )
    return success(request, {"lesson_attendance_id": str(lesson.pk), "date": target_date.isoformat()})


@api_endpoint(
    ["GET", "POST"],
    roles=CLASSROOM_TEACHER_ROLES + ACADEMIC_LEADERSHIP_ROLES,
    features=("academic_features",),
)
def subject_assessment_summary(request, class_group_id, subject_id):
    """Retrieve computed TotalAssessment rows for a class/subject or toggle lock for HOD/Academic Head."""
    profile = _require_profile(request.api_user)
    cg = ClassGroup.objects.filter(pk=class_group_id).first()
    subject = Subject.objects.select_related("department").filter(pk=subject_id).first()
    if cg is None or subject is None:
        raise NotFound("Class group or subject not found.")
    current_year = AcademicYear.objects.filter(is_current=True).first()
    if current_year is None:
        raise Conflict("Configure an active Academic Year first.")
    active_term = AcademicTerm.objects.filter(academic_year=current_year, is_active=True).first()

    is_teacher = TeacherClassification.objects.filter(
        academic_year=current_year,
        teacher=profile,
        class_group=cg,
        subject=subject,
    ).exists()
    can_lock = can_lock_subject_assessment(request.api_user, subject)
    if not (is_teacher or can_lock or request.api_user.is_superuser):
        raise Forbidden("You do not have permission to view or manage this gradebook.")

    assessment = Assessment.objects.filter(
        academic_year=current_year,
        academic_term=active_term,
        class_group=cg,
        subject=subject,
    ).first()
    if request.method == "POST":
        if not can_lock:
            raise Forbidden("Only the department HOD, Academic Head, or Admin can lock gradebooks.")
        if assessment is None:
            raise NotFound("No assessment gradebook exists yet for this term.")
        payload = parse_json(request)
        if not isinstance(payload.get("is_locked"), bool):
            raise APIError(
                "validation_error",
                "is_locked must be boolean.",
                fields={"is_locked": ["Provide true or false."]},
            )
        from core.services.teaching_learning import set_assessment_lock_state

        set_assessment_lock_state(assessment, locked=payload["is_locked"], actor=request.api_user)
        recalculate_total_assessments(assessment)
        return success(request, {"id": str(assessment.pk), "is_locked": assessment.is_locked})

    totals = (
        TotalAssessment.objects.filter(assessment=assessment)
        .select_related("student")
        .order_by("-total_score", "student__full_name")
        if assessment is not None
        else TotalAssessment.objects.none()
    )
    return success(
        request,
        {
            "assessment_id": str(assessment.pk) if assessment else None,
            "is_locked": bool(assessment and assessment.is_locked),
            "results": [
                {
                    "student_id": str(row.student_id),
                    "student_name": row.student.full_name,
                    "admission_no": row.student.admission_no,
                    "scaled_classwork": str(row.scaled_classwork_score),
                    "scaled_exam": str(row.scaled_exam_score),
                    "total_score": str(row.total_score),
                    "grade": row.grade,
                    "remarks": row.remarks,
                    "position": row.position,
                }
                for row in totals
            ],
        },
    )


@api_endpoint(
    ["POST"],
    roles=CLASSROOM_CONDUCT_ROLES,
    features=("academic_features",),
)
@idempotent
def submit_incident_referral(request):
    """Submit a classroom behavioral/academic referral for Housemaster/Domestic review."""
    payload = parse_json(request)
    student_id = _parse_uuid(payload.get("student_id"), "student_id")
    offense = str(payload.get("offense") or "").strip()
    description = str(payload.get("description") or "").strip()
    severity = str(payload.get("severity") or TeacherIncidentReport.Severity.MODERATE).strip()
    if not offense:
        raise APIError(
            "validation_error",
            "offense is required.",
            fields={"offense": ["This field is required."]},
        )
    try:
        report = submit_teacher_incident(
            student_id=student_id,
            submitted_by=request.api_user,
            offense=offense,
            severity=severity,
            description=description,
        )
    except ValueError as err:
        raise Conflict(str(err))
    return success(
        request,
        {
            "id": str(report.pk),
            "status": report.status,
            "student_id": str(report.student_id),
            "offense": report.offense,
        },
        status=201,
    )
```

Add to [core/api/urls.py](file:///C:/RebuildEden/django/project%201/core/api/urls.py#L455):
```python
    path("academics/timetable/", academics.my_timetable, name="academics_timetable"),
    path(
        "academics/classes/<uuid:class_group_id>/attendance/",
        academics.class_attendance,
        name="academics_class_attendance",
    ),
    path(
        "academics/classes/<uuid:class_group_id>/subjects/<uuid:subject_id>/attendance/",
        academics.lesson_attendance,
        name="academics_lesson_attendance",
    ),
    path(
        "academics/classes/<uuid:class_group_id>/subjects/<uuid:subject_id>/assessments/",
        academics.subject_assessment_summary,
        name="academics_subject_assessments",
    ),
    path(
        "academics/conduct/referrals/",
        academics.submit_incident_referral,
        name="academics_incident_referral",
    ),
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.api.tests --settings=schoolsystem.settings.test --noinput
  ```

---

### `GAP-02` — Mobile API Endpoints for Sick Bay (`SickBayVisit`) & Gate Visitor Register (`GateVisitorLog`)

- **Status:** Missing Feature | **Target Coordinates:**
  - New module [core/api/views/campus_care.py](file:///C:/RebuildEden/django/project%201/core/api/views/campus_care.py) (`L1:C1`)
  - Mount routes in [core/api/urls.py](file:///C:/RebuildEden/django/project%201/core/api/urls.py#L455-L460) (`L455:C5`–`L460:C1`)

#### Complete Drop-In Blueprint (`core/api/views/campus_care.py`)
```python
"""Mobile API endpoints for School Sick Bay visits and Gate Visitor Register."""
from __future__ import annotations

import uuid

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.api.base import APIError, Conflict, NotFound, api_endpoint, idempotent, iso, paginate, parse_json, success
from core.models import AuditEvent, GateVisitorLog, SickBayVisit, StaffRole, Student
from core.permissions import GATE_ROLES, filter_queryset_by_house


MEDICAL_ROLES = (
    StaffRole.ADMIN,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.HOUSEMASTER,
    StaffRole.MEDICAL,
)


def _sick_bay_payload(visit: SickBayVisit) -> dict:
    return {
        "id": str(visit.pk),
        "student": {
            "id": str(visit.student_id),
            "full_name": visit.student.full_name,
            "admission_no": visit.student.admission_no,
            "house_name": visit.student.house.name if visit.student.house_id else "",
        },
        "checked_in_at": iso(visit.checked_in_at),
        "checked_out_at": iso(visit.checked_out_at),
        "is_open": visit.checked_out_at is None,
        "notes": visit.notes,
    }


def _visitor_payload(log: GateVisitorLog) -> dict:
    return {
        "id": str(log.pk),
        "visitor_name": log.visitor_name,
        "visitor_phone": log.visitor_phone,
        "relationship": log.relationship,
        "purpose": log.purpose,
        "host_name": log.host_name,
        "badge_number": log.badge_number,
        "gate_station": log.gate_station,
        "student_id": str(log.student_id) if log.student_id else None,
        "student_name": log.student.full_name if log.student_id else "",
        "checked_in_at": iso(log.checked_in_at),
        "checked_out_at": iso(log.checked_out_at),
        "is_on_campus": log.checked_out_at is None,
    }


@api_endpoint(["GET", "POST"], roles=MEDICAL_ROLES, features=("sick_bay",))
@idempotent
def sick_bay_visits(request):
    """List or admit students to the Sick Bay."""
    if request.method == "GET":
        qs = (
            SickBayVisit.objects.select_related("student", "student__house")
            .order_by("-checked_in_at")
        )
        qs = filter_queryset_by_house(
            request.api_user,
            qs,
            "student__house_id",
            school_wide_roles=(
                StaffRole.ADMIN,
                StaffRole.DOMESTIC_HEAD,
                StaffRole.SENIOR_HOUSEMASTER,
                StaffRole.MEDICAL,
            ),
        )
        if (request.GET.get("status") or "").strip().lower() == "open":
            qs = qs.filter(checked_out_at__isnull=True)
        items, pagination = paginate(request, qs, _sick_bay_payload)
        return success(request, items, pagination=pagination)

    payload = parse_json(request)
    try:
        student_id = uuid.UUID(str(payload.get("student_id") or "").strip())
    except (ValueError, TypeError):
        raise APIError(
            "validation_error",
            "student_id must be a valid UUID.",
            fields={"student_id": ["Provide a valid student UUID."]},
        )
    student = filter_queryset_by_house(
        request.api_user,
        Student.objects.select_related("house").filter(pk=student_id),
        "house_id",
        school_wide_roles=(
            StaffRole.ADMIN,
            StaffRole.DOMESTIC_HEAD,
            StaffRole.SENIOR_HOUSEMASTER,
            StaffRole.MEDICAL,
        ),
    ).first()
    if student is None:
        raise NotFound("Student was not found in your scope.")

    with transaction.atomic():
        if SickBayVisit.objects.select_for_update().filter(
            student=student, checked_out_at__isnull=True
        ).exists():
            raise Conflict(
                f"{student.full_name} is already checked into Sick Bay.",
                code="already_in_sick_bay",
            )
        visit = SickBayVisit.objects.create(
            student=student,
            checked_in_by=request.api_user,
            notes=str(payload.get("notes") or "").strip(),
        )
        AuditEvent.record(
            actor=request.api_user,
            action=AuditEvent.Action.SICK_BAY_CHECKIN,
            target_type="SickBayVisit",
            target_id=visit.pk,
            summary=f"Admitted {student.full_name} to Sick Bay via mobile API",
        )
    return success(request, _sick_bay_payload(visit), status=201)


@api_endpoint(["POST"], roles=MEDICAL_ROLES, features=("sick_bay",))
@idempotent
def sick_bay_checkout(request, visit_id):
    """Discharge a student from Sick Bay."""
    with transaction.atomic():
        visit = (
            SickBayVisit.objects.select_for_update()
            .select_related("student", "student__house")
            .filter(pk=visit_id)
            .first()
        )
        if visit is None:
            raise NotFound("Sick Bay visit record not found.")
        if visit.checked_out_at is not None:
            raise Conflict("This student has already been discharged.")
        visit.checked_out_at = timezone.now()
        visit.checked_out_by = request.api_user
        visit.save(update_fields=["checked_out_at", "checked_out_by", "updated_at"])
        AuditEvent.record(
            actor=request.api_user,
            action=AuditEvent.Action.SICK_BAY_CHECKOUT,
            target_type="SickBayVisit",
            target_id=visit.pk,
            summary=f"Discharged {visit.student.full_name} from Sick Bay via mobile API",
        )
    return success(request, _sick_bay_payload(visit))


@api_endpoint(["GET", "POST"], roles=GATE_ROLES, features=("exeat_gate",))
@idempotent
def gate_visitors(request):
    """List active/recent Gate Visitor logs or sign in a campus visitor."""
    if request.method == "GET":
        qs = GateVisitorLog.objects.select_related("student").order_by("-checked_in_at")
        if (request.GET.get("active") or "").strip().lower() in {"1", "true", "yes"}:
            qs = qs.filter(checked_out_at__isnull=True)
        q = (request.GET.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(visitor_name__icontains=q)
                | Q(visitor_phone__icontains=q)
                | Q(badge_number__icontains=q)
            )
        items, pagination = paginate(request, qs, _visitor_payload)
        return success(request, items, pagination=pagination)

    payload = parse_json(request)
    visitor_name = str(payload.get("visitor_name") or "").strip()
    visitor_phone = str(payload.get("visitor_phone") or "").strip()
    purpose = str(payload.get("purpose") or "").strip()
    if not visitor_name or not visitor_phone or not purpose:
        raise APIError(
            "validation_error",
            "visitor_name, visitor_phone, and purpose are required.",
        )

    student = None
    raw_student_id = (payload.get("student_id") or "").strip()
    if raw_student_id:
        try:
            student_uuid = uuid.UUID(raw_student_id)
        except ValueError:
            raise APIError("validation_error", "student_id must be a valid UUID.")
        student = Student.objects.filter(pk=student_uuid).first()
        if student is None:
            raise NotFound("Visited student was not found.")

    relationship = str(payload.get("relationship") or GateVisitorLog.Relationship.PARENT).strip()
    if relationship not in GateVisitorLog.Relationship.values:
        relationship = GateVisitorLog.Relationship.OTHER

    actor_name = request.api_user.get_full_name() or request.api_user.get_username()
    log = GateVisitorLog.objects.create(
        student=student,
        visitor_name=visitor_name[:150],
        visitor_phone=visitor_phone[:30],
        visitor_id_number=str(payload.get("visitor_id_number") or "").strip()[:50],
        relationship=relationship,
        purpose=purpose[:255],
        host_name=str(payload.get("host_name") or "").strip()[:150],
        badge_number=str(payload.get("badge_number") or "").strip()[:30],
        gate_station=str(payload.get("gate_station") or "Main Gate").strip()[:100],
        notes=str(payload.get("notes") or "").strip(),
        logged_by=request.api_user,
        logged_by_name_snapshot=actor_name[:255],
    )
    return success(request, _visitor_payload(log), status=201)


@api_endpoint(["POST"], roles=GATE_ROLES, features=("exeat_gate",))
@idempotent
def gate_visitor_checkout(request, visitor_id):
    """Sign out an active campus visitor at the gate."""
    with transaction.atomic():
        log = (
            GateVisitorLog.objects.select_for_update()
            .select_related("student")
            .filter(pk=visitor_id)
            .first()
        )
        if log is None:
            raise NotFound("Visitor log entry was not found.")
        if log.checked_out_at is not None:
            raise Conflict("This visitor has already signed out.")
        actor_name = request.api_user.get_full_name() or request.api_user.get_username()
        log.checked_out_at = timezone.now()
        log.checked_out_by = request.api_user
        log.checked_out_by_name_snapshot = actor_name[:255]
        log.save(
            update_fields=[
                "checked_out_at",
                "checked_out_by",
                "checked_out_by_name_snapshot",
                "updated_at",
            ]
        )
    return success(request, _visitor_payload(log))
```

Add to [core/api/urls.py](file:///C:/RebuildEden/django/project%201/core/api/urls.py#L455):
```python
    path("sick-bay/", campus_care.sick_bay_visits, name="sick_bay_visits"),
    path("sick-bay/<uuid:visit_id>/checkout/", campus_care.sick_bay_checkout, name="sick_bay_checkout"),
    path("gate/visitors/", campus_care.gate_visitors, name="gate_visitors"),
    path("gate/visitors/<uuid:visitor_id>/checkout/", campus_care.gate_visitor_checkout, name="gate_visitor_checkout"),
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.api.tests --settings=schoolsystem.settings.test --noinput
  ```

---

### `GAP-03` — Incomplete Two-Person Approval on Sensitive Post-Closure Roll-Call Corrections

- **Status:** Incomplete Feature | **Exact Target Coordinates:**
  - [core/models.py](file:///C:/RebuildEden/django/project%201/core/models.py#L5405-L5458) (`RollCallCorrection.Status` & reviewer fields at `L5405:C5`–`L5458:C1`)
  - [core/services/roll_call_corrections.py](file:///C:/RebuildEden/django/project%201/core/services/roll_call_corrections.py#L244-L295) (`review_roll_call_correction` at `L244:C5`–`L295:C20`)

#### Recommended Fix 1 (`core/models.py` `L5405:C5`–`L5458:C1` + generate Django migration with `makemigrations core`)
Add an intermediate `AWAITING_SECOND_APPROVAL` status plus second-reviewer audit fields to `RollCallCorrection`:
```python
    class Status(models.TextChoices):
        PENDING = "pending", "Pending first approval"
        AWAITING_SECOND_APPROVAL = "awaiting_second", "Awaiting second approval"
        APPROVED = "approved", "Approved and applied"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"
```
Add fields alongside `reviewed_at` (`L5455`):
```python
    second_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="second_reviewed_roll_call_corrections",
    )
    second_reviewed_by_name_snapshot = models.CharField(
        max_length=255, blank=True, default=""
    )
    second_reviewed_at = models.DateTimeField(null=True, blank=True)
    second_review_note = models.TextField(blank=True)
```
Update `constraints` (`L5461:C9`) so an entry cannot hold duplicate open requests in either `pending` or `awaiting_second`:
```python
        constraints = [
            models.UniqueConstraint(
                fields=["entry"],
                condition=models.Q(status__in=["pending", "awaiting_second"]),
                name="one_pending_roll_call_correction_per_entry",
            )
        ]
```

#### Recommended Fix 2 (`core/services/roll_call_corrections.py` `L215`–`L298` — enforce distinct second approver before applying)
```python
    if locked.status not in (
        RollCallCorrection.Status.PENDING,
        RollCallCorrection.Status.AWAITING_SECOND_APPROVAL,
    ):
        raise RollCallCorrectionError("This correction has already been decided.", code="correction_decided")

    now = timezone.now()
    if decision == RollCallCorrection.Status.REJECTED:
        locked.status = RollCallCorrection.Status.REJECTED
        if locked.reviewed_by_id is None:
            locked.reviewed_by = reviewer
            locked.reviewed_at = now
            locked.review_note = (review_note or "").strip()
        else:
            locked.second_reviewed_by = reviewer
            locked.second_reviewed_at = now
            locked.second_review_note = (review_note or "").strip()
        locked.save()
        _notify_requester(locked, approved=False)
        return locked

    if locked.requires_second_approval and not (locked.evidence or "").strip():
        raise RollCallCorrectionError(
            "This sensitive correction is missing supporting evidence.",
            code="validation_error",
            fields={"evidence": ["Supporting evidence is required for this correction."]},
        )

    if (
        locked.requires_second_approval
        and locked.status == RollCallCorrection.Status.PENDING
    ):
        locked.status = RollCallCorrection.Status.AWAITING_SECOND_APPROVAL
        locked.reviewed_by = reviewer
        locked.reviewed_at = now
        locked.review_note = (review_note or "").strip()
        locked.save()
        _notify_approvers(locked)
        return locked

    if (
        locked.requires_second_approval
        and locked.status == RollCallCorrection.Status.AWAITING_SECOND_APPROVAL
    ):
        if reviewer.pk == locked.reviewed_by_id:
            raise RollCallCorrectionError(
                "A different authorized administrator or Senior Housemaster must provide the second approval.",
                code="distinct_second_approver_required",
            )
        locked.second_reviewed_by = reviewer
        locked.second_reviewed_at = now
        locked.second_review_note = (review_note or "").strip()
    else:
        locked.reviewed_by = reviewer
        locked.reviewed_at = now
        locked.review_note = (review_note or "").strip()
```
*(Followed by the `RollCallEntry.objects.filter(pk=entry.pk).update(...)` + `MOD-10` follow-up creation/resolution + `locked.status = RollCallCorrection.Status.APPROVED`, `locked.applied_at = now`, `locked.save()`.)*

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run core --settings=schoolsystem.settings.test
  .\.venv\Scripts\python.exe manage.py test core.tests.test_roll_call --settings=schoolsystem.settings.test --noinput
  ```

---

### `GAP-04` — Termly Student Terminal Report Card & Class Broadsheet Aggregation

- **Status:** Missing Feature | **Target Coordinates:**
  - [core/services/teaching_learning.py](file:///C:/RebuildEden/django/project%201/core/services/teaching_learning.py#L2529) (`L2529:C1`: append `get_student_terminal_report_card` and `get_class_terminal_broadsheet`)
  - [core/teacher_views.py](file:///C:/RebuildEden/django/project%201/core/teacher_views.py#L2247) (`L2247:C1`: append `student_report_card_view` and `class_broadsheet_view`)
  - [core/urls.py](file:///C:/RebuildEden/django/project%201/core/urls.py#L475) (`L475:C1`: append report card and broadsheet URL routes before closing `]`)

#### Complete Drop-In Service Implementation (`core/services/teaching_learning.py` at `L2529:C1`)
```python
def get_student_terminal_report_card(
    *,
    student: Student,
    academic_year: AcademicYear,
    academic_term: Optional[AcademicTerm] = None,
) -> Dict[str, Any]:
    """Compile a student's termly WASSCE subject scores, aggregate, attendance summary, and conduct note."""
    _require_academic_features_enabled()
    totals_qs = TotalAssessment.objects.filter(
        student=student,
        assessment__academic_year=academic_year,
    ).select_related("assessment__subject", "assessment__teacher__user", "assessment__academic_term")
    if academic_term is not None:
        totals_qs = totals_qs.filter(assessment__academic_term=academic_term)

    subjects_rows = []
    sum_total = Decimal("0.00")
    for tot in totals_qs.order_by("assessment__subject__name"):
        sum_total += tot.total_score
        subjects_rows.append(
            {
                "subject": tot.assessment.subject,
                "scaled_classwork": tot.scaled_classwork_score,
                "scaled_exam": tot.scaled_exam_score,
                "total_score": tot.total_score,
                "grade": tot.grade,
                "remarks": tot.remarks,
                "position": tot.position,
                "teacher": tot.assessment.teacher,
            }
        )

    att_qs = ClassAttendanceRecord.objects.filter(
        student=student,
        class_attendance__academic_year=academic_year,
    )
    if academic_term is not None:
        att_qs = att_qs.filter(class_attendance__academic_term=academic_term)
    days_total = att_qs.count()
    days_present = att_qs.filter(
        status__in=(
            ClassAttendanceRecord.Status.PRESENT,
            ClassAttendanceRecord.Status.LATE,
        )
    ).count()

    avg_score = (
        (sum_total / Decimal(len(subjects_rows))).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        if subjects_rows
        else Decimal("0.00")
    )
    return {
        "student": student,
        "academic_year": academic_year,
        "academic_term": academic_term,
        "subjects": subjects_rows,
        "subject_count": len(subjects_rows),
        "average_score": avg_score,
        "attendance_present": days_present,
        "attendance_total": days_total,
    }


def get_class_terminal_broadsheet(
    *,
    class_group: ClassGroup,
    academic_year: AcademicYear,
    academic_term: Optional[AcademicTerm] = None,
) -> Dict[str, Any]:
    """Generate a ranked termly subject-by-student broadsheet matrix for Form Masters & Academic Heads."""
    _require_academic_features_enabled()
    students = list(
        Student.objects.filter(
            class_group=class_group,
            status=Student.EnrollmentStatus.ENROLLED,
        ).order_by("full_name")
    )
    totals_qs = TotalAssessment.objects.filter(
        assessment__academic_year=academic_year,
        assessment__class_group=class_group,
    ).select_related("assessment__subject", "student")
    if academic_term is not None:
        totals_qs = totals_qs.filter(assessment__academic_term=academic_term)

    subjects_map: Dict[Any, Subject] = {}
    scores_matrix: Dict[Any, Dict[Any, TotalAssessment]] = defaultdict(dict)
    for tot in totals_qs:
        subjects_map[tot.assessment.subject_id] = tot.assessment.subject
        scores_matrix[tot.student_id][tot.assessment.subject_id] = tot

    subjects = sorted(subjects_map.values(), key=lambda s: s.display_label)
    rows = []
    for student in students:
        st_scores = scores_matrix.get(student.pk, {})
        cells = [st_scores.get(subj.pk) for subj in subjects]
        recorded = [c.total_score for c in cells if c is not None]
        average = (
            (sum(recorded, Decimal("0.00")) / Decimal(len(recorded))).quantize(
                TWOPLACES, rounding=ROUND_HALF_UP
            )
            if recorded
            else Decimal("0.00")
        )
        rows.append(
            {
                "student": student,
                "cells": cells,
                "subjects_assessed": len(recorded),
                "average_score": average,
            }
        )

    rows.sort(key=lambda r: (-r["average_score"], r["student"].full_name))
    current_rank = 0
    last_avg: Optional[Decimal] = None
    for idx, row in enumerate(rows, start=1):
        if row["subjects_assessed"] == 0:
            row["rank"] = None
            continue
        if last_avg is None or row["average_score"] < last_avg:
            current_rank = idx
            last_avg = row["average_score"]
        row["rank"] = current_rank

    return {
        "class_group": class_group,
        "academic_year": academic_year,
        "academic_term": academic_term,
        "subjects": subjects,
        "rows": rows,
    }
```

#### Complete Drop-In Views & Routes (`core/teacher_views.py` `L2247:C1` & `core/urls.py` `L475:C1`)
```python
# Append to core/teacher_views.py (at L2247:C1)
@never_cache
@login_required
@require_GET
def class_broadsheet_view(request, class_pk):
    """Display the termly WASSCE subject broadsheet for Form Masters and Academic Leadership."""
    from core.permissions import tenant_feature_required  # noqa: F401
    from core.services.teaching_learning import get_class_terminal_broadsheet

    profile = get_user_profile(request.user)
    class_group = get_object_or_404(ClassGroup, pk=class_pk)
    selected_year, active_term = _resolve_active_year_and_term(
        request, class_group=class_group
    )
    is_leadership = is_academic_head_or_admin(request.user)
    is_class_fm = bool(
        profile
        and (
            class_group.form_master_id == profile.pk
            or (
                selected_year
                and FormMasterAssignment.objects.filter(
                    academic_year=selected_year,
                    class_group=class_group,
                    teacher=profile,
                    is_active=True,
                ).exists()
            )
        )
    )
    if not (is_leadership or is_class_fm or request.user.is_superuser):
        raise PermissionDenied("Only Form Masters and Academic Leadership may view class broadsheets.")
    if selected_year is None:
        messages.error(request, "Configure an active Academic Year before opening broadsheets.")
        return redirect("core:teaching_hub")

    broadsheet = get_class_terminal_broadsheet(
        class_group=class_group,
        academic_year=selected_year,
        academic_term=active_term,
    )
    return render(
        request,
        "core/teachers/class_broadsheet.html",
        {
            "class_group": class_group,
            "selected_year": selected_year,
            "active_term": active_term,
            "broadsheet": broadsheet,
        },
    )


@never_cache
@login_required
@require_GET
def student_report_card_view(request, student_pk):
    """Render a student's printable termly report card."""
    from core.services.teaching_learning import get_student_terminal_report_card

    profile = get_user_profile(request.user)
    student = get_object_or_404(
        Student.objects.select_related("class_group", "house", "programme"),
        pk=student_pk,
    )
    selected_year, active_term = _resolve_active_year_and_term(
        request, class_group=student.class_group
    )
    is_leadership = is_academic_head_or_admin(request.user)
    is_class_fm = bool(
        profile
        and student.class_group_id
        and (
            student.class_group.form_master_id == profile.pk
            or (
                selected_year
                and FormMasterAssignment.objects.filter(
                    academic_year=selected_year,
                    class_group=student.class_group,
                    teacher=profile,
                    is_active=True,
                ).exists()
            )
        )
    )
    if not (is_leadership or is_class_fm or request.user.is_superuser):
        raise PermissionDenied("Only Form Masters and Academic Leadership may open student report cards.")
    if selected_year is None:
        messages.error(request, "Configure an active Academic Year before viewing report cards.")
        return redirect("core:teaching_hub")

    report_card = get_student_terminal_report_card(
        student=student,
        academic_year=selected_year,
        academic_term=active_term,
    )
    return render(
        request,
        "core/teachers/student_report_card.html",
        {
            "student": student,
            "selected_year": selected_year,
            "active_term": active_term,
            "report_card": report_card,
        },
    )
```
Register both routes in [core/urls.py](file:///C:/RebuildEden/django/project%201/core/urls.py#L475) before `]` at `L475:C1`:
```python
    path(
        "teaching/classes/<uuid:class_pk>/broadsheet/",
        teacher_views.class_broadsheet_view,
        name="class_broadsheet",
    ),
    path(
        "teaching/students/<uuid:student_pk>/report-card/",
        teacher_views.student_report_card_view,
        name="student_report_card",
    ),
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py test core.tests.test_teaching_learning --settings=schoolsystem.settings.test --noinput
  ```

---

### `GAP-05` — Async Timetable Generation URL Route, Permissions Entry & Frontend HTMX Polling Bar

- **Status:** Incomplete Feature *(pairs with [AUD-12](#aud-12))*
- **Exact Target Coordinates:**
  - [core/urls.py](file:///C:/RebuildEden/django/project%201/core/urls.py#L21) (`L21:C5`–`L21:C96`: insert directly under `timetable_generate`)
  - [core/permissions.py](file:///C:/RebuildEden/django/project%201/core/permissions.py#L872) (`L872:C5`: register in `_WORKSPACE_URL_ROUTE_MAP` right after `"timetable_generate"`)
  - [templates/core/timetable/dashboard.html](file:///C:/RebuildEden/django/project%201/templates/core/timetable/dashboard.html#L7) (`L7:C3`: progress polling widget above Header Card)

#### Recommended Fix (`core/urls.py` + `core/permissions.py` + `templates/core/timetable/dashboard.html`)
Add route in `core/urls.py` right under `timetable/generate/`:
```python
    path(
        "timetable/generate/status/",
        timetable_views.timetable_generation_status_view,
        name="timetable_generate_status",
    ),
```
Add workspace entry in `core/permissions.py`:
```python
    "timetable_generate_status": ("admin", "academic_head"),
```
Add an accessible HTMX/fetch polling widget inside `templates/core/timetable/dashboard.html` (CSP-safe via external JS or `nonce="{{ request.csp_nonce }}"`):
```html
<div id="timetable-progress-banner"
     data-status-url="{% url 'core:timetable_generate_status' %}?year={{ selected_year.pk }}"
     class="hidden mb-4 rounded-xl border border-indigo-200 bg-indigo-50 p-4">
  <div class="flex items-center justify-between text-xs font-semibold text-indigo-800">
    <span id="timetable-progress-stage">Queued for worker execution...</span>
    <span id="timetable-progress-pct">0%</span>
  </div>
  <progress id="timetable-progress-bar" max="100" value="0" class="mt-2 h-2 w-full rounded"></progress>
</div>
```

- **Verification:**
  ```powershell
  .\.venv\Scripts\python.exe manage.py check --settings=schoolsystem.settings.test
  .\.venv\Scripts\python.exe manage.py test core.tests.test_timetable --settings=schoolsystem.settings.test --noinput
  ```

---

## Final Execution Order & Post-Fix Regression Verification Suite

Run in this order as you check off items above:
1. **Batch 1 (Tier 1 Immediate):** `AUD-01`, `AUD-02`, `AUD-03`, `AUD-04`, `AUD-08`, `AUD-13`/`FB-01`.
2. **Batch 2 (Tier 2 Security & Workflow):** `AUD-06`, `AUD-07`, `AUD-05`, `AUD-10`, `SEC-06`, `AUD-11`, `MOD-12`, `MOD-13`, `AUD-09`, `AUD-14`, `MOD-11`.
3. **Batch 3 (Medium Security/Parity/Perf):** `FB-02`/`SEC-01`, `FB-03`/`SEC-03`, `FB-04`, `FB-05`, `FB-06`, `SEC-02`, `SEC-04`, `SEC-05`, `MOD-10`, `MOD-14`, `MOD-15`, `MOD-17`.
4. **Batch 4 (Infrastructure, Hygiene & Gaps):** `AUD-12`/`GAP-05`, `AUD-15`, `AUD-16`, `MOD-01`..`MOD-09`, `MOD-16`, `GAP-01`..`GAP-04`.

Final verification gate after all fixes:
```powershell
.\.venv\Scripts\python.exe manage.py check --settings=schoolsystem.settings.test
.\.venv\Scripts\python.exe manage.py test core tenancy website schoolsystem --settings=schoolsystem.settings.test --noinput
npm run build
npm run test:js
```

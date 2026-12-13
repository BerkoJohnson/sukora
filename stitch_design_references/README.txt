ANDROID APP DESIGN REFERENCES — SHS BOARDING & DORM MANAGEMENT
Captured: 11 November 2026

PURPOSE
Use these web screenshots and screen notes as the source material for designing
a native Android app in Google Stitch. The app should use the existing Django
mobile API. These are design references, not a request to reproduce the desktop
layout on a phone and not a request to write code.

HOW TO USE THIS FOLDER
Start with STITCH_PROMPT.txt, which contains the complete role-based prompt to
paste into Google Stitch. Each PNG also has a matching TXT with the same base
name. Attach relevant screenshots and matching notes for the workflows being
designed. Use the complete API contract in ..\docs\API.md and the web interface
as sources of truth. If a design idea conflicts with either, do not invent a
replacement: record the mismatch as a question.

CAPTURE SCOPE AND PRIVACY
- The source is the Atebubu SHS tenant at http://atebubu-shs.localhost:8000/.
- The accessible browser session was signed in as a System Administrator.
- These screenshots show the administrator's web view only. Other staff roles
  have different access; do not assume every role sees these menus or actions.
- Identifying student rows, staff-account rows, audit entries, and notification
  contents are blurred in the saved images. Do not try to recover or copy names,
  IDs, phone numbers, or other personal information from the live system.
- The screenshots are desktop web views. Adapt the hierarchy and interactions
  for a phone; do not copy the narrow desktop sidebar literally.
- The login screen and school picker were not captured in this authenticated
  session. The API guide describes school discovery and sign-in.
- No record was created, approved, deleted, or changed for this capture.
  Mutation confirmations were therefore not captured.
- notifications-toasts.png shows the app's actual toast component, manually
  previewed without saving data. Its green message explicitly says no record
  was saved; the red network-error message uses the web component's real text.
- student-validation.png and exeat-validation.png show browser required-field
  prompts from empty forms. These are validation examples, not success toasts.
- The live tenant contained real-looking records. Images with records are
  blurred to retain layout while protecting personal data.

VISUAL DIRECTION OBSERVED
- Calm school-operations look: dark navy navigation, light cool-grey page
  background, white cards, thin borders, rounded corners, dark text, compact
  labels, and restrained blue/green/amber/red status colors.
- Keep the logo and school identity visible, but do not expose the API hostname
  or let staff edit the school's technical API address.
- Use readable labels, large touch targets, clear status wording, and simple
  confirmations. Avoid turning dense desktop tables into tiny phone tables.
- Keep screen wording free of technical terms. API paths and technical notes in
  these TXT briefs are for matching the design to the existing system; never
  show endpoint names, UUIDs, tokens, database terms, or API jargon to staff.
- Keep the action and current status next to the record they affect. Provide
  clear loading, empty, offline/error, success, and permission-denied states.
- Do not show personal data in sample designs. Use fictional sample records.

STAFF ROLES — API GUIDE IS AUTHORITATIVE
A = Administrator: school-wide records and configuration, staff management,
  reports, and student-card tools where enabled.
S = Senior Housemaster: school-wide oversight, exeat approvals/reviews, reports,
  housing overview, and other explicitly permitted operational tasks.
H = Housemaster: own-house students, leave requests, approvals, and roll call.
T = House Tutor: own-house roll call and leave requests they may create; no gate
  controls or exeat approval.
Teacher: only required confirmations assigned to them.
G = Gate Officer: gate verification and movements; no student registry.
M = Medical Lead: medical leave requests and approvals allowed by policy.

These are API role boundaries, not a promise that every role has a matching
web page. Enforce access on the server and only display actions permitted by
the current account, house, and school feature settings. In particular:
- The mobile API lists student registry access for A/S/H, with H house-scoped.
- Gate operations are for A/G; gate staff do not get the full registry.
- Roll call is for A/S/H/T and is house-scoped where required.
- Exeat list/create/approval access differs by action; a visible row does not
  mean the current user can approve it.
- Configuration is administrator-only. Reports and housing sections have
  their own role rules; see ..\docs\API.md.

MAIN TASK FLOWS TO DESIGN
1. Choose a school, sign in, and land on a role-aware home screen.
2. Review updates and open the task from a notification or a home shortcut.
3. Find a student (only for roles allowed to search the registry).
4. Create a leave request, review its approvals, and track its status.
5. At the gate, verify a pass, record departure, and later record return.
6. Start roll call for the permitted house, mark each student, resolve
   exceptions, review the totals, and complete the session.
7. Follow up overdue returns, conduct incidents, and attendance corrections
   only when the role can handle them.
8. Keep reports and infrequent school setup separate from daily actions.

API AND SIGN-IN RULES THAT AFFECT SCREEN DESIGN
- School discovery uses GET /api/v1/public/schools/; the selected school is
  verified before sign-in. Store the API origin internally and never display
  it as an editable setting.
- Use POST /api/v1/auth/login/ and the returned user, school, role, features,
  and capabilities to shape the app. A role hint must not grant access.
- Store the opaque token using Android secure storage. Refresh rotates it;
  replace it safely. Biometric unlock is local and must have a password/PIN
  fallback. Never send biometric data to the server.
- Use the endpoints and action rules in ..\docs\API.md. Show server validation
  messages in plain language and retain request IDs for support diagnostics.
- A feature disabled for a school must not appear usable. The server remains
  authoritative if a screen is stale or a permission changes.

SCREEN INVENTORY
Core pages: dashboard, houses, students, exeats, conduct, roll call, gate,
guardian SMS, reports, late returns, configuration, and notifications.
Additional captured states: student and exeat forms, empty-form validation,
student filters, new roll-call dialog, notification panel/inbox, emergency
message tab, configuration tabs, add-staff/add-house dialogs, roster import,
student promotion, scheduled report email, SMS opt-out screens, and the
non-mutating toast-component preview.

NOT CAPTURED / NEEDS ANOTHER TEST SESSION
- Login, school picker, and separate Housemaster, Tutor, Teacher, Gate Officer,
  and Medical Lead views need safe test accounts.
- No successful-save toast or approval/return success state was triggered,
  because it would change live tenant records.
- Empty states in the live data are not proof that the feature is unsupported.
- Screens not visible in the web navigation, including some mobile-only API
  extensions, need a separate product decision and must not be invented.

ACCEPTANCE CHECKS FOR THE STITCH DESIGN
- Every screen maps to a screenshot or is clearly identified as a necessary
  API-backed screen not present in the captured web session.
- Each role sees only its permitted information and actions.
- School selection, sign-in, and expired/revoked-session paths are included.
- Main journeys show their start, next action, review step, and completion state.
- Forms, filters, tables, lists, empty states, errors, confirmations, and
  notifications are represented where applicable.
- Use fictional data and phone-friendly layouts; preserve the observed branding
  and real workflow rules without copying student records.

SCREEN NOTES
dashboard.txt
houses.txt
students.txt
student-filters.txt
student-registration.txt
student-validation.txt
exeats.txt
exeat-create.txt
exeat-validation.txt
conduct.txt
conduct-new.txt
roll-call.txt
roll-call-new.txt
gate.txt
late-returns.txt
notifications-panel.txt
notifications-inbox.txt
guardian-sms.txt
guardian-sms-emergency.txt
reports.txt
boarding-kpi.txt
demographics-report.txt
sms-usage-report.txt
config-audit-report.txt
configuration.txt
configuration-system-settings.txt
configuration-school-structure.txt
configuration-people.txt
configuration-ids-&-tools.txt
configuration-add-staff.txt
configuration-add-house.txt
student-import.txt
student-promotion.txt
scheduled-report-emails.txt
sms-opt-outs.txt
notifications-toasts.txt

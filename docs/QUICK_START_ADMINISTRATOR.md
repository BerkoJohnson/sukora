# Headmaster and System Administrator — one-page quick start

The Headmaster makes the final decisions. The System Administrator makes them only while the school has no
active Headmaster account.

**Goal:** configure safely, review exceptions, and avoid bypassing audited
workflows.

## Daily and weekly checks

1. Review **Exeat Reviews**, **Late Returns**, **Attendance Corrections**, and
   **Disputes** for items needing a decision.
2. Review **Capacity Exceptions** weekly. No single exception may exceed seven days.
3. Review **Gate Duty Roster** for gaps and expired assignments.
4. Review export and audit records. Confirm exports were authorized and stored
   safely.
5. Check that SMS remains disabled until a paid worker/Beat and the D6 policy
   are in place.

## Configuration rules

- Operational timings and escalation thresholds are in **Escalation Settings**.
  Changes are configuration-audited.
- Assign each roll-call staff account one or more specific dormitories when
  creating or editing the account. Staff can choose among assigned dormitories,
  but each roll call covers only one selected dormitory.
- Standard group SMS campaigns require approval by a different `ADMIN`
  account.
- Do not add or edit exeats, movements, completed roll calls, corrections,
  reviews, or disputes in Django admin. Those screens are read-only; use the
  workflow pages.
- Do not delete records or backups. D1 requires retention until a written
  schedule and legal-hold process are approved.
- Do not enable background jobs or SMS on the web-only Render service. The
  current deployment has `BACKGROUND_JOBS_ENABLED=False` and `SMS_ENABLED=False`.
- Do not restore a tenant in place. Follow D7/D8 written authorization and Eden
  Sys execution.

## Inviting staff

- Open **Configuration → People → Invitations**. Choose the role, then show the
  code once or send it by SMS or email. New staff open **Join with a code** on the
  sign-in page and choose their own password.
- To invite up to 100 people, choose **Invite many people** and fill in the blank
  list. Nothing is sent until you have checked it.
- A code works once, within seven days. Cancel it if it went to the wrong person.
- Create Headmaster and System Administrator accounts under **Staff Accounts**.
  They are never invited.

## Headmaster decisions

- General emergency authorization: you, the Assistant Head (Domestic) or a Senior
  Housemaster may authorize.
- Override reviews: you or the Assistant Head (Domestic) reviews each one within
  24 hours. You cannot review your own. A System Administrator can review one the
  Headmaster authorized.
- Your own exeat requests: you may approve them, and the pass says that the same
  person did both.
- Late return at six hours: the system notifies you; decide further escalation
  and record the decision.
- Overcapacity: approve only a written, time-bound exception of seven days or
  less. Only you can go beyond seven days in total.
- Disputes: decide only cases you did not raise.

## Account and support safety

Use a named account, never a shared login. Report suspected credential exposure
to Eden Sys; the school owns credential rotation. Remote support must be
time-limited, scoped, logged, and revocable under D8.

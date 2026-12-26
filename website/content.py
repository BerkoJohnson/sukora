"""Single source of truth for public website copy and structured content.

Every feature, service, step, snapshot and FAQ answer in this module was
verified against the implementation before being written down:

* Features and workflows: ``core/models.py``, ``core/urls.py``,
  ``core/views.py``, ``core/services/``, ``finance/`` and
  ``PROJECT_CONTEXT.md``.
* Feature entitlements and quotas: ``tenancy/feature_defaults.py``.
* SMS & guardian consent behaviour: ``core/services/sms.py``,
  ``core/services/guardian_decisions.py``, ``core/tasks.py``,
  ``core/models.py`` (``SMSDelivery``, ``SMSConfiguration``).

Nothing here may claim a capability the repository does not implement. Where a
policy is undecided the answer directs the visitor to contact Edensys rather
than inventing a commitment.

Templates render this content; they must never restate it. To change copy,
change it here.
"""

# ---------------------------------------------------------------------------
# Calls to action
# ---------------------------------------------------------------------------
PRIMARY_CTA_LABEL = "Request a Demo"
SECONDARY_CTA_LABEL = "Contact Us"
EXPLORE_CTA_LABEL = "Explore Features"
LOGIN_CTA_LABEL = "Login"

HEADLINE = (
    "The school management system for Ghanaian schools, from KG to SHS."
)
SUBHEADLINE = (
    "One system for student records, timetables, marks and report cards, "
    "school fees and messages to parents. SHS and SHTS schools also get "
    "houses, exeats, roll call and gate control."
)

PRODUCT_SUMMARY = (
    "A complete school management system for Ghanaian KG, Primary, JHS, SHS "
    "and SHTS schools."
)

# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------
NAV_LINKS = (
    {"label": "Features", "url_name": "website:features", "key": "features"},
    {"label": "How it works", "url_name": "website:how_it_works", "key": "how_it_works"},
    {"label": "Pricing", "url_name": "website:pricing", "key": "pricing"},
    {"label": "FAQs", "url_name": "website:faq", "key": "faq"},
    {"label": "Contact", "url_name": "website:contact", "key": "contact"},
)

FOOTER_LINKS = (
    {"label": "Home", "url_name": "website:home"},
    {"label": "Features", "url_name": "website:features"},
    {"label": "How it works", "url_name": "website:how_it_works"},
    {"label": "Pricing", "url_name": "website:pricing"},
    {"label": "FAQs", "url_name": "website:faq"},
    {"label": "Support", "url_name": "website:services"},
    {"label": "Contact", "url_name": "website:contact"},
)

# ---------------------------------------------------------------------------
# Features — one entry per verified capability
# ---------------------------------------------------------------------------
FEATURES = (
    {
        "key": "student-records",
        "number": "01",
        "title": "Student records, bulk import & bed placement",
        "summary": (
            "A guided 3-step profile for every student, with bed placement for "
            "SHS and SHTS boarders, inside your school's isolated database."
        ),
        "benefit": (
            "Staff stop juggling parallel spreadsheets, whole classes import "
            "cleanly, and in a boarding school every bed is accounted for."
        ),
        "badge": "All levels · CSSPS and beds for SHS",
        "screen": {
            "src": "img/eden/screens/students.webp",
            "alt": (
                "Student registry listing students with their class and day "
                "or boarding status, and buttons to register or import."
            ),
            "caption": "Student registry",
        },
        "points": (
            "Guided 3-step registration wizard (Identity & Bio, Academics & "
            "Cascading Placement, Guardians & Review) with instant portrait "
            "preview and automatic low-bandwidth compression.",
            "Live guardian phone recognition: entering a parent's phone "
            "surfaces existing siblings and lets staff link the guardian in "
            "one click without duplicate records.",
            "For SHS and SHTS, a strict hierarchy (Programme → Class Group, House → "
            "Dormitory → Room → Bed) with double-decker bunk labels "
            "(Bed 1 · Upper, Bed 1 · Lower, Single).",
            "Visual House Bunk Charts with direct vacant-bed assignment, "
            "one-step bulk room + auto-bunk allocation, and safe two-phase "
            "bed swapping.",
            "Bulk roster & Ghanaian CSSPS placement import from Excel (.xlsx) "
            "or CSV (up to 10 MB / 2,000 rows) supporting BECE index numbers "
            "and optional auto-admission generation.",
            "Atomic import validation refuses duplicate admission/index "
            "numbers, gender-incompatible dormitories, and room-capacity "
            "overflows—never silently overwriting existing students.",
            "Cohort promotion moves a whole class up one level into the next "
            "academic year after a preview, without rebuilding each profile.",
            "Time-bound dormitory capacity exceptions record the reason, "
            "approving officer, additional beds and end date instead of "
            "informally overfilling a room.",
        ),
    },
    {
        "key": "admissions",
        "number": "02",
        "title": "Admissions, transfers & family contacts",
        "summary": (
            "One record that follows a child from application to leaving, with "
            "the people the school may and must not hand them to."
        ),
        "benefit": (
            "Nobody joins, leaves or is collected without a record of who "
            "agreed to it and when."
        ),
        "badge": "All levels",
        "points": (
            "Admission applications with your school's own document checklist. "
            "An applicant can be accepted only when every required document "
            "has been checked.",
            "An accepted applicant becomes a student without typing the "
            "details again.",
            "Transfers, withdrawals and returns carry a date and a reason, and "
            "are final only when the person with the final say approves them.",
            "A student who leaves keeps their history, and a student who "
            "returns continues the same record.",
            "A contact list for each child shows who to call first and who may "
            "collect them.",
            "A person can be blocked from collecting a child. Staff see a "
            "clear warning, and messages about that child stop going to them.",
        ),
    },
    {
        "key": "teaching",
        "number": "03",
        "title": "Timetables, class registers & report cards",
        "summary": (
            "Timetables, lesson attendance, marks and printed results, with "
            "grades that fit each level."
        ),
        "benefit": (
            "Teachers enter marks once, a second person checks them, and "
            "report cards come from the same record."
        ),
        "badge": "All levels · Second-person approval",
        "screen": {
            "src": "img/eden/screens/report-card.webp",
            "alt": (
                "Printable report card for one SHS student, with marks, "
                "grades and positions for each subject."
            ),
            "caption": "Student report card",
        },
        "points": (
            "Timetables are generated from your subjects, classes and "
            "teachers, and can be adjusted and printed for a class or a "
            "teacher.",
            "Teachers take attendance for their own lessons.",
            "Results are final only after someone other than the teacher "
            "approves them. Results printed earlier are marked Provisional.",
            "Every changed mark keeps the old mark, the new mark, the person "
            "and the time.",
            "Printable class broadsheets and student report cards.",
            "JHS uses the NaCCA scale. SHS and SHTS start with A1 to F9, and "
            "KG and Primary can add their own grades.",
            "SHS and SHTS students can take a subject taught to another "
            "class.",
        ),
    },
    {
        "key": "fees",
        "number": "04",
        "title": "School fees",
        "summary": (
            "Prices, student bills, payments and receipts, with approval for "
            "anything out of the ordinary."
        ),
        "benefit": (
            "The bursar can see who owes, and every discount, refund and "
            "correction shows who approved it."
        ),
        "badge": "All levels · Bursar's own pages",
        "screen": {
            "src": "img/eden/screens/fees.webp",
            "alt": (
                "Fees page with the money received today, the total still "
                "owed and a search for a student's account."
            ),
            "caption": "School fees for the bursar",
        },
        "points": (
            "Prices for each term can differ by school level, class year, and "
            "day or boarding students.",
            "Cash, bank and mobile money payments are entered by hand, and "
            "each one has a printable receipt.",
            "A printable list shows every student who owes and how much.",
            "Discounts, scholarships, refunds, reversals and cancelled bills "
            "need approval.",
            "Bills and payments are never edited or deleted. Mistakes are "
            "cancelled or reversed and stay on the record.",
            "Daily cash closing compares the money counted with the money "
            "recorded, and a difference needs a note.",
        ),
    },
    {
        "key": "welfare",
        "number": "05",
        "title": "Sick bay & guidance",
        "summary": (
            "A sick bay register and private counselling cases, each open only "
            "to the staff who need it."
        ),
        "benefit": (
            "Students get help quickly, and their private information stays "
            "with the people helping them."
        ),
        "badge": "All levels · Restricted access",
        "points": (
            "Sick bay check-in and check-out for any student, day or boarding.",
            "Teachers and other staff can refer a student to a Counsellor.",
            "Only Counsellors can read guidance notes in the system. "
            "Administrators see that a case exists and its status, never the "
            "notes.",
            "The person who made a referral sees its status, and an outcome if "
            "the Counsellor shares one.",
        ),
    },
    {
        "key": "roll-call",
        "number": "06",
        "title": "Boarding roll calls, offline capture & muster sheets",
        "summary": (
            "Structured dorm attendance with offline resilience, gate sync, "
            "and printable power-outage muster sheets."
        ),
        "benefit": (
            "Absences are recorded against a named session, students on "
            "approved exeats are never falsely chased, and every absence has "
            "a clear follow-up path."
        ),
        "badge": "SHS and SHTS only · Offline-ready",
        "screen": {
            "src": "img/eden/screens/roll-call.webp",
            "alt": (
                "Evening roll call for one house, with present and absent "
                "totals above the list of boarders."
            ),
            "caption": "Evening roll call for one house",
        },
        "points": (
            "Sessions open for a house or assigned dormitory with every "
            "boarder starting unmarked and real-time present/absent/exeat "
            "counts.",
            "Students with a recorded gate departure are marked On Exeat "
            "automatically so night roll calls stay synchronized with the gate.",
            "Browser offline queue lets staff continue marking attendance "
            "through temporary Wi-Fi drops and sync once reconnected.",
            "Printable A4 Roll-Call Muster Sheet grouped by dormitory and "
            "room for power outages (dumsor) and physical lights-out rounds, "
            "pre-highlighting boarders on active approved exeats.",
            "Unfinished sessions expire automatically after one hour; "
            "unexcused absences enter a follow-up queue that can record "
            "resolutions or escalate directly into conduct records.",
            "House-scoped roll-call correction review and conflict flagging "
            "whenever a roll call disagrees with a gate movement.",
        ),
    },
    {
        "key": "exeat",
        "number": "07",
        "title": "Exeat approvals, guardian consent & policy control",
        "summary": (
            "End-to-end exeat governance from request and guardian consent "
            "through daytime policy enforcement and reconciliation."
        ),
        "benefit": (
            "Schools gain verifiable parent consent without forcing parents "
            "to create accounts, plus audited controls for after-hours "
            "emergencies."
        ),
        "badge": "SHS and SHTS only · Guardian consent",
        "screen": {
            "src": "img/eden/screens/exeat-create.webp",
            "alt": (
                "New exeat request for a boarder, with the type, destination "
                "and times filled in."
            ),
            "caption": "New exeat request",
        },
        "points": (
            "Numbered exeat passes per academic term carrying category, "
            "reason, destination, and expected departure/return windows.",
            "Online Guardian Consent: parents receive a single-use, expiring "
            "SMS link to approve or decline from their phone with no login "
            "required.",
            "Verbal Phone-Call Consent: housemasters and senior staff can log "
            "verified telephone consent with mandatory call notes and an "
            "officer audit snapshot, invalidating the online link.",
            "Exeat Approvals Hub scoped by house or school, supporting bulk "
            "approval, inline rejection remarks, consent link reissuance, "
            "and pre-departure cancellation notices.",
            "Each school sets its own departure hours, which are checked when a "
            "pass is created; Emergency and Medical passes support audited "
            "overrides that enter a mandatory 24-hour senior post-hoc review "
            "queue.",
            "Missing-gate-scan reconciliation records an explicit outcome and "
            "reason, while overdue returns automatically raise staff alerts "
            "and guardian reminders.",
        ),
    },
    {
        "key": "gate",
        "number": "08",
        "title": "Gate QR terminal, movement logs & visitor register",
        "summary": (
            "Dedicated security-gate interface for QR pass verification, "
            "student transit logging, and visiting-day visitor control."
        ),
        "benefit": (
            "Gate officers verify passes in seconds, hand over shifts with "
            "printed off-campus manifests, and keep a digital visitor logbook."
        ),
        "badge": "SHS and SHTS only · QR scanner",
        "screen": {
            "src": "img/eden/screens/gate.webp",
            "alt": (
                "Gate page with QR pass checking, students who are out now "
                "and approved passes waiting to leave."
            ),
            "caption": "Gate and student movement",
        },
        "points": (
            "Built-in camera QR code scanner and fast pass lookup displaying "
            "student portrait, approval status, and guardian consent badge.",
            "One-tap actual departure and actual return logging that feeds "
            "directly into evening roll calls and overdue tracking.",
            "Printable A4 landscape Gate Transit & Movement Handover Sheet "
            "listing every student currently off-campus and approved passes "
            "awaiting departure for guard shift changes.",
            "Gate Visitor Register & Visiting-Day Entry/Exit Log recording "
            "visitor name, phone, Ghana Card ID, relationship, student/host "
            "visited, badge number, and gate post.",
            "One-click visitor checkout, bulk checkout, and persistent "
            "Overnight / Overstay badges across day boundaries with a "
            "printable physical logbook.",
            "Movements past expected return automatically surface in the "
            "overdue monitor and trigger late-return incident follow-up.",
            "Gate duty assignments cover scheduled shifts and temporary cover, "
            "with an approving officer, start/end times and a recorded reason.",
        ),
    },
    {
        "key": "id-cards",
        "number": "09",
        "title": "Student ID cards with privacy-preserving QR codes",
        "summary": (
            "Printable dual-sided CR80 student cards generated in bulk with "
            "unguessable verification codes."
        ),
        "benefit": (
            "Anyone scanning a card in public can confirm whether a movement "
            "is authorised without a single piece of student PII being exposed."
        ),
        "badge": "CR80 bulk export · Zero-PII public check",
        "points": (
            "CR80 dual-sided card layout with student portrait, school crest, "
            "and QR code exported in bulk so an entire cohort prints from one "
            "job.",
            "Each QR code embeds a random, unguessable token—never the "
            "student's name or admission number.",
            "For SHS and SHTS students, the public verification page confirms "
            "only whether an approved movement is active and departed. It never "
            "reveals name, photo, admission number, or destination.",
            "Verification pages carry strict noindex headers so search "
            "engines never crawl or cache student pass checks.",
            "Lost or damaged cards can be invalidated immediately and "
            "reissued with a fresh rotated token.",
            "Includes a built-in movement-concern reporting form so a member "
            "of the public can flag a suspicion straight to boarding staff.",
        ),
    },
    {
        "key": "sms",
        "number": "10",
        "title": "Parent & guardian SMS notifications",
        "summary": (
            "Tracked text messages for every step of an exeat, and approved "
            "group notices to parents at any level."
        ),
        "benefit": (
            "Guardians hear from the school in time, and the school sees the "
            "honest delivery status of every message."
        ),
        "badge": "Secondary fallback · Honest delivery trace",
        "screen": {
            "src": "img/eden/screens/guardian-sms.webp",
            "alt": (
                "Group SMS page with a message to JHS 3 parents and the "
                "number of phone numbers it will reach."
            ),
            "caption": "Group SMS to parents",
        },
        "points": (
            "Lifecycle SMS events: request received (with online consent "
            "link), approved, rejected, cancelled, left campus, safe return, "
            "and daily overdue reminders.",
            "Secondary guardian fallback automatically routes alerts and "
            "active consent links when the primary number cannot be reached.",
            "Queued background dispatch with automatic retries prevents "
            "temporary provider outages from dropping messages or slowing "
            "down staff actions.",
            "Honest delivery tracking displays real status (queued, sent, "
            "delivered, failed with provider error) directly on each exeat.",
            "Dual-switch protection: SMS starts off by default and requires "
            "both a subscription entitlement and the school's own toggle.",
            "Monthly SMS quota monitoring with automated low-quota alerts "
            "and a full SMS usage audit report.",
            "Guardian Group SMS can go to a class year in any school, or to "
            "all boarders or one house in an SHS or SHTS. The person with the "
            "final say approves ordinary messages, while an audited emergency "
            "broadcast sends immediately and is reviewed afterwards.",
            "A manual opt-out register records guardian requests to stop "
            "messaging, and no SMS is queued to a number on that register.",
        ),
    },
    {
        "key": "reports",
        "number": "11",
        "title": "17 operational reports & daily boarding digest",
        "summary": (
            "Categorised institutional intelligence across five domains with "
            "executive verdicts, scheduled emails, and morning digests."
        ),
        "benefit": (
            "Headmasters and senior housemasters walk into meetings and "
            "inspections with instant, print-ready answers—never manual tallies."
        ),
        "badge": "17 reports · 5 categories · 05:30 daily digest",
        "screen": {
            "src": "img/eden/screens/reports.webp",
            "alt": (
                "Reports page with the report list, filters and a summary of "
                "beds in use."
            ),
            "caption": "Reports and analytics",
        },
        "points": (
            "17 operational reports organised into 5 categories: Housing & "
            "Beds, Roll Call & Attendance, Exeats & Movement, Conduct & "
            "Welfare, and Staff & System Hygiene. Most of them cover boarding, "
            "so a school without SHS or SHTS students uses fewer.",
            "Executive verdict banners at the top of every report summarise "
            "the key takeaway before staff inspect the underlying tables.",
            "Boarding KPIs, occupancy and demographic breakdowns across "
            "houses, dormitories, rooms, and academic programmes.",
            "Print-friendly institutional layouts and sanitized CSV exports "
            "(with formula-injection protection) for further analysis.",
            "For SHS and SHTS, a Daily Morning Boarding Digest (05:30) notifying "
            "housemasters (house-scoped) and senior staff (school-wide) of "
            "off-campus, overdue, pending, and unplaced counts.",
            "Scheduled report email delivery plus a full Configuration Audit "
            "Trail showing who changed any school setting and when.",
        ),
    },
    {
        "key": "conduct",
        "number": "12",
        "title": "Conduct, late-return incidents & dispute resolution",
        "summary": (
            "Structured disciplinary logging, late-return case resolution, "
            "dispute tracking, and teacher quick lookup."
        ),
        "benefit": (
            "Schools maintain a consistent, defensible pastoral record with "
            "attributed corrections instead of informal notes."
        ),
        "badge": "Late returns · Disputes · Teacher lookup",
        "points": (
            "Disciplinary records with configurable conduct categories, "
            "severity levels, action taken, and term vs. all-time filtering.",
            "Incidents can be raised directly from an unresolved roll-call "
            "absence or logged by teaching staff via Teacher Quick Lookup.",
            "For SHS and SHTS, a Late-Return Incident workflow tied directly "
            "to overdue gate movements.",
            "Dispute Cases queue with interactive status filtering (All, "
            "Open, Under review, Resolved) for contesting attendance or "
            "movement flags.",
            "Original entries are preserved: corrections are timestamped and "
            "attributed rather than silently overwritten or deleted.",
            "Critical incidents trigger immediate notifications for the staff "
            "responsible for student conduct.",
        ),
    },
    {
        "key": "staff-invitations",
        "number": "13",
        "title": "Staff accounts & invitations",
        "summary": (
            "Invite staff with a one-time code, and they create their own "
            "accounts."
        ),
        "benefit": (
            "A new term's staff can be invited in one go, and nobody has to "
            "make up or share passwords for other people."
        ),
        "badge": "All levels · Headmaster and administrators",
        "screen": {
            "src": "img/eden/screens/staff-invitations.webp",
            "alt": (
                "Staff invitations page showing who was invited, their role, "
                "and whether each code was sent or used."
            ),
            "caption": "Staff invitations",
        },
        "points": (
            "Invite one person, or up to 100 at a time from an Excel or CSV "
            "list. The list is checked first, and nothing is sent until you "
            "confirm.",
            "Send the code by SMS or email, or show it on screen and hand it "
            "over yourself.",
            "Each code works once and stops working after 7 days.",
            "You choose the person's role, and their house or campus, before "
            "the code is sent. They cannot change it when they join.",
            "Headmaster and System Administrator accounts cannot be created "
            "with a code.",
            "See which invitations are open, used, expired or not sent, and "
            "send one again or cancel it.",
        ),
    },
)

# ---------------------------------------------------------------------------
# Real application screens. The school and people in them are made up.
# ---------------------------------------------------------------------------
HOME_SCREENS = (
    {
        "src": "img/eden/screens/dashboard.webp",
        "alt": (
            "School dashboard with student numbers, beds in use, students "
            "who are out, and sick bay and conduct counts."
        ),
        "caption": "School dashboard",
        "detail": "Students, beds and movement at a glance",
        "feature_key": "reports",
    },
    {
        "src": "img/eden/screens/report-card.webp",
        "alt": (
            "Report card for one SHS student, with marks, grades and "
            "positions for each subject."
        ),
        "caption": "Report cards",
        "detail": "Marks approved by a second person, ready to print",
        "feature_key": "teaching",
    },
    {
        "src": "img/eden/screens/fees.webp",
        "alt": (
            "Fees page showing money received today, the total still owed "
            "and a search for a student's account."
        ),
        "caption": "School fees",
        "detail": "Bills, payments and receipts in one place",
        "feature_key": "fees",
    },
    {
        "src": "img/eden/screens/guardian-sms.webp",
        "alt": (
            "Group SMS page with a message to JHS 3 parents and the number "
            "of phone numbers it will reach."
        ),
        "caption": "Group SMS to parents",
        "detail": "Written by one person, approved by another",
        "feature_key": "sms",
    },
)

# ---------------------------------------------------------------------------
# Services — proposed offerings, awaiting confirmation
# ---------------------------------------------------------------------------
SERVICES_INTRO = (
    "Support is agreed with each school. These are the areas we can discuss "
    "after the system is in use; the exact scope and any cost are confirmed "
    "before work begins."
)

SERVICES_PROVISIONAL_NOTE = (
    "Service scope is confirmed per school. Nothing in this section should be "
    "read as a service-level commitment, a guaranteed response time, or a "
    "promise of on-site attendance."
)

SERVICES = (
    {
        "number": "01",
        "title": "Subscription and account support",
        "body": (
            "Managing your school's account: onboarding new staff as duties "
            "change, reviewing usage against your plan, and answering "
            "questions about your subscription."
        ),
    },
    {
        "number": "02",
        "title": "Technical assistance",
        "body": (
            "Support when something is not behaving as expected, including "
            "access to the school's environment with a time-limited, logged "
            "grant where that is necessary to investigate."
        ),
    },
    {
        "number": "03",
        "title": "SMS configuration and guardian-consent guidance",
        "body": (
            "Assistance setting up guardian SMS notifications and online "
            "consent links, plus practical guidance on message volume so "
            "monthly quota is used deliberately."
        ),
    },
)

# ---------------------------------------------------------------------------
# How it works
# ---------------------------------------------------------------------------
STEPS = (
    {
        "number": "1",
        "title": "Discuss the school's requirements",
        "body": (
            "We walk through how your school actually runs — registers, "
            "results, fees and messages to parents, plus houses, exeats and "
            "gate control for SHS and SHTS — and confirm which roles need "
            "access."
        ),
    },
    {
        "number": "2",
        "title": "Configure the school and authorised users",
        "body": (
            "Your school gets its own isolated environment and verified "
            "domain. Academic year and terms, classes, subjects, fee prices "
            "and staff accounts are set up first, with houses, dormitories "
            "and exeat categories for SHS and SHTS."
        ),
    },
    {
        "number": "3",
        "title": "Bring in your student records",
        "body": (
            "Student rosters or CSSPS placement sheets are imported in bulk "
            "— or entered via the 3-step wizard — and placed in their classes. "
            "SHS and SHTS boarders are then given rooms and beds."
        ),
    },
    {
        "number": "4",
        "title": "Begin using the system",
        "body": (
            "Class registers, marks, fees and messages come into use as your "
            "staff are ready, followed by roll call, exeats and gate control "
            "in an SHS or SHTS."
        ),
    },
)

# ---------------------------------------------------------------------------
# Frequently asked questions
# ---------------------------------------------------------------------------
FAQS = (
    {
        "question": "What exactly is SUKORA?",
        "category": "The system",
        "answer": (
            "It is a complete school management system for KG, Primary, JHS, "
            "SHS and SHTS. Staff manage student records, timetables, marks, "
            "fees and messages to parents in one place. SHS and SHTS schools "
            "also manage houses, exeats, roll call and the gate."
        ),
        "related_url": "website:features",
        "related_label": "Explore system features",
    },
    {
        "question": "Is this a website or an installed program?",
        "category": "The system",
        "answer": (
            "It is a web app staff use in a browser on a computer or phone. "
            "The project can be installed from the browser as a Progressive "
            "Web App; there is no separate app-store download."
        ),
        "related_url": "website:features",
        "related_label": "See the system features",
    },
    {
        "question": "Can one school see another school's students?",
        "category": "The system",
        "answer": (
            "Each school has its own isolated data schema, and staff access is "
            "restricted by role and school. Read the Privacy Policy for more "
            "about how school information is handled."
        ),
        "related_url": "website:privacy",
        "related_label": "Read the Privacy Policy",
    },
    {
        "question": "How are student records, CSSPS intakes and beds handled?",
        "category": "Student records",
        "answer": (
            "Staff can register students or import Excel/CSV rosters, including "
            "CSSPS intake lists. For SHS and SHTS boarders, records include "
            "house, dormitory, room and bed; the Features page has the full "
            "workflow."
        ),
        "related_url": "website:features",
        "related_anchor": "student-records",
        "related_label": "Student records and placement",
    },
    {
        "question": "How does roll call work — including during power outages (dumsor)?",
        "category": "SHS and SHTS",
        "answer": (
            "Staff record attendance for a house or dormitory. The system "
            "supports offline queuing for connection drops and printable "
            "muster sheets for physical rounds."
        ),
        "related_url": "website:features",
        "related_anchor": "roll-call",
        "related_label": "Roll-call details",
    },
    {
        "question": "How do exeats and guardian consent work without parent logins?",
        "category": "SHS and SHTS",
        "answer": (
            "Guardians can approve or decline an exeat through a single-use "
            "SMS link without creating an account. Authorised staff can also "
            "record phone consent."
        ),
        "related_url": "website:features",
        "related_anchor": "exeat",
        "related_label": "Exeat and consent details",
    },
    {
        "question": "What happens at the school gate and on visiting days?",
        "category": "SHS and SHTS",
        "answer": (
            "Gate staff can verify passes, record departures and returns, and "
            "keep a visitor register. These workflows are described on the "
            "Features page."
        ),
        "related_url": "website:features",
        "related_anchor": "gate",
        "related_label": "Gate and visitor features",
    },
    {
        "question": "What does scanning a student ID card actually reveal?",
        "category": "SHS and SHTS",
        "answer": (
            "The public check shows movement status, not a student's name, "
            "photograph, admission number or destination. See the Features "
            "page for the ID-card workflow."
        ),
        "related_url": "website:features",
        "related_anchor": "id-cards",
        "related_label": "Student ID card details",
    },
    {
        "question": "How do guardian text messages work, and what do they cost?",
        "category": "Pricing",
        "answer": (
            "Schools can text guardians about exeats and send approved group "
            "notices. SMS is charged separately from the subscription. Check "
            "the Pricing page for current published information."
        ),
        "related_url": "website:pricing",
        "related_label": "See pricing information",
    },
    {
        "question": "How much does the system cost?",
        "category": "Pricing",
        "answer": (
            "Pricing depends on the school's setup. Check the Pricing page "
            "for current published information or ask us for a school-specific "
            "figure."
        ),
        "related_url": "website:pricing",
        "related_label": "Pricing information",
    },
    {
        "question": "How long does onboarding take?",
        "category": "Getting started",
        "answer": (
            "Timing depends on the school's roster and setup. We agree a "
            "practical sequence with the school rather than promise a fixed "
            "duration."
        ),
        "related_url": "website:how_it_works",
        "related_label": "See the setup steps",
    },
    {
        "question": "How do staff get their accounts?",
        "category": "Getting started",
        "answer": (
            "The Headmaster or an administrator invites them with a one-time "
            "code, by SMS, by email or in person. Each person uses the code "
            "to create their own account. Many staff can be invited at once "
            "from an Excel or CSV list."
        ),
        "related_url": "website:features",
        "related_anchor": "staff-invitations",
        "related_label": "Staff accounts and invitations",
    },
    {
        "question": "Will our staff be trained?",
        "category": "Support",
        "answer": (
            "Staff orientation can be discussed during onboarding. Its scope "
            "and any cost are agreed with each school."
        ),
        "related_url": "website:services",
        "related_label": "Support information",
    },
    {
        "question": "What support is available after we go live?",
        "category": "Support",
        "answer": (
            "Account and technical assistance can be discussed per school. "
            "Response times and service levels are agreed directly, not "
            "published as guarantees."
        ),
        "related_url": "website:services",
        "related_label": "Support information",
    },
    {
        "question": "How do we see the system before committing?",
        "category": "Getting started",
        "answer": (
            "Request a demonstration and tell us which parts of the system you "
            "want to see."
        ),
        "related_url": "website:demo_request",
        "related_label": "Request a demo",
    },
    {
        "question": "Who owns the system, and is it linked to a particular school?",
        "category": "The system",
        "answer": (
            "Eden Creative Systems (Edensys) develops and owns the system. "
            "No school is presented as its owner or commercial endorser."
        ),
    },
)

# ---------------------------------------------------------------------------
# Privacy and trust statements — every claim below is verifiable in source
# ---------------------------------------------------------------------------
TRUST_FACTS = (
    {
        "title": "Each school's data is isolated",
        "body": (
            "Every school is provisioned into its own PostgreSQL schema. A "
            "request is served only against the school whose verified domain "
            "it arrived on, and an unregistered hostname is rejected rather "
            "than resolved to any school's data."
        ),
    },
    {
        "title": "Permissions are enforced on the server",
        "body": (
            "Role restrictions are applied in the application itself, not "
            "merely hidden in the interface. A housemaster's access to "
            "student records, approvals, roll calls and corrections is "
            "strictly limited to their own house."
        ),
    },
    {
        "title": "Student photographs are protected & private",
        "body": (
            "Portraits are stored outside the public web directory, served "
            "with strict no-store privacy headers only to authenticated "
            "staff, and never exposed on public QR verification pages."
        ),
    },
    {
        "title": "Short-lived sessions & signed password resets",
        "body": (
            "Staff sessions expire after 30 minutes of inactivity and end "
            "when the browser closes. Password resets use cryptographically "
            "signed, single-use links that expire automatically after 24 hours."
        ),
    },
    {
        "title": "Abuse is rate limited",
        "body": (
            "Sign-in attempts, public forms and verification endpoints are "
            "rate limited by client address, and forms are protected against "
            "cross-site request forgery."
        ),
    },
    {
        "title": "Privileged changes are logged",
        "body": (
            "Configuration edits, staff account changes, guardian phone "
            "consent records, emergency overrides and disciplinary "
            "corrections are recorded with the user responsible and timestamp."
        ),
    },
    {
        "title": "Daily checksum-verified offsite backups",
        "body": (
            "School schemas are backed up daily with SHA checksums and synced "
            "offsite. Restores verify archive integrity before writing and "
            "never drop or overwrite an existing database."
        ),
    },
    {
        "title": "Transport is encrypted",
        "body": (
            "In production the service runs over HTTPS only with HTTP/2, "
            "HSTS, secure session and CSRF cookies, and a restrictive Content "
            "Security Policy."
        ),
    },
)

TRUST_LIMITS = (
    "No system can guarantee absolute security, and this one does not claim "
    "to. Eden Creative Systems makes no claim of formal certification against "
    "any security or privacy standard, and publishes no availability "
    "guarantee. Your school remains responsible for the accuracy of the "
    "records it holds and for deciding who on its staff should have access."
)

# ---------------------------------------------------------------------------
# Authentic product preview & multi-screen workspace snapshots
# ---------------------------------------------------------------------------
# Styled directly after the real dark-navy application UI (`templates/base.html`,
# `house_bunk_chart.html`, `approvals_hub.html`, `gate_dashboard.html`,
# `reports/dashboard.html`). All names, references, and numbers are synthetic
# examples — no real student record or school identity appears anywhere here.
PRODUCT_PREVIEW = {
    "disclaimer": (
        "Authentic interface preview modeled on the live application. All "
        "student initials, house names, pass references and counts shown are "
        "synthetic examples."
    ),
    "school_label": "Demo Senior High School",
    "term_label": "2026/27 · Term 1",
    "sidebar_nav": (
        {"label": "Dashboard", "active": False},
        {"label": "Houses & Dorms", "active": True, "badge": "4"},
        {"label": "Student Registry", "active": False},
        {"label": "Exeats & Movement", "active": False, "badge": "3"},
        {"label": "Roll Call", "active": False},
        {"label": "Gate Terminal", "active": False},
        {"label": "Conduct", "active": False},
        {"label": "Reports (17)", "active": False},
    ),
    "roll_call": {
        "title": "Evening Roll Call · Lights-Out",
        "meta": "House 2 (Unity) · Boys' Block B · Offline queue ready",
        "stats": (
            {"label": "Present", "value": "184", "tone": "green"},
            {"label": "On Exeat", "value": "6", "tone": "blue"},
            {"label": "Absent", "value": "2", "tone": "amber"},
        ),
        "rows": (
            {"name": "K. Mensah", "room": "B-12 · Bed 1 Upper", "status": "Present", "tone": "green"},
            {"name": "E. Boateng", "room": "B-12 · Bed 1 Lower", "status": "Present", "tone": "green"},
            {"name": "Y. Osei", "room": "B-12 · Bed 2 Upper", "status": "On Exeat (Gate)", "tone": "blue"},
            {"name": "D. Appiah", "room": "B-12 · Bed 2 Lower", "status": "Absent · Follow-up", "tone": "amber"},
        ),
    },
    "exeat": {
        "title": "Exeat Approvals Hub",
        "meta": "House 2 Queue · Guardian consent verified",
        "rows": (
            {
                "reference": "EX-2026-0418",
                "detail": "Medical · District Hospital · Online consent: Approved",
                "window": "Out 10:30 · Back 16:00 (Daytime)",
                "status": "Ready to approve",
                "tone": "amber",
            },
            {
                "reference": "EX-2026-0417",
                "detail": "Family · Home visit · Phone consent logged",
                "window": "Out 08:00 · Back 17:30",
                "status": "Approved",
                "tone": "green",
            },
            {
                "reference": "EX-2026-0416",
                "detail": "Emergency · Night override · 24h senior review",
                "window": "Expected back 15:00",
                "status": "Overdue",
                "tone": "red",
            },
        ),
    },
    "notifications": (
        "SMS delivered — Consent link sent to primary guardian",
        "Online consent recorded — Approved by guardian (no login)",
        "SMS delivered — Gate departure logged at Main Gate",
        "SMS delivered — Safe return confirmed at 15:42",
        "SMS queued — Overdue reminder (secondary guardian fallback)",
    ),
    "workspace_tabs": (
        {
            "id": "bunk-chart",
            "label": "Bunk Chart & Placement",
            "eyebrow": "Houses & Dorms › House 2 › Bunk Chart",
            "title": "Room B-12 · Double-Decker Bunk Allocation",
            "subtitle": (
                "Cascading House → Dormitory → Room → Bed placement with "
                "one-click vacant bed assignment and safe bed swapping."
            ),
            "metrics": (
                {"label": "Capacity", "value": "6 / 8 beds"},
                {"label": "Vacant", "value": "2 bunks"},
                {"label": "Unplaced in House", "value": "4 boarders"},
            ),
            "bunks": (
                {
                    "bunk": "Bunk 1",
                    "upper_label": "Bed 1 · Upper",
                    "upper_student": "K. Mensah · Form 2 Science",
                    "upper_state": "occupied",
                    "lower_label": "Bed 1 · Lower",
                    "lower_student": "E. Boateng · Form 2 Science",
                    "lower_state": "occupied",
                },
                {
                    "bunk": "Bunk 2",
                    "upper_label": "Bed 2 · Upper",
                    "upper_student": "Y. Osei · Form 3 General Arts",
                    "upper_state": "exeat",
                    "lower_label": "Bed 2 · Lower",
                    "lower_student": "Vacant · Assign unplaced boarder",
                    "lower_state": "vacant",
                },
                {
                    "bunk": "Bunk 3",
                    "upper_label": "Bed 3 · Upper",
                    "upper_student": "S. Owusu · Form 1 Visual Arts",
                    "upper_state": "occupied",
                    "lower_label": "Bed 3 · Lower",
                    "lower_student": "Vacant · Assign unplaced boarder",
                    "lower_state": "vacant",
                },
            ),
            "footnote": "Supports bulk room + automatic sequential bunk allocation and Form 1 CSSPS imports.",
        },
        {
            "id": "guardian-consent",
            "label": "Exeats & Guardian Consent",
            "eyebrow": "Exeats & Movement › Approvals Hub",
            "title": "Two-Way Guardian Consent & Policy Checks",
            "subtitle": (
                "Parents confirm requests via a single-use SMS link without "
                "creating an account, or staff log verified phone consent."
            ),
            "metrics": (
                {"label": "Pending", "value": "3 passes"},
                {"label": "Daytime Window", "value": "05:00 – 18:00"},
                {"label": "24h Override Review", "value": "1 item"},
            ),
            "passes": (
                {
                    "ref": "EX-2026-0418",
                    "student": "A. Frimpong · Form 3 Business",
                    "category": "Medical · District Hospital",
                    "consent": "Online SMS consent: Approved (10:12)",
                    "consent_tone": "green",
                    "status": "Ready for bulk approve",
                    "status_tone": "blue",
                },
                {
                    "ref": "EX-2026-0419",
                    "student": "M. Adjei · Form 2 Home Economics",
                    "category": "Family · Bereavement",
                    "consent": "Phone consent logged · Call notes attached",
                    "consent_tone": "amber",
                    "status": "Approved · Awaiting gate",
                    "status_tone": "green",
                },
                {
                    "ref": "EX-2026-0420",
                    "student": "K. Darko · Form 1 Agriculture",
                    "category": "Emergency · Night clinic referral",
                    "consent": "Audited override · Secondary SMS sent",
                    "consent_tone": "red",
                    "status": "24h senior review",
                    "status_tone": "red",
                },
            ),
            "footnote": "Honest SMS delivery trace shows queued, sent, delivered, or failed state per pass.",
        },
        {
            "id": "gate-visitors",
            "label": "Gate QR & Visitor Log",
            "eyebrow": "Operations › Gate Terminal & Visitor Register",
            "title": "Pass Verification & Visiting-Day Control",
            "subtitle": (
                "Camera QR scan confirms approved passes in seconds while "
                "the visitor logbook tracks parents, vendors, and badges."
            ),
            "metrics": (
                {"label": "Off Campus Now", "value": "6 boarders"},
                {"label": "Visitors On Site", "value": "14 active"},
                {"label": "Overstay Flags", "value": "0"},
            ),
            "gate_card": {
                "pass_ref": "EX-2026-0417 · QR Verified",
                "student": "Y. Osei · House 2 · Room B-12",
                "consent": "Guardian consent verified · Daytime window valid",
                "action": "Departure logged 08:14 · Main Gate",
            },
            "visitors": (
                {
                    "name": "G. Mensah (Parent)",
                    "detail": "Ghana Card verified · Visiting K. Mensah",
                    "badge": "Badge #V-14",
                    "status": "On Campus",
                    "tone": "green",
                },
                {
                    "name": "R. Tetteh (Supplier)",
                    "detail": "Main Gate · Kitchen provisions delivery",
                    "badge": "Badge #V-09",
                    "status": "Checked Out 11:20",
                    "tone": "slate",
                },
            ),
            "footnote": "Includes printable A4 Gate Transit Handover Sheet for security guard shift changes.",
        },
        {
            "id": "reports-digest",
            "label": "17 Reports & Digest",
            "eyebrow": "Reports › Categorised Institutional Directory",
            "title": "Executive Verdicts & Daily 05:30 Digest",
            "subtitle": (
                "17 operational reports across 5 categories with print-ready "
                "views, CSV exports, and automated morning briefings."
            ),
            "categories": (
                "Housing & Beds",
                "Roll Call & Attendance",
                "Exeats & Movement",
                "Conduct & Welfare",
                "Staff & System Hygiene",
            ),
            "verdict": (
                "96.4% bed utilisation across 6 houses · 4 unplaced boarders "
                "flagged for House 2 · 0 unresolved overnight gate mismatches."
            ),
            "digest_items": (
                {"label": "Total active boarders", "value": "1,420"},
                {"label": "Physically off-campus", "value": "6"},
                {"label": "Overdue returns", "value": "1"},
                {"label": "Open roll-call follow-ups", "value": "2"},
            ),
            "footnote": "Scheduled report emails and daily 05:30 digests run automatically without manual spreadsheets.",
        },
    ),
}

# ---------------------------------------------------------------------------
# Verified absences
# ---------------------------------------------------------------------------
# Each entry was checked against the codebase. Publishing what the system does
# *not* do prevents a school from buying on an assumption. Nothing here should
# be removed without first implementing the capability.
NOT_INCLUDED = (
    "No parent, guardian or student login — staff operate the system, while "
    "guardians confirm exeats via single-use SMS links.",
    "No house, exeat, roll call or gate pages for KG, Primary or JHS, even "
    "where the school has boarders.",
    "No online fee payments from parents — the bursar records cash, bank and "
    "mobile money payments by hand.",
    "No library, catering, clinical medical-chart or payroll records.",
    "No transport, vehicle or GPS tracking.",
    "No biometric or fingerprint capture — attendance is entered by staff "
    "(with printable muster sheets for power outages).",
    "No separate App Store or Play Store binary — installs directly from the "
    "browser as a lightweight Progressive Web App (PWA).",
    "No two-factor authentication or third-party single sign-on.",
    "No online card checkout — school enquiries are followed up directly by "
    "Edensys.",
)

# ---------------------------------------------------------------------------
# Rollout detail for the "How it works" page
# ---------------------------------------------------------------------------
ROLLOUT_PREPARATION = (
    {
        "title": "Your school's structure",
        "body": (
            "The levels, classes and subjects you teach, and the academic year "
            "and terms you operate. SHS and SHTS schools also need their "
            "houses, dormitories, rooms and beds."
        ),
    },
    {
        "title": "Which staff need access",
        "body": (
            "The headmaster, administrators, teachers, bursar and other staff "
            "who will use the system, plus house staff and gate officers in an "
            "SHS or SHTS, so permissions match your school from day one."
        ),
    },
    {
        "title": "Your student roster or CSSPS list",
        "body": (
            "Admission or BECE index numbers, names, gender, programmes, "
            "classes, and guardian contacts. A rough Excel or CSV sheet is "
            "enough to start — the import validates every row before writing."
        ),
    },
    {
        "title": "Your exeat & gate rules (SHS and SHTS)",
        "body": (
            "Who may approve passes, whether guardian SMS consent is required "
            "per category, and what the gate should verify before releasing a "
            "student."
        ),
    },
)

# ---------------------------------------------------------------------------
# Contact page
# ---------------------------------------------------------------------------
CONTACT_INTRO = (
    "The quickest way to reach us is by phone, WhatsApp or email. If you would "
    "rather we come back to you with times, use the demonstration request form "
    "and we will follow up."
)

CONTACT_RESPONSE_NOTE = (
    "We aim to respond to enquiries as promptly as we can. We do not publish a "
    "guaranteed response time, and we would rather be straight about that than "
    "promise one we cannot keep."
)

CONTACT_HELPFUL = (
    "Your school's name and where in Ghana you are.",
    "Which levels you teach, and whether you are asking about results, fees, "
    "messages to parents, boarding, exeats or something else.",
    "Roughly how many students you have, if you are asking about cost.",
    "Who at the school would join a demonstration, and their role.",
)

# ---------------------------------------------------------------------------
# Page metadata
# ---------------------------------------------------------------------------
PAGE_META = {
    "home": {
        "title": "School Management for Ghanaian Schools, KG to SHS",
        "description": (
            "Student records, timetables, marks, report cards, school fees and "
            "messages to parents for Ghanaian schools, with houses, exeats, "
            "roll call and gate control for SHS and SHTS."
        ),
    },
    "features": {
        "title": "System Features",
        "description": (
            "What SUKORA does: student records, admissions, timetables, report "
            "cards, fees, welfare, messages, reports and, for SHS and SHTS, "
            "houses, exeats, roll call and the gate."
        ),
    },
    "services": {
        "title": "School Support",
        "description": (
            "Discuss account, technical and guardian-messaging support for "
            "your school management system."
        ),
    },
    "how_it_works": {
        "title": "How it works",
        "description": (
            "Four steps from an initial discussion to a working school system: "
            "requirements, configuration, student records and a staged "
            "go-live."
        ),
    },
    "pricing": {
        "title": "Pricing",
        "description": (
            "Subscription pricing by number of students for the SUKORA school "
            "management system, with SMS charged separately per message sent."
        ),
    },
    "faq": {
        "title": "Frequently asked questions",
        "description": (
            "Concise answers about SUKORA, with links to "
            "feature, pricing, onboarding, support and privacy details."
        ),
    },
    "contact": {
        "title": "Contact",
        "description": (
            "Contact Eden Creative Systems about the SUKORA school management "
            "system by phone, WhatsApp or email, or request a demonstration."
        ),
    },
    "demo_request": {
        "title": "Request a Demo",
        "description": (
            "Request a demonstration of the SUKORA school management system for "
            "your school."
        ),
    },
    "privacy": {
        "title": "Privacy Policy",
        "description": (
            "How Eden Creative Systems handles information submitted through "
            "this website and information held in school environments."
        ),
    },
    "terms": {
        "title": "Terms of Service",
        "description": (
            "The terms that apply to use of this website and to evaluation of "
            "the SUKORA school management system."
        ),
    },
}

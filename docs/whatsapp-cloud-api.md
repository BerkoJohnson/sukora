# WhatsApp Cloud API integration

The school WhatsApp channel sends approved exeat updates and copies of approved
school group notices through Meta's WhatsApp Cloud API, and provides a built-in
two-way parent help menu and staff inbox (`/whatsapp/inbox/`). A school can use it
when its subscription includes Guardian Communication and it has its own WhatsApp
number (see **One number per school**). It is an optional channel, separate from
SMS.

## Meta setup

1. In Meta for Developers, create or select a WhatsApp-enabled app and add the
   WhatsApp product. Use the Meta-provided test phone number and test recipient
   while validating the integration.
2. Record the phone-number ID, a system-user access token, the app secret, and
   the Graph API version for that app. Keep these values in the server's secret
   environment only; do not put them in source control or browser-visible
   settings.
3. Create and obtain approval for three utility message templates in the same
   WhatsApp Business Account:
   - `school_exeat_update`, language `en_US`, with five body parameters in this
     order: guardian/staff name, student name, status text, exeat reference,
     expected return time. For example:
     `Hello {{1}}, update for {{2}}: exeat {{4}} is {{3}}. Expected return: {{5}}.`
   - `school_exeat_consent`, language `en_US`, with six body parameters in this
     order: guardian name, student name, status text, exeat reference,
     expected return time, single-use guardian consent URL. For example:
     `Hello {{1}}, {{2}} has a pending exeat ({{4}}, {{3}}). Expected return: {{5}}. Review and respond: {{6}}`
   - `school_notice`, language `en_US`, with two body parameters: guardian name,
     notice text. For example: `Hello {{1}}, school notice: {{2}}.`
4. Configure the Meta app's webhook callback as
   `https://<pilot-school-host>/webhooks/whatsapp/`, enter the same secret
   verification token configured below, and subscribe the WhatsApp account to
   the `messages` webhook field. The endpoint verifies `X-Hub-Signature-256`,
   updates delivery statuses (`sent`, `delivered`, `read`, `failed`), and
   processes inbound parent messages.
5. Ensure the application host is HTTPS-reachable and the Celery worker and
   Beat scheduler are running.

## Server environment

Set these variables in the server's secret environment:

| Variable | Purpose |
| --- | --- |
| `WHATSAPP_ACCESS_TOKEN` | System-user token authorized to send messages |
| `WHATSAPP_PHONE_NUMBER_ID` | Phone-number ID of the first school's number |
| `WHATSAPP_APP_SECRET` | Validates `X-Hub-Signature-256` webhook signatures |
| `WHATSAPP_VERIFY_TOKEN` | Verifies Meta's webhook subscription handshake |
| `WHATSAPP_GRAPH_API_VERSION` | Graph API version, formatted like `vNN.N` |
| `WHATSAPP_TENANT_SCHEMA` | Schema of the school that owns `WHATSAPP_PHONE_NUMBER_ID` |
| `WHATSAPP_PHONE_NUMBER_TENANT_MAP` | Numbers of further schools, as JSON: `{"<phone-number ID>": "<schema>"}` |
| `WHATSAPP_EXEAT_TEMPLATE` | Approved exeat template name (default `school_exeat_update`) |
| `WHATSAPP_EXEAT_CONSENT_TEMPLATE` | Approved exeat guardian consent template name with 6 parameters including the consent URL (default `school_exeat_consent`) |
| `WHATSAPP_NOTICE_TEMPLATE` | Approved notice template name (default `school_notice`) |
| `WHATSAPP_TEMPLATE_LANGUAGE` | Exact approved template locale (default `en_US`) |

Apply the tenant migration using the project's tenant-schema migration workflow
before enabling the channel. In the school Configuration hub, verify that the
WhatsApp setup checks pass, then enable WhatsApp. The channel remains off by
default; enabling or disabling it does not change the SMS switch.

## One number per school

Schools never share a number. A parent's reply goes to the school that owns the
number, so a shared one would show it to the wrong school.

- `WHATSAPP_PHONE_NUMBER_ID` belongs to the school in `WHATSAPP_TENANT_SCHEMA`.
- Add every other school's number to `WHATSAPP_PHONE_NUMBER_TENANT_MAP`. An entry
  there wins if it names the same number.
- A school without a number does not see WhatsApp and sends nothing. Its exeats and
  SMS carry on as normal.
- All numbers use the same access token, app secret, templates and webhook, so
  they must sit under the same Meta app and WhatsApp Business Account.
- One webhook address serves every school. Messages for a number that no school
  owns are ignored and logged.

## Consent and pilot limits

Record explicit opt-in in the student registration form for each guardian's
primary number, or for a staff member's number in staff account settings. The
school should retain its consent record. Alternate guardian numbers are not
used without their own consent record. Changing a recorded number clears its
opt-in; obtain consent again before re-enabling it.

Messages are queued only for opted-in contacts and use approved templates.
Meta test numbers can message only test recipients added in the Meta app.
Production delivery requires the account's business setup, approved templates,
and any required billing configuration. Check Meta's WhatsApp Manager for
current pricing and delivery status.

This integration supports:
- **Outbound templates:** exeat lifecycle updates (`school_exeat_update`) and
  approved group-notice copies (`school_notice`) for opted-in contacts.
- **Two-way pre-defined parent help menu:** When a parent messages first
  (`Hi`, `MENU`, `HELP`, or an interactive list tap), Meta opens a free 24-hour
  customer service window. No extra Meta templates are needed for replies inside
  that window.
  - Verified parent numbers (matched to an active student's primary or
    secondary guardian) can look up **Child Campus & Exeat Status** (`1`) and
    **House & Housemaster Contact** (`2`) if they have an SHS or SHTS child.
    Other parents see only the help questions. Unrecognized numbers never receive
    student-specific records.
  - All callers can browse school-configured **Pre-Defined Help Questions**
    (`WhatsAppHelpTopic`, managed in **Configuration → System → Pre-Defined
    WhatsApp Help Questions**; titles max 24 chars per Meta list limits).
  - Replying `0` (`staff`) or sending a free-form question flags the thread for
    staff attention in **WhatsApp Help (`/whatsapp/inbox/`)**.
  - Replying `STOP` opts out every guardian and staff member on that number and
    cancels template messages still waiting to go to it. To opt back in, record
    consent again on the student or staff record.
  - Emoji reactions are added to an existing thread. They get no reply and do not
    flag it for staff.
  - The greeting above the menu is set in **Configuration → System → Welcome
    message** (up to 600 characters).
- **Staff Help Inbox (`/whatsapp/inbox/`):** `Admin` and `Senior Housemaster`
  staff can inspect conversations, filter threads needing reply, insert
  pre-defined FAQ answers, mark conversations resolved, and send free-form
  manual replies while the 24-hour Meta service window is open.

Group-notice composition and approval still use the existing group-message
workflow, which requires SMS to be enabled when composing group campaigns. The
**Recent campaigns** list shows how many WhatsApp copies were delivered, sent,
waiting or failed. Emergency broadcasts go by SMS only. Line breaks in a notice
are sent as spaces, because Meta does not accept them in template text.

## Failed and delayed messages

- Outages and rate limits are retried. Errors that cannot fix themselves, such as a
  missing template or an expired token, fail at once with Meta's reason.
- `dispatch-queued-whatsapp-deliveries` also resends inbox replies that have waited
  more than five minutes. A reply is marked failed once the 24-hour window closes.
- Without a worker, webhooks are handled inside the request. Run
  `run_periodic_job dispatch-queued-whatsapp-deliveries` on a schedule there.

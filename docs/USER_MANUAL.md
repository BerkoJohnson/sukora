# SUKORA school management system — user manual

This is the plain-language operating guide for the pilot. It complements the
technical `README.md`. It does **not** replace school policy or the approved
decisions in `DECISIONS.md`.

## 1. Before you start

- Use your **named** account. Never share a login or use another person's
  account.
- Check that the correct academic term and house are selected before saving.
- If something looks wrong, record the facts and raise a dispute or notify the
  Senior Housemaster. Do not edit a closed record directly.
- SMS is disabled during the pilot. An action that shows “SMS queued” is not a
  guarantee that a guardian received a message.

### 1.1 What your school sees

SUKORA shows only what fits your school's levels (`D24`).

- **KG, Primary and JHS:** no programmes, exeats, gate, houses, dormitories or roll call. The
  person in charge of a class is the **Class Teacher**. Heads of department are for JHS only.
- **SHS and SHTS:** everything in this guide. The person in charge of a class is the
  **Form Master**.
- **Schools with both:** administrators see everything. Only SHS and SHTS students can have a
  programme, house or exeat. A teacher sees exeats only after being given an SHS or SHTS class.

Any student, day or boarding, can be checked in to the **Sick Bay**. In a basic school, reports
group students by class. When sending a message to parents, schools with KG, Primary or JHS can
choose **All students** or one class year. Parents see the exeat and housemaster options on
WhatsApp only if they have an SHS or SHTS child.

To add a student in a basic school, enter their details, choose the class, and add the parent or
guardian. The levels are set in **System Configuration → System Settings**. Settle all open exeats
before removing SHS or SHTS.

### 1.2 Headmaster and System Administrator

The Headmaster makes the final decisions. The System Administrator runs the system.

| Task | Headmaster | System Administrator |
|---|---|---|
| Accounts, settings, imports, student records, admissions | Yes | Yes |
| Record a payment, ask for a refund or discount | Yes | Yes |
| Approve refunds, discounts, reversals and cancelled bills; set fee prices | Yes | No |
| Finalise transfers, withdrawals and re-admissions | Yes | No |
| Approve exeats, emergency overrides and extra beds | Yes | No |
| Approve group messages and results | Yes | No |
| Block a person from collecting a child | Yes | Yes |
| Remove that block | Yes | No |

- **Until your school has an active Headmaster account, the System Administrator makes these decisions.**
- To add the first Headmaster, a System Administrator opens **Configuration → Staff** and chooses the
  **Headmaster** role. After that, only a Headmaster can add, change or remove a Headmaster account.
- Add a second Headmaster account for the person who acts when the Headmaster is away.
- If the only Headmaster leaves, ask Eden Sys to add the next one.
- Nobody approves their own message or override. When the Headmaster starts one, a System Administrator
  can be the second person.

## 2. Common tasks

### 2.1 Approve or reject an exeat

1. Open **Exeats → Pending approvals**.
2. Check the student, destination, dates, reason, and guardian details.
3. Approve only if the request is in your jurisdiction.
4. A rejection must include a clear reason so the requester can correct it.
5. Do not approve your own child's or relative's pass. Escalate it.
6. You cannot approve a request you made. It says **Waiting for someone else to approve**. Another approver, such
   as the Senior Housemaster, must decide. You can choose **Withdraw request** if it was a mistake. Only the
   Headmaster may approve their own request, and the pass then says so.

A medical/infirmary lead may approve only **Medical** passes. A Housemaster
initiates but does not authorize a general **Emergency** movement; the
Headmaster, Assistant Head (Domestic) or a Senior Housemaster authorizes it and
records the reason. The Headmaster or the Assistant Head (Domestic) reviews it
within 24 hours. Nobody reviews an override they authorized, and Senior
Housemasters do not review overrides.

### 2.2 Change an exeat time

Use **Reschedule** on the exeat. Record the reason and the new departure and
return times. Rescheduling is blocked after the gate has recorded departure.
Do not change times by editing the database or Django admin.

### 2.3 Record a gate departure or return

1. Verify the pass at **Gate → Verify pass**.
2. Confirm the student's identity and the pass status.
3. Use **Log Departure** or **Log Return** once. Do not repeat the action if the
   page is slow; refresh and check the movement record first.
4. A late return creates a late-return incident. Record the return even when it
   is late; do not leave the pass open to avoid the incident.

Gate-duty enforcement is opt-in. If it is enabled and you are not on the current
roster, ask the Senior Housemaster or an administrator to cover the gate.

Before logging a departure, choose who is collecting the student: a listed
contact, **Leaving on their own**, or **Someone else, approved by the office**
with their name and who approved it. Blocked people cannot be chosen. The
parent's departure SMS names who it was.

### 2.3a Reopening day: who is not back

For SHS and SHTS boarders.

1. The Headmaster, administrator, Domestic Head or Senior Housemaster opens
   **Reopening Day** and presses **Start reopening list**.
2. Housemasters and House Tutors press **Back at school** as their students
   arrive.
3. **Not back** lists the missing by house, with guardians' numbers.
4. The Headmaster or Domestic Head can press **Message parents of students not
   back**. A parent gets at most one of these texts a day, and SMS must be on.
5. Close the list when everyone is accounted for.

### 2.3b Speak-up box: reports without a name

1. The Administrator, Headmaster or Counsellor opens **Speak-up Box**, presses
   **Open the box** and prints the poster. The school needs an active School
   Counsellor account first.
2. Students scan the code and send a report. SUKORA keeps no name.
3. The Counsellor and the Headmaster are alerted and read the reports. A report
   marked **This is about the Headmaster** is shown to Counsellors only.
4. Readers note what was done and set the status.
5. **New link** stops every printed poster, for example if one was shared widely.

### 2.4 Complete a roll call

1. Open **Roll call** and choose one of the dormitories assigned to your
   account. Each session covers only that dormitory's active boarders; start a
   separate session for each assigned dormitory you need to check.
2. Mark every student: Present, Absent, On Exeat, Infirmary, or Activity.
3. Verify the entry for every student, then complete the session.
4. A completed session is locked. If a correction is needed, use the
   **Attendance corrections** workflow.

### 2.5 Correct a closed roll call

1. Open the completed session and choose **Request correction** on the entry.
2. Record the new status, a factual reason, and evidence (register, tutor note,
   or other document reference).
3. Present ↔ Absent and conduct-linked corrections require a second approver.
4. The requester cannot approve their own correction. A Senior Housemaster or
   administrator decides it.
5. Never use the normal roll-call screen or Django admin to change a completed
   session.

### 2.6 Handle a late return

1. Check **Operations → Late returns**.
2. At the first late return, contact the guardian and Housemaster.
3. At two hours late, the system escalates to the Senior Housemaster and the
   Assistant Head (Domestic) of the student's campus and creates a written incident.
4. At six hours late, the system escalates to the Headmaster.
5. The Headmaster decides any further escalation. Record the decision and keep
   the incident open until it is reviewed.
6. Do not put medical details in an SMS or in a broadly visible note.

### 2.7 Open and decide a dispute

1. Open **Disputes → New dispute**.
2. Select the student, category, and the exact record in dispute.
3. State what happened and what outcome is requested.
4. A different Senior Housemaster or administrator reviews the case. The person
   who raised it cannot decide it.
5. Record the decision and link any correction through the approved workflow.
   Do not change the disputed record first and close the case afterwards.

### 2.8 Export a report

1. Open **Reports & Stats** and select the report and period.
2. Check the scope shown on screen (house or school-wide).
3. Use **CSV**, **XLSX**, or **PDF**. Every export is logged with your name,
   report, filters, format, and row count.
4. Treat exports as sensitive student records. Store them only in the approved
   school location and delete local copies under the school's document-handling
   rules. Do not send them to personal email or WhatsApp.

### 2.9 Manage admissions through student registration

1. In the administrator workspace, open **Student Registry → Admissions**.
2. Before recording applications, open **Document requirements** and configure
   the school's required and optional checklist items. Changes apply to new
   applications; existing applications keep their original checklist.
3. Choose **New application** to record the applicant, intended programme and
   academic year, and primary guardian contact.
4. Open the application, mark each document as received, then verify it after
   checking the school's physical copy. SUKORA records checklist status only;
   it does not store document files.
5. Record an accept or decline decision with a reason. An application cannot be
   accepted until all required documents are verified. The decision, reviewer
   and time are audited.
6. For an accepted application, choose **Complete registration as student**.
   Applicant and guardian details are prefilled in the existing Student
   Registration form. Confirm the school's admission number, the index number (for SHS and SHTS only), class,
   residency and any boarding placement, then submit to create the final student
   record and link it to the application.

**Fill in admission numbers automatically.** An administrator or the Headmaster opens
**System Configuration → System Settings → Admission Numbers**, turns it on, and chooses what the numbers begin with. New
students then get the next number, such as ATS-2027-001. You can still change it before saving.

The workflow is staff-managed. It does not provide public submissions or
document uploads. Do not enter sensitive medical or disciplinary details in an
application.

### 2.9a Set a school up from one workbook

1. Set the current academic year and term.
2. In the administrator workspace, open **Students → Setup Workbook** and
   download the blank workbook.
3. Fill in the sheets you need: programmes, subjects, classes, houses, staff,
   students with their parents, fee balances and past results. Leave the rest.
4. Choose the file and press **Check the file**. Correct what it lists.
5. Choose the file again and press **Import**. Nothing is saved unless every
   sheet is correct. A Staff sheet sends each person an invitation.

Only the Headmaster (or an administrator standing in) can import fee balances.

### 2.10 Transfer, withdraw or re-admit a student

1. Open the student's record and choose **Transfer or withdraw**. For a student who has
   left, choose **Re-admit**. To find a past student, filter the Student Registry by status.
2. Enter the reason and the date, then select **Send request**. A transfer also needs the
   new school. Do not write medical details in the notes.
3. An administrator opens **Student Registry → Transfers & withdrawals** and views the
   request. Settle anything listed in red first, such as an open exeat or sick-bay visit.
4. The administrator selects **Record student as left**. For a returning student, they
   choose the class and bed, then select **Enrol student**.

Nothing changes until the administrator finalises the request, on or after its date. When a
student leaves, their bed is freed and their QR card stops working, but their records stay. A
returning student needs a new ID card.

For an applicant from another school, choose **Transfer from another school** as the type of
entry on the admission application.

### 2.11 Bill and collect school fees

**Set prices (administrator).** Open **School Fees → Fee prices** and choose **Add a price**.
Enter the fee, the term and the amount. Choose a class year, or day or boarding, only if the
price differs for them. Changing a price does not change bills already sent.

**Bill a class.** Open **School Fees → Bill a class**, choose the class, term and pay-by date,
then select **Preview bills**. Check the amounts before you select **Bill students**. Billing a
class again adds only fees a student has not been billed for.

If a price is missing, the person who sets prices can enter the fee and amount on the same page.
It applies to every class in the year chosen, for that term. Everyone else is told who to ask.

**Record a payment.** Find the student on the **School Fees** page, open their account and
choose **Record payment**. Bank and mobile money payments need the reference. Check it against
your statement, then print the receipt.

- Money clears the oldest bill first. Anything extra goes towards the next bill.
- A student who has left can still pay.

**Ask for a change.** On the student's fees account, choose **Discount or scholarship**,
**Cancel bill**, **Reverse** or **Refund** and give the reason. An administrator decides under
**School Fees → Fee approvals**. Do not pay out a refund before it is approved.

**See who owes.** **School Fees → Who owes** lists unpaid fees by how late they are.

**Close the day's cash.** Open **School Fees → Cash closing**, count the cash and enter the
total. Add a note if it does not match. No more cash can be added to that day afterwards, so
close only when you have finished.

### 2.12 Choose subjects for SHS students

Students take every subject taught to their class until you change it. The Academic Head and
administrators can make changes. Form Masters can view their own class.

Open **Subject choices** beside the class on the **Academic Head** page, or from its broadsheet.

**Leave out a subject.** Untick it beside the student's name, then choose **Save choices**. Core
subjects are listed at the top of the page and cannot be left out.

**Add a subject from another class.** Under **Add a subject from another class**, choose the
student, then the subject and class. Choose **Add subject**. The student now appears on that
class's lesson register and mark sheet. To undo it, choose **Remove** beside the subject.

**Read the warnings.** The **To check** column shows lesson clashes, too few or too many subjects,
and Form 3 students with more than 9 examined subjects. Warnings do not stop you saving.

**Start a new school year.** Choose **Use last year's choices**. SUKORA lists any subject whose
class it cannot match, so that you can add it with another class or choose **Leave out**.

You cannot drop or move a subject once the student has marks in it this term. Clear those marks
first or wait until next term. Results from earlier terms are kept.

### 2.13 Enter, submit and approve marks

**Enter marks (subject teacher).** Open the class's gradebook from the **Teaching Hub**. Type each
score, or choose **Absent** or **Excused** beside it, then select **Save Marks**.

- **Absent** counts as 0.
- **Excused** from an exercise leaves that exercise out of the student's total.
- **Excused** from the exam gives no total, grade or position in that subject.

**Submit marks.** Choose **Submit for approval** when every student has a score, Absent or Excused.
If you give no classwork, set its percentage to 0 first.
You cannot change the marks after that. If they are returned, the reason appears at the top of the
gradebook. Correct the marks and submit them again. If the teacher is unavailable, the Academic Head
or an administrator can submit instead, but someone else must approve.

**Approve marks (HOD, Academic Head or administrator).** Open your dashboard and choose **Check
marks** under **Marks to approve**. Choose **Approve marks**, or give a reason and choose **Return
to teacher**. You cannot approve a subject you teach to that class, or marks you submitted.

**Correct approved marks.** An approver opens the gradebook, gives a reason and chooses **Reopen
marks**. The teacher corrects the marks and submits them again.

**See who changed a mark.** Open **Mark history** at the bottom of the gradebook.

Report cards and broadsheets say **Provisional** until the marks on them are approved.

### 2.13a Cumulative record card

1. Open **Record Cards** and choose the pupil. Class teachers see their own class.
2. Choose the academic year. Marks and attendance fill in from SUKORA.
3. Write the **Conduct and behaviour** comment and add the **Co-curricular
   activities**.
4. Press **Print**.

### 2.13b Let parents sign in

1. Check that parents' phone numbers are correct.
2. Open **Parent Sign-in** and press **Turn on**.
3. Give parents the link or the QR code.

Parents see their child's class, attendance, fees and exeats. Each sign-in code
uses one text message. Press **Turn off** to close it.

### 2.13c Mobile money payments

Once the school's Paystack key is set up, a parent signed in to **Parent
Sign-in** can pay all or part of a child's fees by mobile money. The receipt
appears in the child's fee account by itself.

Open **Online Payments** to see every attempt. Press **Check with Paystack** on
one that is still **Waiting**. One marked **Needs checking** has a different
amount; compare it with the Paystack dashboard before you record anything. Never
enter an online payment by hand without checking there first.

### 2.14 Record who may collect a child

Open the student's record, view the full record and choose **Manage contacts**.

**Add a person.** Choose **Add a contact** and enter their name, phone number and relationship. Say
whether they may collect the child, and who to call first in an emergency. School messages still go
only to the main and second guardian, which you change on **Edit Student**.

**Confirm existing guardians.** They start as **Not confirmed**. Choose **Edit details** beside each
one and answer **May collect the child**.

**Check a number.** Call the person, then choose **Mark number as checked**. If their number changes,
check it again.

**Block a person (administrators only).** Choose **Block this person** and give the reason. To block
the main guardian, also choose who takes over. Use **Block someone not listed** for anyone else.

- They get no more messages about this child, and any open exeat link sent to them stops working.
- They cannot be added back as a guardian or contact until an administrator unblocks them.
- Other staff see "Must not collect. Call the office." Only administrators can read the reason.

**Class teachers** see who may collect each student under **Collection** on their class page.

**At the gate**, search for the student to see who may collect them. If a blocked person asks to visit
the child, the page stops the check-in. Call the office. Check them in only if the office approves.

Open **History of changes** at the bottom of the contacts page to see who changed what.

## 3. Capacity exceptions

Dormitory capacity is blocked by default. Only the Headmaster or Assistant
Head (Domestic) may approve a written, time-bound exception, for no more than seven
days at a time. If the extra beds in one dormitory would last more than seven
days in total, only the Headmaster can approve them. A break shorter than seven
days does not start the count again. Record the reason and review the exception weekly. Overcapacity
must not become permanent.

## 4. What to do when something goes wrong

| Problem | Action |
|---|---|
| Wrong pass or wrong student | Stop. Do not record a movement. Notify the gate lead and raise a dispute. |
| Duplicate roll-call session | Do not delete it. Notify the Senior Housemaster; preserve both records for review. |
| Attendance changed after closure | Use the correction workflow with reason and evidence. |
| Late return not visible | Check the exeat and movement record, then notify the Senior Housemaster. Do not create a second pass. |
| Suspected account compromise | Stop using the account and notify the Headmaster and Eden Sys. Do not change shared credentials. |
| Data loss or bad restore | Follow D7/D8: obtain written authorization before any restore. |

## 5. Privacy and access

- Access student information only for your role and house.
- Do not export or forward a whole register unless the school has approved the
  purpose.
- Medical details are restricted. Do not copy them into general notes, SMS, or
  dispute summaries.
- The school owns the data. Eden Sys supports the system as processor under D8.

## 6. Training and support

Use the role quick starts in this folder. Record training attendance and open
questions in `TRAINING_AND_HANDOVER.md`. Report defects through the school's
approved support channel; never test fixes against live student data.

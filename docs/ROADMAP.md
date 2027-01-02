# SUKORA roadmap: seven batches

Agreed with the project owner on 2027-01-02. Each batch is built and tested on its
own. Policy decisions made along the way are in `DECISIONS.md` (D46 onwards).

| Batch | What it adds |
| --- | --- |
| 1 | Who collected the child at the gate, and a reopening-day list of boarders who are not back |
| 2 | Speak-up box: anonymous reports read by the Counsellor and the Headmaster |
| 3 | One workbook that imports a school's starting data together |
| 4 | Health alerts and medicines, kept by the Medical Lead |
| 5 | Pupil records: a cumulative record card for basic schools, optional for SHS |
| 6 | Parent sign-in with a code sent to their phone |
| 7 | Mobile money payments into each school's own account |

## Setting up mobile money

You can do steps 1 to 4 yourself for a trial. No real money moves with a test key.

1. Open an account at paystack.com for the school, in the school's name. Going live needs the
   school's registration documents and its settlement account; Paystack says what it needs.
2. In the Paystack dashboard, copy the **test** secret key (it starts `sk_test_`).
3. On the server, add the setting named on the **Online Payments** page (`PAYSTACK_SECRET_KEY`, or
   `PAYSTACK_SECRET_KEY_<SCHEMA>` when the server holds several schools) and restart. Never put the
   key in the code, a message or an email.
4. In the Paystack dashboard, paste the webhook address shown on the same page.
5. Turn on **Parent Sign-in**, sign in as a parent and make a test payment. It should show
   **Test only**, and the dashboard should show the webhook as delivered.
6. Only then replace the key with the live one (`sk_live_`) and make one small real payment. Check
   the receipt and that the money reaches the school's account.

## Still needed from people, not code

- **Mobile money:** each school (or the business) needs its own payment provider
  account. Keys are entered by the account holder. They are never sent in chat or
  kept in the code.
- **Health:** ask the school whether visiting doctors will use the system, and what
  the health teacher and health prefect record today.
- **Pupil records:** confirm that the school uses the cumulative record card in the
  sample, and whether excused and sick days count as absent.
- **Records export for WAEC:** find out the format before building an export.
  Checked 2027-01-02: WAEC Ghana's BECE page says continuous assessment is 30% of
  the result and the exam 70%, but gives no format, class years, mark scale or
  deadline (https://waecgh.org/home/bece-school/). Ask a JHS head for the WAEC
  circular, or a picture of the screen where they enter the scores.
- **Speak-up box:** ring 112 and the Helpline of Hope numbers (0800 800 800 and
  0800 900 900) before printing posters. The Ministry pages that list them are old.

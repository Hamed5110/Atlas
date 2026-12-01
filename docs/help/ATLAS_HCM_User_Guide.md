# ATLAS HCM User Guide

ATLAS HCM manages airfare entitlements, ticket allocation, excess-recovery loans, HR letters,
attendance and finance postings. Everything is stored in one SQL Server database
(HCM_Airfare_Management). This guide is also loaded into the local AI assistant, so you can ask
AI Insights any question answered here.

## Getting started

ATLAS HCM runs in your web browser. Open the address your IT team gave you (on the server itself
that is http://localhost:3389) and sign in with your user name and password.

The whole airfare process: Employees → Opening Balances → Entitlement Rates → Airfare Allocation →
Loans (if needed) → Finance Ledger → Reports. Set up the first three once per employee or per year;
Allocation is the daily ticket desk. Loans and finance postings are created automatically from
Allocation.

### Your first visit

1. Sign in. After several wrong passwords the account locks; an administrator can unlock it on Users & Access.
2. Choose your language with the EN | ع switch on the login page or at the bottom of the menu. Arabic switches the whole screen to right-to-left.
3. The Dashboard shows live totals: employees, open tickets, active loans, the amount outstanding and the budget forecast. Click any card to open that screen.
4. Use the menu on the left to move between screens. Most list screens have a search box and an Export button.
5. Settings holds the company profile, logos, WhatsApp and the entitlement rules. Change these only if you are responsible for policy.

### A typical day for HR

1. Add new joiners on Employees with the correct join date, company and pay group.
2. Check Opening Balances exist for the current year for anyone travelling soon.
3. Process ticket requests on Airfare Allocation (Calculate, settle the excess, Save or Issue).
4. Review Loans / EMI for payments due, and run the monthly EMI recovery at month end.
5. Issue HR letters as needed and check the Audit Log if anything looks wrong.

### Who can do what (user roles)

Every user account must have at least one role; the menu only shows the screens a user's roles
allow. An administrator sets roles on Users & Access → New user (or Edit). A user can hold
several roles at once, for example HR Manager and Finance Manager.

- System Admin: everything, including users, settings, backups, WhatsApp setup and AI repairs.
- HR Manager: employees, opening balances, allocation, HR letters, Form Builder, attendance and ESS approvals.
- Finance Manager: loans and EMI, finance ledger, reports, payroll export and audit views.
- Employee: self-service only — own requests and balances. Link the user to the employee record with "Link employee" so ESS shows the right person.

To create a user: Users & Access → New user → enter username, display name and a temporary
password of at least 12 characters → tick one or more roles → Create user. If the button stays
disabled, the line next to it says what is still missing.

### Custom roles (Roles & Permissions)

Administrators can create their own roles on Admin > Roles & Permissions. A custom role copies one
or more built-in roles and then removes modules, for example "Payroll Clerk" = Finance Manager
without Commissions and Finance Ledger. It can never grant more than the roles it copies.

To create a custom role: Roles & Permissions > New role (or Copy on a built-in role card) > enter a
name > pick the built-in roles under "Copy from" > untick the modules this role must not use >
Save role. Then assign it on Users & Access like any other role.

- The permission matrix shows, for every role and module, Full access, a partial count (n of total
  endpoints) or no access. It is built from the live system, so it is always current.
- Blocked modules are hidden from the menu and refused by the server (403), not only hidden.
- A user who also holds a built-in role directly keeps that role's full access.
- Changes apply the next time the user signs in.
- A role still assigned to users cannot be deleted; set it to Inactive or move the users first.
  An inactive role grants nothing.

## Help and the AI assistant

Open Help & Guide in the menu (every user can). Search the guide, or type a question in
"Ask the assistant" and press Ask. The assistant answers from this guide, the runbooks, the live
system settings and screens. If the answer is not in the library it searches the web (DuckDuckGo
and Wikipedia), shows the links it used, and remembers the result in the database so the next
answer is local. Questions nobody could answer are saved as knowledge gaps for the administrator.
Only your question is sent to the web — never employee or payroll data.

The assistant can also check the application live. Ask "Is the system working?" and it checks the
database, the local AI model and the help library right then. Ask "How many open loans do we have?"
or "What needs my attention today?" and it quotes the same numbers your own dashboard shows you —
never figures your role cannot see. Questions can be typed in English or Arabic.

Under each answer, "Was this helpful?" asks for Yes or No. Yes saves the answer as a confirmed answer
that the assistant reuses for the same question. No saves the question as a knowledge gap so the
administrator can improve this guide. Only the person who asked can rate an answer, and only answers
the assistant really gave can be confirmed. Everything is stored in the database (ai_learning_events).
The assistant runs on the company's own AI server (Ollama); a slow answer stops after about two and a
half minutes with a message instead of waiting forever.

Every change is recorded. Creating, editing or deleting a record writes an entry to the Audit Log.
Deleted records are hidden, not erased, so they can be traced.

## Color themes

Click the Theme button at the bottom of the menu (next to the EN | ع language switch), or open
Settings → Color theme, to choose one of 15 color themes: Arctic Sky (default, sky blue with
mint), Enterprise Vibrant, Honey Cream, Lavender Lime, Sapphire, Slate Indigo, Warm Sand, Ocean
Teal, Royal Plum, Graphite, Emerald Jade, Midnight Gold, Olive Grove, Desert Rose or Aurora. Every
theme meets WCAG 2.1 AA contrast. Your choice is saved to your profile in the database, so it follows you
to any computer. "Use company default" returns to the company theme. Administrators can click
"Set as company default" to make the selected theme the default for everyone who has not chosen
their own.

## Glossary

- Entitlement: the airfare amount an employee may claim, in BHD.
- Accrual: how entitlement builds up over time (daily, monthly, or all at once).
- Entitlement method: Rolling (live since 4 November 2026) keeps one continuous balance with no year-end reset; Calendar is the original yearly method. Chosen in Settings.
- Maximum balance: the most airfare days an employee can hold — 60 days. Anything above it is not carried.
- Airfare cycle: under the Calendar method only, the period entitlement is counted in — 1 January to 31 December, or from each employee's joining anniversary.
- Opening balance: days and amount carried into the year, entered on Opening Balances. Never more than the maximum balance (60 days).
- Accrued days: entitlement days earned in the current cycle up to the travel date.
- Already paid days: entitlement days already used by earlier tickets.
- Per-day rate: annual rate ÷ rate cycle days. Default 150 ÷ 60 = 2.50 BHD per entitlement day.
- Balance days: entitlement days still available to claim.
- Max payout: the amount paid for a full balance (BHD 150 by default), set in Settings. One day is worth max payout ÷ maximum balance (150 ÷ 60 = 2.50).
- Current-year remaining: what is left from this cycle's earnings after tickets.
- Total available funds: opening balance + everything earned − everything already drawn.
- Rate source: where the rate came from — employee, pay group, company or global.
- Excess: ticket amount above the entitlement.
- Settlement option: how the excess is handled — Self paid, Fully company paid, Make loan, or Entitlement amount.
- EMI: equal monthly instalment that recovers a loan. Tenure: number of months it is recovered over.
- Approval authority: name or reference of the approver; required for a loan or a second ticket in a cycle.
- Trip type: round trip (one claim) or one way. Two one-way tickets count as two claims.
- Vesting: rule for when earned entitlement becomes usable — pro-rata, cliff, or graded.
- Carry-forward: how much unused balance rolls into the next cycle, and when it expires (Calendar method). Under Rolling, unused days are always kept up to 60 and never expire.
- Trial balance: finance report showing total debits equal total credits.
- COA: chart of accounts — the list of finance ledger accounts.
- Voucher no.: number given to an issued HR document such as an offer letter.

## Employees and opening balances

Allocation can only be as accurate as the employee record and the opening balance. Check these two
first whenever an amount looks wrong.

### Employees

1. Open Employees and click New, or Edit on an existing row.
2. Fill in code, full name, company, join date, pay group and status.
3. Save. Employee codes must be unique within a company.
4. Use Export Excel for a full list, or Bulk import to load many at once.

The join date sets when entitlement starts (and the anniversary, if the cycle is set to joining
date). The pay group decides which rate applies.

### Opening balances

1. Open Opening Balances and click New, or import an Excel file.
2. Choose the employee and the balance year.
3. Enter the opening days and opening amount carried into that year.
4. Save, then calculate on Airfare Allocation.

One opening balance per employee per year. Opening days must be between 0 and the maximum balance
in Settings (60 days); the import and the New/Edit form reject anything above it. Under Rolling, the
opening balance is the employee's starting balance on 1 January of that year. Deleted employees are hidden, not
erased; their opening balances become orphans and are flagged by AI Insights diagnostics.

## Entitlement rates and rules

The rate is the yearly airfare amount in BHD. Allocation picks the rate active on the travel date,
using the first it finds in this order: employee rate → pay group rate → company rate → global rate
(Settings). The Allocation result shows which one was used as "rate source".

### Adding a rate

1. Open Entitlement Rates and click New.
2. Choose the scope (employee, pay group, company or global) and who it applies to.
3. Enter the annual amount, an optional cap amount, and the effective from / to dates.
4. Save. Avoid overlapping dates for the same scope; overlaps are flagged by diagnostics.

### How entitlement is earned

- Daily (default): earned every working day — 2.5 entitlement days per 30 working days. A full year earns 30 days, which is 75.00 at a rate of 150.
- Monthly: 2.5 entitlement days (6.25 at a rate of 150) for each completed month, counted across the whole cycle.
- Immediate: the full 60-day cycle (the whole rate, 150) is available on day one.

Working days are counted on a 30-day-month, 360-day-year basis. One entitlement day is worth the
rate ÷ 60 (2.50 at a rate of 150), so the 150 cap equals 60 days — about two years of service.
There is no year-end close: entitlement runs continuously.

### Rolling balance (live method)

Since 4 November 2026 the system uses the Rolling method (Settings > Entitlement Method & Limits):

1. The balance can never exceed the maximum balance — 60 days (BHD 150). Extra days are not carried.
2. A full 60-day balance stays valid with no expiry date, but it does not grow while it is full.
3. Unused days are never wiped on 1 January and never expire.
4. When a ticket uses part of the balance, the leftover days are kept and earning restarts from the
   day after the ticket's travel date.
5. Max payout comes from Settings, so changing it changes the value of a day for everyone using the
   global rate. Employee, pay group and company rates still take priority.
6. Draft and submitted tickets also use the balance, so the same days cannot be booked twice.

Opening balances come first: an employee with an imported opening balance starts from it on
1 January of its year. It is the balance at the start of that day, so every ticket from 1 January
onward is deducted from it. The Allocation screen shows it as "Opening days".

New year start: every employee starts 2026 on 1 January with accrued days 0 plus their opening
balance (0 days if none was imported). Accrued days count from 1 January, or from the day after the
last ticket. The Allocation screen shows Opening days + Accrued days = Balance days, never above
60. Nothing is removed at year end: the balance simply continues. Importing an opening balance
later replaces the zero start. Previews for dates before 4 November 2026 use the Calendar method,
also counted from 1 January. To go back, set Entitlement method to Calendar in Settings.

Rolling examples (max payout 150, 60-day maximum, 2.50 a day):

- Opening balance of 60 days on 1 January 2026, no ticket: still 60 days (150.00) on 1 January 2027.
- Opening balance of 90 days: only 60 days are kept.
- 60 days, then a 75.00 ticket on 1 March (30 days): 30 days are kept; by 1 September another 15
  days are earned, so 45 days (112.50) are available.
- A ticket that uses all 60 days on 1 April: the balance is 0, then 2.5 days (6.25) by 1 May.
- New joiner on 1 January 2026: 30 days (75.00) by 30 December 2026, 60 days (150.00) a year later,
  then it stays at 60 until a ticket is taken.

## Issuing a ticket (Airfare Allocation)

Airfare Allocation is the ticket desk. It calculates what the employee can claim, records the
ticket and its documents, creates a recovery loan if needed, and produces an A4 slip.

1. Employee: start typing a name or code and pick from the list.
2. Travel date and Ticket amount: enter the date of travel and the ticket cost in BHD.
3. Origin and Destination: type an airport code or city (for example DXB, Kochi, Lahore). About 9,000 airports are listed.
4. Click Calculate entitlement. The result panel shows the entitlement, rate source, per-day rate, balance days and max payout.
5. If the ticket costs more than the entitlement, choose how the excess is settled; for Make loan set the tenure in months and check the EMI preview.
6. Trip type: Round trip (enter leave start and end dates — they print on the slip) or One way.
7. Approval authority: required for Make loan or a second or later ticket in the cycle.
8. Manager WhatsApp: a primary and an optional alternate number (8–15 digits, maximum 2 recipients). Save as defaults stores them for next time.
9. Attach the ticket document and the leave settlement (PDF or JPG) if you have them.
10. Click Save ticket to record it without messaging anyone, or Issue & WhatsApp to record it and send the approval message with the PDFs.

### Settlement options

- Self paid: employee pays the excess directly; no loan.
- Fully company paid: company absorbs the full excess.
- Make loan: a recovery loan is created and recovered by EMI; needs Approval authority.
- Entitlement amount: the ticket is capped at the entitlement; greyed out when the entitlement is zero.

### Worked example

Default settings (daily accrual, rate 150, cap 150, 0% loan interest), employee joined before
1 January, travelling on 1 July with no earlier ticket this year: 180 working days earn 15
entitlement days × 2.50 = 37.50. Adding a 50.00 opening balance gives 87.50 available. A 180.00
ticket leaves 92.50 excess. With Make loan over 6 months the EMI is 92.50 ÷ 6 = 15.42 per month.

Buttons stay disabled until the form is complete; the button text says what is missing ("Choose
excess settlement", "Enter approval authority", "Enter WhatsApp to notify").

## Ticket register and changes

The ticket register lists every ticket with totals for Draft, Awaiting approval and Approved /
paid. Status flow: Draft → Submitted → Approved → Paid. Rejected tickets can be re-opened to Draft.

- Editing or deleting a ticket with a linked recovery loan asks: Delete loan or Keep loan.
- Editing the ticket automatically revises an unpaid linked loan.
- If the loan already has payments, reverse those payments on Loans before the loan can be revised.
- A settled loan cannot be deleted until you Reopen it on Loans.
- Print allocation (A4) produces the slip on the company letterhead; reprint any time from the register.

## Loans and EMI

Recovery loans come from Allocation (Make loan); you can also create a loan by hand. Filter by
Active, Deferred or Settled. Open a loan to see its schedule.

- Post payment: records a repayment and reduces the outstanding.
- Defer: pauses recovery until a later date; Return resumes it.
- Restructure: changes rate, EMI months or first due date (not allowed while settled).
- Settle in full: clears the outstanding; Reopen reverses it.
- Delete: blocked while payments exist.
- Run monthly EMI: posts this month's instalments for all active loans — run once per month.

Every loan action asks for confirmation first. Payments and recoveries post to the Finance Ledger
automatically. Recovery method and interest are set under Settings → Recovery & Loans.

## HR letters and the Form Builder

Letter types: offer letters, contracts (limited / unlimited), warning letters, disciplinary
notices, mistake fines, promotion notices, salary revisions, experience certificates, relieving
certificates. Each issued document gets a voucher number.

1. Open the letter screen (for example Offer Letters).
2. Select the company — this sets the logo, address and CR number on the letterhead.
3. Fill in the English and Arabic fields. The employee is optional for offers.
4. Click Preview and check both columns, then Issue to save the A4 PDF. Optionally send it by WhatsApp.

To change a letter's print layout, open HR Forms (Form Builder), pick the letter type, expand a
field's card and adjust placement (zone, width, alignment), label, value format, look, spacing and
page options. Click Save, then issue a test letter. Reset print defaults undoes all layout changes.
A "Letter body" badge means the value is already in the main text; tick "Include in zones" to also
print it in a zone.

## ESS, time tracking and AI Insights

ESS requests: open ESS Requests and click New request. The full-page form asks for the employee,
the request type, the leave dates (quick buttons for 1, 2 or 3 weeks or 30 days), and for travel
requests a Return ticket or One-way trip with the route and travel dates. It warns before you submit
when the leave overlaps another open request of the same employee.

### ESS request steps

Every request card shows its progress: Submitted → Approved → Ticket allocated → Paid (or Rejected).

1. Submitted — the employee (or HR on their behalf) sends the request.
2. Approved or Rejected — HR or a manager decides. A rejection needs a reason.
3. Ticket allocated — issuing the ticket in Airfare Allocation links it to the request.
4. Paid — the request is closed.

Employees see and change only their own requests, and only while they are Submitted. HR, managers
and administrators manage every request. Finance and auditors can view requests but not change them.

### Editing and deleting ESS requests

The Edit and Delete buttons on each card follow these rules. When a button is not available, the
card says why on a lock line.

- Submitted: edit everything (the employee or HR). Delete: yes, a reason is optional.
- Approved: HR edits; changing travel details sends the request back for approval. Delete: HR, with a reason.
- Ticket allocated: notes only ("Edit notes"). Delete: no — delete the ticket in Airfare Allocation first; that returns the request to Approved. "Open ticket to edit or delete" on the card (or the ticket number on the route line) opens Airfare Allocation with that ticket's Edit dialog already open; "Delete ticket" is at the bottom left of the dialog.
- Paid: notes only ("Edit notes"). Delete: System Admin only, with a reason; the ticket and finance records stay unchanged.
- Rejected: notes only; create a new request for new dates. Delete: HR.

More rules:

- Saving without changing anything does nothing ("No changes yet").
- The history at the bottom of the notes ("Approved by …", "Edited by … route was BAH-KHI, now
  BAH-DXB", "Deleted by …") is written by the system and cannot be edited or removed.
- Deleted requests are hidden, not erased; they stay in the Audit Log and in backups.
- If two people edit the same request at the same time, the second save is refused with "changed by
  someone else"; the form reloads the latest version so nothing is overwritten.
- WhatsApp: changes and withdrawals notify the approver. When HR changes or cancels a request, the
  employee is notified too, if the employee has a WhatsApp number on the Employees screen. The
  WhatsApp icon on a card is amber when that number is missing.

Time tracking: punches sync from the biometric device automatically. Open the date-wise attendance
report, choose the date range and export PDF or Excel. The period list includes today, this week,
this month, this quarter, this year and year to date. Employee TT Summary and Department TT Summary
add the payroll columns used by Zoho-style attendance summaries: Worked Days, Weekly Off, Holiday,
Leave (shown on its own, because paid and unpaid leave are not recorded separately), Paid Off
(weekly off + holiday), LOP Days (absent on a working day) and Payable Days (worked + paid off).
A half day counts as half. The month grid (Muster Roll) still shows one month at a time.
Late and not-in alerts go to WhatsApp as short
text messages: each reporting manager first receives only their own team, then HR receives one summary
grouped by manager. See the ATLAS Time Tracking Guide for shifts, the late rule and manager numbers.

### AI Insights — how the local AI helps you

AI Insights is an assistant that runs entirely on the company server (Ollama, no cloud needed).

- Ask in plain language: "which loans are overdue", "explain the airfare process", "why is this employee's balance low".
- It answers from the live database plus a local knowledge library: product facts, the database schema, this user guide, the runbooks and process documents, and what it has learned before.
- Diagnostics find problems such as overlapping rates, orphan opening balances, missing loan schedules or stale tickets. Repairs are never automatic — each one is shown first and applied only when you confirm it.
- It learns: every diagnosis, confirmed repair, feedback ("this worked / did not work"), Help answer rated helpful and research result is saved in the database (ai_learning_events) and used in later answers. Repeated findings are counted once, open questions are never treated as facts, and feedback raises or lowers the confidence of the matching repair.
- The help library is re-read from the help documents at every start; an administrator can click "Sync help library" on AI Insights after adding or editing documents.

## Finance ledger and reports

First-time setup: open Finance Ledger, click Seed COA once, click Backfill if tickets and loans
already exist, then view the Trial balance (debits must equal credits) and export to Excel or PDF.

Ticket issued posts ticket expense, loan receivable (if a loan) and cash. Loan recovery posts debit
cash, credit loan receivable. A posting problem never stops a ticket or loan from saving; journals
can be backfilled later.

Reports: open Reports, pick a ready-made report (employee master, opening balances, entitlements,
ticket register, loan outstanding, loan statement, liability projections, excess recovery) or build
one in the Report Designer, set filters, then export to PDF or Excel.

The Reports catalog is grouped (Analytics & insights, Airfare & entitlement, Workforce & compliance,
Loans/commission/finance, Time tracking) and has a search box. Results show summary insight cards,
a "Search in results" box and page-by-page navigation of 100 rows (exports always contain every row).
The Layout bar above the table changes the same rows: Standard (every row plus a total), Grouped
(headings and subtotals, which can be folded), Summary (one line per group), Share (each group's
amount as a percent of the total, with a small bar), Ranked (highest amount first, with its share)
and, for a week or a month of attendance, Calendar. Excel and PDF use the layout on screen.
"Save layout" remembers it for next time.

### Analytics and insight reports

- Travel Spend Trend: monthly fares, ticket count, average fare, change versus the previous month,
  3-month average and the overall trend direction.
- Top Routes: city pairs ranked by spend with share of total, trips and average fare.
- Ticket Cost Anomalies: flags fares far from the median fare of the same route using a robust
  score (median absolute deviation). Score 2.5 or more = REVIEW, 3.5 or more = OUTLIER. Routes with
  fewer than 5 tickets are compared with a pooled group. A flag means "check it", not an error.
- Employees Without Recent Travel: days since each employee's last ticket, including employees who
  never travelled, so unused entitlement is visible early. Filter "As of date".
- Passport & Visa Expiry: expired documents and documents expiring within 30 / 60 / 90 days
  (filter "Expiring by", default 90 days ahead). Employees with no expiry date recorded are counted
  in an insight card so the data can be completed.
- Headcount & Diversity: headcount, gender, nationalities, average tenure and age per department
  plus an "All departments" total.
- Service Milestones: upcoming 1/2/3/5/10/15/20/25/30-year anniversaries and probation reviews
  in the date range (default the next 60 days).
- Loan Arrears Aging: loans whose outstanding balance is above what the EMI schedule expects,
  with installments behind, oldest unpaid due date and aging bucket 1-30 / 31-60 / 61-90 / 90+ days.
  Usually this means recoveries were not posted; post them on Loans and EMI.

## WhatsApp

ATLAS sends approval messages and PDFs (allocation slips, offer letters, contracts) and short text
attendance messages (late, not in, no clock-out) through a connected company phone (Evolution API on
port 8080). Full steps, restart recovery and the difference between "Evolution offline" and a phone
that needs a new QR scan are in **WhatsApp in ATLAS (Evolution)**.

1. Open Settings and find the WhatsApp panel.
2. Create an instance if none exists, then scan the QR code with the company WhatsApp phone.
3. Wait until the status shows Connected.
4. Save the default manager numbers (maximum 2) so Allocation fills them in automatically.

From Allocation a text summary is sent first, then each document as its own message. Only PDF and
image files are sent; Excel and CSV are always blocked. If the phone is disconnected the message is
queued in the database instead of lost — reconnect in Settings, then send again.

## Settings reference

- Entitlement method (Rolling): Rolling keeps one continuous balance (no year-end reset); Calendar is the original yearly method.
- Maximum balance (60 days): the most days an employee can hold; also the opening-balance limit.
- Rolling go-live date (4 Nov 2026): from this date the Rolling balance applies, starting on 1 January of this year from the imported opening balance (or 0 days). Earlier dates use Calendar.
- Maximum payout (150): BHD paid for a full balance when no employee, pay group or company rate is set.
- Accrual frequency (default Daily): Daily pro-rata, Monthly per completed month, or Immediate.
- Accrual cap (× rate, default none): multi-year limit as a multiple of the annual rate.
- Vesting type (default Pro-rata): Pro-rata, Cliff, or Graded. Cliff period default 360 days. Probation days default 0.
- Carry-forward limit (default Unlimited): Unlimited, Fixed amount, or Percentage; optional expiry months and grace days.
- Advance booking (On): allow booking against future accrual; the excess becomes a loan.
- Negative balance (On): allow requests above the available balance.
- Partial claims (On): claim less than the ticket price and pay the rest personally.
- Dependent coverage (Self only): Self, Self + 1 dependent, or Family.
- Cycle reset basis (Calendar): calendar year or joining anniversary; used only by the Calendar method.
- Mid-cycle rate change (Prorate): Prorate, Restart, or Ignore.
- Rounding rule (Nearest): Nearest, Round up, or Round down.
- Default annual rate 150; rate cycle days 60 (150 ÷ 60 = 2.50 per day); entitlement cap 150.
- Recovery method (Manual): Manual, Auto-deduct from future entitlement, or Salary deduction. Loan interest default 0%.
- Transaction lock (0 days), Re-credit on cancellation (On), Currency conversion (Static, rate 1).

Company profile: logo PNG/JPG/WebP up to 2 MB stored in the database; CR number and address print in
the letter footer; currency BHD for all companies. A company cannot be deleted while it is the last
company or has active employees.

## Admin and IT

- Application and API: http://<server>:3389 (the only port used). Health: /health/live and /ready.
- Database: SQL Server on port 1433, one database: HCM_Airfare_Management. All application data, preferences (theme and language), attachments, report templates, WhatsApp queue and events, the time-tracking repair knowledge and AI memory are stored there. Only generated document PDFs, backups and logs are files on disk; the WhatsApp service (Evolution API) keeps its own connection data.
- WhatsApp service: Evolution API on port 8080. Local AI: Ollama on the server.
- Program folder: C:\HCM Airfare. Logs: C:\HCM Airfare\logs (service-startup.log, service-api-err.log, service-api-out.log).

Restarting: stop the python (uvicorn) process on port 3389, then run start-service.ps1 (or the
"HCM Airfare API 3389" scheduled task). It waits for SQL Server, starts WhatsApp, applies database
updates, then starts the API. If the API is already running, start-service.ps1 exits without
restarting.

Publishing a new web interface: in atlas-next run npm run build, then copy the out folder into
src\airfare_management\interface\web_dist_next with robocopy /MIR (exit codes 0–3 mean success).

Users & Access creates users, assigns roles and unlocks accounts. Lookups holds the drop-down lists.
Take a database backup before major changes; restore only with administrator approval.

## Troubleshooting

### Button says "Enter approval authority"

Type the approver's name or reference; required for Make loan and for a second or later ticket in the same cycle.

### Button says "Choose excess settlement"

The ticket costs more than the entitlement; pick a settlement option.

### Issue & WhatsApp is disabled

Enter at least the primary manager number, or save default numbers in Settings → WhatsApp. Use Save ticket to record without messaging.

### Entitlement amount option is greyed out

The employee has nothing available to claim; choose another option.

### Available amount looks wrong

Check the opening balance year, join date, pay group, the active rate and its dates, the cap, and earlier tickets this cycle. Available = opening + earned − drawn.

### Airport not found

Type the three-letter code (for example COK) or the city name.

### Where did year-end close go

It was removed; entitlement runs continuously.

### Cannot delete a ticket

Its linked loan is settled; reopen the loan first.

### Cannot delete a loan

It has payments; reverse them first. Restructure not allowed: the loan is settled; reopen it first.

### WhatsApp message queued, not sent

The phone session is offline; reconnect in Settings → WhatsApp, then send again.

### WhatsApp panel says "Evolution offline" or "not reachable at 127.0.0.1:8080"

ATLAS itself is fine; the WhatsApp helper service (Evolution) on the ATLAS server is not answering.
This often happens after the server restarts.

1. On the ATLAS server, run `start-evolution.ps1` (or `restart-service.ps1`).
2. Wait about one minute.
3. Open Settings → WhatsApp and confirm the panel shows Connected (not "Evolution offline").
4. If the phone still shows offline, scan the QR code again with the company WhatsApp phone.
5. Resend the message. You can still change recipient numbers on the ticket or letter while you wait.

You can also ask Help & Guide: "Why is WhatsApp offline?" — it checks Evolution right then and
explains what it found in everyday words.

### Toast says "Evolution not ready — scan QR"

The helper is usually running; this WhatsApp **instance** is not Connected yet (or another
instance is fighting for the same phone — only one is allowed).

1. Open **Settings → WhatsApp**.
2. Select the instance named in the message (the name shown in Settings — not a lab label).
3. Scan the QR with the company phone until status is Connected.
4. Retry Heal / Send test / Issue & WhatsApp.

### WhatsApp stopped after a server restart

Run start-service.ps1 or start-evolution.ps1, then check Settings shows Connected.

### Excel attachment not sent

Spreadsheets are always blocked on WhatsApp; send the PDF.

### Print layout change not showing

Click Save, tick "Include in zones" for Letter body fields, then issue a new PDF.

### Wrong logo or address on a letter

Check the selected company and its profile in Settings.

### Logo upload rejected

Use PNG, JPG or WebP no larger than 2 MB.

### Trial balance empty

Click Seed COA once, then Backfill.

### Account locked

An administrator can unlock it on Users & Access.

### Cannot edit or delete an ESS request

Read the lock line on the request card; it says who can make the change. After a ticket is issued,
change travel details on the ticket in Airfare Allocation. Paid requests can be deleted only by a
System Admin, with a reason.

### "Changed by someone else" when saving an ESS request

Another user saved the same request first. The form reloads the latest version; make your change
again and save.

### Wrong language

Use the EN | ع switch. Your choice is saved to your profile in the database, so it follows you to any
computer after you sign in.

### Wrong colors or theme not showing

Click the Theme button at the bottom of the menu (or Settings → Color theme) and pick a theme, or "Use company default". After an update, refresh the browser (Ctrl+F5) once.

### Excel import fails

Match the column headings from the screen's export, keep one header row, check dates and codes.

### New features not visible after an update

Interface changes need the new build in web_dist_next; backend changes need an API restart. Then refresh the browser.

### Page does not load

Open /health/live on port 3389; if no answer, check service-api-err.log and restart the service.

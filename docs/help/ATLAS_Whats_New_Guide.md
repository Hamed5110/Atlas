# ATLAS HCM What's New and Everyday Tips

This chapter explains the newest parts of ATLAS HCM in plain words: the dashboard work list,
colour themes, using ATLAS on a phone, who may change which settings, Excel import and export,
and how to check that the application is working.

## The dashboard "Needs attention" list

The Dashboard (Home) shows a card called **Needs attention**. It lists the things waiting on you,
most urgent first:

- ESS requests to review, and approved requests whose ticket still has to be issued.
- Tickets waiting for a decision.
- Passports and visas that have expired or will expire soon.
- Employees who were due back from leave today or earlier.
- Loan instalments that are due soon or overdue.

Red items are overdue, amber items are due soon. Click a row and ATLAS opens that exact record,
not the whole list: a ticket (and a leave return linked to a ticket) opens that ticket with its
documents, an expiring passport or visa opens the employee's edit form, an approved ESS request
opens Airfare Allocation ready to issue its ticket, a request to review opens the request itself
and a loan instalment opens the loan's schedule. When nothing is
waiting the card says so. You only see items for screens your role can open; an employee sees only
their own ESS request.

## The "Open loans" card

The Dashboard also has an **Open loans** card. It shows the loans with the largest balance still to
recover. Click a loan to open its instalment schedule on the Loans screen. Finance and HR roles see
this card; employees do not.

## Colour themes

How to change your colour theme:

1. Click the **Theme** button at the bottom of the side menu, next to the EN | ع language switch.
2. Click the theme you like. It is saved at once and a "Theme saved" message appears.

There is no Save button to press. The same list is also on the Settings screen under
**Color theme**. There are 15 themes:

- Arctic Sky (the default): crisp sky blue with a mint accent.
- Enterprise Vibrant: slate background, indigo buttons and a colour for each part of the business.
- Honey Cream: cream paper, a light menu and honey highlights.
- Lavender Lime: lavender surfaces, a deep violet menu and a lime glow.
- Sapphire: royal blue with a navy menu.
- Slate Indigo, Warm Sand, Ocean Teal, Royal Plum, Graphite, Emerald Jade, Midnight Gold,
  Olive Grove, Desert Rose and Aurora.

Every theme passes the WCAG 2.1 AA readability check, so text is easy to read in all of them. Your
choice is saved to your profile and follows you to any computer or phone. **Use company default**
goes back to the company theme. Administrators can click **Set as company default** to change the
theme for everyone who has not picked their own.

If the colours look old after an update, refresh the page with Ctrl+F5 (on a phone, close and reopen
the browser tab).

## Using ATLAS on a phone or tablet

On a screen narrower than a laptop, the side menu is replaced by a bar at the bottom of the screen
with up to four shortcuts and a **More** button:

- **Home** opens the Dashboard.
- **Tickets** opens Airfare Allocation.
- **People** opens Employees.
- **Inbox** opens ESS requests.
- **More** opens the full menu.

If your role cannot open one of these screens, its place is taken by the next screen you can open
(Loans, Finance, Reports, Time or Settings). Buttons and fields are larger on a phone so they are
easy to tap, and in pop-up forms the main button sits at the bottom, full width. On a laptop or desktop the normal side menu
returns. The arrow button at the top edge of the side menu folds it into a slim icon bar and back.

## Who can change which settings

Everyone can read the Settings screen, but only some roles can save changes:

- **Settings (company rules)**: only a System Admin can save. Other users see the values with a
  "Read only — an administrator changes these rules" note and no Save button.
- **WhatsApp default numbers**: a System Admin or HR Manager can save them.
- **HR Form Builder**: a System Admin or HR Manager can create and edit forms; other roles can only
  view them.
- **Your own colour theme and language**: every user can change their own.

If a Save button is missing, your role does not allow that change. Ask your administrator.

## Excel import and export

Most list screens have an Excel toolbar (Airfare Allocation, Loans, ESS, Commissions, Entitlement
rules, Rates, Time Tracking, Lookups, Users, Roles, Audit, HR Forms and Settings):

- **Export Excel** downloads what you see, with your current filters.
- **Excel template** downloads an empty sheet with the right columns.
- **Import Excel** uploads a filled sheet (start from the template or from an export). Choose what
  happens when a row already exists: "Add new and update existing", "Add new only (skip existing)"
  or "Update existing only".
- **Verify** first shows what will be added, changed or left alone. Nothing is saved until you
  import, and a file with any error saves nothing at all.
- **Download errors** gives a sheet that lists every problem row and why, so you can fix the file
  and upload it again.

## Asking the Help assistant

Open **Help & Guide** and type your question in everyday words, in English or Arabic. Spelling
mistakes are fine. The assistant answers from this guide, the screens of the application and the
company setup. If the answer is not in the guide it searches the web and shows the links it used.
Only your question is sent to the web, never employee or payroll data.

You can ask for the answer in a different way, for example "explain simpler", "step by step",
"give me an example" or "tell me more". You can also ask live questions, for example:

- "Is the system working?"
- "Why is WhatsApp offline?"
- "How many open loans do we have?"
- "How many employees are active?"
- "What needs my attention today?"

For live questions the assistant checks the application at that moment and quotes the numbers your
own dashboard would show you. It never shows figures your role cannot see. WhatsApp questions also
check whether Evolution (the WhatsApp helper on the server) is answering.

## How to check that ATLAS is working

Ask the Help assistant "Is the system working?". It checks, right then:

- that the database answers,
- that the company's local AI model is running,
- how many help documents it has learned and when they were last updated,
- whether meaning search (understanding questions in your own words) is ready,
- whether WhatsApp Evolution is answering on the ATLAS server.

What the answers mean:

- **Database not responding**: pages will not load or save. Tell IT; nobody should keep entering
  data until it is back.
- **Local AI not running**: everything else works. The assistant still answers, but shows the
  matching help text instead of a written answer.
- **Meaning search still building**: answers still work, using keyword search. It finishes on its
  own within a few minutes after a restart.
- **WhatsApp / Evolution offline** (panel may say "not reachable at 127.0.0.1:8080"): ATLAS is
  fine; the WhatsApp helper on the server is not running — often because PostgreSQL was not ready
  after a reboot. Ask IT to run start-evolution.ps1 (or restart-service.ps1) on that server (it
  now starts PostgreSQL first when needed), wait until Settings → WhatsApp shows Connected, then
  resend. You can still change recipient numbers while you wait. If Evolution answers but the
  phone is offline, scan the QR code again. The full guide is **WhatsApp in ATLAS (Evolution)**.

Administrators can refresh what the assistant knows with **AI Insights → Sync help library**. This
reads the latest user guides into the database; new guides are also picked up automatically each
time the application starts.

## Quality checks behind every change

Every change to ATLAS is tested before it reaches you: the automated tests must all pass, every
colour theme is checked for readable contrast, phone layouts are checked, and the Save buttons are
checked against the same role rules the server enforces. A change is installed on the live server
only after the owner has approved how it looks.

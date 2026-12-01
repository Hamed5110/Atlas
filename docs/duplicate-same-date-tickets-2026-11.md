# Duplicate same-date tickets — review list (Nov 2026)

> **Read-only report.** Nothing was changed in the database. Any cancellation of the
> extra tickets is a separate, approved step. Extras with a linked live loan need the
> loan handled (reversed/cancelled) before the ticket can be cancelled.

Live ticket = `deleted_at IS NULL` and status in draft, submitted, approved, paid.
A duplicate group = same employee with more than one live ticket on the same travel date.
Within each group tickets are ordered by `created_at`; the earliest is **first**, the rest **extra**.
Hint: *likely test/duplicate entry* = same route and cost as an earlier ticket in the group and created within 15 minutes of it; *different trip?* = route or cost differ from every earlier ticket; *same route+cost, entered later* = same route and cost but created more than the window apart.

## Summary

- Groups: **7**
- Tickets in groups: **23**
- Extra tickets: **16**
- Ticket cost on extras: **5,351.00**
- Entitlement drawn on extras: **0.00**
- Extras with a live loan: **6** (outstanding **2,550.00**)
- Extras hinted *different trip?*: **2**
- Extras hinted *likely test/duplicate entry*: **11**
- Extras hinted *same route+cost, entered later*: **3**

| Employee | Travel date | Tickets | Extras | Statuses |
|---|---|---|---|---|
| 0001 HASAN ABDULLA MAHMOOD | 2026-09-12 | 7 | 6 | approved |
| 0001 HASAN ABDULLA MAHMOOD | 2026-09-16 | 2 | 1 | approved |
| 0001 HASAN ABDULLA MAHMOOD | 2026-09-20 | 2 | 1 | approved |
| 0001 HASAN ABDULLA MAHMOOD | 2026-09-21 | 3 | 2 | approved |
| 0036 CHANDAN KUMAR PANDIT | 2026-09-08 | 2 | 1 | approved |
| 0212 MOHAMMED SHAMEEM | 2026-09-08 | 4 | 3 | approved |
| 0263 AALIA AYOOB SHAIKH ALI MOHSEN ALARAIBI | 2026-09-13 | 3 | 2 | approved |

## 0001 — HASAN ABDULLA MAHMOOD — 12 Sep 2026 (7 tickets)

| Role | Ticket | Route | Cost | Entitlement | Company paid | Excess handling | Status | Created | Loan | Principal | Outstanding | Paid | Hint | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| first | T-000034 | BAH-DXB | 500.00 | 52.50 | 52.50 | SELF_PAID | approved | 2026-09-12 13:01:37 | - | - | - | - | - | Trip type: Round trip (going and return) Approval authority: RedTeam V&V Manager… |
| extra | T-000035 | BAH-DXB | 500.00 | 0.00 | 0.00 | SELF_PAID | approved | 2026-09-12 13:03:09 | - | - | - | - | likely test/duplicate entry | Trip type: Round trip (going and return) Approval authority: RedTeam V&V Manager… |
| extra | T-000036 | BAH-DXB | 500.00 | 0.00 | 0.00 | SELF_PAID | approved | 2026-09-12 13:04:19 | - | - | - | - | likely test/duplicate entry | Trip type: Round trip (going and return) Approval authority: RedTeam V&V Manager… |
| extra | T-000037 | BAH-DXB | 500.00 | 0.00 | 0.00 | SELF_PAID | approved | 2026-09-12 13:31:09 | - | - | - | - | same route+cost, entered later | Trip type: Round trip (going and return) Approval authority: RedTeam V&V Manager… |
| extra | T-000038 | BAH-DXB | 250.00 | 0.00 | 0.00 | SELF_PAID | approved | 2026-09-12 13:31:14 | - | - | - | - | different trip? | Trip type: Round trip (going and return) Approval authority: RedTeam V&V Manager… |
| extra | T-000039 | BAH-DXB | 500.00 | 0.00 | 0.00 | SELF_PAID | approved | 2026-09-12 13:40:06 | - | - | - | - | likely test/duplicate entry | Trip type: Round trip (going and return) Approval authority: RedTeam V&V Manager… |
| extra | T-000040 | BAH-DXB | 250.00 | 0.00 | 0.00 | SELF_PAID | approved | 2026-09-12 13:40:12 | - | - | - | - | likely test/duplicate entry | Trip type: Round trip (going and return) Approval authority: RedTeam V&V Manager… |

## 0001 — HASAN ABDULLA MAHMOOD — 16 Sep 2026 (2 tickets)

| Role | Ticket | Route | Cost | Entitlement | Company paid | Excess handling | Status | Created | Loan | Principal | Outstanding | Paid | Hint | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| first | T-000051 | BAH-DXB | 1.00 | 0.83 | 0.83 | SELF_PAID | approved | 2026-09-16 12:28:45 | - | - | - | - | - | Trip type: Round trip (going and return) Approval authority: V&V auto vv-save-wi… |
| extra | T-000052 | BAH-DXB | 1.00 | 0.00 | 0.00 | SELF_PAID | approved | 2026-09-16 12:32:18 | - | - | - | - | likely test/duplicate entry | Trip type: Round trip (going and return) Approval authority: smoke restart-smoke |

## 0001 — HASAN ABDULLA MAHMOOD — 20 Sep 2026 (2 tickets)

| Role | Ticket | Route | Cost | Entitlement | Company paid | Excess handling | Status | Created | Loan | Principal | Outstanding | Paid | Hint | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| first | T-000057 | BAH-DXB | 100.00 | 0.00 | 0.00 | SELF_PAID | approved | 2026-09-20 06:15:19 | - | - | - | - | - | redteam leave-dates PUT probe |
| extra | T-000060 | BAH-DXB | 100.00 | 0.00 | 0.00 | SELF_PAID | approved | 2026-09-20 06:15:59 | - | - | - | - | likely test/duplicate entry | redteam leave-dates PUT probe |

## 0001 — HASAN ABDULLA MAHMOOD — 21 Sep 2026 (3 tickets)

| Role | Ticket | Route | Cost | Entitlement | Company paid | Excess handling | Status | Created | Loan | Principal | Outstanding | Paid | Hint | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| first | T-000062 | BAH-DXB | 100.00 | 1.04 | 1.04 | SELF_PAID | approved | 2026-09-21 06:14:34 | - | - | - | - | - | Trip type: Round trip (going and return) Approval authority: REDTEAM-VV redteam … |
| extra | T-000063 | BAH-DXB | 100.00 | 0.00 | 0.00 | SELF_PAID | approved | 2026-09-21 06:14:34 | - | - | - | - | likely test/duplicate entry | redteam leave-dates PUT probe |
| extra | T-000064 | BAH-DXB | 100.00 | 0.00 | 0.00 | SELF_PAID | approved | 2026-09-21 06:14:34 | - | - | - | - | likely test/duplicate entry | Trip type: One way Approval authority: REDTEAM-VV redteam leave-dates probe |

## 0036 — CHANDAN KUMAR PANDIT — 08 Sep 2026 (2 tickets)

| Role | Ticket | Route | Cost | Entitlement | Company paid | Excess handling | Status | Created | Loan | Principal | Outstanding | Paid | Hint | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| first | T-000026 | BAH-DEL | 300.00 | 51.67 | 51.67 | CONVERT_TO_LOAN | approved | 2026-09-08 08:21:26 | L-000022 (active) | 248.33 | 248.33 | 0.00 | - | Approval authority: QASIM JAWAD MAKI Manager WhatsApp: 97366766549 |
| extra | T-000027 | BAH-DEL | 300.00 | 0.00 | 0.00 | CONVERT_TO_LOAN | approved | 2026-09-08 08:22:03 | L-000023 (active) | 300.00 | 300.00 | 0.00 | likely test/duplicate entry | Approval authority: QASIM JAWAD MAKI Manager WhatsApp: 97366766549 |

## 0212 — MOHAMMED SHAMEEM — 08 Sep 2026 (4 tickets)

| Role | Ticket | Route | Cost | Entitlement | Company paid | Excess handling | Status | Created | Loan | Principal | Outstanding | Paid | Hint | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| first | T-000028 | BEK-DEL | 500.00 | 51.67 | 51.67 | CONVERT_TO_LOAN | approved | 2026-09-08 08:31:20 | L-000024 (active) | 448.33 | 448.33 | 0.00 | - | Approval authority: GHALEB HUSAIN Manager WhatsApp: 97366766549 |
| extra | T-000029 | BAH-DEL | 550.00 | 0.00 | 0.00 | CONVERT_TO_LOAN | approved | 2026-09-08 08:50:07 | L-000025 (active) | 550.00 | 550.00 | 0.00 | different trip? | Approval authority: GHALEB HUSAIN Manager WhatsApp: 97339225135 |
| extra | T-000030 | BAH-DEL | 550.00 | 0.00 | 0.00 | CONVERT_TO_LOAN | approved | 2026-09-08 08:51:12 | L-000026 (active) | 550.00 | 550.00 | 0.00 | likely test/duplicate entry | Approval authority: GHALEB HUSAIN Manager WhatsApp: 97339999635 |
| extra | T-000031 | BAH-DEL | 550.00 | 0.00 | 0.00 | CONVERT_TO_LOAN | approved | 2026-09-08 09:15:27 | L-000027 (active) | 550.00 | 550.00 | 0.00 | same route+cost, entered later | Approval authority: GHALEB HUSAIN Manager WhatsApp: 97366766549 |

## 0263 — AALIA AYOOB SHAIKH ALI MOHSEN ALARAIBI — 13 Sep 2026 (3 tickets)

| Role | Ticket | Route | Cost | Entitlement | Company paid | Excess handling | Status | Created | Loan | Principal | Outstanding | Paid | Hint | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| first | T-000044 | DEL-MAA | 300.00 | 32.71 | 32.71 | CONVERT_TO_LOAN | approved | 2026-09-13 06:05:50 | L-000029 (active) | 267.29 | 267.29 | 0.00 | - | Trip type: Round trip (going and return) Approval authority: HADYA ABDULAZIZ ALM… |
| extra | T-000045 | DEL-MAA | 300.00 | 0.00 | 0.00 | CONVERT_TO_LOAN | approved | 2026-09-13 06:06:11 | L-000030 (active) | 300.00 | 300.00 | 0.00 | likely test/duplicate entry | Trip type: Round trip (going and return) Approval authority: HADYA ABDULAZIZ ALM… |
| extra | T-000046 | DEL-MAA | 300.00 | 0.00 | 0.00 | CONVERT_TO_LOAN | approved | 2026-09-13 06:42:07 | L-000031 (active) | 300.00 | 300.00 | 0.00 | same route+cost, entered later | Trip type: Round trip (going and return) Approval authority: HADYA ABDULAZIZ ALM… |

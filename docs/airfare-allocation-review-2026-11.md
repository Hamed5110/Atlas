# Airfare Allocation — Logic Review, Scenarios & Enhancement Plan

*Review date: 3 Nov 2026 · Scope: read-only review of the HCM Airfare backend (`C:\HCM Airfare\src\airfare_management`) and the Next.js front end (`C:\Airfare_Allowance\atlas-next`). No source files or database rows were changed. The numbers below come from running the pure domain function `calculate_allocation_entitlement` with realistic inputs (no database connection).*

Path shorthand used below: `services` = `domain/services.py`, `main` = `api/main.py`, `tickets` = `api/routers/tickets.py`, `payable` = `application/airfare_payable.py`, `policy` = `infrastructure/policy.py`, `ledger` = `infrastructure/entitlement_ledger.py`, `contracts` = `application/contracts.py`, `fare` = `application/fare_policy.py`.

---

## 0. Executive summary

* **The core maths is a faithful port of ATLAS.** It works out like this: 1 month of service = 2.5 airfare days = **BHD 6.25** at the BHD 150 rate. One year = 30 days = **BHD 75**. The "60-day cycle / BHD 150 max payout" therefore equals **two years** of accrual. With a BAH-DXB median fare of BHD 175, most tickets are bound to produce an excess and a loan. That explains the production pattern (22 active loans, many tickets with entitlement 0). This is a policy question rather than a code bug, but users rarely understand it, and nothing in the UI explains it.
* **Real logic bugs found** (details in §2):
  1. **Partial claims burn the whole balance.** A ticket stores the *full available* entitlement as its draw (`main::allocation_issue` → `ticket.entitlement = final_entitlement_amount`), and later balances subtract `SUM(ticket.entitlement)`. Example: an employee with BHD 118.96 available books an BHD 80 ticket. By 31 Dec they show BHD 31.46 instead of BHD 70.42, so BHD 38.96 is lost.
  2. **Unused balance disappears on 1 January** (calendar mode) unless HR imports an opening balance for the new year. Nothing creates that row automatically. The year-end endpoints return 410, yet the Settings text promises "no year-end wipe".
  3. **Back-dated tickets bypass the controls.** Both the spend total and the "second ticket needs approval" count only look at tickets dated on or before the new travel date (`main::_allocation_query`, `main::allocation_issue`). A ticket entered with an earlier date double-spends the balance and skips the approval rule.
  4. **Several Settings switches do nothing:** carry-forward expiry and grace, re-credit on cancel, dependant coverage, currency conversion, rate-change handling, the `airfare_rate_days` cycle length, graded-vesting steps, and "salary" loan recovery. The transaction lock only applies to ticket and loan deletes. Ticket edits and opening balances are not locked, despite what the description says.
  5. **Auto-deduct mismatch:** the loan is netted off in the *preview*, but *issue* pays the gross amount and leaves the loan untouched (`main::_decorate_allocation` vs `allocation_issue`).
  6. **Different screens give different answers.** The Airfare Payable report resolves rates and caps differently from the allocation screen. The desktop client's legacy `/v1/entitlements/preview` (`services::calculate_entitlement_scenario`) shows **BHD 82.19** for a new joiner where the engine shows **BHD 41.04**, because it uses MaxPayout/30 on a 365-day basis.
  7. **"Entitlement amount" settlement overwrites `ticket_cost` with the entitlement.** The real fare is lost from cost reports, the GL posting and the fare benchmark. The benchmark also mixes one-way and round-trip fares.
* **Biggest simplification opportunity:** one **Entitlement Wallet** per employee. It would come from one engine and show a days ledger (earned, used, carried, expired, encashed, adjusted), a "why this amount" explanation, a what-if simulator, and a year-end rollover wizard. The same view would be visible in ESS. This matches what Bayzat, ZenHR and SAP Ticket Benefit offer.

---

## 1. How days are earned, used, carried and paid (plain language)

### 1.1 The rules as coded today

| Concept | What the system does | Where |
|---|---|---|
| **Earning (accrual)** | Counts service days on a **30/360 calendar**: every month counts as 30 days and a year caps at 360. Each 30 counted days earn **2.5 airfare days**. | `services::allocation_working_days`, `_working_days_window`, `calculate_allocation_entitlement.accrue` |
| **Money value of a day** | `per-day = rate ÷ 60` (hard-coded). At BHD 150 that is **BHD 2.50 per airfare day**. | `services::calculate_allocation_entitlement` (`cycle_days = AIRFARE_CYCLE_DAYS`, `_ = rate_days`) |
| **Accrual start** | The latest of: 1 Jan of the travel year, the joining date (+ probation days), or the day after the last ticket that drew entitlement. | `services::_accrual_start`, `calculate_allocation_entitlement` |
| **Calculation date** | The **travel date** of the ticket. Future travel dates accrue up to that future date. | `main::allocation_issue` (`as_of_date = payload.as_of_date`) |
| **Cycle** | Default **calendar year** (1 Jan–31 Dec). The optional "joining date" mode uses the hire anniversary. | `services::calculate_allocation_entitlement`, `_anniversary_window` |
| **Carry-forward** | Only through an **Opening Balance row** (per employee per year, imported or typed in). It is kept as a pot until drawn. | `main::_allocation_query` (looks up `balance_year == cycle_start.year`) |
| **Using (draw)** | Each approved or paid ticket subtracts its stored `ticket.entitlement` (= the full available amount at issue time). | `main::_allocation_query` (`SUM(TicketRow.entitlement)`) |
| **Cap** | The payout per ticket is limited to the cap rate, which defaults to the rate (BHD 150). The *total* is capped at the rate only when there is no opening balance. | `services::calculate_allocation_entitlement` (`elif total > max_payout and opening_for_total <= 0`, `final = min(entitlement, cap_rate)`) |
| **Excess** | Ticket minus entitlement is settled as Self paid, Company paid, Loan (EMI = excess ÷ months) or "Entitlement amount". | `services::settle_excess_ticket` |
| **Paying** | Ticket status runs draft → submitted → approved → paid. Allocation *issue* creates the ticket directly as **approved**. | `tickets::change_ticket_status`, `main::allocation_issue` |
| **Rate** | Resolved in this order: employee rate row → pay group → company → global rate row → global preference (BHD 150). | `services::resolve_airfare_rate_hierarchy`, `main::_allocation_query` |

**Quick conversion card at BHD 150** (worth putting on screen):

| Service | Airfare days | BHD |
|---|---|---|
| 1 month | 2.5 | 6.25 |
| 6 months | 15 | 37.50 |
| 1 year | 30 | 75.00 |
| 2 years (= "full cycle" / max payout) | 60 | 150.00 |

### 1.2 Worked scenarios (BHD 150 rate, 60-day cycle, calendar-year mode, default policy)

Verdict legend: ✅ correct and clear · ⚠️ correct but confusing · ❌ gap or bug.

| # | Scenario | Inputs | What the system does today | Result | Verdict |
|---|---|---|---|---|---|
| S1 | **Existing employee with opening balance** | Joined 2019; 2026 opening 30 d / BHD 75; travel 30 Jun 2026; no ticket yet | Opening 75 + accrual Jan–Jun 15 d (BHD 37.50) | **BHD 112.50** available, "45 days" | ✅ (`services::calculate_allocation_entitlement`) |
| S1b | Same, large opening | Opening 60 d / BHD 150; travel 31 Dec | Total 150 + 75 = 225. The per-ticket cap limits the payout to 150. Screen shows "90 days remaining". | **BHD 150** paid, BHD 75 left for a 2nd ticket | ⚠️ "Entitlement cap" says *per cycle* but acts *per ticket*, and 90 days ≠ BHD 150 on screen |
| S2 | **New joiner mid-year** | Joined 15 Apr 2026; travel 31 Oct 2026 | 30/360 from 15 Apr → 197 days → 16.4167 d | **BHD 41.04** | ✅ engine; ❌ desktop legacy endpoint shows **BHD 82.19** for the same case (`services::calculate_entitlement_scenario` NEW_JOINER uses rate/30 and 365 days) |
| S3 | **Second ticket in the same year** | Opening 75; 1st ticket 15 Mar; 2nd ticket 30 Nov | 1st: 75 + 6.25 d (15.63) = **90.63** drawn. 2nd: accrual 16 Mar–30 Nov = 21.25 d → **53.13**. Approval reference required. | 90.63 + 53.13 = 143.76 for the year | ✅ maths; ❌ if the 2nd ticket is *back-dated* before the 1st, neither the draw nor the approval rule sees the 1st (`main::allocation_issue` `travel_date <= as_of_date`) |
| S4 | **Ticket above entitlement → loan** | No opening; travel 15 Jul; BAH-DXB fare 175; 6-month loan | Entitlement 16.25 d = **40.63**; excess **134.37** → loan, EMI **22.40** × 6 | Company pays 40.63; employee repays 134.37 | ⚠️ correct, but structurally *every* ticket in a year without an opening balance becomes a loan (annual value 75 < typical fare 175) |
| S5 | **Year-end carry-forward** | Employee unused at 31 Dec 2026 = BHD 75; no 2027 opening row; travel 15 Jan 2027 | 2027 window only (1.25 d) | **BHD 3.13** — the 75 is gone | ❌ silent wipe unless HR imports a 2027 opening row. Carry-forward limit only applies to imported openings; expiry and grace are never applied. |
| S6 | **Resignation / final settlement** | Leaves 31 Aug 2026 with opening 75 + 20 d accrued (BHD 50) | No exit date, no encashment, no automatic loan recovery. Once marked inactive the employee drops off the Payable report (`payable::collect_airfare_payable` `active == True`). | BHD 125 liability not shown or settled anywhere | ❌ gap. Note that Bahrain LMRA Law Art. 27(a) separately obliges the last employer to pay the expat's return transport. |
| S7 | **Unpaid leave / long absence** | 3 months unpaid leave in 2026 | Accrual counts calendar presence; absences and LWOP are not linked | Still earns 7.5 d = **BHD 18.75** | ❌ policy gap (most GCC policies exclude LWOP from service) |
| S8 | **Rate change mid-year** | Rate 150 until 30 Jun, 200 from 1 Jul; travel 31 Dec | Rate resolved on the travel date and applied to *all* days in the window: 30 d × 200/60 | **BHD 100.00** (true pro-rata would be **87.50**) | ❌ "Prorate" setting does not prorate; "Restart" is unreachable (no `rate_effective_from` passed). If it were reached it would wipe the opening balance and still accrue from 1 Jan. |
| S9 | **Rejoin after exit** | Left Mar 2026, rejoined 1 Sep 2026 | Only one `join_date`. If HR edits it to 1 Sep: accrual 10.08 d = **BHD 25.21**, but earlier 2026 tickets and the 2026 opening row still apply. If HR does not edit it: the gap months accrue as service. | Depends on manual edits | ❌ no service-period model |
| S10 | **Ticket cancelled / refunded** | Approved ticket deleted | No "cancelled" status; soft-delete removes it from the spend total so the balance returns automatically. Blocked if the loan has payments. Partial refunds have to be typed into `entitlement` by hand. | Balance restored | ⚠️ works by accident of the query; the `recredit_on_cancel` switch is ignored; paid tickets can be deleted; no refund record |
| S11 | **Partial claim (cheaper ticket)** | Opening 75; travel 31 Jul: available **118.96**; ticket costs 80 | Company pays 80, but the ticket stores entitlement 118.96 as the draw | 31 Dec balance **31.46** instead of **70.42** | ❌ **bug: BHD 38.96 lost** |
| S12 | **Advance booking** | Booked 3 Nov for travel 20 Dec | Accrual projected to 20 Dec | Pays ~BHD 9.79 (3.92 d) of not-yet-earned days | ⚠️ Settings text says "currently accrued"; if the employee leaves before travel, it is over-paid |

---

## 2. Logic findings

Impact: H/M/L = business impact. Confidence: H = verified by reading the code and running the function; M = verified by reading the code only.

| ID | Finding | Impact | Conf. | Evidence |
|---|---|---|---|---|
| F1 | **Draw = full available entitlement, not the amount used.** Partial claims (S11) burn the remaining balance. The same in the Payable report. | **H** | H | `main::allocation_issue` (`entitlement=entitlement.final_entitlement_amount`), `main::_allocation_query` and `payable::_evaluate` (`SUM(TicketRow.entitlement)`) |
| F2 | **Calendar-year wipe** of unused accrual without an opening row. No rollover job exists (`/v1/entitlement/period-end`, `/year-end-close`, `/accrue-annual` return 410). The Settings description claims "No fiscal year-end wipe". | **H** | H | `services::allocation_working_days` (current year only), `main::_allocation_query` opening lookup, `api/routers/entitlement.py` 410 handlers, `policy` `cycle_reset_basis` description |
| F3 | **Value semantics:** rate 150 = 60 days = two years of accrual, so the annual value is 75. "Immediate" accrual grants **60** days (two years) at once while "Daily" gives 30 per year. `airfare_rate_days` (default 60) is stored, loaded into `global_days`, and then ignored (`_ = rate_days`). | **H** (policy) | H | `services::calculate_allocation_entitlement`, `main::_allocation_query` (`global_days`), `contracts::AllocationQueryHandler` |
| F4 | **Out-of-order travel dates.** The spend total, the last-ticket lookup and the second-ticket approval count only look at tickets with `travel_date <= new travel date`, so a back-dated ticket double-spends and skips approval. No row lock: two concurrent issues can draw the same balance. | **M-H** | H (logic) / M (concurrency) | `main::_allocation_query` (`travel_date <= cycle_end`), `main::allocation_issue` (`prior_tickets`) |
| F5 | **Engine bypass.** `POST /v1/tickets` and `PUT /v1/tickets/{id}` accept free-typed `entitlement` / `company_paid`. Update does not re-run the engine, fare check, second-ticket rule, negative-balance rule or transaction lock. Approve (draft → approved) does not re-check the balance and creates a default 12-month loan. | M | H | `tickets::create_ticket`, `update_ticket`, `change_ticket_status` |
| F6 | **Three or four engines can disagree.** (a) The Payable report uses employee-master `custom_airfare_rate`, always loads all caps, and treats the opening balance's `maximum_payout` as a cap; the allocation screen does none of this. (b) The legacy `/v1/entitlements/preview` (used by `desktop/main.py`) calls `calculate_entitlement` / `calculate_entitlement_scenario`: NEW_JOINER gives 82.19 vs 41.04, and CARRY_FORWARD uses a hard-coded 30-day cap. (c) The "modern ledger" `accrue_annual_python` writes `opening_balance = accruals = prorated`, so `reconcile` reports a variance equal to every accrual. It also uses the full annual rate per 365 days. Its accrue endpoints are disabled, but the Accounts, Reconcile and Payroll-export pages are still live. | M | H | `payable::_evaluate` vs `main::_allocation_query`; `main::entitlement_preview`; `ledger::accrue_annual_python`, `ledger::reconcile`; `atlas-next/app/(app)/entitlement/*` |
| F7 | **Settings that are stored but not enforced:** `carry_forward_expiry_months`, `carry_forward_grace_days`, `recredit_on_cancel`, `dependent_coverage`, `currency_conversion`/`static_conversion_rate`, `rate_change_handling` (prorate and ignore do nothing; restart is unreachable and wipes the opening), `graded_vesting_steps` (the engine hard-codes 50%/100%), `loan_recovery_method = salary` (no EMI payroll export), `airfare_rate_days`. `transaction_lock_days` is only checked on ticket delete and one loan operation, yet the description says tickets, opening balances and loans. | M | H | `policy` catalog vs `services::AllocationPolicy` / `to_allocation_policy`; `main::_assert_unlocked` usages; `main::update_balance` comment "do not apply transaction_lock_days" |
| F8 | **Auto-deduct inconsistency.** With `auto_deduct` + `before_accrual`, the preview shows the net figure (entitlement − outstanding loan), but issue settles on the **gross** figure and never reduces the loan. | M | H | `main::_decorate_allocation` vs `main::allocation_issue` |
| F9 | **"Entitlement amount" settlement:** `ticket_cost` is overwritten with the entitlement, `employee_payable = 0`, and the excess is "not recovered". The real fare disappears from cost reports, the GL posting (`finance_gl.post_ticket_issue`) and the fare benchmark. It is really a *cash allowance / encashment* option without the name. | M | H | `services::settle_excess_ticket` (ENTITLEMENT_AMOUNT branch), `main::allocation_issue` (`issued_ticket_cost`) |
| F10 | **Fare benchmark quality.** Median of `ticket_cost` mixes one-way and round-trip (trip type lives only in `notes`) and includes truncated "Entitlement amount" tickets. Both cause false green/red lights. | M | H | `fare::_costs`, `main::allocation_issue` notes composition |
| F11 | **Advance booking projects accrual** to a future travel date. The description says "currently accrued". | M | H | `main::allocation_issue`; `policy` `advance_booking_allowed` text |
| F12 | **Cap semantics.** A cap of `0` means *uncapped* (`cap_rate > 0` test): with opening 300 the employee is paid 375. The "per cycle" cap is really per ticket. The total is uncapped whenever an opening exists, so "remaining days" can show up to 120 while the payout is limited to 150. | L-M | H | `services::calculate_allocation_entitlement` (`final = ... if cap_rate > 0`) |
| F13 | **Probation + cliff vesting double-count.** The cliff is measured from *join + probation*. Example: joined 1 Jun 2025, probation 90, cliff 360 → still 0 on 30 Jun 2026 (395 real service days). After the cliff, accrual is retro-granted from 1 Jan. | L-M | H | `services::calculate_allocation_entitlement` (vesting block) |
| F14 | **Rounding mix.** `quantize_money` uses HALF_EVEN (`calculate_emi` → stored `monthly_installment`, auto-deduct net, `resolve_entitlement_rate`). `atlas_round` uses HALF_UP (engine, `fn_atlas_loan_emi` → settlement preview EMI). There is also the configurable `rounding_rule`. Example: BHD 100.25 over 2 months shows EMI **50.13** at settlement but the stored loan says **50.12**. Days display 16.4160 vs accrued 16.4167. | L | H | `services::quantize_money`, `atlas_round`, `calculate_emi`, `fn_atlas_loan_emi`; `main::allocation_issue` |
| F15 | **30/360 quirks.** Day 31 counts as an extra day; joining on 31 Jan earns the same as 1 Feb; end of February counts 58 days, not 60; 28 Feb → 1 Mar jumps 3 days. Effect ≤ 2 days (≤ BHD 0.42). It is legacy parity, but it explains the "odd" 41.04-type amounts. | L | H | `services::allocation_working_days` |
| F16 | **Opening-balance data rules are inconsistent.** Excel import allows 0–60 days but manual entry allows 0–365. Amount and days are independent, and the amount wins in the engine (30 days + BHD 200 is accepted). `maximum_payout` is stored but ignored by allocation, yet used as a cap by the Payable report. Edits silently change historic entitlements (no snapshot, no lock). | M | H | `main::_preview_opening_balance_import`, `BalanceCreate`/`BalanceUpdate`, `main::update_balance` |
| F17 | **ESS shows no live balance.** The dashboard returns only the current-year opening row, the last ticket and loans. An ESS request has no amount or quote and no balance pre-check. | M | H | `main::ess_dashboard`, `create_ess_request` |
| F18 | **Dead or duplicate code.** `PolicySettings` and `AllocationPolicy` duplicate each other with different spellings (`pro_rata`/`prorata`, `percentage`/`percent`, `accrual_cap_multiplier`/`_multiple`). `calculate_entitlement` and `calculate_entitlement_scenario` exist alongside `EntitlementQueryHandler`. `atlas-next/lib/settings-catalog.ts` is unused and has wrong text ("Monthly 1/12 of the rate", "Immediate full rate"). The `excess_handling != "employee_full"` filter matches a value nothing produces. `carry_forward_forfeited` and `loan_offset` result fields are never set. `delete_ticket` soft-deletes the loan *before* the lock check (relies on rollback). `change_ticket_status` does not check `deleted_at`. | L | H | as named |
| F19 | **Exit, rejoin and LWOP are not modelled** (S6, S7, S9). There is no `exit_date`, service periods or absence link. Inactive employees can still be issued through allocation (no active check), but they vanish from the Payable report. | M-H | H | `infrastructure/database.py::EmployeeRow`, `payable::collect_airfare_payable`, `main::allocation_issue` |

What is right and worth keeping: the residual-pot logic after a same-year ticket (opening + whole-cycle accrual − all draws) reconciles correctly (S3 sums to 143.76 ≈ 75 + 68.75). The rate hierarchy is effective-dated. The same-date duplicate guard works. The loan schedule is deterministic. The fare check with enforce/warn/off is a good control.

---

## 3. Enhancement brainstorm

### 3.1 Benchmark: how GCC HR/payroll products handle annual air tickets

| Product | Notable behaviour | Source |
|---|---|---|
| **Bayzat** | One policy per employee group (seniority/country). Allowance **per cycle** (annual or **every 2 years**). Dependants share one amount. Request window and **max requests per cycle**. Redeem as **reimbursement, booking or encashment**. Auto-encashment workflows. | [Bayzat: set up air ticket policy](https://bayzathelp.zendesk.com/hc/en-gb/articles/13937322643857-Setting-up-an-air-ticket-allowance-policy), [Air ticket request](https://bayzathelp.zendesk.com/hc/en-gb/articles/23328000633489-Air-ticket-request), [Platform guides](https://resources.bayzat.com/bayzat-platform-guides/index.html) |
| **ZenHR** | Monthly **provision** = (beneficiaries + 1) × amount × quantity ÷ recurrence, posted to an Air Ticket Provision GL with a clearance account. Start from hire date or a custom date. **Per-period buckets** (e.g. 2023 full ticket + 0.833 of 2024). "Allow request before eligibility". "**Employees can see current balance**". Cash-out goes through payroll. | [ZenHR air ticketing module](https://help.zenhr.com/en/support/solutions/articles/43000479998-how-to-use-employees-air-ticketing-module), [Monthly provisions](https://help.zenhr.com/en/support/solutions/articles/43000710016-manage-monthly-provisions), [GL accounts](https://help.zenhr.com/en/support/solutions/articles/43000758613-gl-accounts-explanation) |
| **SAP (Ticket Benefit, MENA)** | Infotype 3408: **accrual vs in-full**, frequency, tickets per cycle, **route and class**, dependants. Payroll function TBCAL calculates balances. IT3409 records issuance. **Auto-encashment workbench** for employees in the penultimate month of the cycle. | [SAP Community: Ticket Benefit](https://community.sap.com/t5/enterprise-resource-planning-blog-posts-by-sap/streamlining-expat-air-ticket-allowances-how-sap-ticket-benefit-solution/ba-p/14287683) |
| **Oracle Fusion HCM** | Accrual-plan pattern: calendar vs anniversary year, carry-over ceilings, **final disbursement on termination**, discretionary (partial) disbursement, liability rate. | [Oracle: payroll elements for absences](https://docs.oracle.com/en/cloud/saas/human-resources/faipe/define-payroll-elements-to-process-absences.html) |
| **HR Chronicle (UAE)** / **CMiC** | Sector + travel class. Annual *or* once in 2 years. Family tickets by age group or count. Encash vs ticket vs both. Dependant fares by age; single/married/family contract types. | [HR Chronicle airfare policy](https://knowledgebase.hrchronicle.com/kb/setting-up-airfare-management-policy/), [CMiC flight benefits](https://docs.cmicglobal.com/portal/Content/E_Reference_Material/PYC_-_International_Payroll/Reference/Flight_Benefits.htm) |
| **Darwinbox** | No dedicated GCC air-ticket accrual documented publicly; handled through its configurable T&E policy engine. | [Darwinbox T&E](https://explore.darwinbox.com/lp/travel-expense-management-software) |
| **Bahrain law** | LMRA Law 19/2006 **Art. 27(a)**: on termination or permit cancellation, the last employer pays the expat's transport to the contract or home location. This is separate from any contractual annual allowance. | [LMRA Art. 27](https://www.lmra.gov.bh/en/page/show/32), [ICLG Bahrain 2026](https://iclg.com/practice-areas/employment-and-labour-laws-and-regulations/bahrain/) |

**What the market agrees on:** a policy object (amount, frequency, dependants, route/class, redeem modes), visible employee balances, encashment, monthly provisioning to the GL, and per-period buckets with expiry. This app has strong per-ticket controls (fare check, approvals, loans) but lacks the *balance-as-a-ledger* and *policy-object* layers.

### 3.2 (a) Policy improvements

1. **Decide and display the value basis.** Choose either "BHD 150 per 2 years (current, biennial)" or "BHD 150 per year (annual)". Make the cycle length a real setting (honour `airfare_rate_days`: 60 → 2.5 d/month biennial; 30 → annual). Most GCC policies are annual; Bayzat explicitly supports annual and biennial.
2. **Days ledger with expiry.** Each year's accrual is a *bucket* (like ZenHR's 2023/2024 split) with optional expiry (honour `carry_forward_expiry_months` + grace) and a carry-forward cap. FIFO consumption uses the oldest bucket first.
3. **Encashment on exit** (and optionally at cycle end). Policy choices: pay the full balance / pro-rata / forfeit; recover outstanding loans from the final settlement first; flag the **LMRA Art. 27 repatriation ticket** as a separate, non-accrual entitlement.
4. **Unpaid-leave exclusion.** LWOP and long absence (> N days) pause accrual. Source this from time tracking or an "absence periods" table.
5. **Service periods for rejoiners.** Store multiple employment periods; a rejoin starts a new period, with a policy option to restore or forfeit the previous balance.
6. **True pro-rata on rate change.** Accrue each sub-period at its effective-dated rate (the rate table already has `effective_from/to`). Remove or repair "restart".
7. **Advance against future accrual, with a limit.** Allow at most N months ahead (e.g. 6). Anything beyond becomes a loan. Make it explicit rather than implicit through the travel date.
8. **Dependants and family fare caps.** Per-person entitlement by age band (infant/child/adult), "self + spouse + 2 children" caps, and one shared request (Bayzat, ZenHR, CMiC pattern).
9. **Route-based allowance.** Rate by home sector + class (the `airline_sector`, `travel_class` and `origin_country` fields already exist but are unused). Use the fare benchmark median as the default rate per sector, refreshed yearly.
10. **Blackout periods and request windows** (e.g. no travel during peak months or audit close; must request ≥ 21 days before travel).
11. **Loan guardrails.** Maximum excess as a % of salary, maximum tenure by grade, and auto-recovery from future entitlement or payroll (make "salary" actually export EMIs).
12. **Cancellation and refund policy.** Add a `cancelled` status (not delete), refund amount and penalty handling, and re-credit rules (honour `recredit_on_cancel`).

### 3.3 (b) Features that make it simpler

1. **Entitlement Wallet (one screen per employee, also in ESS):** today's balance in days and BHD, next full-ticket date, buckets with expiry, open loans and EMIs, last ticket, and a "Book now" button. One API (`GET /v1/employees/{id}/wallet`) backed by the same engine everywhere.
2. **Days ledger timeline:** earned (monthly), used (ticket), carried, expired, encashed, adjusted (who/why), with a running balance. This is what users mean by "how to manage the days".
3. **"Why this amount" explanation** on every preview, ticket print and WhatsApp message. Example: "Jan 1 → Jul 15 = 195 service days → 16.25 days × BHD 2.50 = BHD 40.63; opening BHD 0; cap BHD 150; draws BHD 0". It can be built from `policy_notes` plus the intermediate values the engine already computes.
4. **What-if simulator:** "If I travel on date X with fare Y" → entitlement, excess, loan options and EMI table, plus the earliest date the fare is fully covered. Available in HR and ESS.
5. **Year-end rollover wizard:** compute each employee's closing balance as of 31 Dec through the engine, apply the carry-forward cap and expiry, show exceptions, then write next-year opening rows in one click with an audit batch id. This replaces the manual Excel import.
6. **Bulk annual allocation / provisioning:** a monthly accrual run posting a provision to the GL (ZenHR pattern), so Finance sees liability without running reports.
7. **ESS self-booking with auto-checks:** the employee picks route and date and uploads an agent quote. The system runs the balance, fare benchmark, duplicate-date, blackout and loan-limit checks *before* HR sees it, then routes it to the approval matrix.
8. **Reminders:** "balance BHD X expires on date Y", "full ticket available from date Z", "loan EMI due", sent by WhatsApp or e-mail.
9. **Approval matrix:** by amount, excess %, red fare, 2nd ticket and loan tenure, replacing the free-text "approval authority" with real approvers and an audit trail (WhatsApp approval already exists and can be the channel).
10. **Travel agent quote upload + OCR:** extract fare, route, dates and PNR to pre-fill the issue form and store the real fare (fixes F9 and F10).
11. **Payroll export for loan EMIs and encashments:** a monthly file (CSV or Focus format) with employee, EMI and reference, plus import of deductions back as loan payments.

### 3.4 (c) Data quality and admin

1. **Duplicate detection** beyond same date: same route within ±7 days, same PNR or quote file hash, overlapping ESS leave windows.
2. **Opening-balance reconciliation:** compare the imported opening with the engine's computed closing balance for the prior year and flag differences > BHD 1. Enforce amount ≈ days × rate ÷ 60, one validation range (0–60 days), and lock or version edits.
3. **Policy change impact preview:** before saving a setting, run the engine for all active employees under old and new settings and show the Δ liability and the top affected employees (the Payable report code can be reused).
4. **Single-engine guarantee:** the Payable report, ESS, desktop and allocation all call one `EntitlementService.for_employee(id, as_of)`. Retire the legacy preview and the dead ledger, or make them read from the engine.
5. **Inert-setting guard:** hide or label settings that are not yet enforced, and add a unit test per setting proving it changes the outcome.
6. **Integrity sweep report:** tickets whose stored entitlement ≠ engine recomputation, tickets with ENTITLEMENT_AMOUNT truncation, loans whose EMI ≠ schedule, inactive employees with balance or loans.

---

## 4. Prioritised shortlist (top 8)

| # | Item | Value | Effort | Risk | Files that would change |
|---|---|---|---|---|---|
| 1 | **Record the amount actually used** (`entitlement_used = min(fare, available)`), use it for all draws, backfill and report the affected tickets (fixes F1/S11) | Stops silent balance loss on cheaper tickets | **S** | Low-Med (changes balances for past partial claims; needs a before/after report and sign-off) | `main` (`allocation_issue`, `_allocation_query`), `payable::_evaluate`, `infrastructure/schema.py::TicketRow` (+ migration), `tickets::update_ticket` |
| 2 | **Year-end rollover wizard + days ledger with expiry** (fixes F2; enforces carry-forward cap, expiry and grace) | Removes the 1 January wipe and the manual Excel step | **M** | Med (finance must agree the carry rules) | new `application/rollover.py`, `main` opening-balance endpoints, `services::calculate_allocation_entitlement` (expiry), `policy`, `atlas-next/app/(app)/opening-balances/page.tsx` |
| 3 | **Integrity guard on issue and edit:** whole-cycle spend and second-ticket count (not ≤ travel date), row lock per employee, engine re-check on edit/approve, manual override only with reason + audit (fixes F4/F5) | Closes double-spend and approval bypass | **S-M** | Low | `main::allocation_issue`, `main::_allocation_query`, `tickets::create_ticket`/`update_ticket`/`change_ticket_status` |
| 4 | **Entitlement Wallet + "why this amount"** in HR and ESS, plus the conversion card (1 month = 2.5 d = BHD 6.25) | Biggest UX simplification; fixes F17; explains the loans | **M** | Low | new `GET /v1/employees/{id}/wallet` in `main`, `main::ess_dashboard`, `atlas-next/app/(app)/allocation/page.tsx`, `ess/page.tsx` |
| 5 | **Policy decision: annual vs biennial value**, making `airfare_rate_days` real; optional route-based rate by sector (F3) | Aligns pay-outs with real fares (median 175) and cuts structural loans | **S** code / **M** policy | Med-High (financial impact; needs a management decision; run the impact preview first) | `services` (`AIRFARE_CYCLE_DAYS` use), `contracts::AllocationQueryHandler`, `main::_allocation_query`, `policy` |
| 6 | **One engine everywhere:** the Payable report reuses `_allocation_query`; retire or redirect `/v1/entitlements/preview` (desktop), the dead ledger pages and `lib/settings-catalog.ts`; merge `PolicySettings`/`AllocationPolicy`; hide inert settings (F6/F7/F18) | Same number on every screen; less confusion | **M** | Low-Med (the desktop client must switch endpoints) | `payable`, `main::entitlement_preview`, `desktop/main.py`, `ledger`, `api/routers/entitlement.py`, `services`, `policy`, `atlas-next/app/(app)/entitlement/*` |
| 7 | **Exit and rejoin:** `exit_date`, final settlement (encash / forfeit / pro-rata), loan recovery from final pay, LMRA Art. 27 repatriation flag, service periods for rejoiners, LWOP exclusion (S6/S7/S9) | Legal and financial correctness at exit; liability visible | **M-L** | Med | `infrastructure/database.py::EmployeeRow` (+ periods table), `services::_accrual_start`, `application/hr_lifecycle.py`, `payable` |
| 8 | **Settlement and benchmark hygiene:** store the real fare and trip type on every ticket; rename "Entitlement amount" to "Cash allowance (encash)" with proper `employee_payable`; benchmark per trip type; make auto-deduct issue match the preview; unify rounding to HALF_UP (F8/F9/F10/F14) | Correct cost reports, GL and fare lights | **S** | Low | `services::settle_excess_ticket`, `main::allocation_issue`/`_decorate_allocation`, `fare::_costs`, `schema::TicketRow` (+ `trip_type`), `services::quantize_money` callers |

**Runners-up:** payroll export for loan EMIs (makes "salary" recovery real); what-if simulator in ESS; policy-change impact preview; true pro-rata on rate change; dependant and family fare caps; approval matrix replacing the free-text approval authority.

---

## Appendix A — How the numbers were produced

Scenario figures came from calling `services.calculate_allocation_entitlement` and `settle_excess_ticket` directly in the project's virtualenv (pure functions, no DB session, `PYTHONDONTWRITEBYTECODE=1`). Key outputs:

```
S1  opening 75, 30 Jun          -> accrued 15.0 d, final 112.50
S1b opening 150, 31 Dec         -> calc 225.00, final 150.00, remaining 90 d
S2  join 15 Apr, 31 Oct         -> 16.4167 d, 41.04   (legacy scenario fn: 82.19)
S3  1st 15 Mar / 2nd 30 Nov     -> 90.63 / 53.13
S4  no opening, 15 Jul, fare175 -> 40.63, loan 134.37, EMI 22.40 x 6
S5  15 Jan 2027, no opening     -> 3.13
S8  rate 200 at 31 Dec          -> 100.00 (pro-rata would be 87.50)
S11 partial: draw 118.96 vs 80  -> 31.46 vs 70.42 at 31 Dec
Cap 0 with opening 300          -> final 375.00 (cap None -> 150.00)
Probation 90 + cliff 360        -> 0.00 at 395 real service days
Restart (if reachable)          -> opening wiped, accrual still 30 d from 1 Jan
```

## Appendix B — Items needing a business decision before any code change

1. Is the BHD 150 rate meant per **year** or per **two years**? (This drives F3 and shortlist #5.)
2. Should a cheaper ticket leave the unused remainder in the pot? (Industry practice: yes. Shortlist #1.)
3. Carry-forward rule: unlimited, capped (days or BHD), and expiry after how many months?
4. On exit: encash the balance, forfeit it, or pay pro-rata? Is the loan recovered from the final settlement?
5. Does LWOP pause accrual, and from how many days?
6. Advance booking: how many months ahead may be drawn before the excess becomes a loan?

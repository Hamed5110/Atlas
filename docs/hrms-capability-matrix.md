# ATLAS HRMS Capability Matrix

Research baseline: Workday / SAP SuccessFactors / Oracle HCM (enterprise taxonomy),
BambooHR (easy UX), Frappe HR (open-source module blueprint), SAP HCM PA/OM/Time/ESS
(education guide). ATLAS extends the existing stack — it does not fork Frappe or clone SuccessFactors.

| Capability | SAP HCM | BambooHR Core | Frappe HR | ATLAS (now) | Target phase |
| --- | --- | --- | --- | --- | --- |
| Employee master (PA) | Yes | Yes | Yes | Yes (+ Basic/HRA/SDA) | Harden |
| Org units / positions (OM) | Yes | Light | Yes | Add-on | P1 |
| Org chart | Yes | Yes | Yes | Add-on | P1 |
| Time & attendance | Yes | Add-on | Yes | Strong (biometric) | P0 harden |
| Shifts / roster | Yes | Limited | Yes | Yes | Done |
| Company calendar / holidays | Yes | Yes | Yes | Yes (Start→End) | Done |
| Leave types & balances | Yes | Yes | Yes | Partial (ESS airfare) | P1 |
| Who’s Out calendar | — | Yes | Yes | Add-on People home | P0–P1 |
| ESS leave request | Yes | Yes | Yes | ESS + leave module | P1 |
| MSS manager inbox | Yes | Yes | Yes | Add-on | P1 |
| Resignation / exit | Yes | Yes | Yes | Docs only → workflow | P1 |
| Offer / contracts | — | Hiring | Yes | Yes (HR docs) | Done |
| Recruitment ATS | Yes | Yes | Yes | Add-on | P3 |
| Onboarding checklist | — | Yes | Yes | Add-on | P3 |
| Performance appraisals | Yes | Pro | Yes | Add-on | P3 |
| Payroll engine | Yes | Add-on | Yes | Export first | P2 |
| Salary structure | Yes | Yes | Yes | Basic/HRA/SDA | P2 slip |
| Benefits admin | Yes | Tracking | Yes | Later | P4 |
| Loans / advances | — | — | Yes | Yes | Done |
| WhatsApp / alerts | — | — | — | Yes (Evolution) | Done |
| AI assistant | Emerging | Yes | — | AI Insights | P4 |

## Non-goals

- Do not embed Frappe/ERPNext or SuccessFactors data models wholesale.
- Do not use inactive Sentrifugo as a base.
- Full multi-country statutory payroll is out of Phase 1–2 (export / bureau file instead).

## Success bar

BambooHR Core parity for People + Time Off + Records; SAP Time Management operational parity for biometric factories; managers resolve leave/exit from one inbox.

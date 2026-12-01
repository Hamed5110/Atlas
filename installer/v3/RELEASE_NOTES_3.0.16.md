# ATLAS HCM 3.0.16 — default company, print align, WhatsApp pack select

## Fixes
- **Default company:** prefer active id `0001` (not code `0001`/`DEFAULT`); shared `pickPrimaryCompanyId`; admin scope uses live active company, not a ghost `0001`.
- **Print formats:** PDF Loan AR = **القرض** (was الفائض); preview labels match PDF (`Travel Date :`, `Reporting To :`, …); Arabic meta cells wrap instead of clipping.
- **WhatsApp:** one pack composer — checkboxes for A4 slip / Ticket / Leave, then Issue & WhatsApp uploads + sends **one** merged PDF with those parts.

## Upgrade
Same AppId. Install over previous build; DataDir kept.

# Send test WhatsApp — location & process

**Date:** 2026-09-14

## Where is the button?

1. Open **Time Tracking** (left nav).  
2. Click tab **WhatsApp alerts**.  
3. Card **Company WhatsApp settings**.  
4. Purple button **Send test WhatsApp** (next to Save settings).

Also on the same row: Process WA queue (real queue only), Run auto tick now, Heal Evolution.

```
Time Tracking → WhatsApp alerts → Company WhatsApp settings → Send test WhatsApp
```

## What it does (vs Process WA queue)

| Button | Purpose |
|--------|---------|
| **Send test WhatsApp** | Immediate **PDF** sample: **HR** = all sample employees; **RM** = that manager's team only |
| Process WA queue | Only sends alerts already queued by sync/evaluate (PDF digests) |
| Run auto tick now | Runs scheduled sync + evaluate (may enqueue real alerts) |

Research: Evolution `sendMedia` document + ATLAS gates (PDF allowed; XLSX blocked). AttendancePay / Meta WA ops use an explicit **test send** in settings so operators verify delivery before go-live.

## Prerequisites

1. Save **HR WhatsApp** (e.g. `97334130996`).  
2. Evolution instance open (**Heal Evolution** if needed).  
3. Optional: employee with `reporting_officer_id` + manager `whatsapp_mobile` to also receive RM team PDF.

## Files

| Path | Role |
|------|------|
| `application/time_tracking_service.py` → `send_tt_test_whatsapp` | Build late.xlsx-style PDF + Evolution send_media |
| `application/tt_alert_pdf.py` / `tt_alert_dispatch.py` | Columns, digests, queue media |
| `api/routers/time_tracking.py` → `POST /v1/time-tracking/alerts/test-send` | API |
| `atlas-next/.../time-tracking/page.tsx` | Button `tt-send-test-wa` |
| `scripts/tt_test_wa_true_mode_vv.py` | True-mode V&V |

## Operator check

1. Hard-refresh → WhatsApp alerts → **Send test WhatsApp**.  
2. Phone receives “ATLAS TEST WhatsApp — attendance sample…”.  
3. Logs → Alert log shows `test_*_hr` / `test_*_rm`.

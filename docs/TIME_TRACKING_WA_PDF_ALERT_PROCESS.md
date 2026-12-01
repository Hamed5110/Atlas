# WhatsApp late alerts as PDF attachments

## Goal

Attendance WhatsApp alerts send as **PDF document attachments** (not plain text only, not XLSX).

| Recipient | Scope | Format |
|-----------|--------|--------|
| Reporting manager | Only employees who report to them (`reporting_officer_id` → manager `whatsapp_mobile`) | PDF |
| HR | All due employees for the company/day | PDF |
| Escalation | All due (when rule mode = escalation) | PDF |

Columns match operator sample `late.xlsx` / sheet `Attendance_DateWise_Report`:

`Name, Code, Date, Day, TimeIn, Late, Status, Reporting To, Department, Nationality`

**Emp Department removed** (duplicate of Department — operator request).

## Research / arrangement

- [Evolution sendMedia](https://doc.evolution-api.com/v1/api-reference/message-controller/send-media): `mediatype=document`, `mimetype=application/pdf`, base64/URL media, caption + `fileName`.
- Meta / Cloud API: one document message per recipient (no multi-employee bulk endpoint) — so ATLAS batches **many employees into one PDF**, then one WA send per role/number.
- Role-scoped digests (manager vs HR) are standard for attendance WhatsApp automation; ATLAS stores digests under `{attachment_root}/tt-wa-alerts/{company_id}/{date}/`.
- Caption states role + row count + “your team” vs “all employees”.

## Process

1. Scheduler / `evaluate_alerts` → `evaluate_alerts_pdf_digests` (ladder timing unchanged: fire = shift start + grace + buffer).
2. Due rows grouped: by RM WhatsApp (team PDF) and one HR PDF (all).
3. PDF built via `build_late_alert_pdf` → queue payload includes `media_path`, `file_name`, `mimetype`.
4. `process_alert_queue` → `validate_attachment_bytes` → Evolution `send_media` with caption.
5. Dedup key: `{alert_type}_pdf` + recipient + role + work_date.
6. **Resolved** punches: same digest pattern (`resolved_pdf`) — never one text per employee. Prior alerts are employee-scoped (`*_member` markers); legacy `tt_resolved` text queue items are skipped.

## UI

**Time Tracking → WhatsApp alerts → Company WhatsApp settings**

- Copy explains PDF / RM vs HR scope.
- **Send test WhatsApp**: HR PDF = all sample employees; RM PDF = that manager’s team only.

## Code map

| Piece | Path |
|-------|------|
| Columns + PDF builder | `application/tt_alert_pdf.py` / `tt_attendance_report.py` |
| Digest enqueue | `application/tt_alert_dispatch.py` |
| Evaluate / queue / test | `application/time_tracking_service.py` |
| WA gate (PDF allow / XLSX block) | `whatsapp/gates.py` |

## Red-team / true-mode

```text
python scripts/tt_wa_pdf_alert_true_mode_vv.py
```

Expect GREEN: unit PDF gates pass, login, test-send returns `format=pdf_attachment`, alert log has `test_*_pdf`, UI serves.

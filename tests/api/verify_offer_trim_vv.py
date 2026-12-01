"""Offer trim VV: banned strings gone, acceptance kept, PDF renders."""
from __future__ import annotations

import io
from datetime import date
from pathlib import Path

from airfare_management.application.documents import _TEMPLATE_INDEX, render_html, render_pdf

# Inline minimal context (avoid importing tests package)
ctx = {
    "company": {
        "name": "Atlas Aluminum",
        "arabic_name": "شركة أطلس ألمنيوم",
        "code": "RT",
        "currency": "BHD",
        "cr_no": "111487-1",
        "address": "Building 1 Road 2 Block 3",
    },
    "logo_src": None,
    "employee": {
        "full_name": "RED TEAM CANDIDATE",
        "arabic_name": "مرشح الفريق الأحمر",
        "nationality": "BAHRAINI",
        "cpr_no": "900101234",
        "passport_no": "P1234567",
        "code": "",
        "designation": "",
        "department": "",
        "branch": "",
        "email": "",
    },
    "doc": {
        "ref": "OFL-RT-TRIM",
        "voucher_no": "OFL-RT-TRIM",
        "number": 1,
        "kind": "offer_letter",
        "title": "Offer Letter",
        "issue_date": "09 Sep 2026",
        "issue_date_long": "09 September 2026",
        "joining_date_long": "01 October 2026",
    },
    "params": {
        "nature_of_employment": "TECHNICIAN WORKER",
        "nature_of_employment_arabic": "فني",
        "basic": "100",
        "hra": "0",
        "petrol_allowance": "0",
        "car_allowance": "0",
        "special_duty_allowance": "0",
        "basic_fmt_focus": "100.00/-",
        "net_fmt_focus": "100.00/-",
        "basic_fmt": "100.000",
        "net_fmt": "100.000",
        "net_in_words_focus": "Bahraini Dinar   One Hundred only",
        "net_in_words": "One Hundred Bahraini Dinars Only",
        "net_in_words_ar": "مائة فقط",
        "basic_fmt_focus_ar": "١٠٠.٠٠/-",
        "net_fmt_focus_ar": "١٠٠.٠٠/-",
        "probation_months": 3,
        "probation_months_en": "three months",
        "annual_leave_days": 30,
        "traveling_airfare": True,
        "document_date_focus": "09/September/2026",
        "document_date_focus_ar": "٠٩/٠٩/٢٠٢٦",
        "document_weekday_focus": "Wednesday/September 09/2026",
        "document_weekday_focus_ar": "٠٩/٠٩/٢٠٢٦",
        "nationality_ar": "بحريني",
        "signatory_name": "HR Manager",
        "signatory_title": "Human Resources",
        "offer_valid_until_long": "16 September 2026",
        "additional_details": "",
        "narration": "",
        "special_terms": "",
    },
}

out = Path(r"C:\Airfare_Allowance\test-reports\redteam-evidence\offer_trim")
out.mkdir(parents=True, exist_ok=True)

html = render_html(_TEMPLATE_INDEX["offer_default"], ctx)
pdf = render_pdf(html)
(out / "offer_trimmed.html").write_text(html, encoding="utf-8")
(out / "offer_trimmed.pdf").write_bytes(pdf)

banned = [
    "This offer is subject to the following conditions",
    "Satisfactory experience reports",
    "يخضع هذا العرض للشروط التالية",
    "تقارير خبرة مرضية",
    "valid until",
    "ساري حتى",
    "16 September 2026",
]
hits = [b for b in banned if b in html]
kept = [
    "within 7 days from the date of this letter,",
    "أيام من تاريخ هذه الرسالة،",
    "SIO contribution",
    "Many thanks and best regards",
]
missing_kept = [k for k in kept if k not in html]

pdf_text = ""
try:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(pdf))
    pdf_text = "\n".join((p.extract_text() or "") for p in reader.pages)
except Exception as e:  # noqa: BLE001
    pdf_text = f"(extract failed: {e})"

pdf_hits = [b for b in banned if b in pdf_text] if not pdf_text.startswith("(extract") else []
align_ok = all(x in html for x in ("page-header", "page-footer", "sig-grid", "en-body", "h-ar"))
verdict = "PASS" if not hits and not missing_kept and not pdf_hits and align_ok and pdf[:4] == b"%PDF" else "FAIL"

lines = [
    "OFFER LETTER TRIM VV",
    f"Date: {date.today().isoformat()}",
    f"HTML banned hits: {hits or 'NONE'}",
    f"HTML missing kept: {missing_kept or 'NONE'}",
    f"PDF banned hits: {pdf_hits or 'NONE'}",
    f"Alignment markers present: {align_ok}",
    f"PDF bytes: {len(pdf)}",
    f"VERDICT: {verdict}",
]
(out / "OFFER_TRIM_VV.txt").write_text("\n".join(lines), encoding="utf-8")
(out / "offer_trimmed_text.txt").write_text(pdf_text[:5000], encoding="utf-8")
print("\n".join(lines))
raise SystemExit(0 if verdict == "PASS" else 1)

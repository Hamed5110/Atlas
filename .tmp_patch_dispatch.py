from pathlib import Path

p = Path(r"C:\HCM Airfare\src\airfare_management\application\tt_alert_dispatch.py")
src = p.read_text(encoding="utf-8")
new_section = Path(r"C:\HCM Airfare\.tmp_dispatch_section.py").read_text(encoding="utf-8")

start = src.index("def resolve_manager_whatsapp(")
end = src.index("def send_queue_item_media_or_text(")
src = src[:start] + new_section + src[end:]

old_doc = '"""Dispatch late/attendance WhatsApp as PDF digests (RM team vs HR all)."""'
assert src.count(old_doc) == 1
src = src.replace(old_doc, '"""Dispatch attendance WhatsApp as plain-text reports (manager team first, then HR)."""')

old_imp = """from airfare_management.application.tt_alert_pdf import (
    caption_for_digest,
    late_report_row,
)
"""
assert src.count(old_imp) == 1
src = src.replace(
    old_imp,
    """from airfare_management.application.tt_wa_text_report import (
    ReportLine,
    build_manager_index,
    format_hr_report,
    format_manager_report,
)
""",
)
old_dt = "from datetime import UTC, date, datetime\n"
assert src.count(old_dt) == 1
src = src.replace(old_dt, "from datetime import UTC, date, datetime, timedelta\n")
for unused in ("from collections import defaultdict\n",):
    if src.count("defaultdict") == 1:
        src = src.replace(unused, "")
p.write_text(src, encoding="utf-8")
print("ok", len(src.splitlines()))

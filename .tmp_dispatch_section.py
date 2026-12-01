def resolve_manager_whatsapp(session: Session, emp: EmployeeRow) -> tuple[str, bool]:
    """Return (number, used_hr_fallback); manager matched by employee code or full name."""
    settings = session.scalar(
        select(TtCompanyAlertSettingsRow).where(TtCompanyAlertSettingsRow.company_id == emp.company_id)
    )
    hr = _digits(settings.hr_whatsapp if settings else "")
    _, mgr = build_manager_index(session, emp.company_id).lookup(emp)
    mobile = _digits(getattr(mgr, "whatsapp_mobile", "") or "") if mgr is not None else ""
    if mobile:
        return mobile, False
    return hr, True


NO_PUNCH_TAG = ":no_punch"
RESOLVE_AFTER = ("not_reported_1h_member", "escalation_2h_member")


def evaluate_alerts_text_reports(session: Session, *, company_id: str, work_date: date) -> int:
    """Queue plain-text WhatsApp reports for each due rule.

    Order per wave: one message per reporting manager (own team only), then one HR
    summary grouped by manager. Each employee is reported once per alert type per day,
    so later shifts get their own wave instead of being swallowed by an earlier one.
    """
    rules = list(
        session.scalars(
            select(TtAlertRuleRow).where(
                TtAlertRuleRow.company_id == company_id,
                TtAlertRuleRow.is_active == True,  # noqa: E712
            )
        )
    )
    if not rules:
        return 0
    settings = session.scalar(
        select(TtCompanyAlertSettingsRow).where(TtCompanyAlertSettingsRow.company_id == company_id)
    )
    buffer_min = (
        int(getattr(settings, "alert_buffer_minutes", DEFAULT_WA_ALERT_BUFFER_MINUTES))
        if settings is not None
        else DEFAULT_WA_ALERT_BUFFER_MINUTES
    )
    buffer_min = max(0, min(buffer_min, 240))
    late_after = late_after_setting(getattr(settings, "late_after_minutes", None))
    now_local = _local_now((settings.timezone if settings else None) or "Asia/Bahrain")
    now_utc = datetime.now(UTC)
    company = session.get(CompanyRow, company_id)
    company_name = company.name if company else ""
    hr_num = _digits(settings.hr_whatsapp if settings else "")
    esc_num = _digits(settings.escalation_whatsapp if settings else "") or hr_num
    days = list(
        session.scalars(
            select(TtAttendanceDayRow).where(
                TtAttendanceDayRow.company_id == company_id,
                TtAttendanceDayRow.work_date == work_date,
            )
        )
    )
    if not days:
        return 0
    index = build_manager_index(session, company_id)
    shifts: dict[str, TtShiftRow | None] = {}

    def shift_of(day: TtAttendanceDayRow) -> TtShiftRow | None:
        if not day.shift_id:
            return None
        if day.shift_id not in shifts:
            shifts[day.shift_id] = session.get(TtShiftRow, day.shift_id)
        return shifts[day.shift_id]

    reported: set[tuple[str, str]] = set()
    no_punch_reported: set[str] = set()
    resolved_done: set[str] = set()
    for eid, a_type, body in session.execute(
        select(TtAlertLogRow.employee_id, TtAlertLogRow.alert_type, TtAlertLogRow.message_body).where(
            TtAlertLogRow.company_id == company_id,
            TtAlertLogRow.work_date == work_date,
            TtAlertLogRow.employee_id.is_not(None),
        )
    ):
        a_type = str(a_type or "")
        if a_type.endswith("_member"):
            reported.add((str(eid), a_type))
            if a_type in RESOLVE_AFTER or str(body or "").endswith(NO_PUNCH_TAG):
                no_punch_reported.add(str(eid))
        if a_type in ("resolved", "resolved_pdf", "resolved_member"):
            resolved_done.add(str(eid))

    def due_for(rule: TtAlertRuleRow, day: TtAttendanceDayRow, shift: TtShiftRow | None) -> bool:
        if shift is None or shift.deleted_at:
            return False
        fire_at = wa_alert_fire_at(
            work_date,
            shift.start_time,
            grace_minutes=late_after,
            alert_buffer_minutes=buffer_min,
        )
        if rule.alert_type == "late":
            return should_enqueue_late_wa(
                now_local=now_local,
                fire_at=fire_at,
                status=day.status,
                late_minutes=int(day.late_minutes or 0),
                first_in=day.first_in,
            )
        if rule.alert_type in ("not_reported_1h", "escalation_2h"):
            default = 60 if rule.alert_type == "not_reported_1h" else 120
            return should_enqueue_no_show_escalation(
                now_local=now_local,
                fire_at=fire_at,
                offset_minutes=int(rule.offset_minutes or default),
                first_in=day.first_in,
                status=day.status,
            )
        if rule.alert_type == "missing_out":
            if not (day.status == "Missing Punch" and day.first_in is not None):
                return False
            end_fire = wa_shift_end_fire_at(
                work_date,
                shift.end_time,
                is_overnight=bool(shift.is_overnight),
                offset_minutes=int(rule.offset_minutes or 60),
            )
            return now_local >= end_fire
        return False

    def line_for(emp: EmployeeRow, day: TtAttendanceDayRow, kind: str) -> ReportLine:
        shift = shift_of(day)
        manager, _ = index.lookup(emp)
        return ReportLine(
            employee_id=emp.id,
            name=emp.full_name,
            code=emp.code,
            kind=kind,
            shift_start=(shift.start_time or "")[:5] if shift else "",
            shift_end=(shift.end_time or "")[:5] if shift else "",
            first_in=day.first_in,
            late_minutes=int(day.late_minutes or 0),
            manager=manager,
        )

    seq = 0

    def enqueue(*, alert_type: str, role: str, number: str, text: str, lines: list[ReportLine], fallback: bool) -> int:
        nonlocal seq
        if not number or not lines:
            return 0
        seq += 1
        stamp = now_utc + timedelta(seconds=seq)
        log = TtAlertLogRow(
            id=new_id(),
            company_id=company_id,
            employee_id=lines[0].employee_id,
            work_date=work_date,
            alert_type=f"{alert_type}_text",
            recipient=number,
            recipient_role=role,
            message_body=text[:4000],
            status="queued",
            fallback_used=fallback,
            created_at=stamp,
        )
        session.add(log)
        session.add(
            TtAlertQueueRow(
                id=new_id(),
                company_id=company_id,
                payload_json=json.dumps(
                    {
                        "alert_log_id": log.id,
                        "to": number,
                        "text": text,
                        "provider": "evolution",
                        "template_key": f"tt_{alert_type}_text",
                    }
                ),
                attempts=0,
                next_attempt_at=now_utc,
                status="pending",
                created_at=stamp,
            )
        )
        return 1

    def mark_members(alert_type: str, lines: list[ReportLine]) -> None:
        for ln in lines:
            session.add(
                TtAlertLogRow(
                    id=new_id(),
                    company_id=company_id,
                    employee_id=ln.employee_id,
                    work_date=work_date,
                    alert_type=f"{alert_type}_member",
                    recipient="",
                    recipient_role="digest",
                    message_body=f"included_in_{alert_type}_text" + (NO_PUNCH_TAG if ln.kind == "no_punch" else ""),
                    status="sent",
                    fallback_used=False,
                    created_at=now_utc,
                )
            )
            reported.add((ln.employee_id, f"{alert_type}_member"))

    def send_wave(alert_type: str, mode: str, lines: list[ReportLine]) -> int:
        """Managers first (own team), then HR summary; escalation mode = one summary only."""
        if not lines:
            return 0
        count = 0
        teams: dict[str, tuple[str, list[ReportLine]]] = {}
        for ln in lines:
            emp = employees[ln.employee_id]
            _, mgr = index.lookup(emp)
            num = _digits(getattr(mgr, "whatsapp_mobile", "") or "") if mgr is not None else ""
            if num:
                teams.setdefault(num, (ln.manager, []))[1].append(ln)
        managers_sent: set[str] = set()
        covered: set[str] = set()
        if mode in ("rm", "reporting_manager", "both"):
            for num, (mgr_name, team) in teams.items():
                if num == hr_num and mode == "both":
                    continue
                count += enqueue(
                    alert_type=alert_type,
                    role="rm",
                    number=num,
                    text=format_manager_report(
                        alert_type=alert_type,
                        work_date=work_date,
                        manager_name=mgr_name,
                        lines=team,
                        late_after=late_after,
                        company_name=company_name,
                    ),
                    lines=team,
                    fallback=False,
                )
                managers_sent.add(mgr_name)
                covered.update(ln.employee_id for ln in team)
        if mode == "escalation":
            hr_lines, target, role = lines, esc_num, "escalation"
        elif mode in ("rm", "reporting_manager"):
            hr_lines, target, role = [ln for ln in lines if ln.employee_id not in covered], hr_num, "hr"
        else:
            hr_lines, target, role = lines, hr_num, "hr"
        if hr_lines and target:
            count += enqueue(
                alert_type=alert_type,
                role=role,
                number=target,
                text=format_hr_report(
                    alert_type=alert_type,
                    work_date=work_date,
                    lines=hr_lines,
                    managers_sent=managers_sent,
                    late_after=late_after,
                    company_name=company_name,
                ),
                lines=hr_lines,
                fallback=mode in ("rm", "reporting_manager"),
            )
        mark_members(alert_type, lines)
        return count

    employees: dict[str, EmployeeRow] = {}
    for day in days:
        emp = session.get(EmployeeRow, day.employee_id)
        if emp is not None and emp.deleted_at is None:
            employees[emp.id] = emp

    queued = 0
    for rule in rules:
        if rule.alert_type not in ("late", "not_reported_1h", "escalation_2h", "missing_out"):
            continue
        key = f"{rule.alert_type}_member"
        lines: list[ReportLine] = []
        for day in days:
            emp = employees.get(day.employee_id)
            if emp is None or (emp.id, key) in reported:
                continue
            if not due_for(rule, day, shift_of(day)):
                continue
            if rule.alert_type == "missing_out":
                kind = "no_out"
            elif day.first_in is None:
                kind = "no_punch"
            else:
                kind = "late"
            lines.append(line_for(emp, day, kind))
        queued += send_wave(rule.alert_type, (rule.recipients or "both").lower(), lines)

    resolved = [
        line_for(employees[day.employee_id], day, "in_now")
        for day in days
        if day.employee_id in employees
        and day.first_in is not None
        and day.employee_id in no_punch_reported
        and day.employee_id not in resolved_done
    ]
    if resolved:
        queued += send_wave("resolved", "both", resolved)
    return queued


evaluate_alerts_pdf_digests = evaluate_alerts_text_reports



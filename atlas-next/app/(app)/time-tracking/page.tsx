"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  Clock,
  Download,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Save,
  Square,
  Trash2,
  UserPlus,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Select } from "@/components/ui/input";
import { MultiSelect } from "@/components/ui/multi-select";
import { EmptyState, ErrorState, PageHeader } from "@/components/ui/primitives";
import { TableSkeleton } from "@/components/ui/skeleton";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { Tabs } from "@/components/ui/tabs";
import { toast } from "@/components/ui/toast";
import { api, download, downloadPost, errorMessage } from "@/lib/api";
import { useCompanies } from "@/lib/branding";
import { pickPrimaryCompany, pickPrimaryCompanyId } from "@/lib/company";
import { fmtDate, fmtDateTime, fmtPunchTime } from "@/lib/format";
import { useT } from "@/lib/i18n";
import {
  connectionDraftError,
  connectionSaveBody,
  isCompanyId,
} from "@/lib/tt-connection";
import { fetchEmployeesMaster } from "@/lib/employees-master";
import type { Employee, Lookup } from "@/lib/types";

const ATTENDANCE_STATUS_OPTIONS = [
  "Present",
  "Late",
  "Absent",
  "Absent (Pending)",
  "On Leave",
  "Missing Punch",
  "Half Day",
  "Weekly Off",
  "Holiday",
] as const;

/** Resolve stored employee value to lookup display name (code → name). */
function lookupDisplayName(value: string, lookups: Lookup[]): string {
  const v = value.trim();
  if (!v) return "";
  const byCode = lookups.find((l) => l.code === v);
  return byCode ? byCode.name : v;
}

/** Single-value match (legacy). Empty selected = All. */
function lookupMatches(stored: string | undefined, selected: string, lookups: Lookup[]): boolean {
  if (!selected) return true;
  const raw = (stored || "").trim();
  if (!raw) return false;
  if (raw === selected) return true;
  const display = lookupDisplayName(raw, lookups);
  if (display === selected) return true;
  const hit = lookups.find((l) => l.name === selected || l.code === selected);
  if (!hit) return raw.toLowerCase() === selected.toLowerCase();
  return raw === hit.code || raw === hit.name || display === hit.name;
}

/** Travel Summary–style multi-select: empty array = All. */
function lookupMatchesAny(
  stored: string | undefined,
  selected: string[],
  lookups: Lookup[]
): boolean {
  if (!selected.length) return true;
  return selected.some((s) => lookupMatches(stored, s, lookups));
}

/** Countdown label like −14 min / −13:45 / −2h 05m for auto timers (up to 1440 min). */
function formatAutoCountdown(remainingMs: number): string {
  const totalSec = Math.max(0, Math.ceil(remainingMs / 1000));
  const hours = Math.floor(totalSec / 3600);
  const mins = Math.floor((totalSec % 3600) / 60);
  const secs = totalSec % 60;
  const ss = String(secs).padStart(2, "0");
  const mm = String(mins).padStart(2, "0");
  // Always show seconds so the UI visibly ticks every second (even for long 1440m runs).
  if (hours >= 1) return `−${hours}h ${mm}m ${ss}s`;
  if (mins >= 1) return `−${mins}m ${ss}s`;
  return `−0m ${ss}s`;
}

function toMultiOptions(values: string[]) {
  return values.map((v) => ({ value: v, label: v }));
}

/** True 24h HH:MM — hour 00–23 + minute (not OS AM/PM time picker). */
const HOURS_24 = Array.from({ length: 24 }, (_, i) => String(i).padStart(2, "0"));
const MINS_60 = Array.from({ length: 60 }, (_, i) => String(i).padStart(2, "0"));

function parseHhMm24(value: string): { h: string; m: string } {
  const m = /^(\d{1,2}):(\d{2})$/.exec((value || "").trim());
  if (!m) return { h: "", m: "" };
  const hour = Number(m[1]);
  const min = Number(m[2]);
  if (!Number.isFinite(hour) || !Number.isFinite(min) || hour < 0 || hour > 23 || min < 0 || min > 59) {
    return { h: "", m: "" };
  }
  return { h: String(hour).padStart(2, "0"), m: String(min).padStart(2, "0") };
}

function Time24Select({
  value,
  disabled,
  onChange,
  "data-testid": testId,
}: {
  value: string;
  disabled?: boolean;
  onChange: (hhmm: string) => void;
  "data-testid"?: string;
}) {
  const { h, m } = parseHhMm24(value);
  return (
    <div className="flex items-center gap-1 tabular-nums" data-testid={testId}>
      <Select
        value={h}
        disabled={disabled}
        aria-label="Hour 00-23"
        className="w-[4.5rem]"
        onChange={(e) => {
          const nh = e.target.value;
          if (!nh) {
            onChange("");
            return;
          }
          onChange(`${nh}:${m || "00"}`);
        }}
      >
        <option value="">HH</option>
        {HOURS_24.map((x) => (
          <option key={x} value={x}>
            {x}
          </option>
        ))}
      </Select>
      <span className="font-semibold text-[var(--color-muted-foreground)]">:</span>
      <Select
        value={m}
        disabled={disabled || !h}
        aria-label="Minute 00-59"
        className="w-[4.5rem]"
        onChange={(e) => {
          const nm = e.target.value;
          if (!h || !nm) return;
          onChange(`${h}:${nm}`);
        }}
      >
        <option value="">MM</option>
        {MINS_60.map((x) => (
          <option key={x} value={x}>
            {x}
          </option>
        ))}
      </Select>
    </div>
  );
}
import { ExcelToolbar } from "@/components/excel-toolbar";
import { EmployeeCombobox } from "@/components/employee-combobox";
import {
  CompanyCalendar,
  type CalMonthBoard,
} from "@/components/time-tracking/company-calendar";
import { WorkplacePanel } from "@/components/time-tracking/workplace-panel";

type TabId = "attendance" | "workplace" | "shifts" | "connection" | "alerts" | "calendar" | "logs";

interface AttendanceRow {
  id: string;
  employee_code: string;
  employee_name: string;
  company_id?: string;
  company_name?: string;
  department?: string;
  emp_department?: string;
  sub_section?: string;
  nationality?: string;
  reporting_to?: string;
  work_date: string;
  day?: string;
  shift_code?: string | null;
  shift_name?: string | null;
  /** Linked shift master is_active; null when no shift on the day. */
  shift_active?: boolean | null;
  first_in?: string | null;
  last_out?: string | null;
  worked_hours: number;
  late_minutes: number;
  late_clock?: string;
  early_out_minutes: number;
  overtime_minutes?: number;
  status: string;
}

type ShiftType = "regular" | "route";

const WEEKDAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"] as const;

type ManagerRow = {
  manager: string;
  employee_id: string | null;
  code: string;
  company_id?: string;
  whatsapp: string;
  team_size: number;
  from_master?: boolean;
};

interface ShiftRow {
  id: string;
  code: string;
  name: string;
  start_time: string;
  end_time: string;
  grace_minutes: number;
  half_day_minutes: number;
  full_day_minutes: number;
  is_overnight: boolean;
  is_active: boolean;
  shift_type: ShiftType;
  weekly_off_days: string[];
  ot_enabled: boolean;
  ot_min_minutes: number;
  ot_max_minutes: number;
  ot_after_minutes: number;
  ot_before_shift: boolean;
}

interface EmpShiftRow {
  id: string;
  employee_id: string;
  employee_code: string;
  employee_name: string;
  shift_id: string;
  shift_code: string;
  shift_name: string;
  shift_type?: ShiftType;
  effective_from: string;
  effective_to?: string | null;
}

interface HealthSnapshot {
  last_success_at?: string | null;
  consecutive_failures?: number;
  last_watermark?: number | null;
  alerts_sent_today?: number;
  alert_failures?: number;
  queue_depth?: number;
  next_run_hint?: string;
  last_scheduled_at?: string | null;
  last_scheduled_status?: string | null;
  scheduler?: {
    enabled?: boolean;
    running?: boolean;
    mode?: string;
    sync_interval_seconds?: number;
    alert_interval_seconds?: number;
    last_sync_at?: string | null;
    last_alert_at?: string | null;
  };
  missing_shift_assignments?: number;
  on_leave_today?: number;
  pending_corrections?: number;
  pending_ot_requests?: number;
  open_exceptions?: number;
  today_status_counts?: Record<string, number>;
}

const EMPTY_SHIFT = {
  code: "",
  name: "",
  start_time: "07:00",
  end_time: "16:00",
  grace_minutes: 15,
  half_day_minutes: 180,
  full_day_minutes: 360,
  is_overnight: false,
  is_active: true,
  shift_type: "regular" as ShiftType,
  weekly_off_days: ["FRI"] as string[],
  ot_enabled: true,
  ot_min_minutes: 30,
  ot_max_minutes: 900,
  ot_after_minutes: 540,
  ot_before_shift: false,
};

function hoursFromMinutes(min: number) {
  return Math.round((Number(min) || 0) / 60 * 100) / 100;
}

function minutesFromHours(hours: number) {
  return Math.max(0, Math.round((Number(hours) || 0) * 60));
}

function suggestShiftCode(name: string) {
  const letters = name
    .trim()
    .toUpperCase()
    .replace(/[^A-Z0-9]+/g, "")
    .slice(0, 8);
  return letters || "SHIFT";
}

function fmtHoursMinutes(minutes: number) {
  return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;
}

/** Local calendar date YYYY-MM-DD (Bahrain/device timezone — not UTC). */
function todayIso() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

/** Digits-only WhatsApp (country code, no +) — matches backend normalize. */
function normalizeWaDigits(value: string): string {
  return (value || "").replace(/\D/g, "");
}

/** Parse stored extra_whatsapp blob into unique digits-only numbers. */
function parseExtraWaList(value: string): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const part of (value || "").replace(/[;,]/g, "\n").split("\n")) {
    const digits = normalizeWaDigits(part);
    if (!digits || seen.has(digits)) continue;
    seen.add(digits);
    out.push(digits);
  }
  return out;
}

function joinExtraWaList(nums: string[]): string {
  return parseExtraWaList(nums.join("\n")).join("\n");
}

/** 24h clock in 15-minute steps (00:00 … 23:45). */
const TIME_OPTIONS_15: string[] = Array.from({ length: 96 }, (_, i) => {
  const h = Math.floor(i / 4);
  const m = (i % 4) * 15;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
});

function timeSelectOptions(current: string): string[] {
  const v = (current || "").slice(0, 5);
  if (v && !TIME_OPTIONS_15.includes(v)) return [v, ...TIME_OPTIONS_15];
  return TIME_OPTIONS_15;
}

const TT_REFRESH_MS = 900_000; // 15 minutes

type AttSortKey =
  | "sub_section"
  | "company_name"
  | "shift_name"
  | "shift_active"
  | "employee_code"
  | "employee_name"
  | "work_date"
  | "day"
  | "first_in"
  | "last_out"
  | "late_minutes"
  | "overtime_minutes"
  | "status"
  | "reporting_to";

function attSortValue(row: AttendanceRow, key: AttSortKey): string | number {
  switch (key) {
    case "sub_section":
      return (row.sub_section || "").toLowerCase();
    case "company_name":
      return (row.company_name || "").toLowerCase();
    case "shift_name":
      return (row.shift_name || row.shift_code || "").toLowerCase();
    case "shift_active":
      return row.shift_active == null ? 1 : row.shift_active ? 0 : 2;
    case "employee_code":
      return row.employee_code || "";
    case "employee_name":
      return (row.employee_name || "").toLowerCase();
    case "work_date":
      return row.work_date || "";
    case "day":
      return row.day || "";
    case "first_in":
      return row.first_in || "";
    case "last_out":
      return row.last_out || "";
    case "late_minutes":
      return Number(row.late_minutes || 0);
    case "overtime_minutes":
      return Number(row.overtime_minutes || 0);
    case "status":
      return (row.status || "").toLowerCase();
    case "reporting_to":
      return (row.reporting_to || "").toLowerCase();
    default:
      return "";
  }
}

function TimeTrackingPage() {
  const t = useT();
  const qc = useQueryClient();
  const companies = useCompanies();
  const [companyId, setCompanyId] = useState("");
  const [tab, setTab] = useState<TabId>("attendance");
  const [dateFrom, setDateFrom] = useState(todayIso());
  const [dateTo, setDateTo] = useState(todayIso());
  const [statusFilter, setStatusFilter] = useState<string[]>([]);
  const [department, setDepartment] = useState<string[]>([]);
  const [subSection, setSubSection] = useState<string[]>([]);
  /** Employee home-company multi-filter (People master). Empty = all companies. */
  const [filterCompanyIds, setFilterCompanyIds] = useState<string[]>([]);
  const [attSortKey, setAttSortKey] = useState<AttSortKey>("employee_code");
  const [attSortDir, setAttSortDir] = useState<"asc" | "desc">("asc");
  const [shiftForm, setShiftForm] = useState(EMPTY_SHIFT);
  const [editingShift, setEditingShift] = useState<ShiftRow | null>(null);
  const [showShift, setShowShift] = useState(false);
  const [showAssign, setShowAssign] = useState(false);
  const [editingAssignment, setEditingAssignment] = useState<EmpShiftRow | null>(null);
  const [showEditAssign, setShowEditAssign] = useState(false);
  const [showRouteDays, setShowRouteDays] = useState(false);
  const [showDeleteAll, setShowDeleteAll] = useState(false);
  const [deleteScope, setDeleteScope] = useState<"route" | "all">("route");
  const [deleteConfirm, setDeleteConfirm] = useState("");
  const [empSearch, setEmpSearch] = useState("");
  const [assignDept, setAssignDept] = useState<string[]>([]);
  const [assignEmpDept, setAssignEmpDept] = useState<string[]>([]);
  const [assignSubSection, setAssignSubSection] = useState<string[]>([]);
  const [assignForm, setAssignForm] = useState({
    employee_ids: [] as string[],
    shift_id: "",
    effective_from: todayIso(),
    effective_to: "",
  });
  const [editAssignForm, setEditAssignForm] = useState({
    shift_id: "",
    effective_from: todayIso(),
    effective_to: "",
  });
  const [connForm, setConnForm] = useState({
    host: "",
    port: 1433,
    database_name: "",
    username: "",
    password: "",
    table_name: "esslpunchlog",
    lookback_hours: 48,
    is_active: true,
  });
  const [alertForm, setAlertForm] = useState({
    hr_whatsapp: "",
    escalation_whatsapp: "",
    extra_whatsapp: "",
    digest_time: "09:30",
    batch_alerts: true,
    timezone: "Asia/Bahrain",
    wa_provider: "evolution" as const,
    alert_buffer_minutes: 15,
    late_after_minutes: 15,
    early_out_grace_minutes: 15,
  });
  /** Draft for one Extra fixed number before Add & Save. */
  const [extraWaDraft, setExtraWaDraft] = useState("");
  const extraWaList = useMemo(
    () => parseExtraWaList(alertForm.extra_whatsapp),
    [alertForm.extra_whatsapp]
  );
  const [waReports, setWaReports] = useState({
    late: true,
    absent: true,
    present: true,
    full: false,
  });
  /** Full roster delivery when Full is checked: pdf | chat | chat_pdf */
  const [waSendBy, setWaSendBy] = useState<"pdf" | "chat" | "chat_pdf">("pdf");
  /** Banding: subsection | company | reporting_manager | employee (serial by code) */
  const [waGroupBy, setWaGroupBy] = useState<
    "subsection" | "company" | "reporting_manager" | "employee"
  >("subsection");
  /** false = include every matching employee; true = skip already-sent digests today */
  const [waOnlyNew, setWaOnlyNew] = useState(false);
  /** Auto biometric / WhatsApp — server-side (survives browser close). */
  const [syncAutoMinutes, setSyncAutoMinutes] = useState(15);
  const [waAutoMinutes, setWaAutoMinutes] = useState(15);
  type WaAutoWindow = { start: string; stop: string; minutes: number };
  const emptyWaWindows = (): [WaAutoWindow, WaAutoWindow] => [
    { start: "08:00", stop: "12:00", minutes: 30 },
    { start: "13:00", stop: "18:00", minutes: 60 },
  ];
  const [waAutoWindows, setWaAutoWindows] =
    useState<[WaAutoWindow, WaAutoWindow]>(emptyWaWindows);
  /** How many daily time windows to use (1 or 2). */
  const [waAutoWindowCount, setWaAutoWindowCount] = useState<1 | 2>(2);
  const [waAutoRecipients, setWaAutoRecipients] = useState({
    hr: true,
    managers: false,
    extra: true,
    employees: false,
  });
  /** Report types for Auto WhatsApp only (independent of manual Send checkboxes). */
  const [waAutoReports, setWaAutoReports] = useState({
    late: true,
    absent: true,
    present: true,
    full: false,
  });
  /** Auto-only filters (separate from manual Send WhatsApp filters). Empty = All. */
  const [waAutoCompanyIds, setWaAutoCompanyIds] = useState<string[]>([]);
  const [waAutoSubSection, setWaAutoSubSection] = useState<string[]>([]);
  const [waAutoDepartment, setWaAutoDepartment] = useState<string[]>([]);
  const [waAutoEmpDepartment, setWaAutoEmpDepartment] = useState<string[]>([]);
  const [waAutoEmployeeId, setWaAutoEmployeeId] = useState("");
  const [waAutoSendBy, setWaAutoSendBy] = useState<"pdf" | "chat" | "chat_pdf">("pdf");
  const [waAutoGroupBy, setWaAutoGroupBy] = useState<
    "subsection" | "company" | "reporting_manager" | "employee"
  >("subsection");
  const [waAutoOnlyNew, setWaAutoOnlyNew] = useState(false);
  const [autoNowTick, setAutoNowTick] = useState(() => Date.now());
  type WaRecipient = "hr" | "managers" | "extra" | "employees";
  const [waDateFrom, setWaDateFrom] = useState(todayIso());
  const [waDateTo, setWaDateTo] = useState(todayIso());
  const waCalendarDayRef = useRef(todayIso());
  const waDateFromRef = useRef(waDateFrom);
  const waDateToRef = useRef(waDateTo);
  waDateFromRef.current = waDateFrom;
  waDateToRef.current = waDateTo;
  const [waSubSection, setWaSubSection] = useState<string[]>([]);
  const [waDepartment, setWaDepartment] = useState<string[]>([]);
  const [waEmpDepartment, setWaEmpDepartment] = useState<string[]>([]);
  const [waCompanyIds, setWaCompanyIds] = useState<string[]>([]);
  const [waEmployeeId, setWaEmployeeId] = useState("");
  const [assignCompanyIds, setAssignCompanyIds] = useState<string[]>([]);
  const [calForm, setCalForm] = useState({
    exception_date: todayIso(),
    date_to: todayIso(),
    exception_type: "holiday" as "holiday" | "weekly_off",
    label: "",
  });
  const [calYear, setCalYear] = useState(() => new Date().getFullYear());
  const [calMonth, setCalMonth] = useState(() => new Date().getMonth() + 1);

  const activeCompany = companyId || pickPrimaryCompanyId(companies.data);
  const activeCompanyMeta = useMemo(
    () => (companies.data ?? []).find((c) => c.id === activeCompany),
    [companies.data, activeCompany]
  );

  useEffect(() => {
    if (companyId) return;
    const list = companies.data ?? [];
    if (!list.length) return;
    const preferred = pickPrimaryCompany(list);
    if (preferred?.id) setCompanyId(preferred.id);
  }, [companies.data, companyId]);

  useEffect(() => {
    // Reset draft when company changes so we never save another company's blank form
    setConnForm({
      host: "",
      port: 1433,
      database_name: "",
      username: "",
      password: "",
      table_name: "esslpunchlog",
      lookback_hours: 48,
      is_active: true,
    });
  }, [activeCompany]);

  const health = useQuery({
    queryKey: ["tt-health", activeCompany],
    enabled: !!activeCompany,
    queryFn: () => api<HealthSnapshot>(`/time-tracking/health?company_id=${activeCompany}`),
    refetchInterval: TT_REFRESH_MS,
  });

  const companyFilterOptions = useMemo(
    () =>
      (companies.data ?? []).map((c) => ({
        value: c.id,
        label: c.name || c.code,
      })),
    [companies.data]
  );

  const days = useQuery({
    queryKey: [
      "tt-days",
      activeCompany,
      dateFrom,
      dateTo,
      statusFilter,
      department,
      subSection,
      filterCompanyIds,
    ],
    enabled: !!activeCompany && tab === "attendance",
    queryFn: () => {
      const qs = new URLSearchParams({
        company_id: activeCompany,
        date_from: dateFrom,
        date_to: dateTo,
        limit: "5000",
        ensure_master: "true",
      });
      if (statusFilter.length) qs.set("status", statusFilter.join(","));
      if (department.length) qs.set("department", department.join(","));
      if (subSection.length) qs.set("sub_section", subSection.join(","));
      if (filterCompanyIds.length) qs.set("company_ids", filterCompanyIds.join(","));
      return api<{ count: number; rows: AttendanceRow[]; master_all_companies?: boolean }>(
        `/time-tracking/days?${qs}`
      );
    },
    refetchInterval: TT_REFRESH_MS,
  });

  const shifts = useQuery({
    queryKey: ["tt-shifts", activeCompany],
    enabled: !!activeCompany && (tab === "shifts" || tab === "attendance"),
    queryFn: () => api<ShiftRow[]>(`/time-tracking/shifts?company_id=${activeCompany}`),
  });

  const employees = useQuery({
    // Full People master so Company multi-filter works (Travel Summary style).
    queryKey: ["employees-master", "all-companies", "full_name", "", "tt-filters"],
    enabled: !!activeCompany && (tab === "shifts" || tab === "alerts" || tab === "attendance"),
    queryFn: async () => {
      const all = await fetchEmployeesMaster({
        companyId: null,
        sortBy: "full_name",
      });
      const excluded = new Set(["inactive", "terminated", "cancelled", "canceled", "exit", "resigned"]);
      return all.filter((e) => {
        if (!e.active) return false;
        const status = (e.employment_status || "active").trim().toLowerCase();
        return !excluded.has(status);
      });
    },
  });

  const deptLookups = useQuery({
    queryKey: ["lookups", "departments"],
    enabled: tab === "alerts" || tab === "shifts" || tab === "attendance",
    queryFn: () => api<Lookup[]>("/lookups/departments"),
  });
  const empDeptLookups = useQuery({
    queryKey: ["lookups", "emp_departments"],
    enabled: tab === "alerts" || tab === "shifts" || tab === "attendance",
    queryFn: () => api<Lookup[]>("/lookups/emp_departments"),
  });
  const subSectionLookups = useQuery({
    queryKey: ["lookups", "sub_sections"],
    enabled: tab === "alerts" || tab === "shifts" || tab === "attendance",
    queryFn: () => api<Lookup[]>("/lookups/sub_sections"),
  });

  const empShifts = useQuery({
    queryKey: ["tt-emp-shifts", activeCompany],
    enabled: !!activeCompany && tab === "shifts",
    queryFn: () => api<EmpShiftRow[]>(`/time-tracking/employee-shifts?company_id=${activeCompany}`),
  });

  const activeShifts = useMemo(
    () => (shifts.data ?? []).filter((s) => s.is_active),
    [shifts.data]
  );

  const routeDayCount = useMemo(
    () => (empShifts.data ?? []).filter((a) => a.shift_type === "route").length,
    [empShifts.data]
  );

  const visibleAssignments = useMemo(
    () => (empShifts.data ?? []).filter((a) => showRouteDays || a.shift_type !== "route"),
    [empShifts.data, showRouteDays]
  );

  /** Filter options from Lookups master (active names), plus orphan values still on employees. */
  const assignFilterOptions = useMemo(() => {
    const fromMaster = (lookups: Lookup[], orphanField: "department" | "emp_department" | "sub_section") => {
      const active = lookups.filter((l) => l.active).map((l) => l.name.trim()).filter(Boolean);
      const known = new Set(lookups.flatMap((l) => [l.code, l.name]));
      const orphans = Array.from(
        new Set(
          (employees.data ?? [])
            .map((e) => lookupDisplayName(e[orphanField] || "", lookups))
            .filter((v) => v && !known.has(v))
        )
      );
      return [...new Set([...active, ...orphans])].sort((a, b) => a.localeCompare(b));
    };
    return {
      departments: fromMaster(deptLookups.data ?? [], "department"),
      empDepartments: fromMaster(empDeptLookups.data ?? [], "emp_department"),
      subSections: fromMaster(subSectionLookups.data ?? [], "sub_section"),
    };
  }, [employees.data, deptLookups.data, empDeptLookups.data, subSectionLookups.data]);

  /** WhatsApp send filters: empty = all. Employee list from People master, narrowed by lookup filters. */
  const waFilterEmployees = useMemo(() => {
    const depts = deptLookups.data ?? [];
    const empDepts = empDeptLookups.data ?? [];
    const subs = subSectionLookups.data ?? [];
    return (employees.data ?? []).filter((e) => {
      if (waCompanyIds.length && !waCompanyIds.includes(e.company_id)) return false;
      if (!lookupMatchesAny(e.department, waDepartment, depts)) return false;
      if (!lookupMatchesAny(e.emp_department, waEmpDepartment, empDepts)) return false;
      if (!lookupMatchesAny(e.sub_section, waSubSection, subs)) return false;
      return true;
    });
  }, [
    employees.data,
    waCompanyIds,
    waDepartment,
    waEmpDepartment,
    waSubSection,
    deptLookups.data,
    empDeptLookups.data,
    subSectionLookups.data,
  ]);

  useEffect(() => {
    if (!waEmployeeId) return;
    if (!waFilterEmployees.some((e) => e.id === waEmployeeId)) setWaEmployeeId("");
  }, [waFilterEmployees, waEmployeeId]);

  /** Auto WhatsApp filters — independent of manual Send filters. */
  const waAutoFilterEmployees = useMemo(() => {
    const depts = deptLookups.data ?? [];
    const empDepts = empDeptLookups.data ?? [];
    const subs = subSectionLookups.data ?? [];
    return (employees.data ?? []).filter((e) => {
      if (waAutoCompanyIds.length && !waAutoCompanyIds.includes(e.company_id)) return false;
      if (!lookupMatchesAny(e.department, waAutoDepartment, depts)) return false;
      if (!lookupMatchesAny(e.emp_department, waAutoEmpDepartment, empDepts)) return false;
      if (!lookupMatchesAny(e.sub_section, waAutoSubSection, subs)) return false;
      return true;
    });
  }, [
    employees.data,
    waAutoCompanyIds,
    waAutoDepartment,
    waAutoEmpDepartment,
    waAutoSubSection,
    deptLookups.data,
    empDeptLookups.data,
    subSectionLookups.data,
  ]);

  useEffect(() => {
    if (!waAutoEmployeeId) return;
    if (!waAutoFilterEmployees.some((e) => e.id === waAutoEmployeeId)) setWaAutoEmployeeId("");
  }, [waAutoFilterEmployees, waAutoEmployeeId]);

  const filteredEmployees = useMemo(() => {
    const q = empSearch.trim().toLowerCase();
    const depts = deptLookups.data ?? [];
    const empDepts = empDeptLookups.data ?? [];
    const subs = subSectionLookups.data ?? [];
    return (employees.data ?? []).filter((e) => {
      if (assignCompanyIds.length && !assignCompanyIds.includes(e.company_id)) return false;
      if (!lookupMatchesAny(e.department, assignDept, depts)) return false;
      if (!lookupMatchesAny(e.emp_department, assignEmpDept, empDepts)) return false;
      if (!lookupMatchesAny(e.sub_section, assignSubSection, subs)) return false;
      if (!q) return true;
      return (
        e.code.toLowerCase().includes(q) ||
        e.full_name.toLowerCase().includes(q) ||
        (e.department || "").toLowerCase().includes(q) ||
        (e.emp_department || "").toLowerCase().includes(q) ||
        (e.sub_section || "").toLowerCase().includes(q)
      );
    });
  }, [
    employees.data,
    empSearch,
    assignCompanyIds,
    assignDept,
    assignEmpDept,
    assignSubSection,
    deptLookups.data,
    empDeptLookups.data,
    subSectionLookups.data,
  ]);

  const selectedEmployees = useMemo(() => {
    const set = new Set(assignForm.employee_ids);
    return (employees.data ?? []).filter((e) => set.has(e.id));
  }, [employees.data, assignForm.employee_ids]);

  const openAssignDialog = () => {
    setEmpSearch("");
    setAssignCompanyIds([]);
    setAssignDept([]);
    setAssignEmpDept([]);
    setAssignSubSection([]);
    setAssignForm({
      employee_ids: [],
      shift_id: activeShifts[0]?.id ?? "",
      effective_from: todayIso(),
      effective_to: "",
    });
    setShowAssign(true);
  };

  const openEditAssignDialog = (row: EmpShiftRow) => {
    setEditingAssignment(row);
    setEditAssignForm({
      shift_id: row.shift_id,
      effective_from: row.effective_from,
      effective_to: row.effective_to ?? "",
    });
    setShowEditAssign(true);
  };

  const toggleEmployee = (id: string) => {
    setAssignForm((f) => {
      const has = f.employee_ids.includes(id);
      return {
        ...f,
        employee_ids: has ? f.employee_ids.filter((x) => x !== id) : [...f.employee_ids, id],
      };
    });
  };

  const selectAllFiltered = () => {
    const ids = filteredEmployees.map((e) => e.id);
    setAssignForm((f) => ({
      ...f,
      employee_ids: Array.from(new Set([...f.employee_ids, ...ids])),
    }));
  };

  const clearSelection = () => setAssignForm((f) => ({ ...f, employee_ids: [] }));

  const connection = useQuery({
    queryKey: ["tt-connection", activeCompany],
    enabled: !!activeCompany && tab === "connection" && isCompanyId(activeCompany),
    queryFn: async () => {
      const data = await api<Record<string, unknown>>(`/time-tracking/connection?company_id=${activeCompany}`);
      if (data.configured) {
        setConnForm({
          host: String(data.host ?? ""),
          port: Number(data.port ?? 1433),
          database_name: String(data.database_name ?? ""),
          username: String(data.username ?? ""),
          password: data.password_set ? "********" : "",
          table_name: String(data.table_name ?? "esslpunchlog"),
          lookback_hours: Number(data.lookback_hours ?? 48),
          is_active: Boolean(data.is_active),
        });
      }
      return data;
    },
  });

  const connectionConfigured = Boolean(connection.data?.configured);
  const connectionReadyError = connectionDraftError(activeCompany, connForm, {
    configured: connectionConfigured,
  });
  const canSaveConnection = !connectionReadyError;

  const alertSettings = useQuery({
    queryKey: ["tt-alert-settings", activeCompany],
    enabled: !!activeCompany && (tab === "alerts" || tab === "shifts"),
    queryFn: async () => {
      const data = await api<typeof alertForm & { extra_whatsapp?: string }>(
        `/time-tracking/alert-settings?company_id=${activeCompany}`
      );
      setAlertForm({
        hr_whatsapp: data.hr_whatsapp ?? "",
        escalation_whatsapp: data.escalation_whatsapp ?? "",
        extra_whatsapp: data.extra_whatsapp ?? "",
        digest_time: data.digest_time ?? "09:30",
        batch_alerts: Boolean(data.batch_alerts),
        timezone: data.timezone ?? "Asia/Bahrain",
        wa_provider: "evolution",
        alert_buffer_minutes: Number(
          (data as { alert_buffer_minutes?: number }).alert_buffer_minutes ?? 15
        ),
        late_after_minutes: Number(data.late_after_minutes ?? 15),
        early_out_grace_minutes: Number(
          (data as { early_out_grace_minutes?: number }).early_out_grace_minutes ?? 15
        ),
      });
      return data;
    },
  });

  const alertRules = useQuery({
    queryKey: ["tt-alert-rules", activeCompany],
    enabled: !!activeCompany && tab === "alerts",
    queryFn: () => api<Array<Record<string, unknown>>>(`/time-tracking/alert-rules?company_id=${activeCompany}`),
  });

  const managers = useQuery({
    queryKey: ["tt-managers", activeCompany],
    enabled: !!activeCompany && tab === "alerts",
    queryFn: () => api<ManagerRow[]>(`/time-tracking/managers?company_id=${activeCompany}`),
  });
  const [managerDrafts, setManagerDrafts] = useState<Record<string, string>>({});
  const saveManagerWa = useMutation({
    mutationFn: (m: { employee_id: string; whatsapp: string }) =>
      api<{ whatsapp: string }>("/time-tracking/managers/whatsapp", {
        method: "PUT",
        body: { company_id: activeCompany, ...m },
      }),
    onSuccess: (res, m) => {
      toast.success("Manager WhatsApp saved", res.whatsapp || "Removed");
      setManagerDrafts((d) => {
        const next = { ...d };
        delete next[m.employee_id];
        return next;
      });
      qc.invalidateQueries({ queryKey: ["tt-managers", activeCompany] });
    },
    onError: (err) => toast.error("Could not save manager WhatsApp", errorMessage(err)),
  });

  const calendarMonth = useQuery({
    queryKey: ["tt-calendar-month", activeCompany, calYear, calMonth],
    enabled: !!activeCompany && tab === "calendar",
    queryFn: () =>
      api<CalMonthBoard>(
        `/time-tracking/calendar/month?company_id=${activeCompany}&year=${calYear}&month=${calMonth}`
      ),
  });

  const syncMutation = useMutation({
    mutationFn: () =>
      api(`/time-tracking/sync?company_id=${activeCompany}`, {
        method: "POST",
      }),
    onSuccess: () => {
      toast.success("Sync complete");
      qc.invalidateQueries({ queryKey: ["tt-days"] });
      qc.invalidateQueries({ queryKey: ["tt-health"] });
      qc.invalidateQueries({ queryKey: ["tt-sync-runs"] });
    },
    onError: (err) => toast.error("Sync failed", errorMessage(err)),
  });

  type AutoJobSlice = {
    enabled?: boolean;
    minutes?: number;
    next_at?: string | null;
    remaining_seconds?: number | null;
    last_at?: string | null;
    last_ok?: boolean | null;
    last_detail?: string;
    reports?: string[];
    recipients?: string[];
    send_by?: string;
    group_by?: string;
    only_new?: boolean;
    company_ids?: string;
    sub_section?: string;
    department?: string;
    emp_department?: string;
    employee_id?: string;
    windows?: Array<{ start?: string; stop?: string; minutes?: number }>;
  };

  const autoJobs = useQuery({
    queryKey: ["tt-auto-jobs", activeCompany],
    enabled: !!activeCompany && tab === "alerts",
    refetchInterval: 2000,
    queryFn: () =>
      api<{
        ok?: boolean;
        sync?: AutoJobSlice;
        whatsapp?: AutoJobSlice;
        note?: string;
      }>(`/time-tracking/auto/status?company_id=${activeCompany}`),
  });

  useEffect(() => {
    const id = window.setInterval(() => setAutoNowTick(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);

  const autoHydrateKeyRef = useRef("");
  useEffect(() => {
    const s = autoJobs.data?.sync;
    const w = autoJobs.data?.whatsapp;
    if (!autoJobs.data || !activeCompany) return;
    // Hydrate from server only when company changes or Start/Stop flips — never wipe edits each poll.
    const key = `${activeCompany}|${Boolean(s?.enabled)}|${Boolean(w?.enabled)}`;
    if (autoHydrateKeyRef.current === key) return;
    autoHydrateKeyRef.current = key;
    if (typeof s?.minutes === "number") setSyncAutoMinutes(s.minutes);
    if (typeof w?.minutes === "number") setWaAutoMinutes(w.minutes);
    if (Array.isArray(w?.windows)) {
      const blank = (): WaAutoWindow => ({ start: "", stop: "", minutes: 15 });
      const next: [WaAutoWindow, WaAutoWindow] = [blank(), blank()];
      for (let i = 0; i < 2; i++) {
        const src = w.windows[i];
        if (!src) continue;
        next[i] = {
          start: typeof src.start === "string" ? src.start : "",
          stop: typeof src.stop === "string" ? src.stop : "",
          minutes:
            typeof src.minutes === "number"
              ? Math.max(1, Math.min(1440, src.minutes))
              : 15,
        };
      }
      // Always mirror server: empty windows = always-on / not configured (no phantom row 2).
      setWaAutoWindows(next);
      const n = w.windows.filter((x) => x?.start && x?.stop).length;
      setWaAutoWindowCount(n >= 2 ? 2 : 1);
    }
    if (w?.reports?.length) {
      setWaAutoReports({
        late: w.reports.includes("late"),
        absent: w.reports.includes("absent"),
        present: w.reports.includes("present") || w.reports.includes("normal"),
        full: w.reports.includes("full"),
      });
    }
    if (w?.recipients?.length) {
      setWaAutoRecipients({
        hr: w.recipients.includes("hr"),
        managers: w.recipients.includes("managers"),
        extra: w.recipients.includes("extra"),
        employees: w.recipients.includes("employees"),
      });
    }
    if (w?.send_by === "pdf" || w?.send_by === "chat" || w?.send_by === "chat_pdf") {
      setWaAutoSendBy(w.send_by);
    }
    if (
      w?.group_by === "subsection" ||
      w?.group_by === "company" ||
      w?.group_by === "reporting_manager" ||
      w?.group_by === "employee"
    ) {
      setWaAutoGroupBy(w.group_by);
    }
    if (typeof w?.only_new === "boolean") setWaAutoOnlyNew(w.only_new);
    if (typeof w?.company_ids === "string") {
      setWaAutoCompanyIds(w.company_ids.split(",").map((x) => x.trim()).filter(Boolean));
    }
    if (typeof w?.sub_section === "string") {
      setWaAutoSubSection(w.sub_section.split(",").map((x) => x.trim()).filter(Boolean));
    }
    if (typeof w?.department === "string") {
      setWaAutoDepartment(w.department.split(",").map((x) => x.trim()).filter(Boolean));
    }
    if (typeof w?.emp_department === "string") {
      setWaAutoEmpDepartment(w.emp_department.split(",").map((x) => x.trim()).filter(Boolean));
    }
    if (typeof w?.employee_id === "string") setWaAutoEmployeeId(w.employee_id);
  }, [activeCompany, autoJobs.data, autoJobs.data?.sync?.enabled, autoJobs.data?.whatsapp?.enabled]);

  const remainingMsFromSlice = (
    slice?: AutoJobSlice,
    enabled?: boolean
  ) => {
    if (!enabled || !slice) return 0;
    if (slice.next_at) {
      const t = Date.parse(slice.next_at);
      if (Number.isFinite(t)) return Math.max(0, t - autoNowTick);
    }
    // Fall back to server remaining_seconds (anchored at last successful poll).
    if (typeof slice.remaining_seconds === "number") {
      const fetchedAt = autoJobs.dataUpdatedAt || autoNowTick;
      const endAt = fetchedAt + slice.remaining_seconds * 1000;
      return Math.max(0, endAt - autoNowTick);
    }
    return 0;
  };

  const syncAutoRunning = Boolean(autoJobs.data?.sync?.enabled);
  const waAutoRunning = Boolean(autoJobs.data?.whatsapp?.enabled);
  const syncAutoRemainingMs = remainingMsFromSlice(autoJobs.data?.sync, syncAutoRunning);
  const waAutoRemainingMs = remainingMsFromSlice(autoJobs.data?.whatsapp, waAutoRunning);

  const autoSyncControl = useMutation({
    mutationFn: (opts: { action: "start" | "stop"; minutes?: number }) =>
      api("/time-tracking/auto/sync", {
        method: "POST",
        body: {
          company_id: activeCompany,
          action: opts.action,
          minutes: opts.minutes ?? syncAutoMinutes,
        },
      }),
    onSuccess: (_res, opts) => {
      toast.success(
        opts.action === "start" ? "Auto biometric sync ON" : "Auto biometric sync stopped",
        opts.action === "start"
          ? `Every ${opts.minutes ?? syncAutoMinutes} min · runs forever until Stop`
          : undefined
      );
      qc.invalidateQueries({ queryKey: ["tt-auto-jobs", activeCompany] });
      qc.invalidateQueries({ queryKey: ["tt-health"] });
    },
    onError: (err) => toast.error("Auto sync failed", errorMessage(err)),
  });

  const selectedWaRecipients = (flags: {
    hr: boolean;
    managers: boolean;
    extra: boolean;
    employees: boolean;
  }): WaRecipient[] =>
    (["hr", "managers", "extra", "employees"] as const).filter((k) => flags[k]);

  const selectedWaAutoReports = (flags: {
    late: boolean;
    absent: boolean;
    present: boolean;
    full: boolean;
  }): Array<"late" | "absent" | "present" | "full"> =>
    (["late", "absent", "present", "full"] as const).filter((k) => flags[k]);

  const autoWaControl = useMutation({
    mutationFn: (opts: {
      action: "start" | "stop";
      minutes?: number;
      windows?: WaAutoWindow[];
      reports?: Array<"late" | "absent" | "present" | "full">;
      recipients?: WaRecipient[];
    }) =>
      api("/time-tracking/auto/whatsapp", {
        method: "POST",
        body: {
          company_id: activeCompany,
          action: opts.action,
          minutes: opts.minutes ?? waAutoMinutes,
          windows: opts.windows ?? waAutoWindows,
          reports: opts.reports,
          recipients: opts.recipients,
          send_by: waAutoSendBy,
          group_by: waAutoGroupBy,
          only_new: waAutoOnlyNew,
          company_ids: waAutoCompanyIds.join(","),
          sub_section: waAutoSubSection.join(","),
          department: waAutoDepartment.join(","),
          emp_department: waAutoEmpDepartment.join(","),
          employee_id: waAutoEmployeeId,
        },
      }),
    onSuccess: (_res, opts) => {
      const wins = (opts.windows ?? waAutoWindows).filter((w) => w.start && w.stop);
      toast.success(
        opts.action === "start" ? "Auto WhatsApp ON" : "Auto WhatsApp stopped",
        opts.action === "start"
          ? wins.length
            ? `${wins.length} time window(s) · send inside start–stop until Stop`
            : `Every ${opts.minutes ?? waAutoMinutes} min · until Stop`
          : undefined
      );
      qc.invalidateQueries({ queryKey: ["tt-auto-jobs", activeCompany] });
      qc.invalidateQueries({ queryKey: ["tt-health"] });
      qc.invalidateQueries({ queryKey: ["tt-alert-logs"] });
    },
    onError: (err) => toast.error("Auto WhatsApp failed", errorMessage(err)),
  });

  const clampAutoMinutes = (raw: number) => {
    const n = Math.round(Number(raw));
    if (!Number.isFinite(n)) return 15;
    return Math.max(1, Math.min(1440, n));
  };

  const startSyncAuto = () => {
    const mins = clampAutoMinutes(syncAutoMinutes);
    setSyncAutoMinutes(mins);
    autoSyncControl.mutate({ action: "start", minutes: mins });
  };

  const stopSyncAuto = () => {
    autoSyncControl.mutate({ action: "stop" });
  };

  const startWaAutoSend = () => {
    const recipients = selectedWaRecipients(waAutoRecipients);
    const reports = selectedWaAutoReports(waAutoReports);
    if (!recipients.length) {
      toast.error("Select at least one recipient", "HR, Line manager, Extra, or Employee");
      return;
    }
    if (!reports.length) {
      toast.error("Select at least one report", "Late, Absent, Present, or Full");
      return;
    }
    const selectedSlots = waAutoWindows.slice(0, waAutoWindowCount).map((w) => ({
      start: (w.start || "").trim(),
      stop: (w.stop || "").trim(),
      minutes: clampAutoMinutes(w.minutes),
    }));
    const complete = selectedSlots.filter((w) => w.start && w.stop);
    if (complete.length < waAutoWindowCount) {
      toast.error(
        waAutoWindowCount === 1 ? "Add time window" : "Fill both time windows",
        "Set Time start, Time stop, and Send every minutes for each selected window."
      );
      return;
    }
    const padded: [WaAutoWindow, WaAutoWindow] = [
      complete[0] || { start: "", stop: "", minutes: 15 },
      waAutoWindowCount === 2
        ? complete[1] || { start: "", stop: "", minutes: 15 }
        : { start: "", stop: "", minutes: 15 },
    ];
    setWaAutoWindows(padded);
    const mins = clampAutoMinutes(complete[0].minutes);
    setWaAutoMinutes(mins);
    autoWaControl.mutate({
      action: "start",
      minutes: mins,
      windows: complete.slice(0, waAutoWindowCount),
      reports,
      recipients,
    });
  };

  const stopWaAutoSend = () => {
    autoWaControl.mutate({ action: "stop" });
  };

  const recomputeMutation = useMutation({
    mutationFn: () =>
      api(`/time-tracking/recompute?company_id=${activeCompany}&work_date=${dateFrom}`, {
        method: "POST",
      }),
    onSuccess: () => {
      toast.success("Recomputed");
      qc.invalidateQueries({ queryKey: ["tt-days"] });
      qc.invalidateQueries({ queryKey: ["tt-health"] });
    },
    onError: (err) => toast.error("Recompute failed", errorMessage(err)),
  });

  const saveShift = useMutation({
    mutationFn: () => {
      const start = shiftForm.start_time.slice(0, 5);
      const end = shiftForm.end_time.slice(0, 5);
      const overnight =
        shiftForm.is_overnight ||
        (() => {
          const [sh, sm] = start.split(":").map(Number);
          const [eh, em] = end.split(":").map(Number);
          return eh * 60 + em <= sh * 60 + sm;
        })();
      const body = {
        company_id: activeCompany,
        ...shiftForm,
        code: (shiftForm.code || suggestShiftCode(shiftForm.name)).slice(0, 30),
        start_time: start,
        end_time: end,
        is_overnight: overnight,
        ot_enabled: true,
      };
      if (editingShift) {
        return api(`/time-tracking/shifts/${editingShift.id}`, { method: "PUT", body });
      }
      return api("/time-tracking/shifts", { method: "POST", body });
    },
    onSuccess: () => {
      toast.success(editingShift ? "Shift updated" : "Shift created");
      setShowShift(false);
      setEditingShift(null);
      qc.invalidateQueries({ queryKey: ["tt-shifts"] });
    },
    onError: (err) => toast.error("Save failed", errorMessage(err)),
  });

  const deleteShift = useMutation({
    mutationFn: (id: string) => api(`/time-tracking/shifts/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      toast.success("Shift deactivated");
      qc.invalidateQueries({ queryKey: ["tt-shifts"] });
    },
    onError: (err) => toast.error("Delete failed", errorMessage(err)),
  });

  const assignShift = useMutation({
    mutationFn: () =>
      api<{ ok: boolean; assigned: number; skipped: number }>("/time-tracking/employee-shifts/bulk", {
        method: "POST",
        body: {
          company_id: activeCompany,
          employee_ids: assignForm.employee_ids,
          shift_id: assignForm.shift_id,
          effective_from: assignForm.effective_from,
          effective_to: assignForm.effective_to.trim() || null,
        },
      }),
    onSuccess: (res) => {
      toast.success(
        `Assigned shift to ${res.assigned} employee${res.assigned === 1 ? "" : "s"}` +
          (res.skipped ? ` (${res.skipped} skipped)` : "")
      );
      setShowAssign(false);
      setEmpSearch("");
      setAssignForm({
        employee_ids: [],
        shift_id: "",
        effective_from: todayIso(),
        effective_to: "",
      });
      qc.invalidateQueries({ queryKey: ["tt-emp-shifts"] });
      qc.invalidateQueries({ queryKey: ["tt-days"] });
    },
    onError: (err) => toast.error("Assign failed", errorMessage(err)),
  });

  const updateAssignment = useMutation({
    mutationFn: () => {
      if (!editingAssignment) throw new Error("No assignment selected");
      return api(`/time-tracking/employee-shifts/${editingAssignment.id}`, {
        method: "PUT",
        body: {
          shift_id: editAssignForm.shift_id,
          effective_from: editAssignForm.effective_from,
          effective_to: editAssignForm.effective_to.trim() || null,
        },
      });
    },
    onSuccess: () => {
      toast.success("Assignment updated");
      setShowEditAssign(false);
      setEditingAssignment(null);
      qc.invalidateQueries({ queryKey: ["tt-emp-shifts"] });
      qc.invalidateQueries({ queryKey: ["tt-days"] });
    },
    onError: (err) => toast.error("Update failed", errorMessage(err)),
  });

  const unassignShift = useMutation({
    mutationFn: (id: string) => api(`/time-tracking/employee-shifts/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      toast.success("Assignment removed");
      qc.invalidateQueries({ queryKey: ["tt-emp-shifts"] });
      qc.invalidateQueries({ queryKey: ["tt-days"] });
    },
    onError: (err) => toast.error("Remove failed", errorMessage(err)),
  });

  const deleteAllAssignments = useMutation({
    mutationFn: () =>
      api<{ removed: number }>("/time-tracking/employee-shifts/delete-all", {
        method: "POST",
        body: { company_id: activeCompany, scope: deleteScope, confirm: deleteConfirm },
      }),
    onSuccess: (res) => {
      toast.success(
        `${res.removed} ${deleteScope === "route" ? "route shift" : "shift"} assignment${res.removed === 1 ? "" : "s"} deleted`
      );
      setShowDeleteAll(false);
      setDeleteConfirm("");
      qc.invalidateQueries({ queryKey: ["tt-emp-shifts"] });
      qc.invalidateQueries({ queryKey: ["tt-days"] });
    },
    onError: (err) => toast.error("Delete failed", errorMessage(err)),
  });

  const saveConnection = useMutation({
    mutationFn: () => {
      const err = connectionDraftError(activeCompany, connForm, { configured: connectionConfigured });
      if (err) throw new Error(err);
      return api("/time-tracking/connection", {
        method: "PUT",
        body: connectionSaveBody(activeCompany, connForm),
      });
    },
    onSuccess: () => {
      toast.success("Connection saved");
      qc.invalidateQueries({ queryKey: ["tt-connection"] });
      qc.invalidateQueries({ queryKey: ["tt-health"] });
    },
    onError: (err) => toast.error("Save failed", errorMessage(err)),
  });

  const testConnection = useMutation({
    mutationFn: () => {
      const err = connectionDraftError(activeCompany, connForm, { configured: connectionConfigured });
      if (err) throw new Error(err);
      const body = connectionSaveBody(activeCompany, connForm);
      return api<{ ok: boolean; message?: string; error?: string }>("/time-tracking/connection/test", {
        method: "POST",
        body: {
          company_id: body.company_id,
          host: body.host,
          port: body.port,
          database_name: body.database_name,
          username: body.username,
          password: body.password || (connectionConfigured ? "********" : ""),
          table_name: body.table_name,
          trust_server_certificate: true,
        },
      });
    },
    onSuccess: (res) => {
      if (res.ok) toast.success(res.message || "Connection successful");
      else {
        const hint = (res as { hint?: string }).hint;
        toast.error("Connection failed", [res.error, hint].filter(Boolean).join(" — ") || "Unknown error");
      }
    },
    onError: (err) => toast.error("Connection failed", errorMessage(err)),
  });

  const syncRuns = useQuery({
    queryKey: ["tt-sync-runs", activeCompany],
    enabled: !!activeCompany && tab === "logs",
    queryFn: () => api<Array<Record<string, unknown>>>(`/time-tracking/sync-runs?company_id=${activeCompany}&limit=50`),
  });

  const alertLogs = useQuery({
    queryKey: ["tt-alert-logs", activeCompany],
    enabled: !!activeCompany && tab === "logs",
    queryFn: () => api<Array<Record<string, unknown>>>(`/time-tracking/alert-logs?company_id=${activeCompany}&limit=100`),
  });

  const healWa = useMutation({
    mutationFn: () => api<Record<string, unknown>>("/time-tracking/whatsapp/heal", { method: "POST" }),
    onSuccess: (res) => {
      if (res.ready) {
        toast.success(`Evolution ready (${String(res.instance || "")})`);
        return;
      }
      const steps = Array.isArray(res.admin_action) ? res.admin_action.map(String).slice(0, 2).join(" · ") : "";
      toast.error(
        "Evolution not ready — scan QR",
        steps || String(res.error || "Open Settings → WhatsApp, Connect, scan QR, then retry")
      );
      qc.invalidateQueries({ queryKey: ["wa-qr"] });
      qc.invalidateQueries({ queryKey: ["wa-instances"] });
    },
    onError: (err) => toast.error("Heal failed", errorMessage(err)),
  });

  const saveAlerts = useMutation({
    mutationFn: (opts?: { extra_whatsapp?: string; toastMsg?: string }) =>
      api("/time-tracking/alert-settings", {
        method: "PUT",
        // Escalation + company late-after UI removed — late from shift Late Mark.
        body: {
          company_id: activeCompany,
          ...alertForm,
          escalation_whatsapp: "",
          alert_buffer_minutes: 0,
          early_out_grace_minutes: 0,
          ...(opts?.extra_whatsapp !== undefined
            ? { extra_whatsapp: opts.extra_whatsapp }
            : {}),
        },
      }),
    onSuccess: (_res, opts) => {
      if (opts?.extra_whatsapp !== undefined) {
        setAlertForm((f) => ({ ...f, extra_whatsapp: opts.extra_whatsapp || "" }));
      }
      toast.success(opts?.toastMsg || "Alert settings saved");
      qc.invalidateQueries({ queryKey: ["tt-alert-settings", activeCompany] });
      qc.invalidateQueries({ queryKey: ["tt-alert-rules", activeCompany] });
    },
    onError: (err) => toast.error("Save failed", errorMessage(err)),
  });

  const processQueue = useMutation({
    mutationFn: () =>
      api<{ sent?: number; failed?: number; skipped?: number }>(
        `/time-tracking/alerts/process-queue?company_id=${encodeURIComponent(activeCompany)}`,
        { method: "POST" }
      ),
    onSuccess: (res) => {
      toast.success(`Queue processed — sent ${res.sent ?? 0}, failed ${res.failed ?? 0}`);
      qc.invalidateQueries({ queryKey: ["tt-health"] });
      qc.invalidateQueries({ queryKey: ["tt-alert-logs"] });
    },
    onError: (err) => toast.error("Queue failed", errorMessage(err)),
  });

  const waReportBody = (opts?: {
    sendTo?: "hr" | "managers" | "both";
    recipients?: WaRecipient[];
    reports?: Array<"late" | "absent" | "present" | "full">;
  }) => {
    const reportFlags = opts?.reports?.length
      ? Object.fromEntries((["late", "absent", "present", "full"] as const).map((k) => [k, opts.reports!.includes(k)]))
      : waReports;
    const reports = (["late", "absent", "present", "full"] as const).filter(
      (k) => (reportFlags as Record<string, boolean>)[k]
    );
    const recipients = opts?.recipients?.length ? opts.recipients : undefined;
    const sendTo = opts?.sendTo ?? (recipients?.includes("managers") && !recipients.includes("hr") && !recipients.includes("extra")
      ? "managers"
      : "hr");
    return {
      company_id: activeCompany,
      date_from: waDateFrom,
      date_to: waDateTo,
      reports,
      send_by: waSendBy,
      group_by: waGroupBy,
      send_to: sendTo,
      recipients,
      include_managers: recipients
        ? recipients.includes("managers")
        : sendTo !== "hr",
      only_new: waOnlyNew,
      extra_whatsapp: alertForm.extra_whatsapp,
      sub_section: waSubSection.join(","),
      department: waDepartment.join(","),
      emp_department: waEmpDepartment.join(","),
      company_ids: waCompanyIds.join(","),
      employee_id: waEmployeeId,
    };
  };

  const sendWaReports = useMutation({
    mutationFn: (opts: {
      sendTo?: "hr" | "managers";
      recipients?: WaRecipient[];
      reports?: Array<"late" | "absent" | "present" | "full">;
      label?: string;
    }) =>
      api<{
        ok?: boolean;
        queued?: number;
        skipped_already_sent?: number;
        days?: number;
        date_from?: string;
        date_to?: string;
        by_report?: Record<string, { candidates?: number; new?: number; queued?: number }>;
        queue?: { sent?: number; failed?: number };
      }>("/time-tracking/alerts/send-reports", {
        method: "POST",
        body: waReportBody({
          sendTo: opts.sendTo,
          recipients: opts.recipients,
          reports: opts.reports,
        }),
      }),
    onSuccess: (res, opts) => {
      const parts = (["late", "absent", "present", "full"] as const).map((k) => {
        const b = res.by_report?.[k];
        return `${k}: ${b?.new ?? 0}/${b?.candidates ?? 0}`;
      });
      const range =
        res.date_from && res.date_to
          ? `${res.date_from}→${res.date_to} (${res.days ?? 1}d)`
          : waDateFrom;
      const who =
        opts.label ||
        (opts.recipients?.length
          ? opts.recipients.join(", ")
          : opts.sendTo === "managers"
            ? "line managers"
            : "HR / extra");
      toast.success(
        `WhatsApp queued ${res.queued ?? 0} → ${who}`,
        `${range} · ${parts.join(" · ")} · skipped ${res.skipped_already_sent ?? 0} · queue sent ${res.queue?.sent ?? 0}`
      );
      qc.invalidateQueries({ queryKey: ["tt-health"] });
      qc.invalidateQueries({ queryKey: ["tt-alert-logs"] });
    },
    onError: (err) => toast.error("Send WhatsApp failed", errorMessage(err)),
  });

  /** When the calendar day rolls, From/To that were on “today” advance to the new day. */
  useEffect(() => {
    const rollDatesToToday = () => {
      const today = todayIso();
      const prev = waCalendarDayRef.current;
      if (today === prev) return;
      const from = waDateFromRef.current;
      const to = waDateToRef.current;
      if (from === prev && to === prev) {
        setWaDateFrom(today);
        setWaDateTo(today);
        toast.success("Report dates updated to next day", today);
      }
      waCalendarDayRef.current = today;
    };
    const id = window.setInterval(rollDatesToToday, 30_000);
    const onVis = () => {
      if (document.visibilityState === "visible") rollDatesToToday();
    };
    window.addEventListener("focus", rollDatesToToday);
    document.addEventListener("visibilitychange", onVis);
    rollDatesToToday();
    return () => {
      window.clearInterval(id);
      window.removeEventListener("focus", rollDatesToToday);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, []);

  const downloadWaReport = useMutation({
    mutationFn: async () => {
      const body = waReportBody();
      const from = (waDateFrom || "").split("-").reverse().join("-") || waDateFrom;
      const to = (waDateTo || waDateFrom || "").split("-").reverse().join("-") || waDateTo;
      await downloadPost(
        "/time-tracking/alerts/download-report",
        body,
        `attendance from ${from} to ${to}.pdf`
      );
    },
    onSuccess: () => toast.success("PDF downloaded", "Same layout as WhatsApp report"),
    onError: (err) => toast.error("Download failed", errorMessage(err)),
  });

  const runSchedulerTick = useMutation({
    mutationFn: () =>
      api<{ ok?: boolean; sync?: { ok?: boolean }; alerts?: { ok?: boolean } }>(
        "/time-tracking/scheduler/tick?sync=true&alerts=true",
        { method: "POST" }
      ),
    onSuccess: (res) => {
      toast.success(
        `Auto tick done — sync ${res.sync?.ok ? "ok" : "check"} · alerts ${res.alerts?.ok ? "ok" : "check"}`
      );
      qc.invalidateQueries({ queryKey: ["tt-health"] });
      qc.invalidateQueries({ queryKey: ["tt-sync-runs"] });
      qc.invalidateQueries({ queryKey: ["tt-alert-logs"] });
      qc.invalidateQueries({ queryKey: ["tt-days"] });
    },
    onError: (err) => toast.error("Scheduler tick failed", errorMessage(err)),
  });

  const sendTestWa = useMutation({
    mutationFn: () =>
      api<{
        ok?: boolean;
        results?: Array<{ to: string; role: string; ok: boolean; error?: string; rows?: number }>;
        sample_employee?: string;
        hint?: string;
        format?: string;
        hr_rows?: number;
        rm_rows?: number;
        settings_saved?: boolean;
        hr_whatsapp?: string;
      }>(
        `/time-tracking/alerts/test-send?company_id=${encodeURIComponent(activeCompany)}` +
          `&hr_whatsapp=${encodeURIComponent(alertForm.hr_whatsapp.trim())}` +
          (alertForm.escalation_whatsapp.trim()
            ? `&escalation_whatsapp=${encodeURIComponent(alertForm.escalation_whatsapp.trim())}`
            : ""),
        {
          method: "POST",
          body: {
            company_id: activeCompany,
            hr_whatsapp: alertForm.hr_whatsapp,
            escalation_whatsapp: alertForm.escalation_whatsapp,
            digest_time: alertForm.digest_time,
            batch_alerts: alertForm.batch_alerts,
            timezone: alertForm.timezone,
            alert_buffer_minutes: 0,
            late_after_minutes: alertForm.late_after_minutes,
          },
        }
      ),
    onSuccess: (res) => {
      const parts = (res.results ?? []).map(
        (r) =>
          `${r.role === "rm" ? "Manager" : "HR"} ${r.to}: ${r.ok ? `${r.rows ?? 0} people` : r.error || "fail"}`
      );
      const savedHr = res.settings_saved && res.hr_whatsapp ? `saved HR ${res.hr_whatsapp}` : "";
      if (res.ok) {
        toast.success(
          "Test WhatsApp sent",
          [savedHr, parts.join(" · "), res.hint].filter(Boolean).join(" · ")
        );
      } else {
        toast.error("Test WhatsApp failed", parts.join(" · ") || "Check Evolution / numbers");
      }
      qc.invalidateQueries({ queryKey: ["tt-alert-settings", activeCompany] });
      qc.invalidateQueries({ queryKey: ["tt-alert-logs"] });
      qc.invalidateQueries({ queryKey: ["tt-health"] });
    },
    onError: (err) => toast.error("Test WhatsApp failed", errorMessage(err)),
  });

  const addCalendar = useMutation({
    mutationFn: (input?: {
      exception_date: string;
      date_to?: string;
      exception_type: "holiday" | "weekly_off";
      label: string;
      color?: string;
    }) => {
      const body = { company_id: activeCompany, ...(input ?? calForm) };
      return api<{ days?: number; date_from?: string; date_to?: string }>("/time-tracking/calendar", {
        method: "POST",
        body,
      });
    },
    onSuccess: (res) => {
      const span = res.days && res.days > 1 ? `${res.days} days (${res.date_from} → ${res.date_to})` : "1 day";
      toast.success(`Calendar event added — ${span}`, "Attendance uses it after recompute");
      qc.invalidateQueries({ queryKey: ["tt-calendar-month"] });
      qc.invalidateQueries({ queryKey: ["tt-days"] });
    },
    onError: (err) => toast.error("Save failed", errorMessage(err)),
  });

  const deleteCalendar = useMutation({
    mutationFn: (id: string) => api(`/time-tracking/calendar/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      toast.success("Removed");
      qc.invalidateQueries({ queryKey: ["tt-calendar-month"] });
      qc.invalidateQueries({ queryKey: ["tt-days"] });
    },
    onError: (err) => toast.error("Delete failed", errorMessage(err)),
  });

  const summary = useMemo(() => {
    const rows = days.data?.rows ?? [];
    const counts: Record<string, number> = {};
    for (const r of rows) counts[r.status] = (counts[r.status] ?? 0) + 1;
    return counts;
  }, [days.data]);

  const sortedAttendanceRows = useMemo(() => {
    const rows = [...(days.data?.rows ?? [])];
    const dir = attSortDir === "asc" ? 1 : -1;
    rows.sort((a, b) => {
      const av = attSortValue(a, attSortKey);
      const bv = attSortValue(b, attSortKey);
      let cmp = 0;
      if (typeof av === "number" && typeof bv === "number") cmp = av - bv;
      else {
        cmp = String(av).localeCompare(String(bv), undefined, {
          numeric: true,
          sensitivity: "base",
        });
      }
      if (cmp !== 0) return cmp * dir;
      // Stable tie-break: code then date (keeps serial order predictable).
      return (
        a.employee_code.localeCompare(b.employee_code, undefined, { numeric: true }) ||
        a.work_date.localeCompare(b.work_date)
      );
    });
    return rows;
  }, [days.data?.rows, attSortKey, attSortDir]);

  const toggleAttSort = (key: AttSortKey) => {
    if (attSortKey === key) setAttSortDir((d) => (d === "asc" ? "desc" : "asc"));
    else {
      setAttSortKey(key);
      setAttSortDir("asc");
    }
  };

  const attSortMark = (key: AttSortKey) =>
    attSortKey === key ? (attSortDir === "asc" ? " ▲" : " ▼") : "";

  return (
    <div className="animate-[fade-in_0.3s_ease-out]" data-testid="time-tracking-page">
      <PageHeader
        title={t("page.timeTracking.title")}
        subtitle={t("page.timeTracking.subtitle")}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Select
              aria-label="Company"
              value={isCompanyId(activeCompany) ? activeCompany : ""}
              onChange={(e) => setCompanyId(e.target.value)}
              className="min-w-0 w-full sm:min-w-[180px] sm:w-auto"
              data-testid="tt-company"
            >
              {!isCompanyId(activeCompany) && (
                <option value="" disabled>
                  {companies.isPending ? "Loading companies…" : "Select company…"}
                </option>
              )}
              {(companies.data ?? []).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name || c.code}
                </option>
              ))}
            </Select>
            <Button
              variant="outline"
              onClick={() => recomputeMutation.mutate()}
              disabled={!activeCompany || recomputeMutation.isPending}
            >
              <RefreshCw size={15} /> Refresh
            </Button>
            <Button
              variant="gradient"
              onClick={() => syncMutation.mutate()}
              disabled={!activeCompany || syncMutation.isPending}
              data-testid="tt-sync-now"
            >
              <Clock size={15} /> Sync now
            </Button>
          </div>
        }
      />

      <Card className="mb-4">
        <CardContent className="flex flex-wrap gap-4 py-3 text-sm">
          <span>
            Last sync:{" "}
            <strong>{fmtDateTime(health.data?.last_success_at)}</strong>
          </span>
          <span>
            Failures: <strong>{health.data?.consecutive_failures ?? 0}</strong>
          </span>
          <span>
            Alerts today: <strong>{health.data?.alerts_sent_today ?? 0}</strong>
          </span>
          <span>
            WA queue: <strong>{health.data?.queue_depth ?? 0}</strong>
          </span>
          <span data-testid="tt-auto-sync-status">
            Auto sync:{" "}
            <strong>
              {health.data?.scheduler?.running
                ? `ON · every ${health.data.scheduler.sync_interval_seconds ?? 300}s`
                : health.data?.scheduler?.enabled
                  ? "starting…"
                  : "OFF"}
            </strong>
            {health.data?.last_scheduled_at
              ? ` · last schedule ${fmtDateTime(health.data.last_scheduled_at)}`
              : ""}
          </span>
          <span className="text-[var(--color-muted-foreground)]" data-testid="tt-next-run-hint">
            {health.data?.next_run_hint ?? "In-process auto sync + WA queue"}
          </span>
        </CardContent>
      </Card>

      {!showShift && (
        <Tabs
          tabs={[
            { id: "attendance", label: "Attendance" },
            { id: "shifts", label: "Shifts" },
            { id: "connection", label: "Biometric" },
            { id: "alerts", label: "WhatsApp alerts" },
            {
              id: "workplace",
              label: (() => {
                const n =
                  (health.data?.pending_corrections || 0) +
                  (health.data?.pending_ot_requests || 0) +
                  (health.data?.open_exceptions || 0);
                return n > 0 ? `Workplace (${n})` : "Workplace";
              })(),
            },
            { id: "calendar", label: "Calendar" },
            { id: "logs", label: "Logs" },
          ]}
          active={tab}
          onChange={(id) => setTab(id as TabId)}
          className="mb-4"
        />
      )}

      {tab === "workplace" && isCompanyId(activeCompany) && (
        <WorkplacePanel companyId={activeCompany} />
      )}

      {tab === "attendance" && (
        <Card>
          <CardHeader className="flex flex-row flex-wrap items-end justify-between gap-4">
            <div className="min-w-0 shrink">
              <CardTitle>Daily grid</CardTitle>
              <CardDescription>
                All active employees from People master (any company).{" "}
                {Object.entries(summary)
                  .map(([k, v]) => `${k}: ${v}`)
                  .join(" · ") || "No rows"}
                {days.data?.count != null ? ` · ${days.data.count} rows` : ""}
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-start gap-2" data-testid="tt-daily-filters">
              <Field label="From" className="min-w-[9.5rem]">
                <Input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
              </Field>
              <Field label="To" className="min-w-[9.5rem]">
                <Input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
              </Field>
              <Field label="Company" className="min-w-[12rem]">
                <MultiSelect
                  options={companyFilterOptions}
                  values={filterCompanyIds}
                  onChange={setFilterCompanyIds}
                  placeholder="All companies"
                  data-testid="tt-filter-company"
                />
              </Field>
              <Field label="Department" className="min-w-[12rem]">
                <MultiSelect
                  options={toMultiOptions(assignFilterOptions.departments)}
                  values={department}
                  onChange={setDepartment}
                  placeholder="All departments"
                  data-testid="tt-filter-department"
                />
              </Field>
              <Field label="Sub section" className="min-w-[12rem]">
                <MultiSelect
                  options={toMultiOptions(assignFilterOptions.subSections)}
                  values={subSection}
                  onChange={setSubSection}
                  placeholder="All sub sections"
                  data-testid="tt-filter-sub-section"
                />
              </Field>
              <Field label="Attendance status" className="min-w-[12rem]">
                <MultiSelect
                  options={ATTENDANCE_STATUS_OPTIONS.map((s) => ({ value: s, label: s }))}
                  values={statusFilter}
                  onChange={setStatusFilter}
                  placeholder="All statuses"
                  data-testid="tt-filter-status"
                />
              </Field>
              <div className="flex flex-wrap items-center gap-2 self-end pb-0.5">
                <Button
                  variant="outline"
                  className="h-10"
                  onClick={() =>
                    download(
                      `/time-tracking/report.xlsx?company_id=${activeCompany}&date_from=${dateFrom}&date_to=${dateTo}&department=${encodeURIComponent(department.join(","))}&sub_section=${encodeURIComponent(subSection.join(","))}&status=${encodeURIComponent(statusFilter.join(","))}&company_ids=${encodeURIComponent(filterCompanyIds.join(","))}`,
                      "hcm-attendance.xlsx"
                    )
                  }
                >
                  <Download size={15} /> Excel
                </Button>
                <Button
                  variant="outline"
                  className="h-10"
                  onClick={() =>
                    download(
                      `/time-tracking/report.pdf?company_id=${activeCompany}&date_from=${dateFrom}&date_to=${dateTo}&department=${encodeURIComponent(department.join(","))}&sub_section=${encodeURIComponent(subSection.join(","))}&status=${encodeURIComponent(statusFilter.join(","))}&company_ids=${encodeURIComponent(filterCompanyIds.join(","))}`,
                      "hcm-attendance.pdf"
                    )
                  }
                >
                  <Download size={15} /> PDF
                </Button>
              </div>
            </div>
          </CardHeader>
          <CardContent className="p-0">
            {days.isPending ? (
              <TableSkeleton columns={13} rows={8} label={t("state.loading")} />
            ) : days.isError ? (
              <ErrorState error={days.error} onRetry={() => days.refetch()} />
            ) : !(days.data?.rows.length) ? (
              <EmptyState title="No attendance rows" message="Sync punches or adjust filters." />
            ) : (
              <Table stickyFirst data-testid="tt-daily-grid">
                <THead>
                  <TR>
                    {(
                      [
                        ["sub_section", "Sub section"],
                        ["company_name", "Company"],
                        ["shift_name", "Shift name"],
                        ["shift_active", "Shift status"],
                        ["employee_code", "Code"],
                        ["employee_name", "Name"],
                        ["work_date", "Date"],
                        ["day", "Day"],
                        ["first_in", "Time in"],
                        ["last_out", "Time out"],
                        ["late_minutes", "Late"],
                        ["overtime_minutes", "OT"],
                        ["status", "Attendance status"],
                        ["reporting_to", "Reporting to"],
                      ] as const
                    ).map(([key, label]) => (
                      <TH key={key}>
                        <button
                          type="button"
                          className="inline-flex items-center gap-0.5 text-left font-semibold hover:underline"
                          onClick={() => toggleAttSort(key)}
                          data-testid={`tt-sort-${key}`}
                          aria-label={`Sort by ${label}`}
                        >
                          {label}
                          {attSortMark(key)}
                        </button>
                      </TH>
                    ))}
                  </TR>
                </THead>
                <TBody>
                  {sortedAttendanceRows.map((r) => {
                    const noShift = r.shift_active == null && !r.shift_code && !r.shift_name;
                    const punchClass = noShift
                      ? "font-semibold text-[var(--color-destructive-emphasis)]"
                      : undefined;
                    return (
                    <TR key={r.id}>
                      <TD>{r.sub_section || "—"}</TD>
                      <TD className="whitespace-normal break-words">{r.company_name || "—"}</TD>
                      <TD>{r.shift_name || r.shift_code || "—"}</TD>
                      <TD>
                        {r.shift_active == null ? (
                          "—"
                        ) : (
                          <Badge variant={r.shift_active ? "success" : "destructive"}>
                            {r.shift_active ? "Active" : "Not active"}
                          </Badge>
                        )}
                      </TD>
                      <TD className="tabular-nums font-medium">{r.employee_code}</TD>
                      <TD className="font-medium whitespace-normal break-words">{r.employee_name}</TD>
                      <TD className="whitespace-nowrap">{fmtDate(r.work_date)}</TD>
                      <TD>{r.day ?? "—"}</TD>
                      <TD className={punchClass}>{fmtPunchTime(r.first_in)}</TD>
                      <TD className={punchClass}>{fmtPunchTime(r.last_out)}</TD>
                      <TD>{r.late_clock ?? r.late_minutes}</TD>
                      <TD>{r.overtime_minutes ? fmtHoursMinutes(r.overtime_minutes) : "—"}</TD>
                      <TD>
                        <Badge>{r.status}</Badge>
                      </TD>
                      <TD>{r.reporting_to || "—"}</TD>
                    </TR>
                    );
                  })}
                </TBody>
              </Table>
            )}
          </CardContent>
        </Card>
      )}

      {tab === "shifts" && showShift && (
        <Card data-testid="tt-shift-master-page">
          <CardHeader className="flex flex-row flex-wrap items-end justify-between gap-3 border-b border-[var(--color-border)]">
            <div className="min-w-0 space-y-1">
              <Button
                variant="outline"
                size="sm"
                className="mb-1"
                onClick={() => {
                  setShowShift(false);
                  setEditingShift(null);
                }}
                data-testid="tt-shift-back"
              >
                <ArrowLeft size={15} /> Back to shifts
              </Button>
              <CardTitle className="text-base sm:text-lg">
                {editingShift ? "Shift Master — Edit" : "Shift Master — New"}
              </CardTitle>
              <CardDescription className="text-xs sm:text-sm">
                Shifts & Attendance / Time card / Shift Master
              </CardDescription>
            </div>
            <Button
              variant="gradient"
              className="h-10"
              onClick={() => saveShift.mutate()}
              disabled={saveShift.isPending || !shiftForm.name.trim()}
              data-testid="tt-shift-save"
            >
              <Save size={15} /> Save shift
            </Button>
          </CardHeader>
          <CardContent className="space-y-5 pt-5" data-testid="tt-shift-master-form">
            <section className="space-y-3">
              <h3 className="text-sm font-semibold">General</h3>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                <Field label="Shift name" className="sm:col-span-2 lg:col-span-3">
                  <Input
                    value={shiftForm.name}
                    onChange={(e) =>
                      setShiftForm((f) => ({
                        ...f,
                        name: e.target.value,
                        code: f.code || suggestShiftCode(e.target.value),
                      }))
                    }
                    placeholder="e.g. OT Factory Workers Aug25"
                    data-testid="tt-shift-name"
                  />
                </Field>
                <Field label="Code">
                  <Input
                    value={shiftForm.code}
                    onChange={(e) => setShiftForm((f) => ({ ...f, code: e.target.value }))}
                    placeholder="Auto from name"
                    data-testid="tt-shift-code"
                  />
                </Field>
                <Field label="State">
                  <Select
                    value={shiftForm.is_active ? "active" : "inactive"}
                    onChange={(e) =>
                      setShiftForm((f) => ({ ...f, is_active: e.target.value === "active" }))
                    }
                    data-testid="tt-shift-state"
                  >
                    <option value="active">Active</option>
                    <option value="inactive">Not active</option>
                  </Select>
                </Field>
              </div>
            </section>

            <section className="space-y-3 border-t border-[var(--color-border)] pt-4">
              <h3 className="text-sm font-semibold">Shift timings</h3>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                <Field label="Shift time — From">
                  <Select
                    value={shiftForm.start_time.slice(0, 5)}
                    onChange={(e) => setShiftForm((f) => ({ ...f, start_time: e.target.value }))}
                    data-testid="tt-shift-start"
                  >
                    {timeSelectOptions(shiftForm.start_time).map((opt) => (
                      <option key={`start-${opt}`} value={opt}>
                        {opt}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field label="Shift time — To">
                  <Select
                    value={shiftForm.end_time.slice(0, 5)}
                    onChange={(e) => setShiftForm((f) => ({ ...f, end_time: e.target.value }))}
                    data-testid="tt-shift-end"
                  >
                    {timeSelectOptions(shiftForm.end_time).map((opt) => (
                      <option key={`end-${opt}`} value={opt}>
                        {opt}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field label="Weekly off" className="sm:col-span-2 lg:col-span-3">
                  <div className="flex flex-wrap gap-x-3 gap-y-1 pt-2" data-testid="tt-shift-weekly-off">
                    {WEEKDAYS.map((d) => (
                      <label key={d} className="inline-flex items-center gap-1 text-sm">
                        <input
                          type="checkbox"
                          checked={shiftForm.weekly_off_days.includes(d)}
                          onChange={(e) =>
                            setShiftForm((f) => ({
                              ...f,
                              weekly_off_days: e.target.checked
                                ? [...f.weekly_off_days, d]
                                : f.weekly_off_days.filter((x) => x !== d),
                            }))
                          }
                        />
                        {d.charAt(0) + d.slice(1).toLowerCase()}
                      </label>
                    ))}
                  </div>
                </Field>
                <Field label="Minimum hours for half day">
                  <Input
                    type="number"
                    min={0}
                    step={0.5}
                    value={hoursFromMinutes(shiftForm.half_day_minutes)}
                    onChange={(e) =>
                      setShiftForm((f) => ({
                        ...f,
                        half_day_minutes: minutesFromHours(Number(e.target.value)),
                      }))
                    }
                    data-testid="tt-shift-half-day-hours"
                  />
                </Field>
                <Field label="Minimum hours for full day">
                  <Input
                    type="number"
                    min={0}
                    step={0.5}
                    value={hoursFromMinutes(shiftForm.full_day_minutes)}
                    onChange={(e) =>
                      setShiftForm((f) => ({
                        ...f,
                        full_day_minutes: minutesFromHours(Number(e.target.value)),
                      }))
                    }
                    data-testid="tt-shift-full-day-hours"
                  />
                </Field>
              </div>
            </section>

            <section className="space-y-3 border-t border-[var(--color-border)] pt-4">
              <h3 className="text-sm font-semibold">OT / Late</h3>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                <Field label="Minimum working hours per day">
                  <Input
                    type="number"
                    min={0}
                    step={0.5}
                    value={hoursFromMinutes(shiftForm.ot_after_minutes)}
                    onChange={(e) =>
                      setShiftForm((f) => ({
                        ...f,
                        ot_after_minutes: minutesFromHours(Number(e.target.value)),
                        ot_enabled: true,
                      }))
                    }
                    data-testid="tt-shift-min-work-hours"
                  />
                </Field>
                <Field label="Minimum OT hours per day">
                  <Input
                    type="number"
                    min={0}
                    step={0.25}
                    value={hoursFromMinutes(shiftForm.ot_min_minutes)}
                    onChange={(e) =>
                      setShiftForm((f) => ({
                        ...f,
                        ot_min_minutes: minutesFromHours(Number(e.target.value)),
                        ot_enabled: true,
                      }))
                    }
                    data-testid="tt-shift-min-ot-hours"
                  />
                </Field>
                <Field label="Maximum OT hours per day">
                  <Input
                    type="number"
                    min={0}
                    step={0.5}
                    value={hoursFromMinutes(shiftForm.ot_max_minutes)}
                    onChange={(e) =>
                      setShiftForm((f) => ({
                        ...f,
                        ot_max_minutes: minutesFromHours(Number(e.target.value)),
                        ot_enabled: true,
                      }))
                    }
                    data-testid="tt-shift-max-ot-hours"
                  />
                </Field>
                <Field label="Calculate OT before shift">
                  <Select
                    value={shiftForm.ot_before_shift ? "yes" : "no"}
                    onChange={(e) =>
                      setShiftForm((f) => ({
                        ...f,
                        ot_before_shift: e.target.value === "yes",
                        ot_enabled: true,
                      }))
                    }
                    data-testid="tt-shift-ot-before"
                  >
                    <option value="no">No</option>
                    <option value="yes">Yes</option>
                  </Select>
                </Field>
                <Field label="Late mark for in time (mins)">
                  <Input
                    type="number"
                    min={0}
                    max={240}
                    value={shiftForm.grace_minutes}
                    onChange={(e) =>
                      setShiftForm((f) => ({
                        ...f,
                        grace_minutes: Math.max(0, Math.min(240, Number(e.target.value) || 0)),
                      }))
                    }
                    data-testid="tt-shift-late-mark"
                  />
                </Field>
              </div>
              <p className="text-xs text-[var(--color-muted-foreground)]">
                Example: From 07:00 To 16:00, Friday off, half day 3h, full day 6h, min work 9h, min OT
                0.5h, max OT 15h, late mark 15 mins.
              </p>
            </section>
          </CardContent>
        </Card>
      )}

      {tab === "shifts" && !showShift && (
        <div className="space-y-4">
          <Card>
            <CardHeader className="flex flex-row flex-wrap items-end justify-between gap-3">
              <div className="min-w-0">
                <CardTitle className="text-base sm:text-lg">Shift master</CardTitle>
                <CardDescription className="text-xs sm:text-sm">
                  Name, state, from/to, weekly off, OT hours, late mark. New or Edit opens the full Shift
                  Master page.
                </CardDescription>
              </div>
              <div className="flex flex-wrap items-end gap-2">
                <ExcelToolbar dataset="tt-shifts" />
                <Button
                  variant="outline"
                  className="h-10"
                  disabled={!activeShifts.length}
                  onClick={openAssignDialog}
                  data-testid="tt-assign-open-master"
                >
                  <UserPlus size={15} /> Assign shift
                </Button>
                <Button
                  variant="gradient"
                  className="h-10"
                  onClick={() => {
                    setEditingShift(null);
                    setShiftForm(EMPTY_SHIFT);
                    setShowShift(true);
                  }}
                  data-testid="tt-shift-new"
                >
                  <Plus size={15} /> New shift
                </Button>
              </div>
            </CardHeader>
            <CardContent className="p-0">
              {shifts.isPending ? (
                <TableSkeleton label={t("state.loading")} />
              ) : !(shifts.data?.length) ? (
                <EmptyState title="No shifts" message="Create the first shift for this company." />
              ) : (
                <Table stickyFirst>
                  <THead>
                    <TR>
                      <TH>Name</TH>
                      <TH>State</TH>
                      <TH>From</TH>
                      <TH>To</TH>
                      <TH>Weekly off</TH>
                      <TH>Late mark</TH>
                      <TH>Min work</TH>
                      <TH>OT min/max</TH>
                      <TH />
                    </TR>
                  </THead>
                  <TBody>
                    {shifts.data.map((s) => (
                      <TR key={s.id}>
                        <TD>
                          <span className="font-medium">{s.name}</span>
                          <span className="ms-1 text-xs text-[var(--color-muted-foreground)]">{s.code}</span>
                        </TD>
                        <TD>{s.is_active ? <Badge>Active</Badge> : "Not active"}</TD>
                        <TD>{s.start_time}</TD>
                        <TD>{s.end_time}</TD>
                        <TD>{s.weekly_off_days.length ? s.weekly_off_days.join(", ") : "—"}</TD>
                        <TD>{s.grace_minutes}m</TD>
                        <TD>{hoursFromMinutes(s.ot_after_minutes)}h</TD>
                        <TD className="text-xs">
                          {s.ot_enabled
                            ? `${hoursFromMinutes(s.ot_min_minutes)} / ${hoursFromMinutes(s.ot_max_minutes)}h`
                            : "—"}
                        </TD>
                        <TD className="space-x-2 text-end">
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => {
                              setEditingShift(s);
                              setShiftForm({
                                code: s.code,
                                name: s.name,
                                start_time: s.start_time,
                                end_time: s.end_time,
                                grace_minutes: s.grace_minutes,
                                half_day_minutes: s.half_day_minutes,
                                full_day_minutes: s.full_day_minutes || s.half_day_minutes || 360,
                                is_overnight: s.is_overnight,
                                is_active: s.is_active,
                                shift_type: s.shift_type || "regular",
                                weekly_off_days: s.weekly_off_days,
                                ot_enabled: s.ot_enabled,
                                ot_min_minutes: s.ot_min_minutes,
                                ot_max_minutes: s.ot_max_minutes,
                                ot_after_minutes: s.ot_after_minutes,
                                ot_before_shift: s.ot_before_shift,
                              });
                              setShowShift(true);
                            }}
                          >
                            Edit
                          </Button>
                          <Button size="sm" variant="outline" onClick={() => deleteShift.mutate(s.id)}>
                            <Trash2 size={14} />
                          </Button>
                        </TD>
                      </TR>
                    ))}
                  </TBody>
                </Table>
              )}
            </CardContent>
          </Card>

          <Card data-testid="tt-assignments-card">
            <CardHeader className="flex flex-row flex-wrap items-end justify-between gap-3">
              <div className="min-w-0">
                <CardTitle className="text-base sm:text-lg">Employee shift assignments</CardTitle>
                <CardDescription className="text-xs sm:text-sm">
                  Effective-dated roster — Attendance uses the shift active for each work date. A dated route
                  shift day overrides the regular shift on that day only.
                </CardDescription>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <ExcelToolbar dataset="tt-roster" />
                {routeDayCount > 0 && (
                  <label className="inline-flex items-center gap-2 text-sm text-[var(--color-muted-foreground)]">
                    <input
                      type="checkbox"
                      checked={showRouteDays}
                      onChange={(e) => setShowRouteDays(e.target.checked)}
                      data-testid="tt-show-route-days"
                    />
                    Show route days ({routeDayCount})
                  </label>
                )}
                <Button
                  variant="outline"
                  className="h-10"
                  disabled={!(empShifts.data?.length)}
                  onClick={() => {
                    setDeleteScope(routeDayCount > 0 ? "route" : "all");
                    setDeleteConfirm("");
                    setShowDeleteAll(true);
                  }}
                  data-testid="tt-delete-all-open"
                >
                  <Trash2 size={15} /> Delete assignments
                </Button>
                <Button
                  variant="gradient"
                  className="h-10"
                  disabled={!activeShifts.length}
                  onClick={openAssignDialog}
                  data-testid="tt-assign-open"
                >
                  <UserPlus size={15} /> Assign shift
                </Button>
              </div>
            </CardHeader>
            <CardContent className="p-0">
              {empShifts.isPending || employees.isPending ? (
                <TableSkeleton label={t("state.loading")} />
              ) : !(empShifts.data?.length) ? (
                <EmptyState
                  title="No assignments"
                  message="Assign an active shift to employees so Attendance can show shift codes and late/early."
                />
              ) : (
                <Table stickyFirst>
                  <THead>
                    <TR>
                      <TH className="w-[7rem]">Emp ID</TH>
                      <TH>Name</TH>
                      <TH>Shift</TH>
                      <TH className="w-[7.5rem]">From</TH>
                      <TH className="w-[7.5rem]">To</TH>
                      <TH className="w-[9rem] text-end">Actions</TH>
                    </TR>
                  </THead>
                  <TBody>
                    {visibleAssignments.map((a) => (
                      <TR key={a.id} data-testid={`tt-assignment-row-${a.id}`}>
                        <TD className="font-mono text-xs tabular-nums text-[var(--color-muted-foreground)]">
                          {a.employee_code}
                        </TD>
                        <TD className="text-sm font-medium">{a.employee_name}</TD>
                        <TD className="text-sm">
                          <span className="font-mono text-xs text-[var(--color-muted-foreground)]">
                            {a.shift_code}
                          </span>{" "}
                          <span className="text-[var(--color-foreground)]">{a.shift_name}</span>
                          {a.shift_type === "route" && <Badge className="ms-2">Route day</Badge>}
                        </TD>
                        <TD className="font-mono text-xs tabular-nums">{fmtDate(a.effective_from)}</TD>
                        <TD className="font-mono text-xs tabular-nums text-[var(--color-muted-foreground)]">
                          {a.effective_to ? fmtDate(a.effective_to) : "open"}
                        </TD>
                        <TD className="text-end">
                          <div className="inline-flex items-center justify-end gap-1.5">
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => openEditAssignDialog(a)}
                              data-testid={`tt-assignment-edit-${a.id}`}
                              aria-label={`Edit assignment for ${a.employee_code}`}
                            >
                              <Pencil size={14} /> Edit
                            </Button>
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => unassignShift.mutate(a.id)}
                              data-testid={`tt-assignment-remove-${a.id}`}
                              aria-label={`Remove assignment for ${a.employee_code}`}
                            >
                              <Trash2 size={14} />
                            </Button>
                          </div>
                        </TD>
                      </TR>
                    ))}
                  </TBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </div>
      )}

      {tab === "connection" && (
        <Card>
          <CardHeader>
            <CardTitle>Biometric SQL connection</CardTitle>
            <CardDescription>
              Encrypted at rest on the server — password never shown in responses. Scoped to the company
              selected above.
            </CardDescription>
          </CardHeader>
          <CardContent className="grid max-w-2xl grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="col-span-2 rounded-md border border-[var(--color-border)] bg-[var(--color-muted)]/30 px-3 py-2 text-sm">
              <div>
                Company:{" "}
                <strong data-testid="tt-connection-company">
                  {activeCompanyMeta
                    ? activeCompanyMeta.name || activeCompanyMeta.code
                    : companies.isPending
                      ? "Loading…"
                      : "None selected"}
                </strong>
              </div>
              <div className="text-xs text-[var(--color-muted-foreground)]">
                ID: {isCompanyId(activeCompany) ? activeCompany : "—"} ·{" "}
                {connectionConfigured ? "Saved connection loaded" : "Not configured yet"}
              </div>
            </div>
            {!isCompanyId(activeCompany) && (
              <div className="col-span-2">
                <ErrorState
                  error={new Error("Select a company in the header before configuring biometric SQL.")}
                />
              </div>
            )}
            {connection.isError && <ErrorState error={connection.error} onRetry={() => connection.refetch()} />}
            <Field label="Host / SQL Server IP">
              <Input
                value={connForm.host}
                onChange={(e) => setConnForm((f) => ({ ...f, host: e.target.value }))}
                placeholder="192.168.10.15"
                disabled={!isCompanyId(activeCompany)}
              />
            </Field>
            <Field label="Port">
              <Input
                type="number"
                value={connForm.port}
                onChange={(e) => setConnForm((f) => ({ ...f, port: Number(e.target.value) }))}
                placeholder="1433"
                disabled={!isCompanyId(activeCompany)}
              />
            </Field>
            <Field label="Database name (not the punch table)">
              <Input
                value={connForm.database_name}
                onChange={(e) => setConnForm((f) => ({ ...f, database_name: e.target.value }))}
                placeholder="etrimetracklite1"
                disabled={!isCompanyId(activeCompany)}
              />
            </Field>
            <Field label="Username (read-only in production)">
              <Input
                value={connForm.username}
                onChange={(e) => setConnForm((f) => ({ ...f, username: e.target.value }))}
                placeholder="ro_tt_reader"
                disabled={!isCompanyId(activeCompany)}
              />
            </Field>
            <Field label="Password">
              <Input
                type="password"
                value={connForm.password}
                onChange={(e) => setConnForm((f) => ({ ...f, password: e.target.value }))}
                placeholder={connectionConfigured ? "Leave ******** to keep" : "Required"}
                disabled={!isCompanyId(activeCompany)}
              />
            </Field>
            <Field label="Punch table name">
              <Input
                value={connForm.table_name}
                onChange={(e) => setConnForm((f) => ({ ...f, table_name: e.target.value }))}
                placeholder="esslpunchlog"
                disabled={!isCompanyId(activeCompany)}
              />
            </Field>
            <Field label="Lookback hours">
              <Input
                type="number"
                value={connForm.lookback_hours}
                onChange={(e) => setConnForm((f) => ({ ...f, lookback_hours: Number(e.target.value) }))}
                disabled={!isCompanyId(activeCompany)}
              />
            </Field>
            <Field label="Active">
              <Select
                value={connForm.is_active ? "true" : "false"}
                onChange={(e) => setConnForm((f) => ({ ...f, is_active: e.target.value === "true" }))}
                disabled={!isCompanyId(activeCompany)}
              >
                <option value="true">Yes</option>
                <option value="false">No</option>
              </Select>
            </Field>
            {connectionReadyError && isCompanyId(activeCompany) && (
              <p className="col-span-2 text-sm text-[var(--color-destructive)]" data-testid="tt-connection-guard">
                {connectionReadyError}
              </p>
            )}
            <div className="col-span-2 flex flex-wrap gap-2">
              <Button
                variant="outline"
                onClick={() => {
                  if (connectionReadyError) {
                    toast.error("Cannot test", connectionReadyError);
                    return;
                  }
                  testConnection.mutate();
                }}
                disabled={!canSaveConnection || testConnection.isPending}
                data-testid="tt-test-connection"
              >
                Test connection
              </Button>
              <Button
                variant="gradient"
                onClick={() => {
                  if (connectionReadyError) {
                    toast.error("Cannot save", connectionReadyError);
                    return;
                  }
                  saveConnection.mutate();
                }}
                disabled={!canSaveConnection || saveConnection.isPending}
                data-testid="tt-save-connection"
              >
                <Save size={15} /> Save connection
              </Button>
            </div>
            <p className="col-span-2 text-xs text-[var(--color-muted-foreground)]">
              Steps: select company → Host / Database / Username / Password →{" "}
              <strong>Test connection</strong> → <strong>Save</strong> → Sync now. ODBC Driver 18 uses
              Encrypt + TrustServerCertificate (lab). If Test fails with 18456, the SQL password is wrong;
              with 4060, the database name is wrong or the login has no access — verify the exact name in SSMS.
              Prefer a dedicated read-only SQL login (not sa) for online punch sync.
            </p>
          </CardContent>
        </Card>
      )}

      {tab === "alerts" && (
        <div
          className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(22rem,32rem)]"
          data-testid="tt-alerts-layout"
        >
          <div className="min-w-0 space-y-4">
          <Card>
            <CardHeader>
              <CardTitle>Company WhatsApp settings</CardTitle>
              <CardDescription>
                Short text messages. Each reporting manager gets only their own team first, then HR
                gets one summary. Late cutoff comes from each shift&apos;s Late Mark (Shifts tab).
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {alertSettings.isError && (
                <ErrorState error={alertSettings.error} onRetry={() => alertSettings.refetch()} />
              )}
              <Field label="HR WhatsApp">
                <Input
                  value={alertForm.hr_whatsapp}
                  onChange={(e) => setAlertForm((f) => ({ ...f, hr_whatsapp: e.target.value }))}
                  placeholder="973…"
                  data-testid="tt-alert-hr-wa"
                />
              </Field>
              <div className="col-span-2 space-y-2" data-testid="tt-alert-extra-wa">
                <Field
                  label="Extra fixed WhatsApp numbers"
                  hint="Add one number at a time (country code, digits). Each Save stores that number. Used by Send / Auto when Extra is ticked."
                >
                  <div className="flex flex-wrap items-end gap-2">
                    <Input
                      value={extraWaDraft}
                      onChange={(e) => setExtraWaDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key !== "Enter") return;
                        e.preventDefault();
                        const digits = normalizeWaDigits(extraWaDraft);
                        if (!digits || !isCompanyId(activeCompany) || saveAlerts.isPending) return;
                        if (extraWaList.includes(digits)) {
                          toast.error("Already saved", digits);
                          return;
                        }
                        if (digits.length < 8) {
                          toast.error("Invalid number", "Use country code + mobile (min 8 digits)");
                          return;
                        }
                        const next = joinExtraWaList([...extraWaList, digits]);
                        saveAlerts.mutate({
                          extra_whatsapp: next,
                          toastMsg: `Saved ${digits}`,
                        });
                        setExtraWaDraft("");
                      }}
                      placeholder="973xxxxxxxx"
                      className="min-w-[12rem] flex-1"
                      data-testid="tt-alert-extra-draft"
                    />
                    <Button
                      variant="gradient"
                      size="sm"
                      onClick={() => {
                        const digits = normalizeWaDigits(extraWaDraft);
                        if (!digits) {
                          toast.error("Enter a number", "Country code + mobile, digits only");
                          return;
                        }
                        if (digits.length < 8) {
                          toast.error("Invalid number", "Use country code + mobile (min 8 digits)");
                          return;
                        }
                        if (extraWaList.includes(digits)) {
                          toast.error("Already saved", digits);
                          return;
                        }
                        const next = joinExtraWaList([...extraWaList, digits]);
                        saveAlerts.mutate({
                          extra_whatsapp: next,
                          toastMsg: `Saved ${digits}`,
                        });
                        setExtraWaDraft("");
                      }}
                      disabled={
                        saveAlerts.isPending ||
                        !isCompanyId(activeCompany) ||
                        !normalizeWaDigits(extraWaDraft)
                      }
                      data-testid="tt-alert-extra-add-save"
                    >
                      <Save size={14} /> Save number
                    </Button>
                  </div>
                </Field>
                {extraWaList.length ? (
                  <ul className="space-y-1.5" data-testid="tt-alert-extra-list">
                    {extraWaList.map((num) => (
                      <li
                        key={num}
                        className="flex items-center justify-between gap-2 rounded-md border border-[var(--color-border)] bg-[var(--color-muted)]/20 px-3 py-1.5 text-sm tabular-nums"
                      >
                        <span data-testid={`tt-alert-extra-item-${num}`}>{num}</span>
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => {
                            const next = joinExtraWaList(extraWaList.filter((n) => n !== num));
                            saveAlerts.mutate({
                              extra_whatsapp: next,
                              toastMsg: `Deleted ${num}`,
                            });
                          }}
                          disabled={saveAlerts.isPending || !isCompanyId(activeCompany)}
                          data-testid={`tt-alert-extra-delete-${num}`}
                          title={`Delete ${num}`}
                        >
                          <Trash2 size={14} /> Delete
                        </Button>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-xs text-[var(--color-muted-foreground)]">
                    No fixed numbers yet — type one above and click Save number.
                  </p>
                )}
              </div>
              <Field label="Timezone" hint="Used for late/absent WhatsApp timing (Asia/Bahrain).">
                <Input
                  value={alertForm.timezone}
                  onChange={(e) => setAlertForm((f) => ({ ...f, timezone: e.target.value }))}
                />
              </Field>
              <div className="col-span-2 rounded-md border border-[var(--color-border)] bg-[var(--color-muted)]/25 px-3 py-2 text-xs text-[var(--color-muted-foreground)]">
                Late / Absent use each employee&apos;s shift Late Mark (Shifts). No punch → Absent. Sync /
                attendance refresh every{" "}
                {Math.round((health.data?.scheduler?.sync_interval_seconds ?? 900) / 60)} min.
              </div>
              <div className="col-span-2 space-y-3 rounded-md border border-[var(--color-border)] p-3">
                <p className="text-sm font-semibold">Send WhatsApp reports</p>
                <p className="text-xs text-[var(--color-muted-foreground)]">
                  Filters from Lookups (empty = All). Status logic: Late→Late only, Absent→Absent
                  only, Present→Present only, Full→all. Same Send by / Group by / Download for each.
                  Max 31 days. Send WhatsApp → HR / extra numbers. Reporting managers → each line
                  manager gets their own team report.
                </p>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                  <Field
                    label="From"
                    hint="Advances to the next day automatically at midnight when set to today."
                  >
                    <Input
                      type="date"
                      value={waDateFrom}
                      onChange={(e) => setWaDateFrom(e.target.value)}
                      data-testid="tt-wa-date-from"
                    />
                  </Field>
                  <Field label="To" hint="Same auto next-day roll as From.">
                    <Input
                      type="date"
                      value={waDateTo}
                      onChange={(e) => setWaDateTo(e.target.value)}
                      data-testid="tt-wa-date-to"
                    />
                  </Field>
                  <Field label="Company">
                    <MultiSelect
                      options={companyFilterOptions}
                      values={waCompanyIds}
                      onChange={setWaCompanyIds}
                      placeholder="All companies"
                      data-testid="tt-wa-company"
                    />
                  </Field>
                  <Field label="Sub section">
                    <MultiSelect
                      options={toMultiOptions(assignFilterOptions.subSections)}
                      values={waSubSection}
                      onChange={setWaSubSection}
                      placeholder="All sub sections"
                      data-testid="tt-wa-sub-section"
                    />
                  </Field>
                  <Field label="Department">
                    <MultiSelect
                      options={toMultiOptions(assignFilterOptions.departments)}
                      values={waDepartment}
                      onChange={setWaDepartment}
                      placeholder="All departments"
                      data-testid="tt-wa-department"
                    />
                  </Field>
                  <Field label="Emp department">
                    <MultiSelect
                      options={toMultiOptions(assignFilterOptions.empDepartments)}
                      values={waEmpDepartment}
                      onChange={setWaEmpDepartment}
                      placeholder="All emp departments"
                      data-testid="tt-wa-emp-department"
                    />
                  </Field>
                  <Field
                    label="Employee name"
                    hint="Type to search by name or code. Empty = all employees."
                  >
                    <EmployeeCombobox
                      employees={waFilterEmployees}
                      value={waEmployeeId}
                      onChange={setWaEmployeeId}
                      allowEmpty
                      emptyLabel={`All employees (${waFilterEmployees.length})`}
                      placeholder="Search name or code…"
                      activeOnly={false}
                      labelMode="full"
                      data-testid="tt-wa-employee"
                    />
                  </Field>
                </div>
                <div className="flex flex-wrap gap-4 text-sm">
                  {(
                    [
                      ["late", "Late"],
                      ["absent", "Absent"],
                      ["present", "Present"],
                      ["full", "Full"],
                    ] as const
                  ).map(([k, label]) => (
                    <label key={k} className="inline-flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={waReports[k]}
                        onChange={(e) => setWaReports((f) => ({ ...f, [k]: e.target.checked }))}
                        data-testid={`tt-wa-report-${k}`}
                      />
                      {label}
                    </label>
                  ))}
                </div>
                <div className="flex flex-wrap gap-4 text-sm">
                  <label className="inline-flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={waOnlyNew}
                      onChange={(e) => setWaOnlyNew(e.target.checked)}
                      data-testid="tt-wa-only-new"
                    />
                    Only new (skip already sent)
                  </label>
                </div>
                {waReports.late || waReports.absent || waReports.present || waReports.full ? (
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center gap-3 text-sm" data-testid="tt-wa-send-by">
                      <span className="font-medium text-[var(--color-muted-foreground)]">Send by</span>
                      {(
                        [
                          ["pdf", "PDF"],
                          ["chat", "Chat"],
                          ["chat_pdf", "Chat with PDF"],
                        ] as const
                      ).map(([value, label]) => (
                        <label key={value} className="inline-flex items-center gap-2">
                          <input
                            type="radio"
                            name="tt-wa-send-by"
                            checked={waSendBy === value}
                            onChange={() => setWaSendBy(value)}
                            data-testid={`tt-wa-send-by-${value}`}
                          />
                          {label}
                        </label>
                      ))}
                    </div>
                    <div className="flex flex-wrap items-center gap-3 text-sm" data-testid="tt-wa-group-by">
                      <span className="font-medium text-[var(--color-muted-foreground)]">Group by</span>
                      {(
                        [
                          ["subsection", "By sub section"],
                          ["company", "By company"],
                          ["reporting_manager", "By report manager"],
                          ["employee", "By employee"],
                        ] as const
                      ).map(([value, label]) => (
                        <label key={value} className="inline-flex items-center gap-2">
                          <input
                            type="radio"
                            name="tt-wa-group-by"
                            checked={waGroupBy === value}
                            onChange={() => setWaGroupBy(value)}
                            data-testid={`tt-wa-group-by-${value}`}
                          />
                          {label}
                        </label>
                      ))}
                    </div>
                  </div>
                ) : null}
                <div className="flex flex-wrap gap-2">
                  <Button
                    variant="gradient"
                    onClick={() => sendWaReports.mutate({ sendTo: "hr", label: "HR / extra" })}
                    disabled={
                      sendWaReports.isPending ||
                      !isCompanyId(activeCompany) ||
                      !waDateFrom ||
                      !waDateTo ||
                      (!waReports.late &&
                        !waReports.absent &&
                        !waReports.present &&
                        !waReports.full) ||
                      (!alertForm.hr_whatsapp.trim() && !alertForm.extra_whatsapp.trim())
                    }
                    data-testid="tt-send-wa-reports"
                  >
                    Send WhatsApp
                  </Button>
                  <Button
                    variant="outline"
                    onClick={() => downloadWaReport.mutate()}
                    disabled={
                      downloadWaReport.isPending ||
                      !isCompanyId(activeCompany) ||
                      !waDateFrom ||
                      !waDateTo ||
                      (!waReports.late &&
                        !waReports.absent &&
                        !waReports.present &&
                        !waReports.full)
                    }
                    data-testid="tt-download-wa-report"
                  >
                    <Download size={15} /> {downloadWaReport.isPending ? "Downloading…" : "Download"}
                  </Button>
                  <Button
                    variant="outline"
                    onClick={() =>
                      sendWaReports.mutate({ sendTo: "managers", label: "line managers" })
                    }
                    disabled={
                      sendWaReports.isPending ||
                      !isCompanyId(activeCompany) ||
                      !waDateFrom ||
                      !waDateTo ||
                      (!waReports.late &&
                        !waReports.absent &&
                        !waReports.present &&
                        !waReports.full)
                    }
                    data-testid="tt-send-wa-managers"
                    title="Send this report to each line manager’s WhatsApp (their team only)"
                  >
                    Reporting managers
                  </Button>
                </div>
              </div>
              <div className="col-span-2 flex flex-wrap gap-2">
                <Button variant="gradient" onClick={() => saveAlerts.mutate()} disabled={saveAlerts.isPending}>
                  <Save size={15} /> Save settings
                </Button>
                <Button
                  variant="outline"
                  onClick={() => sendTestWa.mutate()}
                  disabled={
                    sendTestWa.isPending || !alertForm.hr_whatsapp.trim() || !isCompanyId(activeCompany)
                  }
                  data-testid="tt-send-test-wa"
                >
                  Send test WhatsApp
                </Button>
                <Button
                  variant="outline"
                  onClick={() => processQueue.mutate()}
                  disabled={processQueue.isPending}
                  data-testid="tt-process-wa-queue"
                >
                  Process WA queue
                </Button>
                <Button
                  variant="outline"
                  onClick={() => runSchedulerTick.mutate()}
                  disabled={runSchedulerTick.isPending}
                  data-testid="tt-scheduler-tick"
                >
                  Run auto tick now
                </Button>
                <Button variant="outline" onClick={() => healWa.mutate()} disabled={healWa.isPending}>
                  Heal Evolution
                </Button>
              </div>
              <p className="col-span-2 text-xs text-[var(--color-muted-foreground)]" data-testid="tt-test-wa-help">
                Save settings first so extra numbers persist. Leave &quot;Only new&quot; off to include all
                matching employees again. Queue also drains every{" "}
                {health.data?.scheduler?.alert_interval_seconds ?? 60}s.
              </p>
            </CardContent>
          </Card>
          <Card data-testid="tt-managers-card">
            <CardHeader>
              <CardTitle>Reporting managers</CardTitle>
              <CardDescription>
                From each employee&apos;s &quot;Reporting to&quot;. Managers with a WhatsApp number get
                their team&apos;s message first; the rest are only in the HR summary.
                {managers.data && (
                  <>
                    {" "}
                    {managers.data.filter((m) => m.whatsapp).length} of {managers.data.length} managers
                    have WhatsApp.
                  </>
                )}
              </CardDescription>
            </CardHeader>
            <CardContent className="p-0">
              {managers.isError ? (
                <ErrorState error={managers.error} onRetry={() => managers.refetch()} />
              ) : managers.isLoading ? (
                <TableSkeleton rows={4} />
              ) : !managers.data?.length ? (
                <EmptyState
                  title="No reporting managers"
                  message="Set Reporting to on employees to send team reports to managers."
                />
              ) : (
                <Table cards>
                  <THead>
                    <TR>
                      <TH>Manager</TH>
                      <TH>Team</TH>
                      <TH>WhatsApp</TH>
                      <TH />
                    </TR>
                  </THead>
                  <TBody>
                    {managers.data.map((m) => {
                      const draft = m.employee_id ? managerDrafts[m.employee_id] : undefined;
                      const value = draft ?? m.whatsapp;
                      return (
                        <TR key={m.employee_id || m.manager}>
                          <TD className="font-medium whitespace-normal break-words">
                            {m.manager}
                            {m.code ? (
                              <span className="ms-1 text-xs text-[var(--color-muted-foreground)]">({m.code})</span>
                            ) : null}
                          </TD>
                          <TD>{m.team_size}</TD>
                          <TD>
                            {m.employee_id ? (
                              <Input
                                value={value}
                                placeholder="973…"
                                inputMode="tel"
                                className="max-w-[180px]"
                                onChange={(e) =>
                                  setManagerDrafts((d) => ({ ...d, [m.employee_id as string]: e.target.value }))
                                }
                                aria-label={`WhatsApp for ${m.manager}`}
                              />
                            ) : (
                              <Badge variant="warning">Not an employee — HR only</Badge>
                            )}
                          </TD>
                          <TD>
                            {m.employee_id && draft !== undefined && draft !== m.whatsapp ? (
                              <Button
                                size="sm"
                                variant="outline"
                                disabled={saveManagerWa.isPending}
                                onClick={() =>
                                  saveManagerWa.mutate({ employee_id: m.employee_id as string, whatsapp: draft })
                                }
                              >
                                <Save size={14} /> Save
                              </Button>
                            ) : m.whatsapp ? (
                              <Badge variant="success">Gets team report</Badge>
                            ) : null}
                          </TD>
                        </TR>
                      );
                    })}
                  </TBody>
                </Table>
              )}
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Escalation matrix</CardTitle>
              <CardDescription>Default ladder seeded on first connection/settings save</CardDescription>
            </CardHeader>
            <CardContent className="p-0">
              <Table cards>
                <THead>
                  <TR>
                    <TH>Type</TH>
                    <TH>Anchor</TH>
                    <TH>Offset (min)</TH>
                    <TH>Recipients</TH>
                    <TH>Template</TH>
                    <TH>Active</TH>
                  </TR>
                </THead>
                <TBody>
                  {(alertRules.data ?? []).map((r) => (
                    <TR key={String(r.id)}>
                      <TD>{String(r.alert_type)}</TD>
                      <TD>{String(r.anchor)}</TD>
                      <TD>{String(r.offset_minutes)}</TD>
                      <TD>{String(r.recipients)}</TD>
                      <TD>{String(r.template_key)}</TD>
                      <TD>{r.is_active ? "Yes" : "No"}</TD>
                    </TR>
                  ))}
                </TBody>
              </Table>
            </CardContent>
          </Card>
          </div>

          <aside
            className="space-y-4 xl:sticky xl:top-3"
            data-testid="tt-alerts-auto-timers"
          >
            <Card data-testid="tt-sync-auto">
              <CardHeader className="pb-2">
                <CardTitle>Auto biometric sync</CardTitle>
                <CardDescription>
                  Runs all the time on the server until you Stop. Survives browser close and API
                  restart.
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-wrap items-end gap-3">
                <Field label="Minutes" hint="Countdown, then sync punches from biometric.">
                  <Input
                    type="number"
                    min={1}
                    max={1440}
                    value={syncAutoMinutes}
                    onChange={(e) => setSyncAutoMinutes(Number(e.target.value) || 1)}
                    disabled={syncAutoRunning}
                    className="w-28"
                    data-testid="tt-sync-auto-minutes"
                  />
                </Field>
                <Button
                  variant="gradient"
                  onClick={startSyncAuto}
                  disabled={
                    syncAutoRunning ||
                    autoSyncControl.isPending ||
                    !isCompanyId(activeCompany)
                  }
                  data-testid="tt-sync-auto-start"
                >
                  <Play size={15} /> Start
                </Button>
                <Button
                  variant="outline"
                  onClick={stopSyncAuto}
                  disabled={!syncAutoRunning || autoSyncControl.isPending}
                  data-testid="tt-sync-auto-stop"
                >
                  <Square size={15} /> Stop
                </Button>
                {syncAutoRunning ? (
                  <div
                    className="flex min-w-[11rem] flex-col justify-end pb-1 text-sm font-semibold tabular-nums"
                    data-testid="tt-sync-auto-countdown"
                  >
                    <span className="text-xs font-normal text-[var(--color-muted-foreground)]">
                      Always on · next
                    </span>
                    <span>{formatAutoCountdown(syncAutoRemainingMs)}</span>
                  </div>
                ) : null}
              </CardContent>
            </Card>

            <Card data-testid="tt-wa-auto-send">
              <CardHeader className="pb-2">
                <CardTitle>Auto WhatsApp send</CardTitle>
                <CardDescription>
                  Own filters. Sends only inside Time start–Time stop windows, every N minutes.
                  Survives browser close and API restart until Stop. Uses today&apos;s date each
                  cycle (company timezone).
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-wrap items-end gap-3">
                <div className="grid w-full grid-cols-1 gap-2" data-testid="tt-wa-auto-filters">
                  <Field label="Company (auto)">
                    <MultiSelect
                      options={companyFilterOptions}
                      values={waAutoCompanyIds}
                      onChange={setWaAutoCompanyIds}
                      placeholder="All companies"
                      disabled={waAutoRunning}
                      data-testid="tt-wa-auto-company"
                    />
                  </Field>
                  <Field label="Sub section (auto)">
                    <MultiSelect
                      options={toMultiOptions(assignFilterOptions.subSections)}
                      values={waAutoSubSection}
                      onChange={setWaAutoSubSection}
                      placeholder="All sub sections"
                      disabled={waAutoRunning}
                      data-testid="tt-wa-auto-sub-section"
                    />
                  </Field>
                  <Field label="Department (auto)">
                    <MultiSelect
                      options={toMultiOptions(assignFilterOptions.departments)}
                      values={waAutoDepartment}
                      onChange={setWaAutoDepartment}
                      placeholder="All departments"
                      disabled={waAutoRunning}
                      data-testid="tt-wa-auto-department"
                    />
                  </Field>
                  <Field label="Emp department (auto)">
                    <MultiSelect
                      options={toMultiOptions(assignFilterOptions.empDepartments)}
                      values={waAutoEmpDepartment}
                      onChange={setWaAutoEmpDepartment}
                      placeholder="All emp departments"
                      disabled={waAutoRunning}
                      data-testid="tt-wa-auto-emp-department"
                    />
                  </Field>
                  <Field label="Employee (auto)" hint="Empty = all matching filters.">
                    <EmployeeCombobox
                      employees={waAutoFilterEmployees}
                      value={waAutoEmployeeId}
                      onChange={setWaAutoEmployeeId}
                      allowEmpty
                      emptyLabel={`All employees (${waAutoFilterEmployees.length})`}
                      placeholder="Search name or code…"
                      activeOnly={false}
                      labelMode="full"
                      disabled={waAutoRunning}
                      data-testid="tt-wa-auto-employee"
                    />
                  </Field>
                </div>
                <div
                  className="flex w-full flex-wrap gap-x-4 gap-y-2 text-sm"
                  data-testid="tt-wa-auto-reports"
                >
                  <span className="w-full text-xs font-medium text-[var(--color-muted-foreground)]">
                    Reports (auto only)
                  </span>
                  {(
                    [
                      ["late", "Late"],
                      ["absent", "Absent"],
                      ["present", "Present"],
                      ["full", "Full"],
                    ] as const
                  ).map(([key, label]) => (
                    <label key={key} className="inline-flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={waAutoReports[key]}
                        disabled={waAutoRunning}
                        onChange={(e) =>
                          setWaAutoReports((f) => ({ ...f, [key]: e.target.checked }))
                        }
                        data-testid={`tt-wa-auto-report-${key}`}
                      />
                      {label}
                    </label>
                  ))}
                </div>
                <div
                  className="flex w-full flex-wrap gap-x-4 gap-y-2 text-sm"
                  data-testid="tt-wa-auto-recipients"
                >
                  <span className="w-full text-xs font-medium text-[var(--color-muted-foreground)]">
                    Recipients (auto only)
                  </span>
                  {(
                    [
                      ["hr", "HR"],
                      ["managers", "Line manager"],
                      ["extra", "Extra fixed number"],
                      ["employees", "Employee from master"],
                    ] as const
                  ).map(([key, label]) => (
                    <label key={key} className="inline-flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={waAutoRecipients[key]}
                        disabled={waAutoRunning}
                        onChange={(e) =>
                          setWaAutoRecipients((f) => ({ ...f, [key]: e.target.checked }))
                        }
                        data-testid={`tt-wa-auto-recipient-${key}`}
                      />
                      {label}
                    </label>
                  ))}
                </div>
                <div
                  className="flex w-full flex-wrap items-center gap-3 text-sm"
                  data-testid="tt-wa-auto-send-by"
                >
                  <span className="text-xs font-medium text-[var(--color-muted-foreground)]">
                    Send by
                  </span>
                  {(
                    [
                      ["pdf", "PDF"],
                      ["chat", "Chat"],
                      ["chat_pdf", "Chat+PDF"],
                    ] as const
                  ).map(([value, label]) => (
                    <label key={value} className="inline-flex items-center gap-2">
                      <input
                        type="radio"
                        name="tt-wa-auto-send-by"
                        checked={waAutoSendBy === value}
                        disabled={waAutoRunning}
                        onChange={() => setWaAutoSendBy(value)}
                        data-testid={`tt-wa-auto-send-by-${value}`}
                      />
                      {label}
                    </label>
                  ))}
                </div>
                <div
                  className="flex w-full flex-wrap items-center gap-3 text-sm"
                  data-testid="tt-wa-auto-group-by"
                >
                  <span className="text-xs font-medium text-[var(--color-muted-foreground)]">
                    Group by
                  </span>
                  {(
                    [
                      ["subsection", "Sub section"],
                      ["company", "Company"],
                      ["reporting_manager", "Report manager"],
                      ["employee", "Employee"],
                    ] as const
                  ).map(([value, label]) => (
                    <label key={value} className="inline-flex items-center gap-2">
                      <input
                        type="radio"
                        name="tt-wa-auto-group-by"
                        checked={waAutoGroupBy === value}
                        disabled={waAutoRunning}
                        onChange={() => setWaAutoGroupBy(value)}
                        data-testid={`tt-wa-auto-group-by-${value}`}
                      />
                      {label}
                    </label>
                  ))}
                </div>
                <label className="inline-flex w-full items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={waAutoOnlyNew}
                    disabled={waAutoRunning}
                    onChange={(e) => setWaAutoOnlyNew(e.target.checked)}
                    data-testid="tt-wa-auto-only-new"
                  />
                  Only new (auto)
                </label>
                <div
                  className="grid w-full gap-2 rounded-md border border-[var(--color-border)] p-2"
                  data-testid="tt-wa-auto-windows"
                >
                  <div className="flex flex-wrap items-center gap-3 text-sm">
                    <span className="text-xs font-medium text-[var(--color-muted-foreground)]">
                      How many times (24h clock)
                    </span>
                    {(
                      [
                        [1, "1 time"],
                        [2, "2 times"],
                      ] as const
                    ).map(([n, label]) => (
                      <label key={n} className="inline-flex items-center gap-2">
                        <input
                          type="radio"
                          name="tt-wa-auto-window-count"
                          checked={waAutoWindowCount === n}
                          disabled={waAutoRunning}
                          onChange={() => setWaAutoWindowCount(n)}
                          data-testid={`tt-wa-auto-window-count-${n}`}
                        />
                        {label}
                      </label>
                    ))}
                  </div>
                  {waAutoWindows.slice(0, waAutoWindowCount).map((win, idx) => (
                    <div
                      key={idx}
                      className="flex flex-wrap items-end gap-2"
                      data-testid={`tt-wa-auto-window-${idx}`}
                    >
                      <Field label="Time start" hint="24h — hour 00–23">
                        <Time24Select
                          value={win.start}
                          disabled={waAutoRunning}
                          data-testid={`tt-wa-auto-window-${idx}-start`}
                          onChange={(hhmm) =>
                            setWaAutoWindows((prev) => {
                              const next: [WaAutoWindow, WaAutoWindow] = [
                                { ...prev[0] },
                                { ...prev[1] },
                              ];
                              next[idx] = { ...next[idx], start: hhmm };
                              return next;
                            })
                          }
                        />
                      </Field>
                      <Field label="Time stop" hint="24h — hour 00–23">
                        <Time24Select
                          value={win.stop}
                          disabled={waAutoRunning}
                          data-testid={`tt-wa-auto-window-${idx}-stop`}
                          onChange={(hhmm) =>
                            setWaAutoWindows((prev) => {
                              const next: [WaAutoWindow, WaAutoWindow] = [
                                { ...prev[0] },
                                { ...prev[1] },
                              ];
                              next[idx] = { ...next[idx], stop: hhmm };
                              return next;
                            })
                          }
                        />
                      </Field>
                      <Field label="Send every (minutes)">
                        <Input
                          type="number"
                          min={1}
                          max={1440}
                          value={win.minutes}
                          disabled={waAutoRunning}
                          onChange={(e) =>
                            setWaAutoWindows((prev) => {
                              const next: [WaAutoWindow, WaAutoWindow] = [
                                { ...prev[0] },
                                { ...prev[1] },
                              ];
                              next[idx] = {
                                ...next[idx],
                                minutes: Number(e.target.value) || 1,
                              };
                              return next;
                            })
                          }
                          className="w-28"
                          data-testid={`tt-wa-auto-window-${idx}-minutes`}
                        />
                      </Field>
                    </div>
                  ))}
                </div>
                <Button
                  variant="gradient"
                  onClick={startWaAutoSend}
                  disabled={
                    waAutoRunning ||
                    autoWaControl.isPending ||
                    autoJobs.isPending ||
                    !autoJobs.isSuccess ||
                    !isCompanyId(activeCompany) ||
                    selectedWaAutoReports(waAutoReports).length === 0 ||
                    selectedWaRecipients(waAutoRecipients).length === 0 ||
                    (waAutoRecipients.hr && !alertForm.hr_whatsapp.trim()) ||
                    (waAutoRecipients.extra && !alertForm.extra_whatsapp.trim())
                  }
                  data-testid="tt-wa-auto-start"
                >
                  <Play size={15} /> Start
                </Button>
                <Button
                  variant="outline"
                  onClick={stopWaAutoSend}
                  disabled={!waAutoRunning || autoWaControl.isPending}
                  data-testid="tt-wa-auto-stop"
                >
                  <Square size={15} /> Stop
                </Button>
                {waAutoRunning ? (
                  <div
                    className="flex min-w-[11rem] flex-col justify-end pb-1 text-sm font-semibold tabular-nums"
                    data-testid="tt-wa-auto-countdown"
                  >
                    <span className="text-xs font-normal text-[var(--color-muted-foreground)]">
                      {(autoJobs.data?.whatsapp?.windows?.length ?? 0) > 0
                        ? "Window · next"
                        : "Always on · next"}
                    </span>
                    <span>{formatAutoCountdown(waAutoRemainingMs)}</span>
                  </div>
                ) : null}
              </CardContent>
            </Card>
          </aside>
        </div>
      )}

      {tab === "logs" && (
        <div className="space-y-4">
          <Card>
            <CardHeader className="flex flex-row flex-wrap items-end justify-between gap-3">
              <div>
                <CardTitle>Sync log</CardTitle>
                <CardDescription>
                  Auto runs use trigger <code>schedule</code>; Sync now uses <code>manual</code>
                </CardDescription>
              </div>
              <div className="flex flex-wrap items-end gap-2">
                <Button
                  className="h-10"
                  variant="outline"
                  onClick={() => runSchedulerTick.mutate()}
                  disabled={runSchedulerTick.isPending}
                  data-testid="tt-logs-scheduler-tick"
                >
                  Run auto tick now
                </Button>
                <Button
                  className="h-10"
                  variant="outline"
                  onClick={() => processQueue.mutate()}
                  disabled={processQueue.isPending}
                  data-testid="tt-logs-process-wa"
                >
                  Process WA queue
                </Button>
              </div>
            </CardHeader>
            <CardContent className="p-0">
              {syncRuns.isPending ? (
                <TableSkeleton label={t("state.loading")} />
              ) : !(syncRuns.data?.length) ? (
                <EmptyState
                  title="No sync runs yet"
                  message="Use Sync now or wait for in-process auto sync (every 5 min)."
                />
              ) : (
                <Table cards>
                  <THead>
                    <TR>
                      <TH>Started</TH>
                      <TH>Trigger</TH>
                      <TH>Status</TH>
                      <TH>Fetched</TH>
                      <TH>Ins/Upd/Skip/Rej</TH>
                      <TH>Watermark</TH>
                      <TH>Error</TH>
                    </TR>
                  </THead>
                  <TBody>
                    {syncRuns.data.map((r) => (
                      <TR key={String(r.id)}>
                        <TD className="whitespace-nowrap">{fmtDateTime(r.started_at)}</TD>
                        <TD>{String(r.trigger)}</TD>
                        <TD>
                          <Badge>{String(r.status)}</Badge>
                        </TD>
                        <TD>{String(r.fetched)}</TD>
                        <TD>
                          {String(r.inserted)}/{String(r.updated)}/{String(r.skipped)}/{String(r.rejected)}
                        </TD>
                        <TD>
                          {String(r.watermark_before)}→{String(r.watermark_after)}
                        </TD>
                        <TD className="max-w-[220px] truncate text-xs">{String(r.error_message || "—")}</TD>
                      </TR>
                    ))}
                  </TBody>
                </Table>
              )}
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Alert log</CardTitle>
              <CardDescription>Escalation / Resolved messages (Evolution) with de-dupe status</CardDescription>
            </CardHeader>
            <CardContent className="p-0">
              {alertLogs.isPending ? (
                <TableSkeleton label={t("state.loading")} />
              ) : !(alertLogs.data?.length) ? (
                <EmptyState title="No alerts yet" message="Alerts enqueue after sync/recompute when rules fire." />
              ) : (
                <Table cards>
                  <THead>
                    <TR>
                      <TH>When</TH>
                      <TH>Type</TH>
                      <TH>Date</TH>
                      <TH>Recipient</TH>
                      <TH>Role</TH>
                      <TH>Status</TH>
                      <TH>Fallback</TH>
                    </TR>
                  </THead>
                  <TBody>
                    {alertLogs.data.map((r) => (
                      <TR key={String(r.id)}>
                        <TD className="whitespace-nowrap">{fmtDateTime(r.created_at)}</TD>
                        <TD>{String(r.alert_type)}</TD>
                        <TD className="whitespace-nowrap">{fmtDate(r.work_date)}</TD>
                        <TD>{String(r.recipient)}</TD>
                        <TD>{String(r.recipient_role)}</TD>
                        <TD>
                          <Badge>{String(r.status)}</Badge>
                        </TD>
                        <TD>{r.fallback_used ? "Yes" : "No"}</TD>
                      </TR>
                    ))}
                  </TBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </div>
      )}

      {tab === "calendar" && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm text-[var(--color-muted-foreground)]">
              HCM-style company calendar — Fridays (or your shift weekly offs) paint as Weekly Off;
              add holidays from Events.
            </p>
            <ExcelToolbar dataset="tt-calendar" />
          </div>
          {calendarMonth.isError ? (
            <ErrorState error={calendarMonth.error} />
          ) : (
            <CompanyCalendar
              board={calendarMonth.data}
              loading={calendarMonth.isPending}
              selectedDate={calForm.exception_date}
              onSelectDate={(iso) => setCalForm((f) => ({ ...f, exception_date: iso }))}
              onMonthChange={(y, m) => {
                setCalYear(y);
                setCalMonth(m);
              }}
              onAdd={(input) => {
                setCalForm((f) => ({ ...f, ...input }));
                addCalendar.mutate(input);
              }}
              onDelete={(id) => deleteCalendar.mutate(id)}
              adding={addCalendar.isPending}
            />
          )}
        </div>
      )}

      <Dialog
        open={showDeleteAll}
        onClose={() => setShowDeleteAll(false)}
        title="Delete shift assignments"
        description="Removes assignments for this company. Attendance days without a shift show no late or early times."
        footer={
          <Button
            variant="gradient"
            onClick={() => deleteAllAssignments.mutate()}
            disabled={deleteAllAssignments.isPending || deleteConfirm.trim().toUpperCase() !== "DELETE"}
            data-testid="tt-delete-all-confirm"
          >
            <Trash2 size={15} /> Delete
          </Button>
        }
      >
        <div className="space-y-3">
          <Field label="What to delete">
            <Select
              value={deleteScope}
              onChange={(e) => setDeleteScope(e.target.value as "route" | "all")}
              data-testid="tt-delete-all-scope"
            >
              <option value="route">Route shift days only ({routeDayCount})</option>
              <option value="all">All shift assignments ({empShifts.data?.length ?? 0})</option>
            </Select>
          </Field>
          <Field label="Type DELETE to confirm">
            <Input
              value={deleteConfirm}
              onChange={(e) => setDeleteConfirm(e.target.value)}
              placeholder="DELETE"
              data-testid="tt-delete-all-phrase"
            />
          </Field>
        </div>
      </Dialog>

      <Dialog
        open={showAssign}
        onClose={() => setShowAssign(false)}
        size="full"
        title="Assign shift"
        description="Big-screen multi-select — choose one shift, then tick many employees (Frappe HR / Talenta bulk pattern)."
        footer={
          <div className="flex w-full flex-wrap items-center justify-between gap-3">
            <span className="text-sm text-[var(--color-muted-foreground)]" data-testid="tt-assign-count">
              {assignForm.employee_ids.length} selected
            </span>
            <Button
              variant="gradient"
              onClick={() => assignShift.mutate()}
              disabled={
                assignShift.isPending ||
                !assignForm.employee_ids.length ||
                !assignForm.shift_id ||
                !assignForm.effective_from
              }
              data-testid="tt-assign-save"
            >
              <Save size={15} /> Save assignment
              {assignForm.employee_ids.length > 0 ? ` (${assignForm.employee_ids.length})` : ""}
            </Button>
          </div>
        }
      >
        <div className="space-y-4" data-testid="tt-assign-multi">
          <div className="grid gap-3 md:grid-cols-3">
            <Field label="Shift">
              <Select
                value={assignForm.shift_id}
                onChange={(e) => setAssignForm((f) => ({ ...f, shift_id: e.target.value }))}
                data-testid="tt-assign-shift"
              >
                <option value="">Select shift…</option>
                {activeShifts.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.code} — {s.name} ({s.start_time}–{s.end_time})
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Effective from">
              <Input
                type="date"
                value={assignForm.effective_from}
                onChange={(e) => setAssignForm((f) => ({ ...f, effective_from: e.target.value }))}
              />
            </Field>
            <Field label="Effective to (optional)">
              <Input
                type="date"
                value={assignForm.effective_to}
                onChange={(e) => setAssignForm((f) => ({ ...f, effective_to: e.target.value }))}
              />
            </Field>
          </div>

          <div className="grid min-h-[420px] gap-3 lg:grid-cols-2">
            <div className="flex flex-col rounded-[var(--radius-md)] border border-[var(--color-border)]">
              <div className="space-y-2 border-b border-[var(--color-border)] p-3">
                <div className="grid gap-2 sm:grid-cols-2">
                  <Input
                    value={empSearch}
                    onChange={(e) => setEmpSearch(e.target.value)}
                    placeholder="Filter by name or code…"
                    data-testid="tt-assign-search"
                  />
                  <MultiSelect
                    options={companyFilterOptions}
                    values={assignCompanyIds}
                    onChange={setAssignCompanyIds}
                    placeholder="All companies"
                    data-testid="tt-assign-company"
                  />
                  <MultiSelect
                    options={toMultiOptions(assignFilterOptions.departments)}
                    values={assignDept}
                    onChange={setAssignDept}
                    placeholder="All departments"
                    data-testid="tt-assign-dept"
                  />
                  <MultiSelect
                    options={toMultiOptions(assignFilterOptions.empDepartments)}
                    values={assignEmpDept}
                    onChange={setAssignEmpDept}
                    placeholder="All emp departments"
                    data-testid="tt-assign-emp-dept"
                  />
                  <MultiSelect
                    options={toMultiOptions(assignFilterOptions.subSections)}
                    values={assignSubSection}
                    onChange={setAssignSubSection}
                    placeholder="All sub sections"
                    data-testid="tt-assign-sub-section"
                  />
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button type="button" size="sm" variant="outline" onClick={selectAllFiltered}>
                    Select all filtered
                  </Button>
                  <Button type="button" size="sm" variant="outline" onClick={clearSelection}>
                    Clear
                  </Button>
                </div>
              </div>
              <div className="max-h-[52vh] flex-1 overflow-y-auto p-2">
                {employees.isPending ? (
                  <TableSkeleton label={t("state.loading")} />
                ) : !filteredEmployees.length ? (
                  <EmptyState title="No employees" message="Try another search or company." />
                ) : (
                  <ul className="space-y-0.5">
                    {filteredEmployees.map((e) => {
                      const checked = assignForm.employee_ids.includes(e.id);
                      return (
                        <li key={e.id}>
                          <label
                            className={`flex cursor-pointer items-center gap-3 rounded-[var(--radius-sm)] px-2 py-2 text-sm hover:bg-[var(--color-secondary)] ${
                              checked ? "bg-[var(--color-secondary)]" : ""
                            }`}
                          >
                            <input
                              type="checkbox"
                              className="h-4 w-4 accent-[var(--color-primary)]"
                              checked={checked}
                              onChange={() => toggleEmployee(e.id)}
                              data-testid={`tt-assign-emp-${e.code}`}
                            />
                            <span className="font-mono text-xs text-[var(--color-muted-foreground)]">
                              {e.code}
                            </span>
                            <span className="flex-1 font-medium">{e.full_name}</span>
                            <span className="max-w-[40%] truncate text-xs text-[var(--color-muted-foreground)]">
                              {[e.department, e.emp_department, e.sub_section].filter(Boolean).join(" · ") ||
                                "—"}
                            </span>
                          </label>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            </div>

            <div className="flex flex-col rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-muted)]/20">
              <div className="border-b border-[var(--color-border)] px-3 py-2 text-sm font-semibold">
                Selected employees ({selectedEmployees.length})
              </div>
              <div className="max-h-[52vh] flex-1 overflow-y-auto p-2">
                {!selectedEmployees.length ? (
                  <p className="p-3 text-sm text-[var(--color-muted-foreground)]">
                    Tick employees on the left. They appear here as a bulk preview before save.
                  </p>
                ) : (
                  <ul className="space-y-1">
                    {selectedEmployees.map((e) => (
                      <li
                        key={e.id}
                        className="flex items-center justify-between gap-2 rounded-[var(--radius-sm)] bg-white px-2 py-1.5 text-sm"
                      >
                        <span>
                          <span className="font-mono text-xs text-[var(--color-muted-foreground)]">
                            {e.code}
                          </span>{" "}
                          {e.full_name}
                        </span>
                        <Button type="button" size="sm" variant="outline" onClick={() => toggleEmployee(e.id)}>
                          Remove
                        </Button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          </div>
        </div>
      </Dialog>

      <Dialog
        open={showEditAssign}
        onClose={() => {
          setShowEditAssign(false);
          setEditingAssignment(null);
        }}
        size="wide"
        title="Edit shift assignment"
        description="Change shift or effective dates for this employee (Workday mass-change pattern — employee locked)."
        footer={
          <div className="flex w-full flex-wrap items-center justify-end gap-3">
            <Button
              variant="outline"
              onClick={() => {
                setShowEditAssign(false);
                setEditingAssignment(null);
              }}
            >
              Cancel
            </Button>
            <Button
              variant="gradient"
              onClick={() => updateAssignment.mutate()}
              disabled={
                updateAssignment.isPending ||
                !editAssignForm.shift_id ||
                !editAssignForm.effective_from
              }
              data-testid="tt-edit-assign-save"
            >
              <Save size={15} /> Save changes
            </Button>
          </div>
        }
      >
        <div className="grid gap-4 sm:grid-cols-2" data-testid="tt-edit-assign">
          <Field label="Employee">
            <Input
              readOnly
              value={
                editingAssignment
                  ? `${editingAssignment.employee_code} — ${editingAssignment.employee_name}`
                  : ""
              }
              className="bg-[var(--color-muted)]/40 font-medium"
              data-testid="tt-edit-assign-employee"
            />
          </Field>
          <Field label="Shift">
            <Select
              value={editAssignForm.shift_id}
              onChange={(e) => setEditAssignForm((f) => ({ ...f, shift_id: e.target.value }))}
              data-testid="tt-edit-assign-shift"
            >
              <option value="">Select shift…</option>
              {activeShifts.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.code} — {s.name} ({s.start_time}–{s.end_time})
                </option>
              ))}
              {editingAssignment &&
                !activeShifts.some((s) => s.id === editingAssignment.shift_id) && (
                  <option value={editingAssignment.shift_id}>
                    {editingAssignment.shift_code} — {editingAssignment.shift_name} (inactive)
                  </option>
                )}
            </Select>
          </Field>
          <Field label="Effective from">
            <Input
              type="date"
              value={editAssignForm.effective_from}
              onChange={(e) => setEditAssignForm((f) => ({ ...f, effective_from: e.target.value }))}
              data-testid="tt-edit-assign-from"
            />
          </Field>
          <Field label="Effective to (optional)">
            <Input
              type="date"
              value={editAssignForm.effective_to}
              onChange={(e) => setEditAssignForm((f) => ({ ...f, effective_to: e.target.value }))}
              data-testid="tt-edit-assign-to"
            />
          </Field>
        </div>
      </Dialog>
    </div>
  );
}

export default TimeTrackingPage;

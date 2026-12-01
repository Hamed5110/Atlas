"use client";

import { ChevronLeft, ChevronRight, Plus, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, Select } from "@/components/ui/input";
import { EmptyState } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";

export type CalException = {
  id: string;
  exception_date: string;
  exception_type: string;
  label: string;
};

export type CalDayEvent = {
  id: string | null;
  type: string;
  label: string;
  source: "shift" | "exception";
};

export type CalMonthBoard = {
  year: number;
  month: number;
  calendar_name: string;
  calendar_code: string;
  weekly_off_days: string[];
  days: Array<{
    date: string;
    day: number;
    weekday: string;
    events: CalDayEvent[];
  }>;
  exceptions: CalException[];
  presets: Array<{ type: string; label: string; color: string }>;
  shift_link?: {
    weekly_off_days: string[];
    calendar_name: string;
    assigned_employees: number;
    hint: string;
  };
};

export type CalEventInput = {
  exception_date: string;
  date_to?: string;
  exception_type: "holiday" | "weekly_off";
  label: string;
  color?: string;
};

const EVENT_COLORS = [
  "#0ea5e9",
  "#38bdf8",
  "#16a34a",
  "#eab308",
  "#ea580c",
  "#e11d48",
  "#ec4899",
  "#8b5cf6",
  "#171717",
];

const WEEK_HEADERS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTH_NAMES = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

function eventColor(type: string) {
  return type === "weekly_off" ? "#e11d48" : "#0ea5e9";
}

function buildGrid(year: number, month: number, days: CalMonthBoard["days"]) {
  const byDate = new Map(days.map((d) => [d.date, d]));
  const first = new Date(year, month - 1, 1);
  const startPad = first.getDay(); // Sun=0
  const lastDay = new Date(year, month, 0).getDate();
  const cells: Array<CalMonthBoard["days"][number] | null> = [];
  for (let i = 0; i < startPad; i++) cells.push(null);
  for (let d = 1; d <= lastDay; d++) {
    const iso = `${year}-${String(month).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
    cells.push(byDate.get(iso) ?? { date: iso, day: d, weekday: "", events: [] });
  }
  while (cells.length % 7 !== 0) cells.push(null);
  return cells;
}

export function CompanyCalendar({
  board,
  loading,
  selectedDate,
  rangeEnd,
  onSelectDate,
  onMonthChange,
  onAdd,
  onDelete,
  adding,
  mode = "admin",
}: {
  board: CalMonthBoard | undefined;
  loading?: boolean;
  selectedDate: string;
  /** Inclusive leave/range end — days between selectedDate and rangeEnd highlight. */
  rangeEnd?: string;
  onSelectDate: (iso: string) => void;
  onMonthChange: (year: number, month: number) => void;
  onAdd?: (input: CalEventInput) => void;
  onDelete?: (id: string) => void;
  adding?: boolean;
  /** admin = edit holidays; picker = ESS new-request leave calendar (read-only events). */
  mode?: "admin" | "picker";
}) {
  const isPicker = mode === "picker";
  const [draftType, setDraftType] = useState<"holiday" | "weekly_off">("holiday");
  const [draftLabel, setDraftLabel] = useState("");
  const [draftEnd, setDraftEnd] = useState("");
  const [draftColor, setDraftColor] = useState(EVENT_COLORS[0]);
  const [view, setView] = useState<"month" | "week">("month");

  const year = board?.year ?? new Date().getFullYear();
  const month = board?.month ?? new Date().getMonth() + 1;
  const todayIso = useMemo(() => new Date().toISOString().slice(0, 10), []);

  const grid = useMemo(
    () => (board ? buildGrid(board.year, board.month, board.days) : []),
    [board]
  );

  const weekCells = useMemo(() => {
    if (!board || view !== "week") return [];
    const anchor = selectedDate || todayIso;
    const idx = board.days.findIndex((d) => d.date === anchor);
    const focus = idx >= 0 ? board.days[idx] : board.days.find((d) => d.date === todayIso) ?? board.days[0];
    if (!focus) return [];
    const focusDate = new Date(`${focus.date}T12:00:00`);
    const sun = new Date(focusDate);
    sun.setDate(focusDate.getDate() - focusDate.getDay());
    return Array.from({ length: 7 }, (_, i) => {
      const d = new Date(sun);
      d.setDate(sun.getDate() + i);
      const iso = d.toISOString().slice(0, 10);
      return board.days.find((x) => x.date === iso) ?? null;
    });
  }, [board, selectedDate, todayIso, view]);

  const shiftPrev = () => {
    const m = month === 1 ? 12 : month - 1;
    const y = month === 1 ? year - 1 : year;
    onMonthChange(y, m);
  };
  const shiftNext = () => {
    const m = month === 12 ? 1 : month + 1;
    const y = month === 12 ? year + 1 : year;
    onMonthChange(y, m);
  };
  const goToday = () => {
    const now = new Date();
    onMonthChange(now.getFullYear(), now.getMonth() + 1);
    onSelectDate(todayIso);
  };

  const applyPreset = (preset: { type: string; label: string; color?: string }) => {
    setDraftType(preset.type === "weekly_off" ? "weekly_off" : "holiday");
    setDraftLabel(preset.label);
    if (preset.color) setDraftColor(preset.color);
    if (!draftEnd) setDraftEnd(selectedDate);
  };

  const submitAdd = () => {
    if (!selectedDate || !onAdd) return;
    const end = draftEnd.trim() || selectedDate;
    onAdd({
      exception_date: selectedDate,
      date_to: end < selectedDate ? selectedDate : end,
      exception_type: draftType,
      label: draftLabel.trim() || (draftType === "weekly_off" ? "Weekly Off" : "Holiday"),
      color: draftColor,
    });
  };

  const yearHolidays = (board?.exceptions ?? []).filter((e) => e.exception_type === "holiday");
  const yearOffs = (board?.exceptions ?? []).filter((e) => e.exception_type === "weekly_off");
  const rangeStart = selectedDate && rangeEnd && selectedDate > rangeEnd ? rangeEnd : selectedDate;
  const rangeStop = selectedDate && rangeEnd && selectedDate > rangeEnd ? selectedDate : rangeEnd;

  return (
    <div
      className={cn(
        "grid gap-4",
        isPicker ? "lg:grid-cols-1" : "lg:grid-cols-[20rem_minmax(0,1fr)]"
      )}
      data-testid="tt-company-calendar"
    >
      {!isPicker && (
      <Card className="h-fit">
        <CardHeader className="pb-2">
          <CardTitle className="text-base">Events</CardTitle>
          <CardDescription className="text-xs">
            New holiday: Title, Start date, End date. Weekly offs from shift assignments paint
            forever (no end).
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {board?.shift_link ? (
            <div
              className="rounded-[var(--radius-sm)] border border-[var(--color-border)] bg-[var(--color-muted)]/25 px-2.5 py-2 text-xs"
              data-testid="tt-cal-shift-link"
            >
              <p className="font-semibold">
                Linked shifts · {board.shift_link.calendar_name} ·{" "}
                {board.shift_link.assigned_employees} assigned
              </p>
              <p className="mt-1 text-[var(--color-muted-foreground)]">{board.shift_link.hint}</p>
            </div>
          ) : null}

          <ul className="space-y-1.5" data-testid="tt-cal-presets">
            {(board?.presets ?? []).map((p) => (
              <li key={`${p.type}-${p.label}`}>
                <button
                  type="button"
                  className="flex w-full items-center gap-2 rounded-[var(--radius-sm)] px-2 py-1.5 text-left text-sm hover:bg-[var(--color-muted)]/40"
                  onClick={() => applyPreset(p)}
                >
                  <span
                    className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-bold text-white"
                    style={{ background: p.color }}
                  >
                    {p.label.charAt(0)}
                  </span>
                  <span className="truncate">{p.label}</span>
                </button>
              </li>
            ))}
          </ul>

          <div className="space-y-2 border-t border-[var(--color-border)] pt-3">
            <Field label="Title">
              <Input
                value={draftLabel}
                onChange={(e) => setDraftLabel(e.target.value)}
                placeholder="National Day"
                data-testid="tt-cal-label"
              />
            </Field>
            <Field label="Color code">
              <div className="flex flex-wrap gap-1.5 pt-1" data-testid="tt-cal-colors">
                {EVENT_COLORS.map((c) => (
                  <button
                    key={c}
                    type="button"
                    aria-label={`Color ${c}`}
                    className={cn(
                      "h-6 w-6 rounded-full border-2",
                      draftColor === c ? "border-[var(--color-foreground)]" : "border-transparent"
                    )}
                    style={{ background: c }}
                    onClick={() => setDraftColor(c)}
                  />
                ))}
              </div>
            </Field>
            <Field label="Holiday type">
              <Select
                value={draftType}
                onChange={(e) => setDraftType(e.target.value as "holiday" | "weekly_off")}
                data-testid="tt-cal-type"
              >
                <option value="holiday">Holiday</option>
                <option value="weekly_off">Weekly off (one-off / range)</option>
              </Select>
            </Field>
            <Field label="Start date">
              <Input
                type="date"
                value={selectedDate}
                onChange={(e) => {
                  onSelectDate(e.target.value);
                  if (!draftEnd || draftEnd < e.target.value) setDraftEnd(e.target.value);
                }}
                data-testid="tt-cal-start"
              />
            </Field>
            <Field label="End date" hint="Inclusive — creates one Attendance day per date">
              <Input
                type="date"
                min={selectedDate || undefined}
                value={draftEnd || selectedDate}
                onChange={(e) => setDraftEnd(e.target.value)}
                data-testid="tt-cal-end"
              />
            </Field>
            <Button
              variant="gradient"
              className="w-full"
              onClick={submitAdd}
              disabled={adding || !selectedDate || !onAdd}
              data-testid="tt-cal-add"
            >
              <Plus size={15} /> Ok — add event
            </Button>
          </div>

          <div className="space-y-2 border-t border-[var(--color-border)] pt-3">
            <p className="text-xs font-semibold text-[var(--color-muted-foreground)]">
              {year} holidays ({yearHolidays.length})
            </p>
            {yearHolidays.length === 0 ? (
              <p className="text-xs text-[var(--color-muted-foreground)]">None yet.</p>
            ) : (
              <ul className="max-h-40 space-y-1 overflow-y-auto text-sm">
                {yearHolidays.map((e) => (
                  <li key={e.id} className="flex items-center justify-between gap-2">
                    <span className="truncate">
                      <span className="text-[var(--color-muted-foreground)]">{e.exception_date.slice(5)}</span>{" "}
                      {e.label || "Holiday"}
                    </span>
                    {onDelete ? (
                      <Button size="sm" variant="outline" onClick={() => onDelete(e.id)}>
                        <Trash2 size={12} />
                      </Button>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
            {yearOffs.length > 0 && (
              <>
                <p className="pt-2 text-xs font-semibold text-[var(--color-muted-foreground)]">
                  Extra weekly offs ({yearOffs.length})
                </p>
                <ul className="max-h-28 space-y-1 overflow-y-auto text-sm">
                  {yearOffs.map((e) => (
                    <li key={e.id} className="flex items-center justify-between gap-2">
                      <span className="truncate">
                        <span className="text-[var(--color-muted-foreground)]">{e.exception_date.slice(5)}</span>{" "}
                        {e.label || "Weekly Off"}
                      </span>
                      {onDelete ? (
                        <Button size="sm" variant="outline" onClick={() => onDelete(e.id)}>
                          <Trash2 size={12} />
                        </Button>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </>
            )}
          </div>
        </CardContent>
      </Card>
      )}

      <Card>
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3 pb-3">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <Badge data-testid="tt-cal-code">{board?.calendar_code ?? "…"}</Badge>
              <CardTitle className="text-base sm:text-lg" data-testid="tt-cal-name">
                {board?.calendar_name ?? "Company calendar"}
              </CardTitle>
            </div>
            <CardDescription className="text-xs">
              Weekly offs from assigned shifts: {(board?.weekly_off_days ?? []).join(", ") || "—"}.
              Holidays (Start→End) override those days in Attendance after recompute.
            </CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded-[var(--radius-md)] border border-[var(--color-border)] p-0.5">
              {(["week", "month"] as const).map((v) => (
                <button
                  key={v}
                  type="button"
                  className={cn(
                    "rounded-[var(--radius-sm)] px-2.5 py-1 text-xs font-medium capitalize",
                    view === v
                      ? "bg-[var(--color-primary)] text-[var(--color-primary-foreground)]"
                      : "text-[var(--color-muted-foreground)]"
                  )}
                  onClick={() => setView(v)}
                >
                  {v}
                </button>
              ))}
            </div>
            <Button variant="outline" size="sm" onClick={shiftPrev} data-testid="tt-cal-prev">
              <ChevronLeft size={15} />
            </Button>
            <Button variant="outline" size="sm" onClick={goToday} data-testid="tt-cal-today">
              Today
            </Button>
            <Button variant="outline" size="sm" onClick={shiftNext} data-testid="tt-cal-next">
              <ChevronRight size={15} />
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          <p className="mb-3 text-sm font-semibold">
            {MONTH_NAMES[month - 1]} {year}
          </p>
          {loading && !board ? (
            <EmptyState title="Loading calendar…" message="Reading shifts and exceptions." />
          ) : view === "week" ? (
            <div className="grid grid-cols-7 gap-1" data-testid="tt-cal-week">
              {WEEK_HEADERS.map((h) => (
                <div key={h} className="px-1 pb-1 text-center text-xs font-medium text-[var(--color-muted-foreground)]">
                  {h}
                </div>
              ))}
              {weekCells.map((cell, i) => (
                <DayCell
                  key={cell?.date ?? `w-${i}`}
                  cell={cell}
                  selected={cell?.date === selectedDate || cell?.date === rangeEnd}
                  inRange={Boolean(
                    cell && rangeStart && rangeStop && cell.date >= rangeStart && cell.date <= rangeStop
                  )}
                  today={cell?.date === todayIso}
                  onSelect={onSelectDate}
                  onDelete={isPicker ? undefined : onDelete}
                  compact={isPicker}
                />
              ))}
            </div>
          ) : (
            <div className="grid grid-cols-7 gap-1" data-testid="tt-cal-month">
              {WEEK_HEADERS.map((h) => (
                <div key={h} className="px-1 pb-1 text-center text-xs font-medium text-[var(--color-muted-foreground)]">
                  {h}
                </div>
              ))}
              {grid.map((cell, i) => (
                <DayCell
                  key={cell?.date ?? `pad-${i}`}
                  cell={cell}
                  selected={cell?.date === selectedDate || cell?.date === rangeEnd}
                  inRange={Boolean(
                    cell && rangeStart && rangeStop && cell.date >= rangeStart && cell.date <= rangeStop
                  )}
                  today={cell?.date === todayIso}
                  onSelect={onSelectDate}
                  onDelete={isPicker ? undefined : onDelete}
                  compact={isPicker}
                />
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function DayCell({
  cell,
  selected,
  inRange,
  today,
  onSelect,
  onDelete,
  compact,
}: {
  cell: CalMonthBoard["days"][number] | null;
  selected: boolean;
  inRange?: boolean;
  today: boolean;
  onSelect: (iso: string) => void;
  onDelete?: (id: string) => void;
  compact?: boolean;
}) {
  if (!cell) {
    return (
      <div
        className={cn(
          "rounded-[var(--radius-sm)] bg-[var(--color-muted)]/20",
          compact ? "min-h-[3.25rem]" : "min-h-[5.5rem]"
        )}
      />
    );
  }
  return (
    <button
      type="button"
      onClick={() => onSelect(cell.date)}
      className={cn(
        "flex flex-col gap-1 rounded-[var(--radius-sm)] border border-[var(--color-border)] p-1.5 text-left transition-colors hover:bg-[var(--color-muted)]/30",
        compact ? "min-h-[3.25rem]" : "min-h-[5.5rem]",
        selected && "border-[var(--color-primary)] ring-1 ring-[var(--color-primary)]",
        inRange && !selected && "bg-[var(--color-primary)]/10",
        today && "bg-[var(--color-primary)]/5"
      )}
      data-testid={`tt-cal-day-${cell.date}`}
    >
      <span className="text-xs font-semibold tabular-nums">{cell.day}</span>
      <div className="flex flex-1 flex-col gap-0.5">
        {cell.events.map((ev, idx) => (
          <span
            key={`${ev.type}-${ev.id ?? idx}`}
            className="group flex items-center justify-between gap-1 truncate rounded px-1 py-0.5 text-[10px] font-medium text-white"
            style={{ background: eventColor(ev.type) }}
            title={`${ev.label} (${ev.source})`}
          >
            <span className="truncate">{compact ? (ev.type === "weekly_off" ? "WO" : "H") : ev.label}</span>
            {ev.id && onDelete ? (
              <button
                type="button"
                className="hidden shrink-0 rounded bg-black/20 px-0.5 group-hover:inline"
                onClick={(e) => {
                  e.stopPropagation();
                  onDelete(ev.id!);
                }}
                aria-label={`Delete ${ev.label}`}
              >
                ×
              </button>
            ) : null}
          </span>
        ))}
      </div>
    </button>
  );
}

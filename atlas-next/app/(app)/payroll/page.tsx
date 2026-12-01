"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  Lock,
  Play,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Select } from "@/components/ui/input";
import { EmptyState, ErrorState, PageHeader } from "@/components/ui/primitives";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { toast } from "@/components/ui/toast";
import { api, download, errorMessage } from "@/lib/api";
import { useCompanies } from "@/lib/branding";
import { pickPrimaryCompanyId } from "@/lib/company";
import { cn } from "@/lib/utils";
import { isCompanyId } from "@/lib/tt-connection";

type Readiness = {
  ready: boolean;
  can_draft: boolean;
  blockers: Array<{ code: string; count: number; message: string }>;
  warnings: Array<{ code: string; count: number; message: string }>;
};

type PayrollRun = {
  id: string;
  period_code: string | null;
  status: string;
  employee_count: number;
  gross_total: number;
  deduction_total: number;
  net_total: number;
  employer_cost_total: number;
  created_at: string | null;
  approved_by: string | null;
};

type ControlCenter = {
  period: {
    id: string;
    period_code: string;
    date_from: string;
    date_to: string;
    status: string;
    country_code: string;
  };
  attendance: {
    worked: number;
    payable: number;
    lop: number;
    leave: number;
    employee_count: number;
    approved_ot_hours: number;
    calculated_ot_hours: number;
  };
  readiness: Readiness;
  employees: Array<{
    employee_code: string;
    employee_name: string;
    department: string;
    worked_days: number;
    payable_days: number;
    unpaid_leave_days: number;
    lop_days: number;
    approved_ot_hours: number;
    basic_salary: number;
    bank_iban: string;
  }>;
  runs: PayrollRun[];
  periods: Array<{ id: string; period_code: string; status: string }>;
};

type DraftResult = {
  run: PayrollRun;
  payslips: Array<{
    employee_code: string;
    employee_name: string;
    gross: number;
    deductions: number;
    net: number;
    ot_hours: number;
    lop_days: number;
  }>;
  readiness: Readiness;
};

function money(n: number) {
  return n.toLocaleString(undefined, { minimumFractionDigits: 3, maximumFractionDigits: 3 });
}

export default function PayrollPage() {
  const companies = useCompanies();
  const qc = useQueryClient();
  const now = new Date();
  const [companyId, setCompanyId] = useState("");
  const [year, setYear] = useState(now.getFullYear());
  const [month, setMonth] = useState(now.getMonth() + 1);
  const [force, setForce] = useState(false);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const active = companyId || pickPrimaryCompanyId(companies.data);

  const center = useQuery({
    queryKey: ["payroll-cc", active, year, month],
    enabled: isCompanyId(active),
    queryFn: () =>
      api<ControlCenter>(
        `/payroll/control-center?company_id=${active}&year=${year}&month=${month}`
      ),
  });

  const draft = useMutation({
    mutationFn: (periodId: string) =>
      api<DraftResult>(`/payroll/runs/draft`, {
        method: "POST",
        body: { company_id: active, period_id: periodId, force },
      }),
    onSuccess: (data) => {
      setActiveRunId(data.run.id);
      toast.success(`Draft run ready — ${data.payslips.length} payslips`);
      void qc.invalidateQueries({ queryKey: ["payroll-cc"] });
    },
    onError: (e) => toast.error("Draft failed", errorMessage(e)),
  });

  const approve = useMutation({
    mutationFn: (runId: string) =>
      api(`/payroll/runs/${runId}/approve?company_id=${active}`, { method: "POST" }),
    onSuccess: () => {
      toast.success("Payroll run approved");
      void qc.invalidateQueries({ queryKey: ["payroll-cc"] });
    },
    onError: (e) => toast.error("Approve failed", errorMessage(e)),
  });

  const post = useMutation({
    mutationFn: (runId: string) =>
      api(`/payroll/runs/${runId}/post?company_id=${active}`, { method: "POST" }),
    onSuccess: () => {
      toast.success("Payroll posted — bank & SIO available");
      void qc.invalidateQueries({ queryKey: ["payroll-cc"] });
    },
    onError: (e) => toast.error("Post failed", errorMessage(e)),
  });

  const runDetail = useQuery({
    queryKey: ["payroll-run", active, activeRunId],
    enabled: isCompanyId(active) && !!activeRunId,
    queryFn: () =>
      api<{ run: PayrollRun; payslips: DraftResult["payslips"] }>(
        `/payroll/runs/${activeRunId}?company_id=${active}`
      ),
  });

  const latestRun = useMemo(() => {
    const runs = center.data?.runs ?? [];
    if (activeRunId) return runs.find((r) => r.id === activeRunId) ?? runs[0];
    return runs.find((r) => r.status !== "cancelled") ?? runs[0];
  }, [center.data?.runs, activeRunId]);

  const exportLegacy = async () => {
    try {
      await download(`/hrms/payroll-export?company_id=${active}&format=xlsx`, "payroll-master.xlsx");
      toast.success("Master salary export downloaded");
    } catch (e) {
      toast.error("Export failed", errorMessage(e));
    }
  };

  const exportBank = async () => {
    if (!latestRun) return;
    try {
      await download(
        `/payroll/runs/${latestRun.id}/bank-file?company_id=${active}&format=csv`,
        `bank-${center.data?.period.period_code ?? "run"}.csv`
      );
      toast.success("Bank file downloaded");
    } catch (e) {
      toast.error("Bank file failed", errorMessage(e));
    }
  };

  const readiness = center.data?.readiness;
  const att = center.data?.attendance;

  return (
    <div data-testid="payroll-page" className="space-y-6">
      <PageHeader
        title="Payroll Control Center"
        subtitle="Attendance-driven pay run — review readiness, draft, approve, then bank & SIO"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Select value={isCompanyId(active) ? active : ""} onChange={(e) => setCompanyId(e.target.value)}>
              {(companies.data ?? []).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name || c.code}
                </option>
              ))}
            </Select>
            <Select value={String(month)} onChange={(e) => setMonth(Number(e.target.value))}>
              {Array.from({ length: 12 }, (_, i) => (
                <option key={i + 1} value={i + 1}>
                  {new Date(2000, i, 1).toLocaleString(undefined, { month: "short" })}
                </option>
              ))}
            </Select>
            <Select value={String(year)} onChange={(e) => setYear(Number(e.target.value))}>
              {[year - 1, year, year + 1].map((y) => (
                <option key={y} value={y}>
                  {y}
                </option>
              ))}
            </Select>
            <Button
              variant="outline"
              onClick={() => void center.refetch()}
              disabled={!isCompanyId(active)}
            >
              <RefreshCw size={15} /> Refresh
            </Button>
          </div>
        }
      />

      {center.isError ? <ErrorState error={center.error} /> : null}

      {center.data ? (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Tile
              label="Period"
              value={center.data.period.period_code}
              hint={`${center.data.period.date_from} → ${center.data.period.date_to} · ${center.data.period.status}`}
            />
            <Tile
              label="Payable days"
              value={String(att?.payable ?? "—")}
              hint={`${att?.employee_count ?? 0} employees · LOP ${att?.lop ?? 0}`}
            />
            <Tile
              label="Approved OT"
              value={`${att?.approved_ot_hours ?? 0}h`}
              hint={`Calculated ${att?.calculated_ot_hours ?? 0}h (info only)`}
            />
            <Tile
              label="Readiness"
              value={readiness?.ready ? "Ready" : "Blocked"}
              hint={
                readiness?.ready
                  ? `${readiness.warnings.length} warning(s)`
                  : `${readiness?.blockers.length ?? 0} blocker(s)`
              }
              tone={readiness?.ready ? "ok" : "bad"}
            />
          </div>

          <div className="grid gap-4 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <CardHeader>
                <CardTitle>Pre-payroll checks</CardTitle>
                <CardDescription>
                  SAP-style gate — draft is blocked until exceptions and missing punches are cleared
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                {(readiness?.blockers ?? []).length === 0 && (readiness?.warnings ?? []).length === 0 ? (
                  <div className="flex items-center gap-2 text-sm text-emerald-700 dark:text-emerald-400">
                    <CheckCircle2 size={16} /> Period is clear for calculation
                  </div>
                ) : null}
                {(readiness?.blockers ?? []).map((b) => (
                  <div
                    key={b.code}
                    className="flex items-start gap-2 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm dark:border-red-900 dark:bg-red-950/40"
                  >
                    <Lock size={16} className="mt-0.5 shrink-0 text-red-600" />
                    <span>
                      <strong>{b.count}</strong> — {b.message}
                    </span>
                  </div>
                ))}
                {(readiness?.warnings ?? []).map((w) => (
                  <div
                    key={w.code}
                    className="flex items-start gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm dark:border-amber-900 dark:bg-amber-950/40"
                  >
                    <AlertTriangle size={16} className="mt-0.5 shrink-0 text-amber-600" />
                    <span>
                      <strong>{w.count}</strong> — {w.message}
                    </span>
                  </div>
                ))}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Run actions</CardTitle>
                <CardDescription>Draft → Review → Approve → Post</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={force}
                    onChange={(e) => setForce(e.target.checked)}
                  />
                  Force draft despite blockers
                </label>
                <Button
                  variant="gradient"
                  className="w-full"
                  disabled={!center.data.period.id || draft.isPending}
                  onClick={() => draft.mutate(center.data!.period.id)}
                >
                  <Play size={15} /> Calculate draft
                </Button>
                <Button
                  className="w-full"
                  disabled={!latestRun || latestRun.status === "approved" || latestRun.status === "posted"}
                  onClick={() => latestRun && approve.mutate(latestRun.id)}
                >
                  <ShieldCheck size={15} /> Approve run
                </Button>
                <Button
                  variant="outline"
                  className="w-full"
                  disabled={!latestRun || latestRun.status !== "approved"}
                  onClick={() => latestRun && post.mutate(latestRun.id)}
                >
                  Post (lock period)
                </Button>
                <div className="flex gap-2">
                  <Button variant="outline" className="flex-1" onClick={exportBank} disabled={!latestRun}>
                    <Download size={15} /> Bank
                  </Button>
                  <Button variant="outline" className="flex-1" onClick={exportLegacy}>
                    <Download size={15} /> Master
                  </Button>
                </div>
                {latestRun ? (
                  <p className="text-xs text-[var(--color-muted-foreground)]">
                    Latest: {latestRun.status} · net {money(latestRun.net_total)} ·{" "}
                    {latestRun.employee_count} slips
                  </p>
                ) : null}
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader>
              <CardTitle>Attendance inputs</CardTitle>
              <CardDescription>
                Payable days, LOP, and approved OT feeding this period — calculated OT is informational
              </CardDescription>
            </CardHeader>
            <CardContent className="p-0">
              {!center.data.employees.length ? (
                <EmptyState
                  title="No attendance in period"
                  message="Sync biometric punches and recompute days for this month first."
                />
              ) : (
                <Table stickyFirst>
                  <THead>
                    <TR>
                      <TH>Code</TH>
                      <TH>Name</TH>
                      <TH>Dept</TH>
                      <TH className="text-end">Worked</TH>
                      <TH className="text-end">Payable</TH>
                      <TH className="text-end">LOP</TH>
                      <TH className="text-end">OT hrs</TH>
                      <TH className="text-end">Basic</TH>
                      <TH>IBAN</TH>
                    </TR>
                  </THead>
                  <TBody>
                    {center.data.employees.slice(0, 200).map((e) => (
                      <TR key={e.employee_code}>
                        <TD>{e.employee_code}</TD>
                        <TD>{e.employee_name}</TD>
                        <TD>{e.department || "—"}</TD>
                        <TD className="text-end tabular-nums">{e.worked_days}</TD>
                        <TD className="text-end tabular-nums">{e.payable_days}</TD>
                        <TD className="text-end tabular-nums">{e.lop_days + e.unpaid_leave_days}</TD>
                        <TD className="text-end tabular-nums">{e.approved_ot_hours}</TD>
                        <TD className="text-end tabular-nums">{money(e.basic_salary)}</TD>
                        <TD className="font-mono text-xs">{e.bank_iban || "—"}</TD>
                      </TR>
                    ))}
                  </TBody>
                </Table>
              )}
            </CardContent>
          </Card>

          {(runDetail.data?.payslips?.length || draft.data?.payslips?.length) ? (
            <Card>
              <CardHeader>
                <CardTitle>Payslip preview</CardTitle>
                <CardDescription>Gross / deductions / net from Bahrain structure</CardDescription>
              </CardHeader>
              <CardContent className="p-0">
                <Table stickyFirst>
                  <THead>
                    <TR>
                      <TH>Code</TH>
                      <TH>Name</TH>
                      <TH className="text-end">Gross</TH>
                      <TH className="text-end">Deductions</TH>
                      <TH className="text-end">Net</TH>
                      <TH className="text-end">OT</TH>
                      <TH className="text-end">LOP</TH>
                    </TR>
                  </THead>
                  <TBody>
                    {(runDetail.data?.payslips ?? draft.data?.payslips ?? []).map((p) => (
                      <TR key={p.employee_code}>
                        <TD>{p.employee_code}</TD>
                        <TD>{p.employee_name}</TD>
                        <TD className="text-end tabular-nums">{money(p.gross)}</TD>
                        <TD className="text-end tabular-nums">{money(p.deductions)}</TD>
                        <TD className="text-end tabular-nums font-medium">{money(p.net)}</TD>
                        <TD className="text-end tabular-nums">{p.ot_hours}</TD>
                        <TD className="text-end tabular-nums">{p.lop_days}</TD>
                      </TR>
                    ))}
                  </TBody>
                </Table>
              </CardContent>
            </Card>
          ) : null}
        </>
      ) : null}
    </div>
  );
}

function Tile({
  label,
  value,
  hint,
  tone,
}: {
  label: string;
  value: string;
  hint?: string;
  tone?: "ok" | "bad";
}) {
  return (
    <div
      className={cn(
        "rounded-lg border border-[var(--color-border)] bg-[var(--color-card)] px-4 py-3",
        tone === "ok" && "border-emerald-300/60",
        tone === "bad" && "border-red-300/60"
      )}
    >
      <div className="text-xs font-medium uppercase tracking-wide text-[var(--color-muted-foreground)]">
        {label}
      </div>
      <div className="mt-1 text-xl font-semibold tabular-nums">{value}</div>
      {hint ? <div className="mt-0.5 text-xs text-[var(--color-muted-foreground)]">{hint}</div> : null}
    </div>
  );
}

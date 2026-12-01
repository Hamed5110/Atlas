"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmployeeCombobox } from "@/components/employee-combobox";
import { Field, Input, Select, Textarea } from "@/components/ui/input";
import { EmptyState, ErrorState } from "@/components/ui/primitives";
import { TableSkeleton } from "@/components/ui/skeleton";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { toast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useAuth, hasRole } from "@/lib/auth";
import { useEmployeesMaster } from "@/lib/employees-master";
import { fmtDate } from "@/lib/format";

type CorrectionRow = {
  id: string;
  employee_id: string;
  employee_code: string;
  employee_name: string;
  work_date: string;
  kind: string;
  payload: Record<string, unknown>;
  reason: string;
  status: string;
  requester: string;
};

type ExceptionRow = {
  id: string;
  employee_code: string;
  employee_name: string;
  work_date: string;
  code: string;
  severity: string;
  message: string;
  status: string;
};

type OtRow = {
  id: string;
  employee_id: string;
  employee_code: string;
  employee_name: string;
  work_date: string;
  calculated_minutes: number;
  requested_minutes: number;
  approved_minutes: number;
  reason: string;
  status: string;
};

function minsLabel(m: number) {
  const h = Math.floor(m / 60);
  const mm = m % 60;
  return h > 0 ? `${h}h ${mm}m` : `${mm}m`;
}

function todayIso() {
  return new Date().toISOString().slice(0, 10);
}

export function WorkplacePanel({ companyId }: { companyId: string }) {
  const qc = useQueryClient();
  const me = useAuth((s) => s.me);
  const canApprove = hasRole(me, "admin", "hr", "manager", "system_admin", "hr_manager");
  const canPickEmployee = canApprove || hasRole(me, "auditor");
  const myEmployeeId = me?.employee_id ?? "";

  const [corrForm, setCorrForm] = useState({
    employee_id: myEmployeeId,
    work_date: todayIso(),
    kind: "add_punch" as "add_punch" | "edit_punch" | "delete_punch",
    event_time: "08:00",
    direction: "IN" as "IN" | "OUT",
    punch_id: "",
    reason: "",
  });
  const [otForm, setOtForm] = useState({
    employee_id: myEmployeeId,
    work_date: todayIso(),
    requested_minutes: "60",
    reason: "",
  });

  const employees = useEmployeesMaster({
    companyId: companyId || null,
    enabled: !!companyId && canPickEmployee,
    activeOnly: true,
  });

  const corrections = useQuery({
    queryKey: ["tt-corrections", companyId],
    enabled: !!companyId,
    queryFn: () =>
      api<{ rows: CorrectionRow[] }>(
        `/time-tracking/corrections?company_id=${companyId}&status=pending`
      ),
  });

  const exceptions = useQuery({
    queryKey: ["tt-exceptions", companyId],
    enabled: !!companyId,
    queryFn: () =>
      api<{ rows: ExceptionRow[] }>(
        `/time-tracking/exceptions?company_id=${companyId}&status=open`
      ),
  });

  const otRequests = useQuery({
    queryKey: ["tt-ot-requests", companyId],
    enabled: !!companyId,
    queryFn: () =>
      api<{ rows: OtRow[] }>(
        `/time-tracking/overtime-requests?company_id=${companyId}&status=pending`
      ),
  });

  const submitCorrection = useMutation({
    mutationFn: () => {
      const employeeId = canPickEmployee ? corrForm.employee_id : myEmployeeId;
      if (!employeeId) throw new Error("Link an employee profile to submit corrections.");
      const payload: Record<string, unknown> = {};
      if (corrForm.kind === "add_punch" || corrForm.kind === "edit_punch") {
        payload.event_time = `${corrForm.work_date}T${corrForm.event_time}:00`;
        payload.direction = corrForm.direction;
      }
      if (corrForm.kind === "edit_punch" || corrForm.kind === "delete_punch") {
        payload.punch_id = corrForm.punch_id;
      }
      return api("/time-tracking/corrections", {
        method: "POST",
        body: {
          company_id: companyId,
          employee_id: employeeId,
          work_date: corrForm.work_date,
          kind: corrForm.kind,
          payload,
          reason: corrForm.reason,
        },
      });
    },
    onSuccess: () => {
      toast.success("Punch correction submitted");
      setCorrForm((f) => ({ ...f, reason: "", punch_id: "" }));
      qc.invalidateQueries({ queryKey: ["tt-corrections", companyId] });
      qc.invalidateQueries({ queryKey: ["tt-health"] });
    },
    onError: (e) => toast.error("Correction failed", errorMessage(e)),
  });

  const decideCorrection = useMutation({
    mutationFn: ({ id, decision }: { id: string; decision: "approve" | "reject" }) =>
      api(`/time-tracking/corrections/${id}/decide?company_id=${companyId}`, {
        method: "POST",
        body: { decision },
      }),
    onSuccess: () => {
      toast.success("Correction decided");
      qc.invalidateQueries({ queryKey: ["tt-corrections", companyId] });
      qc.invalidateQueries({ queryKey: ["tt-exceptions", companyId] });
      qc.invalidateQueries({ queryKey: ["tt-days"] });
      qc.invalidateQueries({ queryKey: ["tt-health"] });
    },
    onError: (e) => toast.error("Decision failed", errorMessage(e)),
  });

  const markDone = useMutation({
    mutationFn: (id: string) =>
      api(`/time-tracking/exceptions/${id}/done?company_id=${companyId}`, { method: "POST" }),
    onSuccess: () => {
      toast.success("Exception closed");
      qc.invalidateQueries({ queryKey: ["tt-exceptions", companyId] });
      qc.invalidateQueries({ queryKey: ["tt-health"] });
    },
    onError: (e) => toast.error("Close failed", errorMessage(e)),
  });

  const submitOt = useMutation({
    mutationFn: () => {
      const employeeId = canPickEmployee ? otForm.employee_id : myEmployeeId;
      if (!employeeId) throw new Error("Link an employee profile to claim overtime.");
      return api("/time-tracking/overtime-requests", {
        method: "POST",
        body: {
          company_id: companyId,
          employee_id: employeeId,
          work_date: otForm.work_date,
          requested_minutes: Number(otForm.requested_minutes) || 0,
          reason: otForm.reason,
        },
      });
    },
    onSuccess: () => {
      toast.success("Overtime request submitted");
      setOtForm((f) => ({ ...f, reason: "" }));
      qc.invalidateQueries({ queryKey: ["tt-ot-requests", companyId] });
      qc.invalidateQueries({ queryKey: ["tt-health"] });
    },
    onError: (e) => toast.error("OT request failed", errorMessage(e)),
  });

  const decideOt = useMutation({
    mutationFn: ({ id, decision }: { id: string; decision: "approve" | "reject" }) =>
      api(`/time-tracking/overtime-requests/${id}/decide?company_id=${companyId}`, {
        method: "POST",
        body: { decision },
      }),
    onSuccess: () => {
      toast.success("Overtime decided");
      qc.invalidateQueries({ queryKey: ["tt-ot-requests", companyId] });
      qc.invalidateQueries({ queryKey: ["tt-days"] });
      qc.invalidateQueries({ queryKey: ["tt-health"] });
    },
    onError: (e) => toast.error("OT decision failed", errorMessage(e)),
  });

  const anyError = corrections.error || exceptions.error || otRequests.error;

  return (
    <div className="space-y-4" data-testid="tt-workplace">
      {anyError && <ErrorState error={anyError} />}

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Missed punch / correction</CardTitle>
            <CardDescription>
              ESS submits → manager/HR approves → punches recompute (ZenHR / FlexPEO pattern)
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {canPickEmployee && (
              <Field label="Employee" hint="People master — search name or code">
                <EmployeeCombobox
                  employees={employees.data ?? []}
                  value={corrForm.employee_id}
                  onChange={(id) => setCorrForm((f) => ({ ...f, employee_id: id }))}
                  allowEmpty
                  emptyLabel="Select employee…"
                  placeholder="Search name or code…"
                  activeOnly={false}
                  data-testid="tt-corr-employee"
                />
              </Field>
            )}
            <div className="grid grid-cols-2 gap-2">
              <Field label="Work date">
                <Input
                  type="date"
                  value={corrForm.work_date}
                  onChange={(e) => setCorrForm((f) => ({ ...f, work_date: e.target.value }))}
                />
              </Field>
              <Field label="Kind">
                <Select
                  value={corrForm.kind}
                  onChange={(e) =>
                    setCorrForm((f) => ({
                      ...f,
                      kind: e.target.value as typeof f.kind,
                    }))
                  }
                >
                  <option value="add_punch">Add missed punch</option>
                  <option value="edit_punch">Edit punch</option>
                  <option value="delete_punch">Delete punch</option>
                </Select>
              </Field>
            </div>
            {(corrForm.kind === "add_punch" || corrForm.kind === "edit_punch") && (
              <div className="grid grid-cols-2 gap-2">
                <Field label="Time">
                  <Input
                    type="time"
                    value={corrForm.event_time}
                    onChange={(e) => setCorrForm((f) => ({ ...f, event_time: e.target.value }))}
                  />
                </Field>
                <Field label="Direction">
                  <Select
                    value={corrForm.direction}
                    onChange={(e) =>
                      setCorrForm((f) => ({ ...f, direction: e.target.value as "IN" | "OUT" }))
                    }
                  >
                    <option value="IN">IN</option>
                    <option value="OUT">OUT</option>
                  </Select>
                </Field>
              </div>
            )}
            {(corrForm.kind === "edit_punch" || corrForm.kind === "delete_punch") && (
              <Field label="Punch id">
                <Input
                  value={corrForm.punch_id}
                  onChange={(e) => setCorrForm((f) => ({ ...f, punch_id: e.target.value }))}
                  placeholder="Existing punch UUID"
                />
              </Field>
            )}
            <Field label="Reason">
              <Textarea
                value={corrForm.reason}
                onChange={(e) => setCorrForm((f) => ({ ...f, reason: e.target.value }))}
                rows={2}
                data-testid="tt-corr-reason"
              />
            </Field>
            <Button
              onClick={() => submitCorrection.mutate()}
              disabled={submitCorrection.isPending || corrForm.reason.trim().length < 3}
              data-testid="tt-corr-submit"
            >
              Submit correction
            </Button>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Overtime claim</CardTitle>
            <CardDescription>
              Calculated OT is informational; payable OT needs manager/HR approval
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {canPickEmployee && (
              <Field label="Employee" hint="People master — search name or code">
                <EmployeeCombobox
                  employees={employees.data ?? []}
                  value={otForm.employee_id}
                  onChange={(id) => setOtForm((f) => ({ ...f, employee_id: id }))}
                  allowEmpty
                  emptyLabel="Select employee…"
                  placeholder="Search name or code…"
                  activeOnly={false}
                  data-testid="tt-ot-employee"
                />
              </Field>
            )}
            <div className="grid grid-cols-2 gap-2">
              <Field label="Work date">
                <Input
                  type="date"
                  value={otForm.work_date}
                  onChange={(e) => setOtForm((f) => ({ ...f, work_date: e.target.value }))}
                />
              </Field>
              <Field label="Minutes">
                <Input
                  type="number"
                  min={1}
                  max={1440}
                  value={otForm.requested_minutes}
                  onChange={(e) => setOtForm((f) => ({ ...f, requested_minutes: e.target.value }))}
                />
              </Field>
            </div>
            <Field label="Reason">
              <Textarea
                value={otForm.reason}
                onChange={(e) => setOtForm((f) => ({ ...f, reason: e.target.value }))}
                rows={2}
              />
            </Field>
            <Button
              onClick={() => submitOt.mutate()}
              disabled={submitOt.isPending || otForm.reason.trim().length < 3}
              data-testid="tt-ot-submit"
            >
              Submit OT request
            </Button>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Pending punch corrections</CardTitle>
          <CardDescription>{corrections.data?.rows?.length ?? 0} waiting</CardDescription>
        </CardHeader>
        <CardContent>
          {corrections.isLoading ? (
            <TableSkeleton rows={3} columns={5} />
          ) : !corrections.data?.rows?.length ? (
            <EmptyState title="No pending corrections" message="Inbox is clear." />
          ) : (
            <Table>
              <THead>
                <TR>
                  <TH>Employee</TH>
                  <TH>Date</TH>
                  <TH>Kind</TH>
                  <TH>Reason</TH>
                  {canApprove && <TH />}
                </TR>
              </THead>
              <TBody>
                {corrections.data.rows.map((r) => (
                  <TR key={r.id}>
                    <TD>
                      {r.employee_name}{" "}
                      <span className="text-[var(--color-muted-foreground)]">({r.employee_code})</span>
                    </TD>
                    <TD className="font-mono text-xs">{fmtDate(r.work_date)}</TD>
                    <TD>
                      <Badge>{r.kind}</Badge>
                    </TD>
                    <TD className="max-w-[16rem] truncate text-sm">{r.reason}</TD>
                    {canApprove && (
                      <TD className="space-x-2 whitespace-nowrap">
                        <Button
                          size="sm"
                          onClick={() => decideCorrection.mutate({ id: r.id, decision: "approve" })}
                        >
                          Approve
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => decideCorrection.mutate({ id: r.id, decision: "reject" })}
                        >
                          Reject
                        </Button>
                      </TD>
                    )}
                  </TR>
                ))}
              </TBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Pending overtime</CardTitle>
          <CardDescription>{otRequests.data?.rows?.length ?? 0} waiting</CardDescription>
        </CardHeader>
        <CardContent>
          {otRequests.isLoading ? (
            <TableSkeleton rows={3} columns={5} />
          ) : !otRequests.data?.rows?.length ? (
            <EmptyState title="No pending OT" message="No overtime claims awaiting decision." />
          ) : (
            <Table>
              <THead>
                <TR>
                  <TH>Employee</TH>
                  <TH>Date</TH>
                  <TH>Calc</TH>
                  <TH>Requested</TH>
                  <TH>Reason</TH>
                  {canApprove && <TH />}
                </TR>
              </THead>
              <TBody>
                {otRequests.data.rows.map((r) => (
                  <TR key={r.id}>
                    <TD>
                      {r.employee_name}{" "}
                      <span className="text-[var(--color-muted-foreground)]">({r.employee_code})</span>
                    </TD>
                    <TD className="font-mono text-xs">{fmtDate(r.work_date)}</TD>
                    <TD>{minsLabel(r.calculated_minutes)}</TD>
                    <TD>{minsLabel(r.requested_minutes)}</TD>
                    <TD className="max-w-[14rem] truncate text-sm">{r.reason}</TD>
                    {canApprove && (
                      <TD className="space-x-2 whitespace-nowrap">
                        <Button size="sm" onClick={() => decideOt.mutate({ id: r.id, decision: "approve" })}>
                          Approve
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => decideOt.mutate({ id: r.id, decision: "reject" })}
                        >
                          Reject
                        </Button>
                      </TD>
                    )}
                  </TR>
                ))}
              </TBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Open exceptions</CardTitle>
          <CardDescription>
            Missing IN/OUT, late, unauthorized absence — from daily recompute
          </CardDescription>
        </CardHeader>
        <CardContent>
          {exceptions.isLoading ? (
            <TableSkeleton rows={3} columns={5} />
          ) : !exceptions.data?.rows?.length ? (
            <EmptyState title="No open exceptions" message="Attendance evaluation is clean." />
          ) : (
            <Table>
              <THead>
                <TR>
                  <TH>Employee</TH>
                  <TH>Date</TH>
                  <TH>Code</TH>
                  <TH>Message</TH>
                  {canApprove && <TH />}
                </TR>
              </THead>
              <TBody>
                {exceptions.data.rows.map((r) => (
                  <TR key={r.id}>
                    <TD>
                      {r.employee_name}{" "}
                      <span className="text-[var(--color-muted-foreground)]">({r.employee_code})</span>
                    </TD>
                    <TD className="font-mono text-xs">{fmtDate(r.work_date)}</TD>
                    <TD>
                      <Badge variant={r.severity === "error" ? "destructive" : "secondary"}>
                        {r.code}
                      </Badge>
                    </TD>
                    <TD className="max-w-[18rem] truncate text-sm">{r.message}</TD>
                    {canApprove && (
                      <TD>
                        <Button size="sm" variant="outline" onClick={() => markDone.mutate(r.id)}>
                          Done
                        </Button>
                      </TD>
                    )}
                  </TR>
                ))}
              </TBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

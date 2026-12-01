"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmployeeCombobox } from "@/components/employee-combobox";
import { Field, Input, Select } from "@/components/ui/input";
import { EmptyState, ErrorState, PageHeader } from "@/components/ui/primitives";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { toast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useCompanies } from "@/lib/branding";
import { pickPrimaryCompanyId } from "@/lib/company";
import { useEmployeesMaster } from "@/lib/employees-master";
import { isCompanyId } from "@/lib/tt-connection";

type LeaveType = { id: string; code: string; name: string; paid: boolean; annual_days: number };
type LeaveReq = {
  id: string;
  employee_id: string;
  leave_type_id: string;
  date_from: string;
  date_to: string;
  days: number;
  status: string;
  reason: string;
};
type WhosOut = {
  as_of: string;
  people: Array<{
    employee_id: string;
    employee_code: string;
    employee_name: string;
    date_from: string;
    date_to: string;
    leave_type: string;
  }>;
};

export default function LeavePage() {
  const companies = useCompanies();
  const qc = useQueryClient();
  const [companyId, setCompanyId] = useState("");
  const active = companyId || pickPrimaryCompanyId(companies.data);
  const [typeForm, setTypeForm] = useState({ code: "ANNUAL", name: "Annual leave", annual_days: "30" });
  const [reqForm, setReqForm] = useState({
    employee_id: "",
    leave_type_id: "",
    date_from: "",
    date_to: "",
    reason: "",
  });

  const types = useQuery({
    queryKey: ["hrms-leave-types", active],
    enabled: isCompanyId(active),
    queryFn: () => api<LeaveType[]>(`/hrms/leave-types?company_id=${active}`),
  });
  const requests = useQuery({
    queryKey: ["hrms-leave-requests", active],
    enabled: isCompanyId(active),
    queryFn: () => api<LeaveReq[]>(`/hrms/leave-requests?company_id=${active}`),
  });
  const whosOut = useQuery({
    queryKey: ["hrms-whos-out", active],
    enabled: isCompanyId(active),
    queryFn: () => api<WhosOut>(`/hrms/whos-out?company_id=${active}`),
  });
  const employees = useEmployeesMaster({
    companyId: isCompanyId(active) ? active : null,
    enabled: isCompanyId(active),
    activeOnly: true,
  });

  const seedType = useMutation({
    mutationFn: () =>
      api("/hrms/leave-types", {
        method: "POST",
        body: {
          company_id: active,
          code: typeForm.code,
          name: typeForm.name,
          paid: true,
          annual_days: Number(typeForm.annual_days) || 0,
        },
      }),
    onSuccess: () => {
      toast.success("Leave type saved");
      qc.invalidateQueries({ queryKey: ["hrms-leave-types"] });
    },
    onError: (e) => toast.error("Failed", errorMessage(e)),
  });

  const submitReq = useMutation({
    mutationFn: () =>
      api("/hrms/leave-requests", {
        method: "POST",
        body: {
          company_id: active,
          employee_id: reqForm.employee_id,
          leave_type_id: reqForm.leave_type_id,
          date_from: reqForm.date_from,
          date_to: reqForm.date_to,
          reason: reqForm.reason,
        },
      }),
    onSuccess: () => {
      toast.success("Leave request submitted");
      qc.invalidateQueries({ queryKey: ["hrms-leave-requests"] });
    },
    onError: (e) => toast.error("Failed", errorMessage(e)),
  });

  const decide = useMutation({
    mutationFn: ({ id, decision }: { id: string; decision: "approve" | "reject" }) =>
      api(`/hrms/leave-requests/${id}/decide`, { method: "POST", body: { decision } }),
    onSuccess: () => {
      toast.success("Decision saved");
      qc.invalidateQueries({ queryKey: ["hrms-leave-requests"] });
      qc.invalidateQueries({ queryKey: ["hrms-whos-out"] });
    },
    onError: (e) => toast.error("Failed", errorMessage(e)),
  });

  return (
    <div data-testid="leave-page">
      <PageHeader
        title="Leave"
        subtitle="Balances, requests, Who’s Out — BambooHR Time Off pattern"
        actions={
          <Select value={isCompanyId(active) ? active : ""} onChange={(e) => setCompanyId(e.target.value)}>
            {(companies.data ?? []).map((c) => (
              <option key={c.id} value={c.id}>
                {c.name || c.code}
              </option>
            ))}
          </Select>
        }
      />

      {(types.isError || requests.isError) && <ErrorState error={types.error || requests.error} />}

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Who’s Out</CardTitle>
            <CardDescription>{whosOut.data?.as_of ?? "Today"}</CardDescription>
          </CardHeader>
          <CardContent>
            {!whosOut.data?.people?.length ? (
              <EmptyState title="Nobody out" message="Approved leave covering today." />
            ) : (
              <ul className="space-y-2">
                {whosOut.data.people.map((p) => (
                  <li key={`${p.employee_id}-${p.date_from}`} className="flex justify-between text-sm">
                    <span>
                      {p.employee_name} ({p.employee_code})
                    </span>
                    <Badge>{p.leave_type || "Leave"}</Badge>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Leave types</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="grid grid-cols-3 gap-2">
              <Field label="Code">
                <Input value={typeForm.code} onChange={(e) => setTypeForm((f) => ({ ...f, code: e.target.value }))} />
              </Field>
              <Field label="Name">
                <Input value={typeForm.name} onChange={(e) => setTypeForm((f) => ({ ...f, name: e.target.value }))} />
              </Field>
              <Field label="Days/yr">
                <Input
                  value={typeForm.annual_days}
                  onChange={(e) => setTypeForm((f) => ({ ...f, annual_days: e.target.value }))}
                />
              </Field>
            </div>
            <Button variant="outline" onClick={() => seedType.mutate()}>
              Save type
            </Button>
            <div className="flex flex-wrap gap-2">
              {(types.data ?? []).map((t) => (
                <Badge key={t.id}>
                  {t.code}: {t.annual_days}d
                </Badge>
              ))}
            </div>
          </CardContent>
        </Card>
      </div>

      <Card className="mt-4">
        <CardHeader>
          <CardTitle>New leave request</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <Field label="Employee" hint="People master — type to search name or code">
            <EmployeeCombobox
              employees={employees.data ?? []}
              value={reqForm.employee_id}
              onChange={(id) => setReqForm((f) => ({ ...f, employee_id: id }))}
              allowEmpty
              emptyLabel="Select employee…"
              placeholder="Search name or code…"
              activeOnly={false}
              data-testid="leave-employee"
            />
          </Field>
          <Field label="Leave type">
            <Select
              value={reqForm.leave_type_id}
              onChange={(e) => setReqForm((f) => ({ ...f, leave_type_id: e.target.value }))}
            >
              <option value="">Select…</option>
              {(types.data ?? []).map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="From">
            <Input type="date" value={reqForm.date_from} onChange={(e) => setReqForm((f) => ({ ...f, date_from: e.target.value }))} />
          </Field>
          <Field label="To">
            <Input type="date" value={reqForm.date_to} onChange={(e) => setReqForm((f) => ({ ...f, date_to: e.target.value }))} />
          </Field>
          <Field label="Reason" className="sm:col-span-2">
            <Input value={reqForm.reason} onChange={(e) => setReqForm((f) => ({ ...f, reason: e.target.value }))} />
          </Field>
          <div className="flex items-end">
            <Button
              variant="gradient"
              onClick={() => submitReq.mutate()}
              disabled={!reqForm.employee_id || !reqForm.leave_type_id || !reqForm.date_from || !reqForm.date_to}
            >
              Submit
            </Button>
          </div>
        </CardContent>
      </Card>

      <Card className="mt-4">
        <CardHeader>
          <CardTitle>Requests</CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <THead>
              <TR>
                <TH>From</TH>
                <TH>To</TH>
                <TH>Days</TH>
                <TH>Status</TH>
                <TH />
              </TR>
            </THead>
            <TBody>
              {(requests.data ?? []).map((r) => (
                <TR key={r.id}>
                  <TD>{r.date_from}</TD>
                  <TD>{r.date_to}</TD>
                  <TD>{r.days}</TD>
                  <TD>
                    <Badge>{r.status}</Badge>
                  </TD>
                  <TD className="text-right">
                    {r.status === "pending" ? (
                      <div className="flex justify-end gap-1">
                        <Button size="sm" onClick={() => decide.mutate({ id: r.id, decision: "approve" })}>
                          Approve
                        </Button>
                        <Button size="sm" variant="outline" onClick={() => decide.mutate({ id: r.id, decision: "reject" })}>
                          Reject
                        </Button>
                      </div>
                    ) : null}
                  </TD>
                </TR>
              ))}
            </TBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}

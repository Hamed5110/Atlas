"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Select } from "@/components/ui/input";
import { EmptyState, ErrorState, PageHeader } from "@/components/ui/primitives";
import { toast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useCompanies } from "@/lib/branding";
import { pickPrimaryCompanyId } from "@/lib/company";
import { isCompanyId } from "@/lib/tt-connection";

type Inbox = {
  leave: Array<{
    id: string;
    employee_id: string;
    employee_code?: string;
    employee_name?: string;
    date_from: string;
    date_to: string;
    days: number;
    reason: string;
    status: string;
  }>;
  resignations: Array<{
    id: string;
    employee_id: string;
    employee_code?: string;
    employee_name?: string;
    last_working_day: string;
    reason: string;
    status: string;
  }>;
};

export default function MssPage() {
  const companies = useCompanies();
  const qc = useQueryClient();
  const [companyId, setCompanyId] = useState("");
  const active = companyId || pickPrimaryCompanyId(companies.data);

  const inbox = useQuery({
    queryKey: ["hrms-mss", active],
    enabled: isCompanyId(active),
    queryFn: () => api<Inbox>(`/hrms/mss-inbox?company_id=${active}`),
  });

  const leaveDecide = useMutation({
    mutationFn: ({ id, decision }: { id: string; decision: "approve" | "reject" }) =>
      api(`/hrms/leave-requests/${id}/decide`, { method: "POST", body: { decision } }),
    onSuccess: () => {
      toast.success("Leave updated");
      qc.invalidateQueries({ queryKey: ["hrms-mss"] });
    },
    onError: (e) => toast.error("Failed", errorMessage(e)),
  });

  const resignDecide = useMutation({
    mutationFn: ({ id, decision }: { id: string; decision: string }) =>
      api(`/hrms/resignations/${id}/decide`, { method: "POST", body: { decision } }),
    onSuccess: () => {
      toast.success("Resignation updated");
      qc.invalidateQueries({ queryKey: ["hrms-mss"] });
    },
    onError: (e) => toast.error("Failed", errorMessage(e)),
  });

  return (
    <div data-testid="mss-page">
      <PageHeader
        title="Manager inbox"
        subtitle="MSS — leave, resignations, one place to decide"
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

      {inbox.isError ? <ErrorState error={inbox.error} /> : null}

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Leave requests</CardTitle>
            <CardDescription>{inbox.data?.leave?.length ?? 0} pending</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {!inbox.data?.leave?.length ? (
              <EmptyState title="Inbox clear" message="No pending leave." />
            ) : (
              inbox.data.leave.map((r) => (
                <div
                  key={r.id}
                  className="rounded-[var(--radius-sm)] border border-[var(--color-border)] p-3 text-sm"
                >
                  <div className="flex justify-between gap-2">
                    <span>
                      {(r.employee_name || r.employee_code || "Employee") +
                        ` · ${r.date_from} → ${r.date_to} (${r.days}d)`}
                    </span>
                    <Badge>{r.status}</Badge>
                  </div>
                  {r.reason ? <p className="mt-1 text-[var(--color-muted-foreground)]">{r.reason}</p> : null}
                  <div className="mt-2 flex gap-2">
                    <Button size="sm" onClick={() => leaveDecide.mutate({ id: r.id, decision: "approve" })}>
                      Approve
                    </Button>
                    <Button size="sm" variant="outline" onClick={() => leaveDecide.mutate({ id: r.id, decision: "reject" })}>
                      Reject
                    </Button>
                  </div>
                </div>
              ))
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Resignations</CardTitle>
            <CardDescription>{inbox.data?.resignations?.length ?? 0} open</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {!inbox.data?.resignations?.length ? (
              <EmptyState title="No resignations" message="Exit workflow items appear here." />
            ) : (
              inbox.data.resignations.map((r) => (
                <div
                  key={r.id}
                  className="rounded-[var(--radius-sm)] border border-[var(--color-border)] p-3 text-sm"
                >
                  <div className="flex justify-between gap-2">
                    <span>
                      {(r.employee_name || r.employee_code || "Employee") +
                        ` · last day ${r.last_working_day}`}
                    </span>
                    <Badge>{r.status}</Badge>
                  </div>
                  {r.reason ? <p className="mt-1 text-[var(--color-muted-foreground)]">{r.reason}</p> : null}
                  <div className="mt-2 flex flex-wrap gap-2">
                    {r.status === "pending_manager" ? (
                      <>
                        <Button size="sm" onClick={() => resignDecide.mutate({ id: r.id, decision: "manager_approved" })}>
                          Manager OK
                        </Button>
                        <Button size="sm" variant="outline" onClick={() => resignDecide.mutate({ id: r.id, decision: "rejected" })}>
                          Reject
                        </Button>
                      </>
                    ) : null}
                    {r.status === "pending_hr" ? (
                      <Button size="sm" onClick={() => resignDecide.mutate({ id: r.id, decision: "hr_completed" })}>
                        HR complete & deactivate
                      </Button>
                    ) : null}
                  </div>
                </div>
              ))
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

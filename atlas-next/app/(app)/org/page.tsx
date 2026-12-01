"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, Select } from "@/components/ui/input";
import { EmptyState, ErrorState, PageHeader } from "@/components/ui/primitives";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { toast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useCompanies } from "@/lib/branding";
import { pickPrimaryCompanyId } from "@/lib/company";
import { isCompanyId } from "@/lib/tt-connection";

type OrgChart = {
  units: Array<{ id: string; code: string; name: string; parent_id: string | null }>;
  positions: Array<{ id: string; code: string; title: string; org_unit_id: string | null }>;
  employees: Array<{
    id: string;
    code: string;
    full_name: string;
    position_id: string | null;
    reporting_officer_id: string | null;
    designation: string;
    department: string;
  }>;
};

export default function OrgPage() {
  const companies = useCompanies();
  const qc = useQueryClient();
  const [companyId, setCompanyId] = useState("");
  const active = companyId || pickPrimaryCompanyId(companies.data);
  const [unitForm, setUnitForm] = useState({ code: "", name: "" });
  const [posForm, setPosForm] = useState({ code: "", title: "", org_unit_id: "" });

  const chart = useQuery({
    queryKey: ["hrms-org-chart", active],
    enabled: isCompanyId(active),
    queryFn: () => api<OrgChart>(`/hrms/org-chart?company_id=${active}`),
  });

  const addUnit = useMutation({
    mutationFn: () =>
      api("/hrms/org-units", {
        method: "POST",
        body: { company_id: active, code: unitForm.code, name: unitForm.name },
      }),
    onSuccess: () => {
      toast.success("Org unit created");
      setUnitForm({ code: "", name: "" });
      qc.invalidateQueries({ queryKey: ["hrms-org-chart"] });
    },
    onError: (e) => toast.error("Failed", errorMessage(e)),
  });

  const addPos = useMutation({
    mutationFn: () =>
      api("/hrms/positions", {
        method: "POST",
        body: {
          company_id: active,
          code: posForm.code,
          title: posForm.title,
          org_unit_id: posForm.org_unit_id || null,
        },
      }),
    onSuccess: () => {
      toast.success("Position created");
      setPosForm({ code: "", title: "", org_unit_id: "" });
      qc.invalidateQueries({ queryKey: ["hrms-org-chart"] });
    },
    onError: (e) => toast.error("Failed", errorMessage(e)),
  });

  return (
    <div data-testid="org-page">
      <PageHeader
        title="Organization"
        subtitle="SAP OM-lite — units, positions, reporting tree"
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

      {chart.isError ? <ErrorState error={chart.error} /> : null}

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Org units</CardTitle>
            <CardDescription>Faculties / departments (PPOCE-style)</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="grid grid-cols-2 gap-2">
              <Field label="Code">
                <Input value={unitForm.code} onChange={(e) => setUnitForm((f) => ({ ...f, code: e.target.value }))} />
              </Field>
              <Field label="Name">
                <Input value={unitForm.name} onChange={(e) => setUnitForm((f) => ({ ...f, name: e.target.value }))} />
              </Field>
            </div>
            <Button variant="gradient" onClick={() => addUnit.mutate()} disabled={!unitForm.code || !unitForm.name}>
              <Plus size={15} /> Add unit
            </Button>
            <Table>
              <THead>
                <TR>
                  <TH>Code</TH>
                  <TH>Name</TH>
                </TR>
              </THead>
              <TBody>
                {(chart.data?.units ?? []).map((u) => (
                  <TR key={u.id}>
                    <TD>{u.code}</TD>
                    <TD>{u.name}</TD>
                  </TR>
                ))}
              </TBody>
            </Table>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Positions</CardTitle>
            <CardDescription>Job titles under a unit</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="grid grid-cols-2 gap-2">
              <Field label="Code">
                <Input value={posForm.code} onChange={(e) => setPosForm((f) => ({ ...f, code: e.target.value }))} />
              </Field>
              <Field label="Title">
                <Input value={posForm.title} onChange={(e) => setPosForm((f) => ({ ...f, title: e.target.value }))} />
              </Field>
              <Field label="Org unit" className="col-span-2">
                <Select
                  value={posForm.org_unit_id}
                  onChange={(e) => setPosForm((f) => ({ ...f, org_unit_id: e.target.value }))}
                >
                  <option value="">—</option>
                  {(chart.data?.units ?? []).map((u) => (
                    <option key={u.id} value={u.id}>
                      {u.code} — {u.name}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
            <Button variant="gradient" onClick={() => addPos.mutate()} disabled={!posForm.code || !posForm.title}>
              <Plus size={15} /> Add position
            </Button>
            <Table>
              <THead>
                <TR>
                  <TH>Code</TH>
                  <TH>Title</TH>
                </TR>
              </THead>
              <TBody>
                {(chart.data?.positions ?? []).map((p) => (
                  <TR key={p.id}>
                    <TD>{p.code}</TD>
                    <TD>{p.title}</TD>
                  </TR>
                ))}
              </TBody>
            </Table>
          </CardContent>
        </Card>
      </div>

      <Card className="mt-4">
        <CardHeader>
          <CardTitle>People (reporting)</CardTitle>
          <CardDescription>Active employees — Reporting-to from Employee Master</CardDescription>
        </CardHeader>
        <CardContent className="p-0">
          {!chart.data?.employees?.length ? (
            <EmptyState title="No employees" message="Add people in Employee Master." />
          ) : (
            <Table stickyFirst>
              <THead>
                <TR>
                  <TH>Code</TH>
                  <TH>Name</TH>
                  <TH>Department</TH>
                  <TH>Designation</TH>
                  <TH>Reports to</TH>
                </TR>
              </THead>
              <TBody>
                {chart.data.employees.map((e) => (
                  <TR key={e.id}>
                    <TD>{e.code}</TD>
                    <TD>{e.full_name}</TD>
                    <TD>{e.department || "—"}</TD>
                    <TD>{e.designation || "—"}</TD>
                    <TD className="font-mono text-xs">{e.reporting_officer_id || "—"}</TD>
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

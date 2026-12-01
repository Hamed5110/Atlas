"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { EmployeeCombobox } from "@/components/employee-combobox";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, Select } from "@/components/ui/input";
import { PageHeader } from "@/components/ui/primitives";
import { toast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useCompanies } from "@/lib/branding";
import { pickPrimaryCompanyId } from "@/lib/company";
import { useEmployeesMaster } from "@/lib/employees-master";
import { isCompanyId } from "@/lib/tt-connection";

export default function ExitPage() {
  const companies = useCompanies();
  const qc = useQueryClient();
  const [companyId, setCompanyId] = useState("");
  const active = companyId || pickPrimaryCompanyId(companies.data);
  const [form, setForm] = useState({ employee_id: "", last_working_day: "", reason: "" });

  const employees = useEmployeesMaster({
    companyId: isCompanyId(active) ? active : null,
    enabled: isCompanyId(active),
    activeOnly: true,
  });

  const submit = useMutation({
    mutationFn: () =>
      api("/hrms/resignations", {
        method: "POST",
        body: {
          company_id: active,
          employee_id: form.employee_id,
          last_working_day: form.last_working_day,
          reason: form.reason,
        },
      }),
    onSuccess: () => {
      toast.success("Resignation submitted — manager inbox");
      setForm({ employee_id: "", last_working_day: "", reason: "" });
      qc.invalidateQueries({ queryKey: ["hrms-mss"] });
    },
    onError: (e) => toast.error("Failed", errorMessage(e)),
  });

  return (
    <div data-testid="exit-page">
      <PageHeader
        title="Exit / Resignation"
        subtitle="Request → Manager → HR → deactivate"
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

      <Card className="max-w-xl">
        <CardHeader>
          <CardTitle>Submit resignation</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <Field label="Employee" hint="People master — type to search name or code">
            <EmployeeCombobox
              employees={employees.data ?? []}
              value={form.employee_id}
              onChange={(id) => setForm((f) => ({ ...f, employee_id: id }))}
              allowEmpty
              emptyLabel="Select employee…"
              placeholder="Search name or code…"
              activeOnly={false}
              data-testid="exit-employee"
            />
          </Field>
          <Field label="Last working day">
            <Input
              type="date"
              value={form.last_working_day}
              onChange={(e) => setForm((f) => ({ ...f, last_working_day: e.target.value }))}
            />
          </Field>
          <Field label="Reason">
            <Input value={form.reason} onChange={(e) => setForm((f) => ({ ...f, reason: e.target.value }))} />
          </Field>
          <Button
            variant="gradient"
            onClick={() => submit.mutate()}
            disabled={!form.employee_id || !form.last_working_day}
          >
            Submit
          </Button>
        </CardContent>
      </Card>
    </div>
  );
}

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

type Job = { id: string; title: string; department: string; status: string };
type Candidate = {
  id: string;
  job_id: string;
  full_name: string;
  email: string;
  phone: string;
  stage: string;
};
type Cycle = { id: string; name: string; cycle_year: number; status: string };
type Appraisal = {
  id: string;
  cycle_id: string;
  employee_id: string;
  goals: string;
  self_rating: number | null;
  manager_rating: number | null;
  status: string;
};
type OnboardingTask = { id: string; title: string; is_done: boolean; sort_order: number };

const STAGES = ["applied", "screen", "interview", "offer", "hired", "rejected"] as const;

export default function TalentPage() {
  const companies = useCompanies();
  const qc = useQueryClient();
  const [companyId, setCompanyId] = useState("");
  const active = companyId || pickPrimaryCompanyId(companies.data);
  const [tab, setTab] = useState<"recruit" | "onboard" | "appraise">("recruit");
  const [jobForm, setJobForm] = useState({ title: "", department: "" });
  const [candForm, setCandForm] = useState({ job_id: "", full_name: "", email: "", phone: "" });
  const [onboardEmp, setOnboardEmp] = useState("");
  const [cycleForm, setCycleForm] = useState({ name: "", cycle_year: String(new Date().getFullYear()) });
  const [appraisalForm, setAppraisalForm] = useState({
    cycle_id: "",
    employee_id: "",
    goals: "",
    self_rating: "3",
  });

  const jobs = useQuery({
    queryKey: ["hrms-jobs", active],
    enabled: isCompanyId(active),
    queryFn: () => api<Job[]>(`/hrms/jobs?company_id=${active}`),
  });
  const candidates = useQuery({
    queryKey: ["hrms-candidates", active],
    enabled: isCompanyId(active),
    queryFn: () => api<Candidate[]>(`/hrms/candidates?company_id=${active}`),
  });
  const cycles = useQuery({
    queryKey: ["hrms-cycles", active],
    enabled: isCompanyId(active),
    queryFn: () => api<Cycle[]>(`/hrms/appraisal-cycles?company_id=${active}`),
  });
  const appraisals = useQuery({
    queryKey: ["hrms-appraisals", active],
    enabled: isCompanyId(active),
    queryFn: () => api<Appraisal[]>(`/hrms/appraisals?company_id=${active}`),
  });
  const employees = useEmployeesMaster({
    companyId: isCompanyId(active) ? active : null,
    enabled: isCompanyId(active),
    activeOnly: true,
  });
  const onboarding = useQuery({
    queryKey: ["hrms-onboarding", onboardEmp],
    enabled: Boolean(onboardEmp),
    queryFn: () => api<OnboardingTask[]>(`/hrms/onboarding/${onboardEmp}`),
  });

  const addJob = useMutation({
    mutationFn: () =>
      api("/hrms/jobs", {
        method: "POST",
        body: { company_id: active, title: jobForm.title, department: jobForm.department },
      }),
    onSuccess: () => {
      toast.success("Job posted");
      setJobForm({ title: "", department: "" });
      qc.invalidateQueries({ queryKey: ["hrms-jobs"] });
    },
    onError: (e) => toast.error("Failed", errorMessage(e)),
  });

  const addCand = useMutation({
    mutationFn: () =>
      api("/hrms/candidates", {
        method: "POST",
        body: {
          job_id: candForm.job_id,
          full_name: candForm.full_name,
          email: candForm.email,
          phone: candForm.phone,
        },
      }),
    onSuccess: () => {
      toast.success("Candidate added");
      setCandForm({ job_id: "", full_name: "", email: "", phone: "" });
      qc.invalidateQueries({ queryKey: ["hrms-candidates"] });
    },
    onError: (e) => toast.error("Failed", errorMessage(e)),
  });

  const stageCand = useMutation({
    mutationFn: ({ id, stage }: { id: string; stage: string }) =>
      api(`/hrms/candidates/${id}/stage`, { method: "POST", body: { stage } }),
    onSuccess: () => {
      toast.success("Stage updated");
      qc.invalidateQueries({ queryKey: ["hrms-candidates"] });
    },
    onError: (e) => toast.error("Failed", errorMessage(e)),
  });

  const toggleTask = useMutation({
    mutationFn: (taskId: string) => api(`/hrms/onboarding/${taskId}/toggle`, { method: "POST", body: {} }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["hrms-onboarding"] }),
    onError: (e) => toast.error("Failed", errorMessage(e)),
  });

  const addCycle = useMutation({
    mutationFn: () =>
      api("/hrms/appraisal-cycles", {
        method: "POST",
        body: {
          company_id: active,
          name: cycleForm.name,
          cycle_year: Number(cycleForm.cycle_year) || new Date().getFullYear(),
        },
      }),
    onSuccess: () => {
      toast.success("Cycle created");
      setCycleForm({ name: "", cycle_year: String(new Date().getFullYear()) });
      qc.invalidateQueries({ queryKey: ["hrms-cycles"] });
    },
    onError: (e) => toast.error("Failed", errorMessage(e)),
  });

  const addAppraisal = useMutation({
    mutationFn: () =>
      api("/hrms/appraisals", {
        method: "POST",
        body: {
          cycle_id: appraisalForm.cycle_id,
          employee_id: appraisalForm.employee_id,
          goals: appraisalForm.goals,
          self_rating: Number(appraisalForm.self_rating) || null,
          status: "draft",
        },
      }),
    onSuccess: () => {
      toast.success("Appraisal saved");
      qc.invalidateQueries({ queryKey: ["hrms-appraisals"] });
    },
    onError: (e) => toast.error("Failed", errorMessage(e)),
  });

  const empList = Array.isArray(employees.data) ? employees.data : [];

  return (
    <div data-testid="talent-page">
      <PageHeader
        title="Talent"
        subtitle="Recruitment pipeline · onboarding checklist · simple appraisals"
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

      <div className="mb-4 flex flex-wrap gap-2">
        {(
          [
            ["recruit", "Recruitment"],
            ["onboard", "Onboarding"],
            ["appraise", "Appraisals"],
          ] as const
        ).map(([id, label]) => (
          <Button key={id} variant={tab === id ? "gradient" : "outline"} onClick={() => setTab(id)}>
            {label}
          </Button>
        ))}
      </div>

      {(jobs.isError || candidates.isError) && tab === "recruit" ? (
        <ErrorState error={jobs.error || candidates.error} />
      ) : null}

      {tab === "recruit" ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle>Job openings</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="grid grid-cols-2 gap-2">
                <Field label="Title">
                  <Input value={jobForm.title} onChange={(e) => setJobForm((f) => ({ ...f, title: e.target.value }))} />
                </Field>
                <Field label="Department">
                  <Input
                    value={jobForm.department}
                    onChange={(e) => setJobForm((f) => ({ ...f, department: e.target.value }))}
                  />
                </Field>
              </div>
              <Button variant="gradient" onClick={() => addJob.mutate()} disabled={!jobForm.title}>
                Post job
              </Button>
              <Table>
                <THead>
                  <TR>
                    <TH>Title</TH>
                    <TH>Dept</TH>
                    <TH>Status</TH>
                  </TR>
                </THead>
                <TBody>
                  {(jobs.data ?? []).map((j) => (
                    <TR key={j.id}>
                      <TD>{j.title}</TD>
                      <TD>{j.department || "—"}</TD>
                      <TD>
                        <Badge>{j.status}</Badge>
                      </TD>
                    </TR>
                  ))}
                </TBody>
              </Table>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Candidates</CardTitle>
              <CardDescription>Pipeline stages</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="grid gap-2 sm:grid-cols-2">
                <Field label="Job" className="sm:col-span-2">
                  <Select
                    value={candForm.job_id}
                    onChange={(e) => setCandForm((f) => ({ ...f, job_id: e.target.value }))}
                  >
                    <option value="">Select…</option>
                    {(jobs.data ?? []).map((j) => (
                      <option key={j.id} value={j.id}>
                        {j.title}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field label="Name">
                  <Input
                    value={candForm.full_name}
                    onChange={(e) => setCandForm((f) => ({ ...f, full_name: e.target.value }))}
                  />
                </Field>
                <Field label="Email">
                  <Input
                    value={candForm.email}
                    onChange={(e) => setCandForm((f) => ({ ...f, email: e.target.value }))}
                  />
                </Field>
              </div>
              <Button
                variant="outline"
                onClick={() => addCand.mutate()}
                disabled={!candForm.job_id || !candForm.full_name}
              >
                Add candidate
              </Button>
              {!candidates.data?.length ? (
                <EmptyState title="No candidates" message="Add applicants to open jobs." />
              ) : (
                <ul className="space-y-2">
                  {candidates.data.map((c) => (
                    <li
                      key={c.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-[var(--color-border)] px-3 py-2 text-sm"
                    >
                      <span>
                        {c.full_name} <Badge>{c.stage}</Badge>
                      </span>
                      <Select
                        value={c.stage}
                        onChange={(e) => stageCand.mutate({ id: c.id, stage: e.target.value })}
                        className="max-w-[9rem]"
                      >
                        {STAGES.map((s) => (
                          <option key={s} value={s}>
                            {s}
                          </option>
                        ))}
                      </Select>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
        </div>
      ) : null}

      {tab === "onboard" ? (
        <Card>
          <CardHeader>
            <CardTitle>Onboarding checklist</CardTitle>
            <CardDescription>Docs, shift, WhatsApp, portal — after hire</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <Field label="Employee" hint="People master — type to search">
              <EmployeeCombobox
                employees={empList}
                value={onboardEmp}
                onChange={setOnboardEmp}
                allowEmpty
                emptyLabel="Select employee…"
                placeholder="Search name or code…"
                activeOnly={false}
                data-testid="talent-onboard-employee"
              />
            </Field>
            {onboardEmp && onboarding.isError ? <ErrorState error={onboarding.error} /> : null}
            {onboardEmp && !onboarding.data?.length && !onboarding.isLoading ? (
              <EmptyState title="No tasks" message="Checklist seeds on first open." />
            ) : null}
            <ul className="space-y-2">
              {(onboarding.data ?? []).map((t) => (
                <li key={t.id} className="flex items-center gap-3 text-sm">
                  <input
                    type="checkbox"
                    checked={t.is_done}
                    onChange={() => toggleTask.mutate(t.id)}
                    className="size-4"
                  />
                  <span className={t.is_done ? "line-through text-[var(--color-muted-foreground)]" : ""}>
                    {t.title}
                  </span>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : null}

      {tab === "appraise" ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle>Appraisal cycles</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="grid grid-cols-2 gap-2">
                <Field label="Name">
                  <Input
                    value={cycleForm.name}
                    onChange={(e) => setCycleForm((f) => ({ ...f, name: e.target.value }))}
                  />
                </Field>
                <Field label="Year">
                  <Input
                    value={cycleForm.cycle_year}
                    onChange={(e) => setCycleForm((f) => ({ ...f, cycle_year: e.target.value }))}
                  />
                </Field>
              </div>
              <Button variant="gradient" onClick={() => addCycle.mutate()} disabled={!cycleForm.name}>
                Create cycle
              </Button>
              <div className="flex flex-wrap gap-2">
                {(cycles.data ?? []).map((c) => (
                  <Badge key={c.id}>
                    {c.name} ({c.cycle_year})
                  </Badge>
                ))}
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Employee appraisal</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <Field label="Cycle">
                <Select
                  value={appraisalForm.cycle_id}
                  onChange={(e) => setAppraisalForm((f) => ({ ...f, cycle_id: e.target.value }))}
                >
                  <option value="">Select…</option>
                  {(cycles.data ?? []).map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Employee" hint="People master — type to search">
                <EmployeeCombobox
                  employees={empList}
                  value={appraisalForm.employee_id}
                  onChange={(id) => setAppraisalForm((f) => ({ ...f, employee_id: id }))}
                  allowEmpty
                  emptyLabel="Select employee…"
                  placeholder="Search name or code…"
                  activeOnly={false}
                  data-testid="talent-appraisal-employee"
                />
              </Field>
              <Field label="Goals">
                <Input
                  value={appraisalForm.goals}
                  onChange={(e) => setAppraisalForm((f) => ({ ...f, goals: e.target.value }))}
                />
              </Field>
              <Field label="Self rating (1–5)">
                <Input
                  value={appraisalForm.self_rating}
                  onChange={(e) => setAppraisalForm((f) => ({ ...f, self_rating: e.target.value }))}
                />
              </Field>
              <Button
                variant="outline"
                onClick={() => addAppraisal.mutate()}
                disabled={!appraisalForm.cycle_id || !appraisalForm.employee_id}
              >
                Save appraisal
              </Button>
              <Table>
                <THead>
                  <TR>
                    <TH>Goals</TH>
                    <TH>Self</TH>
                    <TH>Status</TH>
                  </TR>
                </THead>
                <TBody>
                  {(appraisals.data ?? []).map((a) => (
                    <TR key={a.id}>
                      <TD className="max-w-[12rem] truncate">{a.goals || "—"}</TD>
                      <TD>{a.self_rating ?? "—"}</TD>
                      <TD>
                        <Badge>{a.status}</Badge>
                      </TD>
                    </TR>
                  ))}
                </TBody>
              </Table>
            </CardContent>
          </Card>
        </div>
      ) : null}
    </div>
  );
}

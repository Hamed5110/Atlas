"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Lock, Minus, Pencil, Plus, ShieldCheck, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog, Dialog } from "@/components/ui/dialog";
import { Field, Input, Textarea } from "@/components/ui/input";
import { ErrorState, PageHeader } from "@/components/ui/primitives";
import { TableSkeleton } from "@/components/ui/skeleton";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { toast } from "@/components/ui/toast";
import { api, errorMessage } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { ExcelToolbar } from "@/components/excel-toolbar";

type Activity = "read" | "write" | "delete";
const ACTIVITIES: Activity[] = ["read", "write", "delete"];

interface ModuleInfo {
  id: string;
  label: string;
  screens: string[];
  endpoints: number;
}

interface ReportInfo {
  id: string;
  label: string;
}

interface RoleInfo {
  code: string;
  name: string;
  description: string;
  users: number;
  builtin: boolean;
  access: Record<string, number>;
  base_roles?: string[];
  denied_modules?: string[];
  screen_acl?: Record<string, string[]>;
  report_acl?: Record<string, string[]>;
  active?: boolean;
}

interface RoleTemplate {
  id: string;
  name: string;
  description: string;
  base_roles: string[];
  denied_modules: string[];
  screen_acl?: Record<string, string[]>;
  report_acl?: Record<string, string[]>;
}

interface RolesResponse {
  builtin: RoleInfo[];
  custom: RoleInfo[];
  modules: ModuleInfo[];
  templates?: RoleTemplate[];
  reports?: ReportInfo[];
  activities?: string[];
}

type AclMap = Record<string, Set<Activity>>;

interface RoleForm {
  name: string;
  description: string;
  base: Set<string>;
  screenAcl: AclMap;
  reportAcl: AclMap;
  active: boolean;
  tab: "screens" | "reports";
}

const EMPTY_FORM: RoleForm = {
  name: "",
  description: "",
  base: new Set(["HR_MANAGER"]),
  screenAcl: {},
  reportAcl: {},
  active: true,
  tab: "screens",
};

function toAclMap(raw?: Record<string, string[]>): AclMap {
  const out: AclMap = {};
  for (const [key, acts] of Object.entries(raw ?? {})) {
    out[key] = new Set(acts.filter((a): a is Activity => ACTIVITIES.includes(a as Activity)));
  }
  return out;
}

function fromAclMap(map: AclMap): Record<string, string[]> {
  const out: Record<string, string[]> = {};
  for (const [key, acts] of Object.entries(map)) {
    const list = ACTIVITIES.filter((a) => acts.has(a));
    if (list.length) out[key] = list;
  }
  return out;
}

function screenLabel(path: string): string {
  const leaf = path.split("/").filter(Boolean).pop() ?? path;
  return leaf.replace(/-/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

/** Endpoints a role reaches in a module: full, partial, or none. */
function AccessCell({ granted, total }: { granted: number; total: number }) {
  if (!total || granted === 0) {
    return (
      <span className="inline-flex items-center gap-1 text-[var(--color-muted-foreground)]" title="No access">
        <Minus size={14} aria-hidden="true" />
        <span className="sr-only">No access</span>
      </span>
    );
  }
  const full = granted >= total;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 text-xs font-semibold",
        full ? "text-[var(--color-success)]" : "text-[var(--color-warning)]"
      )}
      title={`${granted} of ${total} actions`}
    >
      <Check size={14} aria-hidden="true" />
      {full ? "Full" : `${granted}/${total}`}
    </span>
  );
}

function AclRow({
  id,
  label,
  acl,
  onToggle,
}: {
  id: string;
  label: string;
  acl: AclMap;
  onToggle: (id: string, activity: Activity) => void;
}) {
  const acts = acl[id] ?? new Set<Activity>();
  const hasRead = acts.has("read");
  return (
    <div
      className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 rounded-[var(--radius-sm)] border border-[var(--color-border)] px-3 py-2"
      data-testid={`acl-row-${id}`}
    >
      <span className="truncate text-sm font-medium" title={id}>
        {label}
      </span>
      <div className="flex items-center gap-3">
        {ACTIVITIES.map((activity) => {
          const checked = acts.has(activity);
          const disabled = activity !== "read" && !hasRead && !checked;
          return (
            <label
              key={activity}
              className={cn(
                "flex items-center gap-1 text-xs capitalize",
                disabled ? "opacity-40" : "cursor-pointer"
              )}
            >
              <input
                type="checkbox"
                checked={checked}
                disabled={disabled}
                onChange={() => onToggle(id, activity)}
                aria-label={`${activity} ${label}`}
              />
              {activity}
            </label>
          );
        })}
      </div>
    </div>
  );
}

function RolesPage() {
  const t = useT();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<RoleInfo | null>(null);
  const [deleting, setDeleting] = useState<RoleInfo | null>(null);
  const [form, setForm] = useState<RoleForm>(EMPTY_FORM);

  const roles = useQuery({ queryKey: ["roles"], queryFn: () => api<RolesResponse>("/roles") });
  const modules = roles.data?.modules ?? [];
  const builtin = roles.data?.builtin ?? [];
  const custom = roles.data?.custom ?? [];
  const templates = roles.data?.templates ?? [];
  const reportCatalog = roles.data?.reports ?? [];

  const baseModules = useMemo(
    () =>
      modules.filter((m) => builtin.some((r) => form.base.has(r.code) && (r.access[m.id] ?? 0) > 0)),
    [modules, builtin, form.base]
  );

  const fillFullAcl = (mods: ModuleInfo[], reports: ReportInfo[]): Pick<RoleForm, "screenAcl" | "reportAcl"> => {
    const screenAcl: AclMap = {};
    for (const m of mods) {
      for (const s of m.screens) screenAcl[s] = new Set(ACTIVITIES);
    }
    const reportAcl: AclMap = {};
    for (const r of reports) reportAcl[r.id] = new Set<Activity>(["read"]);
    return { screenAcl, reportAcl };
  };

  const openCreate = (copyOf?: RoleInfo) => {
    setEditing(null);
    const base = new Set(
      copyOf ? (copyOf.builtin ? [copyOf.code] : copyOf.base_roles ?? []) : ["HR_MANAGER"]
    );
    const reachable = modules.filter((m) =>
      builtin.some((r) => base.has(r.code) && (r.access[m.id] ?? 0) > 0)
    );
    let screenAcl = toAclMap(copyOf?.screen_acl);
    let reportAcl = toAclMap(copyOf?.report_acl);
    if (!copyOf) {
      const full = fillFullAcl(reachable, reportCatalog);
      screenAcl = full.screenAcl;
      reportAcl = full.reportAcl;
    } else if (copyOf.builtin) {
      const full = fillFullAcl(reachable, reportCatalog);
      screenAcl = full.screenAcl;
      reportAcl = full.reportAcl;
    } else if (!Object.keys(screenAcl).length && copyOf.denied_modules?.length) {
      const kept = reachable.filter((m) => !copyOf.denied_modules!.includes(m.id));
      const full = fillFullAcl(kept, copyOf.denied_modules.includes("reports") ? [] : reportCatalog);
      screenAcl = full.screenAcl;
      reportAcl = full.reportAcl;
    }
    setForm({
      name: copyOf ? `${copyOf.name} (copy)` : "",
      description: copyOf?.description ?? "",
      base,
      screenAcl,
      reportAcl,
      active: true,
      tab: "screens",
    });
    setOpen(true);
  };

  const openFromTemplate = (tpl: RoleTemplate) => {
    setEditing(null);
    setForm({
      name: tpl.name,
      description: tpl.description,
      base: new Set(tpl.base_roles),
      screenAcl: toAclMap(tpl.screen_acl),
      reportAcl: toAclMap(tpl.report_acl),
      active: true,
      tab: "screens",
    });
    setOpen(true);
  };

  const openEdit = (role: RoleInfo) => {
    setEditing(role);
    setForm({
      name: role.name,
      description: role.description,
      base: new Set(role.base_roles ?? []),
      screenAcl: toAclMap(role.screen_acl),
      reportAcl: toAclMap(role.report_acl),
      active: role.active ?? true,
      tab: "screens",
    });
    setOpen(true);
  };

  const save = useMutation({
    mutationFn: () => {
      const body = {
        name: form.name.trim(),
        description: form.description.trim(),
        base_roles: [...form.base],
        screen_acl: fromAclMap(form.screenAcl),
        report_acl: fromAclMap(form.reportAcl),
        active: form.active,
      };
      return editing
        ? api(`/roles/${editing.code}`, { method: "PUT", body })
        : api("/roles", { method: "POST", body });
    },
    onSuccess: () => {
      toast.success(
        editing ? "Role updated" : "Role created",
        "Users with this role get the new access at their next sign-in."
      );
      setOpen(false);
      queryClient.invalidateQueries({ queryKey: ["roles"] });
    },
    onError: (err) => toast.error("Save failed", errorMessage(err)),
  });

  const remove = useMutation({
    mutationFn: (role: RoleInfo) => api(`/roles/${role.code}`, { method: "DELETE" }),
    onSuccess: () => {
      toast.success("Role deleted");
      setDeleting(null);
      queryClient.invalidateQueries({ queryKey: ["roles"] });
    },
    onError: (err) => toast.error("Delete failed", errorMessage(err)),
  });

  const toggleBase = (id: string) =>
    setForm((f) => {
      const next = new Set(f.base);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return { ...f, base: next };
    });

  const toggleAcl = (bucket: "screenAcl" | "reportAcl", id: string, activity: Activity) =>
    setForm((f) => {
      const map = { ...f[bucket] };
      const acts = new Set(map[id] ?? []);
      if (acts.has(activity)) {
        acts.delete(activity);
        if (activity === "read") {
          acts.delete("write");
          acts.delete("delete");
        }
      } else {
        acts.add(activity);
        if (activity !== "read") acts.add("read");
      }
      if (acts.size === 0) delete map[id];
      else map[id] = acts;
      return { ...f, [bucket]: map };
    });

  const setGroupReadAll = (module: ModuleInfo) =>
    setForm((f) => {
      const map = { ...f.screenAcl };
      for (const s of module.screens) {
        const acts = new Set(map[s] ?? []);
        acts.add("read");
        map[s] = acts;
      }
      return { ...f, screenAcl: map };
    });

  const clearGroup = (module: ModuleInfo) =>
    setForm((f) => {
      const map = { ...f.screenAcl };
      for (const s of module.screens) delete map[s];
      return { ...f, screenAcl: map };
    });

  const missing = [
    form.name.trim().length < 2 ? "a name" : null,
    form.base.size === 0 ? "at least one built-in role to copy" : null,
  ].filter(Boolean);
  const allRoles = [...builtin, ...custom];

  return (
    <div className="animate-[fade-in_0.3s_ease-out]" data-testid="roles-page">
      <PageHeader
        title={t("page.roles.title")}
        subtitle={t("page.roles.subtitle")}
        actions={
          <>
            <ExcelToolbar dataset="roles" />
            <Button variant="gradient" onClick={() => openCreate()} data-testid="button-new-role">
              <Plus size={15} /> New role
            </Button>
          </>
        }
      />

      {roles.isPending ? (
        <TableSkeleton label={t("state.loading")} />
      ) : roles.isError ? (
        <ErrorState error={roles.error} onRetry={roles.refetch} />
      ) : (
        <div className="space-y-4">
          {templates.length > 0 ? (
            <Card data-testid="role-templates">
              <CardHeader>
                <CardTitle>Create from template</CardTitle>
                <CardDescription>
                  SAP-style job templates — one click opens a custom role you can tailor with Read / Write / Delete
                  per screen and report. Finance Mark-paid stays separate from HR Approve.
                </CardDescription>
              </CardHeader>
              <CardContent className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                {templates.map((tpl) => (
                  <button
                    key={tpl.id}
                    type="button"
                    data-testid={`template-${tpl.id}`}
                    onClick={() => openFromTemplate(tpl)}
                    className="rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-card)] p-4 text-start transition-colors hover:border-[var(--color-primary)] cursor-pointer"
                  >
                    <p className="font-semibold">{tpl.name}</p>
                    <p className="mt-1 text-xs text-[var(--color-muted-foreground)]">{tpl.description}</p>
                  </button>
                ))}
              </CardContent>
            </Card>
          ) : null}

          <Card>
            <CardHeader>
              <CardTitle>Roles</CardTitle>
              <CardDescription>
                Built-in roles are the ceiling. Custom roles grant Read / Write / Delete per screen and per report
                (SAP ACTVT 03 / 01+02 / 06). The server enforces ACL — not just the menu.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-3 md:grid-cols-2 xl:grid-cols-3" data-testid="roles-list">
              {allRoles.map((role) => (
                <div
                  key={role.code}
                  data-testid={`role-card-${role.code}`}
                  className="flex flex-col gap-2 rounded-[var(--radius-md)] border border-[var(--color-border)] bg-[var(--color-card)] p-4"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="flex items-center gap-1.5 font-semibold">
                        {role.builtin ? <Lock size={13} aria-hidden="true" /> : <ShieldCheck size={13} aria-hidden="true" />}
                        {role.name}
                      </p>
                      <p className="font-mono text-[11px] text-[var(--color-muted-foreground)]">{role.code}</p>
                    </div>
                    <div className="flex shrink-0 flex-wrap justify-end gap-1">
                      <Badge variant={role.builtin ? "secondary" : "default"}>
                        {role.builtin ? "Built-in" : "Custom"}
                      </Badge>
                      {role.active === false ? <Badge variant="warning">Inactive</Badge> : null}
                    </div>
                  </div>
                  <p className="text-xs text-[var(--color-muted-foreground)]">{role.description || "—"}</p>
                  {!role.builtin ? (
                    <p className="text-xs text-[var(--color-muted-foreground)]">
                      {Object.keys(role.screen_acl ?? {}).length} screens · {Object.keys(role.report_acl ?? {}).length}{" "}
                      reports
                    </p>
                  ) : null}
                  <div className="mt-auto flex items-center justify-between pt-1">
                    <span className="text-xs text-[var(--color-muted-foreground)]">
                      {role.users} user{role.users === 1 ? "" : "s"}
                    </span>
                    <div className="flex gap-1">
                      <Button variant="ghost" size="icon-sm" title="Copy" aria-label={`Copy ${role.name}`} onClick={() => openCreate(role)}>
                        <Copy size={15} aria-hidden="true" />
                      </Button>
                      {!role.builtin ? (
                        <>
                          <Button variant="ghost" size="icon-sm" title="Edit" aria-label={`Edit ${role.name}`} onClick={() => openEdit(role)}>
                            <Pencil size={15} aria-hidden="true" />
                          </Button>
                          <Button variant="ghost" size="icon-sm" title="Delete" aria-label={`Delete ${role.name}`} onClick={() => setDeleting(role)}>
                            <Trash2 size={15} className="text-[var(--color-destructive)]" aria-hidden="true" />
                          </Button>
                        </>
                      ) : null}
                    </div>
                  </div>
                </div>
              ))}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Permission matrix</CardTitle>
              <CardDescription>
                Live API endpoint reach by built-in ceiling. Custom ACL further trims Read / Write / Delete per screen.
              </CardDescription>
            </CardHeader>
            <CardContent className="p-0">
              <Table stickyFirst data-testid="permission-matrix">
                <THead>
                  <TR>
                    <TH>Module</TH>
                    {allRoles.map((r) => (
                      <TH key={r.code} className="text-center">
                        {r.name}
                      </TH>
                    ))}
                  </TR>
                </THead>
                <TBody>
                  {modules.map((m) => (
                    <TR key={m.id}>
                      <TD>
                        <p className="font-medium">{m.label}</p>
                        <p className="text-[11px] text-[var(--color-muted-foreground)]">{m.endpoints} actions</p>
                      </TD>
                      {allRoles.map((r) => (
                        <TD key={r.code} className="text-center">
                          <AccessCell granted={r.access[m.id] ?? 0} total={m.endpoints} />
                        </TD>
                      ))}
                    </TR>
                  ))}
                </TBody>
              </Table>
            </CardContent>
          </Card>
        </div>
      )}

      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title={editing ? `Edit ${editing.name}` : "New role"}
        description="Copy a built-in ceiling, then set Read / Write / Delete per screen and report (SAP ACTVT-style)."
        size="wide"
        footer={
          <>
            {missing.length ? (
              <p className="me-auto text-xs text-[var(--color-muted-foreground)]" data-testid="text-role-missing">
                Enter {missing.join(", ")}
              </p>
            ) : null}
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="gradient"
              disabled={missing.length > 0 || save.isPending}
              onClick={() => save.mutate()}
              data-testid="button-save-role"
            >
              {save.isPending ? t("state.saving") : editing ? "Save role" : "Create role"}
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Role name">
              <Input
                value={form.name}
                placeholder="e.g. Payroll Clerk"
                data-testid="input-role-name"
                onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
              />
            </Field>
            {editing ? (
              <Field label="Status">
                <select
                  value={form.active ? "true" : "false"}
                  onChange={(e) => setForm((f) => ({ ...f, active: e.target.value === "true" }))}
                  className="h-10 w-full rounded-[var(--radius-sm)] border border-[var(--color-input)] bg-white px-3 text-sm"
                >
                  <option value="true">Active</option>
                  <option value="false">Inactive (grants nothing)</option>
                </select>
              </Field>
            ) : null}
            <Field label="Description" className="sm:col-span-2">
              <Textarea
                rows={2}
                value={form.description}
                onChange={(e) => setForm((f) => ({ ...f, description: e.target.value }))}
              />
            </Field>
          </div>

          <div>
            <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-[var(--color-muted-foreground)]">
              Copy from <span className="text-[var(--color-destructive)]">*</span>
            </p>
            <div className="flex flex-wrap gap-2" role="group" aria-label="Copy from">
              {builtin.map((r) => {
                const on = form.base.has(r.code);
                return (
                  <button
                    key={r.code}
                    type="button"
                    aria-pressed={on}
                    data-testid={`base-${r.code}`}
                    onClick={() => toggleBase(r.code)}
                    className={cn(
                      "h-9 rounded-full border px-3 text-sm font-medium transition-colors cursor-pointer",
                      on
                        ? "border-[var(--color-primary)] bg-[var(--color-primary-muted)] text-[var(--color-primary)]"
                        : "border-[var(--color-border)] text-[var(--color-muted-foreground)] hover:border-[var(--color-input-hover)]"
                    )}
                  >
                    {r.name}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex gap-2 border-b border-[var(--color-border)] pb-2">
            {(["screens", "reports"] as const).map((tab) => (
              <button
                key={tab}
                type="button"
                onClick={() => setForm((f) => ({ ...f, tab }))}
                className={cn(
                  "h-8 rounded-[var(--radius-sm)] px-3 text-sm font-semibold capitalize cursor-pointer",
                  form.tab === tab
                    ? "bg-[var(--color-primary-muted)] text-[var(--color-primary)]"
                    : "text-[var(--color-muted-foreground)]"
                )}
              >
                {tab}
              </button>
            ))}
          </div>

          {form.tab === "screens" ? (
            <div className="max-h-[22rem] space-y-4 overflow-y-auto pr-1" data-testid="acl-screens">
              {baseModules.length === 0 ? (
                <p className="text-xs text-[var(--color-muted-foreground)]">Pick a built-in role first.</p>
              ) : (
                baseModules.map((m) => (
                  <div key={m.id} className="space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="text-xs font-semibold uppercase tracking-wide text-[var(--color-muted-foreground)]">
                        {m.label}
                      </p>
                      <div className="flex gap-2">
                        <button
                          type="button"
                          className="text-xs font-semibold text-[var(--color-primary)] cursor-pointer"
                          onClick={() => setGroupReadAll(m)}
                        >
                          Read all
                        </button>
                        <button
                          type="button"
                          className="text-xs font-semibold text-[var(--color-muted-foreground)] cursor-pointer"
                          onClick={() => clearGroup(m)}
                        >
                          Clear
                        </button>
                      </div>
                    </div>
                    {m.screens.map((s) => (
                      <AclRow
                        key={s}
                        id={s}
                        label={screenLabel(s)}
                        acl={form.screenAcl}
                        onToggle={(id, activity) => toggleAcl("screenAcl", id, activity)}
                      />
                    ))}
                  </div>
                ))
              )}
            </div>
          ) : (
            <div className="max-h-[22rem] space-y-2 overflow-y-auto pr-1" data-testid="acl-reports">
              {reportCatalog.length === 0 ? (
                <p className="text-xs text-[var(--color-muted-foreground)]">No reports in catalog.</p>
              ) : (
                reportCatalog.map((r) => (
                  <AclRow
                    key={r.id}
                    id={r.id}
                    label={r.label}
                    acl={form.reportAcl}
                    onToggle={(id, activity) => toggleAcl("reportAcl", id, activity)}
                  />
                ))
              )}
            </div>
          )}
        </div>
      </Dialog>

      <ConfirmDialog
        open={Boolean(deleting)}
        onClose={() => setDeleting(null)}
        onConfirm={() => deleting && remove.mutate(deleting)}
        title="Delete role?"
        message={`Delete ${deleting?.name}? Roles still assigned to users cannot be deleted — deactivate them instead.`}
        confirmLabel="Delete"
        destructive
        busy={remove.isPending}
      />
    </div>
  );
}

export default RolesPage;

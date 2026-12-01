"use client";

import { useQuery } from "@tanstack/react-query";
import { Briefcase, CalendarDays, ClipboardList, Users } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Select } from "@/components/ui/input";
import { EmptyState, ErrorState, PageHeader, StatCard } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useCompanies } from "@/lib/branding";
import { pickPrimaryCompanyId } from "@/lib/company";
import type { PeopleHome } from "@/lib/hrms";
import { appPath } from "@/lib/paths";
import { isCompanyId } from "@/lib/tt-connection";

export default function PeopleHomePage() {
  const companies = useCompanies();
  const [companyId, setCompanyId] = useState("");
  const active = companyId || pickPrimaryCompanyId(companies.data);

  const home = useQuery({
    queryKey: ["hrms-people-home", active],
    enabled: isCompanyId(active),
    queryFn: () => api<PeopleHome>(`/hrms/people-home?company_id=${active}`),
  });

  const links = useMemo(
    () => [
      { href: "/leave", label: "Leave & Who’s Out" },
      { href: "/mss", label: "Manager inbox" },
      { href: "/org", label: "Org chart" },
      { href: "/time-tracking", label: "Time Tracking" },
      { href: "/employees", label: "Employee Master" },
      { href: "/payroll", label: "Payroll export" },
      { href: "/talent", label: "Talent" },
      { href: "/exit", label: "Resignations" },
    ],
    []
  );

  return (
    <div className="animate-[fade-in_0.3s_ease-out]" data-testid="people-home-page">
      <PageHeader
        title="People"
        subtitle="BambooHR-style home — who’s out, headcount, pending approvals"
        actions={
          <Select
            value={isCompanyId(active) ? active : ""}
            onChange={(e) => setCompanyId(e.target.value)}
            className="min-w-[12rem]"
            data-testid="people-company"
          >
            {(companies.data ?? []).map((c) => (
              <option key={c.id} value={c.id}>
                {c.name || c.code}
              </option>
            ))}
          </Select>
        }
      />

      {home.isError ? (
        <ErrorState error={home.error} />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <StatCard label="Headcount" value={String(home.data?.headcount ?? "—")} icon={<Users size={18} />} />
          <StatCard
            label="Who’s out today"
            value={String(home.data?.whos_out?.length ?? "—")}
            icon={<CalendarDays size={18} />}
          />
          <StatCard
            label="Pending approvals"
            value={String(home.data?.pending_approvals ?? "—")}
            icon={<ClipboardList size={18} />}
          />
          <StatCard
            label="Open jobs"
            value={String(home.data?.open_jobs ?? "—")}
            icon={<Briefcase size={18} />}
          />
        </div>
      )}

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Who’s out today</CardTitle>
            <CardDescription>{home.data?.as_of ?? "—"}</CardDescription>
          </CardHeader>
          <CardContent>
            {!home.data?.whos_out?.length ? (
              <EmptyState title="Nobody out" message="Approved leave for today appears here." />
            ) : (
              <ul className="space-y-2">
                {home.data.whos_out.map((r) => (
                  <li
                    key={`${r.employee_id}-${r.date_from}`}
                    className="flex items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-[var(--color-border)] px-3 py-2 text-sm"
                  >
                    <span className="font-medium">
                      {r.employee_name}{" "}
                      <span className="text-[var(--color-muted-foreground)]">({r.employee_code})</span>
                    </span>
                    <Badge>
                      {r.date_from.slice(5)} → {r.date_to.slice(5)}
                    </Badge>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Quick links</CardTitle>
            <CardDescription>People · Time · Leave · Pay · Talent</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            {links.map((l) => (
              <Link
                key={l.href}
                href={appPath(l.href)}
                className="inline-flex h-9 items-center rounded-[var(--radius-md)] border border-[var(--color-border)] px-3 text-sm font-medium hover:bg-[var(--color-muted)]"
              >
                {l.label}
              </Link>
            ))}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

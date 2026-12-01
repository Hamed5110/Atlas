"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { EmployeeCombobox } from "@/components/employee-combobox";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Select } from "@/components/ui/input";
import { PageHeader } from "@/components/ui/primitives";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { api } from "@/lib/api";
import { useEmployeesMaster } from "@/lib/employees-master";
import { useT } from "@/lib/i18n";

export default function EntitlementAccountsPage() {
  const t = useT();
  const year = new Date().getFullYear();
  const [employeeId, setEmployeeId] = useState("");
  const [fiscalYear, setFiscalYear] = useState(String(year));

  const employees = useEmployeesMaster({ activeOnly: true });

  const balance = useQuery({
    queryKey: ["entitlement-balance", employeeId, fiscalYear],
    queryFn: () =>
      api<{
        account: {
          opening_balance: number;
          accruals: number;
          used_amount: number;
          adjustments: number;
          current_balance: number;
        } | null;
        transactions: Array<{ id: string; txn_type: string; amount: number }>;
      }>(`/entitlement/employee/${employeeId}/balance?fiscal_year=${fiscalYear}`),
    enabled: Boolean(employeeId),
  });

  const account = balance.data?.account;

  return (
    <div className="animate-[fade-in_0.3s_ease-out]" data-testid="page-entitlement-accounts">
      <PageHeader title={t("page.accounts.title")} subtitle={t("page.accounts.subtitle")} />
      <Card className="mb-4">
        <CardContent className="grid gap-3 p-4 sm:grid-cols-3 sm:items-end">
          <Field label="Employee" hint="People master — type to search">
            <EmployeeCombobox
              employees={employees.data ?? []}
              value={employeeId}
              onChange={setEmployeeId}
              allowEmpty
              emptyLabel="Select employee…"
              placeholder="Search name or code…"
              activeOnly={false}
              data-testid="select-employee"
            />
          </Field>
          <Field label="Fiscal year">
            <Select data-testid="select-fiscal-year" value={fiscalYear} onChange={(e) => setFiscalYear(e.target.value)}>
              {[year - 1, year, year + 1].map((y) => (
                <option key={y} value={y}>
                  {y}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Type">
            <Select data-testid="select-entitlement-type" defaultValue="AIRFARE">
              <option value="AIRFARE">Airfare</option>
            </Select>
          </Field>
        </CardContent>
      </Card>

      <Card className="mb-4" data-testid="card-account-summary">
        <CardHeader>
          <CardTitle>Account summary</CardTitle>
        </CardHeader>
        <CardContent className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          <div>
            <p className="text-xs uppercase text-[var(--color-muted-foreground)]">Opening</p>
            <p className="text-lg font-semibold">{account?.opening_balance ?? "—"}</p>
          </div>
          <div>
            <p className="text-xs uppercase text-[var(--color-muted-foreground)]">Accruals</p>
            <p className="text-lg font-semibold">{account?.accruals ?? "—"}</p>
          </div>
          <div>
            <p className="text-xs uppercase text-[var(--color-muted-foreground)]">Used</p>
            <p className="text-lg font-semibold">{account?.used_amount ?? "—"}</p>
          </div>
          <div>
            <p className="text-xs uppercase text-[var(--color-muted-foreground)]">Adjustments</p>
            <p className="text-lg font-semibold">{account?.adjustments ?? "—"}</p>
          </div>
          <div>
            <p className="text-xs uppercase text-[var(--color-muted-foreground)]">Balance</p>
            <p className="text-lg font-semibold">{account?.current_balance ?? "—"}</p>
          </div>
        </CardContent>
      </Card>

      <Card data-testid="card-transactions">
        <CardHeader>
          <CardTitle>Transactions</CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <THead>
              <TR>
                <TH>Type</TH>
                <TH>Amount</TH>
              </TR>
            </THead>
            <TBody>
              {(balance.data?.transactions ?? []).map((txn) => (
                <TR key={txn.id}>
                  <TD>{txn.txn_type}</TD>
                  <TD>{txn.amount}</TD>
                </TR>
              ))}
            </TBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}

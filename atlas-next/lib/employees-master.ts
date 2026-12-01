/**
 * People master loader — every employee filter/list must use this so names
 * come from /v1/employees (paginated; API max page size 500).
 */
import { useQuery, type UseQueryOptions } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { Employee } from "@/lib/types";

export const EMPLOYEES_PAGE_SIZE = 500;

/** Employment statuses excluded from pickers / WhatsApp / attendance filters. */
export const EXCLUDED_EMPLOYMENT = new Set([
  "inactive",
  "terminated",
  "cancelled",
  "canceled",
  "exit",
  "resigned",
]);

export type FetchEmployeesMasterOpts = {
  /** When set, server filters to this company; omit for all companies. */
  companyId?: string | null;
  sortBy?: "code" | "full_name" | "department" | "branch" | "join_date";
  search?: string;
  /** Soft cap on pages (default 20 → up to 10_000 rows). */
  maxPages?: number;
};

export function isEmployeeMasterEligible(
  e: Pick<Employee, "active" | "employment_status">,
  activeOnly = true
): boolean {
  if (activeOnly && !e.active) return false;
  const status = (e.employment_status || "active").trim().toLowerCase();
  return !EXCLUDED_EMPLOYMENT.has(status);
}

/** Paginate the People master until exhausted. */
export async function fetchEmployeesMaster(
  opts: FetchEmployeesMasterOpts = {}
): Promise<Employee[]> {
  const pageSize = EMPLOYEES_PAGE_SIZE;
  const maxPages = opts.maxPages ?? 20;
  const sortBy = opts.sortBy ?? "full_name";
  const all: Employee[] = [];
  for (let page = 0; page < maxPages; page++) {
    const qs = new URLSearchParams({
      limit: String(pageSize),
      offset: String(page * pageSize),
      sort_by: sortBy,
    });
    if (opts.companyId) qs.set("company_id", String(opts.companyId));
    if (opts.search?.trim()) qs.set("search", opts.search.trim());
    const rows = await api<Employee[]>(`/employees?${qs}`);
    all.push(...rows);
    if (rows.length < pageSize) break;
  }
  return all;
}

export function employeesMasterQueryKey(opts: FetchEmployeesMasterOpts = {}) {
  return [
    "employees-master",
    opts.companyId ?? "all-companies",
    opts.sortBy ?? "full_name",
    opts.search ?? "",
  ] as const;
}

export type UseEmployeesMasterOpts = FetchEmployeesMasterOpts & {
  enabled?: boolean;
  /** Drop inactive / cancelled / terminated (default true for pickers). */
  activeOnly?: boolean;
  queryOptions?: Omit<
    UseQueryOptions<Employee[], Error, Employee[], ReturnType<typeof employeesMasterQueryKey>>,
    "queryKey" | "queryFn" | "enabled"
  >;
};

/** React Query hook: full People master for filters and EmployeeCombobox. */
export function useEmployeesMaster(opts: UseEmployeesMasterOpts = {}) {
  const { enabled = true, activeOnly = true, queryOptions, ...fetchOpts } = opts;
  return useQuery({
    queryKey: employeesMasterQueryKey(fetchOpts),
    enabled,
    queryFn: () => fetchEmployeesMaster(fetchOpts),
    select: (rows) =>
      activeOnly ? rows.filter((e) => isEmployeeMasterEligible(e, true)) : rows,
    staleTime: 60_000,
    ...queryOptions,
  });
}

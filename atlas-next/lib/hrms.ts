/** Shared helpers for HRMS add-on pages. */
export type PeopleHome = {
  company_id: string;
  as_of: string;
  headcount: number;
  shift_assignments: number;
  open_jobs: number;
  whos_out: Array<{
    employee_id: string;
    employee_code: string;
    employee_name: string;
    date_from: string;
    date_to: string;
  }>;
  pending_leave: number;
  pending_resignations: number;
  pending_approvals: number;
};

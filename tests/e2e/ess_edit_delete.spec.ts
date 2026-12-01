import { test, expect, type Page } from "./fixtures/auth";

// Read-only: the queue is served from mocked responses and DELETE is intercepted, so live data is never touched.
const base = {
  employee_id: "e2e-emp",
  request_type: "airfare",
  trip_type: "ROUND_TRIP",
  travel_date: "2026-12-01",
  return_date: "2026-12-14",
  leave_start_date: "2026-12-01",
  leave_end_date: "2026-12-14",
  leave_days: 14,
  origin_code: "BAH",
  destination_code: "COK",
  notes: "",
  version: 1,
};
const requests = [
  { ...base, id: "e2e-submitted", employee_name: "E2E Submitted", status: "submitted" },
  { ...base, id: "e2e-approved", employee_name: "E2E Approved", status: "approved" },
  { ...base, id: "e2e-allocated", employee_name: "E2E Allocated", status: "allocated", ticket_id: "t1", ticket_code: "TKT-1" },
  { ...base, id: "e2e-paid", employee_name: "E2E Paid", status: "paid", ticket_id: "t2", ticket_code: "TKT-2" },
  { ...base, id: "e2e-rejected", employee_name: "E2E Rejected", status: "rejected" },
];

async function mockQueue(page: Page, deleted: string[]) {
  await page.route(/\/v1\/ess\/requests(\?.*)?$/, (route) =>
    route.request().method() === "GET" ? route.fulfill({ json: requests }) : route.continue()
  );
  await page.route(/\/v1\/ess\/requests\/e2e-[a-z]+\?/, (route) => {
    if (route.request().method() !== "DELETE") return route.continue();
    deleted.push(route.request().url());
    return route.fulfill({ status: 204, body: "" });
  });
}

const card = (page: Page, name: string) => page.getByTestId("ess-request-card").filter({ hasText: name });

test("ESS: edit and delete follow the lock rules per status", async ({ page }) => {
  const deleted: string[] = [];
  await mockQueue(page, deleted);
  await page.goto("/ess/");
  await expect(page.getByTestId("ess-request-card")).toHaveCount(5);

  for (const name of ["E2E Submitted", "E2E Approved"]) {
    await expect(card(page, name).getByTestId("ess-edit")).toBeVisible();
    await expect(card(page, name).getByTestId("ess-delete")).toBeVisible();
  }
  for (const name of ["E2E Allocated", "E2E Paid", "E2E Rejected"]) {
    await expect(card(page, name).getByTestId("ess-edit")).toHaveText(/Edit notes/);
  }
  const allocated = card(page, "E2E Allocated");
  await expect(allocated.getByTestId("ess-delete")).toHaveCount(0);
  await expect(allocated.getByTestId("ess-locked")).toContainText("Delete the ticket in Airfare Allocation");
  // The e2e login is a System Admin: paid requests can be deleted with a reason.
  await expect(card(page, "E2E Paid").getByTestId("ess-delete")).toBeVisible();
  await expect(card(page, "E2E Paid").getByTestId("ess-locked")).toHaveCount(0);
  await expect(card(page, "E2E Rejected").getByTestId("ess-delete")).toBeVisible();
  await expect(card(page, "E2E Submitted").getByTestId("ess-stepper")).toContainText("Ticket allocated");

  await expect(card(page, "E2E Submitted").getByTestId("ess-edit")).toHaveAttribute("href", /\/ess\/edit\/?\?id=e2e-submitted/);

  const approved = card(page, "E2E Approved");
  await approved.getByTestId("ess-delete").click();
  await expect(page.locator("[role=dialog]")).toHaveCount(0);
  await expect(approved.getByTestId("ess-delete-panel")).toBeVisible();
  await expect(approved.getByTestId("ess-delete-confirm")).toBeDisabled();
  await approved.getByTestId("ess-delete-reason").fill("Trip cancelled");
  await expect(approved.getByTestId("ess-delete-confirm")).toBeEnabled();
  await approved.getByTestId("ess-delete-confirm").click();
  await expect.poll(() => deleted.length).toBe(1);
  expect(deleted[0]).toContain("/ess/requests/e2e-approved?");
  expect(deleted[0]).toContain("reason=Trip+cancelled");

  const pending = card(page, "E2E Submitted");
  await pending.getByTestId("ess-delete").click();
  await expect(pending.getByTestId("ess-delete-confirm")).toBeEnabled();
  await pending.getByRole("button", { name: "Cancel" }).click();
  await expect(pending.getByTestId("ess-delete-panel")).toHaveCount(0);
});

test("ESS: edit page explains a missing or unknown request", async ({ page }) => {
  await page.goto("/ess/edit/");
  await expect(page.getByText("No request selected")).toBeVisible();
  await page.goto("/ess/edit/?id=00000000-0000-0000-0000-000000000000");
  await expect(page.getByText("Request not found")).toBeVisible({ timeout: 20_000 });
  await expect(page.getByTestId("ess-edit-page")).toHaveCount(0);
  await page.getByTestId("ess-edit-back").click();
  await expect(page.getByTestId("ess-page")).toBeVisible();
});

test("ESS: a paid request opens for notes only and saves just the notes", async ({ page }) => {
  const bodies: Record<string, unknown>[] = [];
  await page.route(/\/v1\/ess\/requests\/e2e-paid$/, (route) => {
    if (route.request().method() === "GET") return route.fulfill({ json: requests[3] });
    if (route.request().method() === "PUT") {
      bodies.push(route.request().postDataJSON());
      return route.fulfill({ json: { ...requests[3], changed: true, reapproval_required: false } });
    }
    return route.continue();
  });
  await page.goto("/ess/edit/?id=e2e-paid");
  await expect(page.getByTestId("ess-notes-only-banner")).toContainText("only the notes can be changed");
  await expect(page.getByTestId("ess-details")).toHaveAttribute("disabled", "");
  await expect(page.getByTestId("ess-leave-to")).toBeDisabled();
  await expect(page.getByTestId("ess-notify-approver")).toBeHidden();
  const save = page.getByTestId("ess-submit");
  await expect(save).toContainText("No changes yet");
  await page.getByTestId("ess-notes").fill("Corrected: travelled with family");
  await expect(save).toContainText("Save notes");
  await save.click();
  await expect.poll(() => bodies.length).toBe(1);
  expect(bodies[0].notes).toBe("Corrected: travelled with family");
  expect(bodies[0].destination_code).toBe("COK");
});

test("ESS: edit form keeps history read-only and asks for re-approval only for detail changes", async ({ page }) => {
  const approved = {
    ...requests[1],
    notes: "Window seat\nApproved by admin on 22-10-2026: Cover arranged",
  };
  const bodies: Record<string, unknown>[] = [];
  await page.route(/\/v1\/ess\/requests\/e2e-approved$/, (route) => {
    if (route.request().method() === "GET") return route.fulfill({ json: approved });
    if (route.request().method() === "PUT") {
      bodies.push(route.request().postDataJSON());
      return route.fulfill({ json: { ...approved, status: "submitted", changed: true, reapproval_required: true } });
    }
    return route.continue();
  });
  await page.goto("/ess/edit/?id=e2e-approved");
  await expect(page.getByTestId("ess-edit-page")).toBeVisible();
  await expect(page.getByTestId("ess-notes")).toHaveValue("Window seat");
  await expect(page.getByTestId("ess-history")).toContainText("Approved by admin on 22-10-2026: Cover arranged");
  const save = page.getByTestId("ess-submit");
  await expect(save).toBeDisabled();
  await expect(save).toContainText("No changes yet");

  await page.getByTestId("ess-notes").fill("Aisle seat");
  await expect(save).toBeEnabled();
  await expect(save).toContainText("Save changes");
  await expect(page.getByTestId("ess-reapproval-banner")).toContainText("changing only the notes keeps the approval");

  await page.getByTestId("ess-leave-to").fill("2026-12-20");
  await expect(save).toContainText("Save and send for re-approval");
  await expect(page.getByTestId("ess-reapproval-banner")).toContainText("Saving sends it back");
  await save.click();
  await expect.poll(() => bodies.length).toBe(1);
  expect(bodies[0].notes).toBe("Aisle seat");
  expect(bodies[0].leave_end_date).toBe("2026-12-20");
  expect(bodies[0].return_date).toBe("2026-12-20");
  await expect(page).toHaveURL(/\/ess\/?$/);
});


test("ESS: an allocated request opens its ticket in Allocation, ready to edit or delete", async ({ page }) => {
  const deletes: Array<{ url: string; ifMatch?: string }> = [];
  await mockQueue(page, []);
  const ticket = {
    ...requests[2],
    id: "t1",
    ticket_number: 66,
    ticket_code: "TKT-1",
    employee_name: "E2E Allocated",
    status: "approved",
    ticket_cost: "250.000",
    entitlement: "200.000",
    excess_handling: "SELF_PAID",
    tenure_months: 12,
    loan_id: null,
    version: 3,
  };
  await page.route(/\/v1\/tickets\/t1$/, (route) => {
    const method = route.request().method();
    if (method === "GET") return route.fulfill({ json: ticket });
    if (method === "DELETE") {
      deletes.push({ url: route.request().url(), ifMatch: route.request().headers()["if-match"] });
      return route.fulfill({ status: 204, body: "" });
    }
    return route.continue();
  });

  await page.goto("/ess/");
  const allocated = card(page, "E2E Allocated");
  await expect(allocated.getByTestId("ess-ticket-link")).toHaveAttribute("href", /\/allocation\/?\?ticket=t1$/);
  await allocated.getByTestId("ess-open-ticket").click();

  await expect(page).toHaveURL(/\/allocation\/?\?ticket=t1$/);
  const editor = page.getByRole("dialog", { name: "Edit ticket #66" });
  await expect(editor).toBeVisible();
  await expect(editor).toContainText("E2E Allocated");
  await editor.getByTestId("btn-edit-delete-ticket").click();

  const confirm = page.getByRole("dialog", { name: "Delete ticket?" });
  await expect(confirm).toContainText("#66");
  await confirm.getByRole("button", { name: "Delete", exact: true }).click();
  await expect.poll(() => deletes.length).toBe(1);
  expect(deletes[0].ifMatch).toBe("3");
  await expect(page).toHaveURL(/\/allocation\/?$/);
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

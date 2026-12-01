import { test, expect } from "./fixtures/auth";

// Read-only: the answer and the vote are mocked, so the live learning store is never written.
test("Help: the assistant's answer can be rated and the vote references the stored answer", async ({ page }) => {
  const votes: unknown[] = [];
  await page.route(/\/v1\/help\/ask$/, (route) =>
    route.fulfill({
      json: {
        answer_id: "e2e-answer",
        answer: "Open **Users & Access** and click Unlock.",
        searched_web: false,
        sources: [{ title: "Guide › Troubleshooting › Account locked", source: "help_guide" }],
        citations: [],
      },
    })
  );
  await page.route(/\/v1\/help\/feedback$/, (route) => {
    votes.push(route.request().postDataJSON());
    return route.fulfill({ json: { recorded: true, helpful: false } });
  });

  await page.goto("/help");
  await page.getByTestId("input-help-question").fill("my account is locked");
  await page.getByTestId("btn-help-ask").click();
  await expect(page.getByTestId("help-answer")).toContainText("Users & Access");
  await expect(page.getByTestId("help-feedback")).toContainText(/helpful/i);

  await page.getByTestId("help-feedback-no").click();
  await expect(page.getByTestId("help-feedback-thanks")).toBeVisible();
  await expect(page.getByTestId("help-feedback-yes")).toHaveCount(0);
  expect(votes).toEqual([{ answer_id: "e2e-answer", helpful: false }]);
});

test("Help: an answer that was not found offers no rating", async ({ page }) => {
  await page.route(/\/v1\/help\/ask$/, (route) =>
    route.fulfill({
      json: { answer_id: null, answer: "I could not find this.", searched_web: true, sources: [], citations: [] },
    })
  );
  await page.goto("/help");
  await page.getByTestId("input-help-question").fill("zebra warpdrive");
  await page.getByTestId("btn-help-ask").click();
  await expect(page.getByTestId("help-answer")).toContainText("could not find");
  await expect(page.getByTestId("help-feedback")).toHaveCount(0);
});

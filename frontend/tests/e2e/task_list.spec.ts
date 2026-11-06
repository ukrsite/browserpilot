import { test, expect } from "@playwright/test";
import { loginOperator, seed, UI_URL } from "./helpers/login";

test("[TC-19.1] the task list shows every state with badges and queue position", async ({ page }) => {
  seed("base");
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  for (const badge of ["Pending", "Running", "Succeeded", "Failed", "Cancelled"]) {
    await expect(page.getByRole("cell", { name: badge, exact: true }).first()).toBeVisible();
  }
  await expect(page.getByText("Queue-me later: create a customer for Delta Rooftops.")).toBeVisible();
  await expect(page.locator('[data-testid="queue-pos"]').first()).toHaveText("#1");
  // failed rows carry the FR-48 reason code
  await expect(page.getByRole("cell", { name: /HUMAN_INTERVENTION_REQUIRED/ }).first()).toBeVisible();
});

test("[TC-19.10] every FR-48 failure reason renders in the list and on its detail page", async ({ page }) => {
  const ids = seed("fr48_all") as unknown as { tasks: Record<string, string> };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("row")).toHaveCount(20); // header + 19 FAILED rows
  for (const reason of ["MODEL_PROVIDER_ERROR", "STEP_LIMIT_EXCEEDED", "LOGIN_FAILED", "VERIFICATION_FAILED",
    "APPROVAL_REJECTED", "APPROVAL_EXPIRED", "WORKER_INTERRUPTED", "APPROVAL_PAYLOAD_MISMATCH"]) {
    await expect(page.getByRole("cell", { name: new RegExp(reason) }).first()).toBeVisible();
  }
  await page.goto(`${UI_URL}/tasks/${ids.tasks.MODEL_PROVIDER_ERROR}`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[data-testid="fr48-code"]')).toContainText("MODEL_PROVIDER_ERROR");
  await expect(page.getByText(/FR-48/).first()).toBeVisible();
});

test("[TC-19.11] an awaiting task links straight to its pending approval", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as { task: string; approval: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("cell", { name: "Awaiting approval", exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: /Review approval/ })).toHaveAttribute(
    "href", `/approvals/${ids.approval}`);
  void ids.task;
});

test("[TC-6.2] the sensitive-action pause is visible on the task itself, approval inline", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as { task: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.task}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText(/sensitive action requires approval/i)).toBeVisible();
  await expect(page.locator('[data-testid="hash-strip"]')).toBeVisible(); // the ApprovalCard renders inline
  await expect(page.getByRole("button", { name: /Approve/ })).toBeVisible();
});

test("[TC-12.18] interrupted tasks flag for review; overdue verification flags the row", async ({ page }) => {
  seed("interrupted_overdue");
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("cell", { name: /Needs operator review/ }).first()).toBeVisible();
  await expect(page.getByRole("cell", { name: /Verification overdue/ }).first()).toBeVisible();
});

test("[TC-19.8] a forty-step timeline renders all steps with invalid ones marked", async ({ page }) => {
  const ids = seed("steps40") as unknown as { task: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.task}`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[data-testid="step-list"] > li')).toHaveCount(40);
  await expect(page.locator('[data-testid="step-list"] > li.invalid')).toHaveCount(5);
  await expect(page.locator('[data-testid="step-list"] > li').first()).toContainText("1");
});

test("[TC-19.6] an unknown task id renders the not-found state", async ({ page }) => {
  const ids = seed("base") as unknown as { missing: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.missing}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText(/task not found/i)).toBeVisible();
  await expect(page.getByRole("link", { name: /all tasks/i })).toBeVisible();
});

import { expect, test } from "@playwright/test";

import { registerAndSignIn } from "./helpers";

test("build a profile by hand, link evidence and see the history", async ({ page }) => {
  await registerAndSignIn(page, `e2e-profile-${Date.now()}@example.com`);
  await expect(page.getByText("No confirmed facts yet.")).toBeVisible();

  await page.getByRole("button", { name: "Add role" }).click();
  await page.getByLabel("Job title (required)").fill("Data Engineer");
  await page.getByLabel("Employer (required)").fill("Analytical Engines");
  await page.getByLabel("Start").first().fill("2019-03");
  await page.getByLabel("I work here now").check();
  await page.getByLabel("Highlights").fill("Built batch pipelines\nMentored two engineers");
  await page.getByRole("button", { name: "Add role" }).click();
  await expect(page.getByText("Data Engineer at Analytical Engines")).toBeVisible();
  await expect(page.getByText("Mar 2019 – Present")).toBeVisible();

  await page.getByRole("button", { name: "Add skill" }).click();
  await page.getByLabel("Skill (required)").fill("Python");
  await page.getByLabel("Proficiency").selectOption("advanced");
  await page.getByRole("button", { name: "Add skill" }).click();
  await expect(page.getByText("Version 2 · Added a skill")).toBeVisible();

  await page.getByRole("button", { name: "Link evidence for Python" }).click();
  await page.getByRole("checkbox", { name: /Data Engineer at Analytical Engines/ }).check();
  await page.getByRole("button", { name: "Save evidence" }).click();
  await expect(page.getByText("Used in: Data Engineer at Analytical Engines")).toBeVisible();

  await page.getByRole("link", { name: "History" }).click();
  await expect(page.getByRole("heading", { name: "Profile history" })).toBeVisible();
  await expect(page.getByText("Version 3")).toBeVisible();
  await expect(page.getByText(/Updated the evidence for Python/)).toBeVisible();
});

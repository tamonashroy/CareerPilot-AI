import { execFileSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test } from "@playwright/test";

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const PASSWORD = "a long end-to-end test password";

/** The development email sender logs each email, so the test reads the link from there. */
async function verificationLink(email: string): Promise<string> {
  for (let attempt = 0; attempt < 30; attempt++) {
    const logs = execFileSync("docker", ["compose", "logs", "worker", "--no-color"], {
      cwd: REPO_ROOT,
      encoding: "utf8",
    });
    const line = logs
      .split("\n")
      .reverse()
      .find((l) => l.includes("email_sent_to_console") && l.includes(`"to": "${email}"`));
    const link = line && /(https?:\/\/[^\s"\\]+\/verify-email#token=[\w-]+)/.exec(line)?.[1];
    if (link) return link;
    await new Promise((done) => setTimeout(done, 1000));
  }
  throw new Error(`No verification email for ${email} in the worker's log`);
}

test("register, confirm the email, sign in and sign out", async ({ page }) => {
  const email = `e2e-${Date.now()}@example.com`;

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Sign in", exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Create an account" }).click();
  // Wait for the new page: until it renders, the sign-in page's own Email field is still there.
  await expect(page.getByRole("heading", { name: "Create your account" })).toBeVisible();

  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Confirm password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: "Check your email" })).toBeVisible();

  await page.goto(await verificationLink(email));
  await expect(page.getByText("Your email address is confirmed.")).toBeVisible();
  // The token is removed from the address bar once read.
  await expect(page).toHaveURL(/\/verify-email$/);
  await page.getByRole("link", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Sign in", exact: true })).toBeVisible();

  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Account", exact: true })).toBeVisible();
  await expect(page.getByText("This browser", { exact: false })).toBeVisible();

  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in", exact: true })).toBeVisible();
  await page.goto("/account");
  await expect(page.getByRole("heading", { name: "Sign in", exact: true })).toBeVisible();
});

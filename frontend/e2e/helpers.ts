import { execFileSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { expect, type Page } from "@playwright/test";

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
export const PASSWORD = "a long end-to-end test password";

/** The development email sender logs each email, so tests read the link from there. */
export async function verificationLink(email: string): Promise<string> {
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

/** Registers a new account, confirms it through the emailed link, and signs in. */
export async function registerAndSignIn(page: Page, email: string): Promise<void> {
  await page.goto("/register");
  await expect(page.getByRole("heading", { name: "Create your account" })).toBeVisible();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Confirm password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: "Check your email" })).toBeVisible();

  await page.goto(await verificationLink(email));
  await expect(page.getByText("Your email address is confirmed.")).toBeVisible();
  await page.goto("/login");
  await expect(page.getByRole("heading", { name: "Sign in", exact: true })).toBeVisible();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Your profile", exact: true })).toBeVisible();
}

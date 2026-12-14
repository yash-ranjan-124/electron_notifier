import { expect, test } from "@playwright/test";

import { ORGANIZATION, api, signInAsAdmin, unique } from "./helpers";

// See fake-provider/idp.py. The API and the browser must both reach it at this address.
const ISSUER = process.env.E2E_ISSUER ?? "http://localhost:9000";

test("an employee signs in through the organization's provider", async ({ browser }) => {
  const email = `sso-${unique()}@example.com`;
  const admin = await (await browser.newContext()).newPage();
  await signInAsAdmin(admin);
  await api(admin, "POST", "/users", { name: "Sam Sample", email, role: "employee" });

  await admin.goto("/admin/settings");
  const form = admin.getByRole("form", { name: "Single sign-on" });
  await form.getByLabel("Issuer address").fill(ISSUER);
  await form.getByLabel("Client ID").fill("event-notifier");
  await form.getByLabel("Client secret").fill("any-secret");
  await form.getByRole("button", { name: "Save single sign-on" }).click();
  await expect(form.getByText("Single sign-on saved.")).toBeVisible();

  try {
    const employee = await (await browser.newContext()).newPage();
    await employee.goto(`/login?org=${ORGANIZATION}`);
    await employee.getByRole("button", { name: "Use single sign-on" }).click();
    await employee.getByLabel("Email").fill(email);
    await employee.getByRole("button", { name: "Sign in" }).click();
    await expect(employee.getByRole("heading", { name: "Upcoming events" })).toBeVisible();
    await expect(employee.getByText("Sam Sample")).toBeVisible();
  } finally {
    await api(admin, "DELETE", "/org/sso");
  }
});

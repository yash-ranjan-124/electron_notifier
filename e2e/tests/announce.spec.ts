import { expect, test } from "@playwright/test";

import {
  ORGANIZATION,
  api,
  ensureEmployees,
  linkIn,
  localTime,
  signInAsAdmin,
  unique,
  waitForMail,
} from "./helpers";

test("publishing reaches an employee, who answers from the email", async ({ browser, request }) => {
  const title = `Python meetup ${unique()}`;
  const admin = await (await browser.newContext()).newPage();
  await signInAsAdmin(admin);
  await ensureEmployees(admin);

  await admin.goto("/admin/events/new");
  await admin.getByLabel("Title").fill(title);
  await admin.getByLabel("Starts", { exact: true }).fill(localTime(10, "17:00"));
  await admin.getByLabel("Ends", { exact: true }).fill(localTime(10, "19:00"));
  await admin.getByLabel("Venue").fill("Room 4");
  await admin.getByLabel("Tags").fill("Python");
  await expect(admin.getByRole("status").filter({ hasText: "would be notified" })).toBeVisible();
  await admin.getByRole("button", { name: "Save draft" }).click();
  admin.once("dialog", (dialog) => dialog.accept());
  await admin.getByRole("button", { name: "Publish" }).click();
  await expect(admin.getByRole("button", { name: "Cancel event" })).toBeVisible();
  const eventPage = admin.url();

  // The employee follows the link, is asked to sign in, and comes back to the event.
  const announcement = await waitForMail(request, `New event: ${title}`);
  const employee = await (await browser.newContext()).newPage();
  await employee.goto(linkIn(announcement, "/api/v1/t/"));
  await employee.getByLabel("Organization").fill(ORGANIZATION);
  await employee.getByLabel("Email", { exact: true }).fill(announcement.to);
  await employee.getByRole("button", { name: "Email me a sign-in link" }).click();
  const signIn = await waitForMail(request, "Your sign-in link", announcement.to);
  await employee.goto(linkIn(signIn, "/verify#"));
  await employee.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(employee.getByRole("heading", { name: title })).toBeVisible();
  await employee.getByRole("button", { name: "Going", exact: true }).click();
  await expect(employee.getByRole("button", { name: "Going", exact: true })).toHaveAttribute(
    "aria-pressed",
    "true",
  );

  await admin.goto(eventPage);
  await expect(admin.getByText("Going", { exact: true }).locator("..")).toContainText("1");

  // A second announcement reaches the open tab without a reload.
  const unread = employee.getByRole("link", { name: /^Notifications/ });
  const before = Number((await unread.textContent())?.match(/\d+/)?.[0] ?? 0);
  const next = await api<{ id: string; version: number }>(admin, "POST", "/events", {
    title: `All hands ${unique()}`,
    venue: "Hall",
    starts_at_local: localTime(12, "10:00"),
    ends_at_local: localTime(12, "11:00"),
    timezone: "UTC",
    audience: { mode: "everyone", departments: [], locations: [] },
  });
  await api(admin, "POST", `/events/${next.id}/publish`, { version: next.version });
  await expect(unread).toContainText(String(before + 1));
});

import { expect, type APIRequestContext, type Page } from "@playwright/test";

export const ORGANIZATION = "demo";
export const ADMIN = { email: "admin@example.com", password: "demo-password" };

const MAIL_URL = process.env.E2E_MAIL_URL ?? "http://localhost:8025";
// Where the API finds the mock Workday: its name inside docker compose.
const WORKDAY = process.env.E2E_WORKDAY_URL ?? "http://mock-workday:8100";

/** Different on every run, so the journeys can be repeated on the same data. */
export const unique = () => Date.now().toString(36);

export function localTime(daysAhead: number, clock: string): string {
  const day = new Date(Date.now() + daysAhead * 86_400_000).toISOString().slice(0, 10);
  return `${day}T${clock}`;
}

export async function signInAsAdmin(page: Page): Promise<void> {
  await page.goto("/login");
  await page.getByLabel("Organization").fill(ORGANIZATION);
  await page.getByLabel("Email", { exact: true }).fill(ADMIN.email);
  await page.getByLabel("Password").fill(ADMIN.password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
}

/** Call the API as whoever is signed in on this page. */
export async function api<T>(page: Page, method: string, path: string, data?: object): Promise<T> {
  const cookies = await page.context().cookies();
  const csrf = cookies.find((cookie) => cookie.name === "csrf_token")?.value ?? "";
  const response = await page.request.fetch(`/api/v1${path}`, {
    method,
    data,
    headers: { "X-CSRF-Token": csrf },
  });
  expect(response.ok(), `${method} ${path}: ${await response.text()}`).toBeTruthy();
  return response.status() === 204 ? (undefined as T) : ((await response.json()) as T);
}

/** Connect the mock Workday and sync, unless an earlier run already did. */
export async function ensureEmployees(page: Page): Promise<void> {
  const people = () => api<{ total: number }>(page, "GET", "/users?size=1");
  if ((await people()).total > 100) return;
  await page.goto("/admin/workday");
  await page.getByLabel("Token address").fill(`${WORKDAY}/ccx/oauth2/demo/token`);
  await page
    .getByLabel("Report address")
    .fill(`${WORKDAY}/ccx/service/customreport2/demo/isu/Event_Notifier`);
  await page.getByLabel("Client ID").fill("mock-client");
  await page.getByLabel("Client secret").fill("mock-secret");
  await page.getByLabel("Refresh token").fill("mock-refresh-token");
  await page.getByRole("button", { name: "Save connection" }).click();
  await expect
    .poll(async () => (await people()).total, { timeout: 90_000 })
    .toBeGreaterThan(100);
}

type Mail = { to: string; text: string };

/** Wait for the newest email with this subject, from the Mailpit test inbox. */
export async function waitForMail(
  request: APIRequestContext,
  subject: string,
  to?: string,
): Promise<Mail> {
  const query = `subject:"${subject}"` + (to ? ` to:${to}` : "");
  let found: { ID: string; To: { Address: string }[] } | undefined;
  await expect
    .poll(
      async () => {
        const response = await request.get(`${MAIL_URL}/api/v1/search`, { params: { query } });
        found = (await response.json()).messages?.[0];
        return found !== undefined;
      },
      { message: `no email: ${query}`, timeout: 60_000 },
    )
    .toBe(true);
  const message = await (await request.get(`${MAIL_URL}/api/v1/message/${found!.ID}`)).json();
  return { to: found!.To[0].Address, text: message.Text };
}

export function linkIn(mail: Mail, containing: string): string {
  const link = mail.text.split(/\s+/).find((word) => word.includes(containing));
  expect(link, `no ${containing} link in: ${mail.text}`).toBeTruthy();
  return link!;
}

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { App } from "./App";

type Call = { method: string; path: string; body: unknown };
type Reply = { status?: number; body?: unknown };

let calls: Call[];
let routes: Record<string, (call: Call) => Reply>;

const me = { id: "u1", name: "Alex", email: "a@example.com", role: "org_admin", organization: "Acme" };
const org = {
  id: "o1",
  name: "Acme",
  slug: "acme",
  timezone: "Europe/London",
  default_reminder_minutes: [10080, 1440],
};
const saved = {
  id: "e1",
  title: "Python meetup",
  description: "",
  category_id: null,
  tags: ["Python"],
  venue: "Room 4",
  online_url: null,
  starts_at_local: "2099-07-15T18:00:00",
  ends_at_local: "2099-07-15T20:00:00",
  timezone: "Europe/London",
  capacity: null,
  reminder_minutes: [10080],
  notify_at_start: false,
  status: "draft",
  version: 3,
};

beforeEach(() => {
  calls = [];
  routes = {
    "GET /auth/me": () => ({ body: me }),
    "GET /org": () => ({ body: org }),
    "GET /categories": () => ({ body: [] }),
    "GET /timezones": () => ({ body: ["UTC", "Europe/London"] }),
    "GET /events/e1": () => ({ body: saved }),
  };
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const path = url.replace("/api/v1", "");
    const body = init.body ? JSON.parse(init.body as string) : null;
    const call = { method: init.method ?? "GET", path, body };
    calls.push(call);
    const route = routes[`${call.method} ${path.split("?")[0]}`];
    const reply = route ? route(call) : { status: 404, body: { detail: "No route" } };
    const text = reply.body === undefined ? null : JSON.stringify(reply.body);
    return new Response(text, { status: reply.status ?? 200 });
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function open(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const type = (label: RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

test("signed-out visitors can sign in with a password", async () => {
  let signedIn = false;
  routes["GET /auth/me"] = () => (signedIn ? { body: me } : { status: 401, body: {} });
  routes["POST /auth/refresh"] = () => ({ status: 401, body: {} });
  routes["GET /events"] = () => ({ body: { items: [], total: 0 } });
  routes["POST /auth/login"] = () => {
    signedIn = true;
    return { status: 204 };
  };
  open("/admin/events");
  await screen.findByRole("heading", { name: "Sign in" });
  type(/Organization/, "acme");
  type(/Email/, "a@example.com");
  type(/Password/, "secret");
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByText(/No events yet/)).toBeTruthy();
  expect(calls.find((call) => call.path === "/auth/login")?.body).toEqual({
    organization: "acme",
    email: "a@example.com",
    password: "secret",
  });
});

test("an expired session refreshes once and retries", async () => {
  let fresh = false;
  routes["GET /auth/me"] = () => (fresh ? { body: me } : { status: 401, body: {} });
  routes["POST /auth/refresh"] = () => {
    fresh = true;
    return { status: 204 };
  };
  routes["GET /events"] = () => ({ body: { items: [saved], total: 1 } });
  open("/admin/events");
  expect(await screen.findByText("Python meetup")).toBeTruthy();
  expect(calls.filter((call) => call.path === "/auth/refresh")).toHaveLength(1);
});

test("a new event starts from the organization's defaults and is saved as a draft", async () => {
  routes["POST /events"] = () => ({ status: 201, body: saved });
  open("/admin/events/new");
  await screen.findByRole("heading", { name: "New event" });
  type(/^Title/, "Python meetup");
  type(/^Starts/, "2099-07-15T18:00");
  type(/^Ends/, "2099-07-15T20:00");
  type(/^Tags/, "Python, , Community ");
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
  expect(await screen.findByRole("button", { name: "Publish" })).toBeTruthy();
  expect(calls.find((call) => call.method === "POST")?.body).toMatchObject({
    title: "Python meetup",
    starts_at_local: "2099-07-15T18:00",
    timezone: "Europe/London",
    tags: ["Python", "Community"],
    reminder_minutes: [10080, 1440],
  });
});

test("unsaved changes block publishing, and edits send the version", async () => {
  routes["PUT /events/e1"] = () => ({ body: { ...saved, title: "Renamed", version: 4 } });
  routes["POST /events/e1/publish"] = () => ({ body: { ...saved, status: "published", version: 5 } });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  open("/admin/events/e1");
  const button = (name: string) => screen.getByRole<HTMLButtonElement>("button", { name });
  await screen.findByRole("heading", { name: "Python meetup" });
  type(/^Title/, "Renamed");
  expect(button("Publish").disabled).toBe(true);
  fireEvent.click(button("Save changes"));
  await screen.findByRole("heading", { name: "Renamed" });
  fireEvent.click(button("Publish"));
  expect(await screen.findByRole("button", { name: "Cancel event" })).toBeTruthy();
  expect(calls.find((call) => call.method === "PUT")?.body).toMatchObject({ version: 3 });
  expect(calls.find((call) => call.path.endsWith("/publish"))?.body).toEqual({ version: 4 });
});

test("a conflicting edit keeps the typed text until the user reloads", async () => {
  routes["PUT /events/e1"] = () => ({ status: 409, body: { detail: "Someone else changed this" } });
  open("/admin/events/e1");
  await screen.findByRole("heading", { name: "Python meetup" });
  type(/^Title/, "Mine");
  fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
  expect((await screen.findByRole("alert")).textContent).toBe("Someone else changed this");
  expect(screen.getByLabelText<HTMLInputElement>(/^Title/).value).toBe("Mine");
  routes["GET /events/e1"] = () => ({ body: { ...saved, title: "Theirs", version: 4 } });
  fireEvent.click(screen.getByRole("button", { name: /reload/ }));
  await waitFor(() =>
    expect(screen.getByLabelText<HTMLInputElement>(/^Title/).value).toBe("Theirs"),
  );
});

test("employees do not see the admin area", async () => {
  routes["GET /auth/me"] = () => ({ body: { ...me, role: "employee" } });
  open("/admin/events");
  expect(await screen.findByText(/Your events will appear here/)).toBeTruthy();
  expect(screen.queryByText("New event")).toBeNull();
});

const connection = {
  token_url: "https://x.workday.com/token",
  report_url: "https://x.workday.com/report",
  client_id: "client",
  scheduled: true,
  incremental: false,
  last_sync_at: null,
};

test("held-back removals need a confirmation", async () => {
  const counts = { received: 1, created: 0, updated: 0, unchanged: 1, deactivated: 0, failed: 0 };
  const run = {
    id: "r1",
    kind: "full",
    status: "needs_review",
    counts,
    problems: [],
    message: "200 of 490 people are no longer in the report.",
    started_at: "2026-12-14T10:00:00Z",
    finished_at: "2026-12-14T10:00:05Z",
  };
  routes["GET /workday/connection"] = () => ({ body: connection });
  routes["GET /workday/sync-runs"] = () => ({ body: { active: false, items: [run] } });
  routes["POST /workday/sync"] = () => ({ status: 202 });
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  open("/admin/workday");
  const button = await screen.findByRole("button", { name: "Confirm removal and sync" });
  fireEvent.click(button);
  expect(calls.some((call) => call.path === "/workday/sync")).toBe(false);
  confirm.mockReturnValue(true);
  fireEvent.click(button);
  await waitFor(() =>
    expect(calls.find((call) => call.path === "/workday/sync")?.body).toEqual({
      confirm_removals: true,
    }),
  );
});

test("saving a connection without new secrets keeps the stored ones", async () => {
  routes["GET /workday/connection"] = () => ({ body: connection });
  routes["GET /workday/sync-runs"] = () => ({ body: { active: false, items: [] } });
  routes["PUT /workday/connection"] = () => ({ body: connection });
  open("/admin/workday");
  fireEvent.click(await screen.findByRole("button", { name: "Save connection" }));
  expect(await screen.findByText("Connection saved.")).toBeTruthy();
  expect(calls.find((call) => call.method === "PUT")?.body).toMatchObject({
    client_secret: null,
    refresh_token: null,
  });
});

test("an alias that is another tag warns before merging", async () => {
  const tag = (id: string, name: string) => ({ id, kind: "skill", name, aliases: [], people: 3 });
  routes["GET /tags"] = () => ({ body: [tag("t1", "JavaScript"), tag("t2", "JS")] });
  routes["PUT /tags/t1"] = () => ({ body: tag("t1", "JavaScript") });
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  open("/admin/tags");
  fireEvent.click(await screen.findByRole("button", { name: "Edit JavaScript" }));
  type(/^Aliases/, "js");
  fireEvent.click(screen.getByRole("button", { name: "Save and merge" }));
  await waitFor(() => expect(calls.some((call) => call.method === "PUT")).toBe(true));
  expect(confirm.mock.calls[0]?.[0]).toContain("Merge JS into JavaScript");
});

test("admins cannot change their own access", async () => {
  const person = {
    id: "u1",
    name: "Alex",
    email: "a@example.com",
    role: "org_admin",
    active: true,
    department: null,
    location: null,
    job_title: null,
    from_workday: false,
    tags: [],
  };
  const other = { ...person, id: "u2", name: "Sam", role: "employee" };
  routes["GET /users"] = () => ({ body: { items: [person, other], total: 2 } });
  open("/admin/employees");
  expect(await screen.findByRole("combobox", { name: "Role of Sam" })).toBeTruthy();
  expect(screen.queryByRole("combobox", { name: "Role of Alex" })).toBeNull();
});

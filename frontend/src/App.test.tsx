import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { App } from "./App";
import { rememberedPlace } from "./shared/returnTo";

const socket = vi.hoisted(() => ({ listeners: {} as Record<string, () => void> }));
vi.mock("socket.io-client", () => ({
  io: () => ({
    on: (name: string, listener: () => void) => (socket.listeners[name] = listener),
    io: { on: () => undefined },
    disconnect: () => undefined,
  }),
}));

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
  weekly_announcements: 5,
  retention_months: 24,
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
  audience: { mode: "matching", departments: [], locations: [] },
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
    "GET /events/audience-options": () => ({ body: { departments: ["Data"], locations: [], tags: [] } }),
    "POST /events/audience-preview": () => ({ body: { count: 12, sample: [], unknown_tags: [], without_ai: false } }),
    "GET /events/e1/activity": () => ({
      body: {
        announced: 12,
        clicked: 7,
        attended: 0,
        responses: { going: 1, interested: 2, declined: 0 },
        deliveries: {
          email: { sent: 10, pending: 2, skipped: 0, failed: 0 },
          push: { sent: 0, pending: 0, skipped: 0, failed: 0 },
        },
      },
    }),
    "GET /me/notifications": () => ({ body: { items: [], total: 0, unread: 0 } }),
  };
  localStorage.clear();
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
    <StrictMode>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[path]}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>
    </StrictMode>,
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
  expect(calls.find((call) => call.path === "/events")?.body).toMatchObject({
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
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  open("/admin/events/e1");
  const button = (name: string) => screen.getByRole<HTMLButtonElement>("button", { name });
  await screen.findByRole("heading", { name: "Python meetup" });
  type(/^Title/, "Renamed");
  expect(button("Publish").disabled).toBe(true);
  fireEvent.click(button("Save changes"));
  await screen.findByRole("heading", { name: "Renamed" });
  fireEvent.click(button("Publish"));
  expect(await screen.findByRole("button", { name: "Cancel event" })).toBeTruthy();
  expect(confirm.mock.calls[0]?.[0]).toContain("notify 12 people");
  expect(await screen.findByText("10 sent, 2 waiting")).toBeTruthy();
  expect(screen.getByText(/announcement has already gone out/)).toBeTruthy();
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

const mine = {
  id: "e1",
  title: "Python meetup",
  description: "Talks",
  category: null,
  tags: ["Python"],
  venue: "Room 4",
  online_url: null,
  starts_at: "2099-07-15T17:00:00Z",
  ends_at: "2099-07-15T19:00:00Z",
  starts_at_local: "2099-07-15T18:00:00",
  ends_at_local: "2099-07-15T20:00:00",
  timezone: "Europe/London",
  status: "published",
  places_left: 1,
  response: null as string | null,
  matching_tags: ["Python"],
  basis: "tags",
  attended: false,
  check_in_open: false,
};

test("employees see their events instead of the admin area", async () => {
  routes["GET /auth/me"] = () => ({ body: { ...me, role: "employee" } });
  routes["GET /me/events"] = () => ({ body: { items: [mine], total: 1 } });
  open("/admin/events");
  expect(await screen.findByText("Matches your profile: Python")).toBeTruthy();
  expect(screen.queryByText("New event")).toBeNull();
  expect(screen.queryByText("Manage events")).toBeNull();
});

test("responding, and withdrawing the response", async () => {
  routes["GET /me/events/e1"] = () => ({ body: mine });
  routes["PUT /me/events/e1/response"] = ({ body }) => ({
    body: { ...mine, response: (body as { response: string | null }).response, places_left: 0 },
  });
  open("/events/e1");
  const going = () => screen.getByRole<HTMLButtonElement>("button", { name: "Going" });
  await screen.findByRole("heading", { name: "Python meetup" });
  fireEvent.click(going());
  await waitFor(() => expect(going().getAttribute("aria-pressed")).toBe("true"));
  expect(going().disabled).toBe(false); // full, but this person has a place
  fireEvent.click(going());
  await waitFor(() => expect(going().getAttribute("aria-pressed")).toBe("false"));
  expect(going().disabled).toBe(true);
  expect(calls.filter((call) => call.method === "PUT").map((call) => call.body)).toEqual([
    { response: "going" },
    { response: null },
  ]);
});

test("a link from an email leads to its event after signing in", async () => {
  let signedIn = false;
  routes["GET /auth/me"] = () => (signedIn ? { body: me } : { status: 401, body: {} });
  routes["POST /auth/refresh"] = () => ({ status: 401, body: {} });
  routes["GET /me/events/e1"] = () => ({ body: mine });
  routes["POST /auth/login"] = () => {
    signedIn = true;
    return { status: 204 };
  };
  open("/events/e1?org=acme");
  await screen.findByRole("heading", { name: "Sign in" });
  expect(screen.getByLabelText<HTMLInputElement>(/Organization/).value).toBe("acme");
  type(/Email/, "a@example.com");
  type(/Password/, "secret");
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("heading", { name: "Python meetup" })).toBeTruthy();
});

test("a scanned code survives signing in and checks the person in", async () => {
  let signedIn = false;
  routes["GET /auth/me"] = () => (signedIn ? { body: me } : { status: 401, body: {} });
  routes["POST /auth/refresh"] = () => ({ status: 401, body: {} });
  routes["POST /auth/login"] = () => {
    signedIn = true;
    return { status: 204 };
  };
  routes["GET /me/events/e1"] = () => ({ body: mine });
  routes["POST /me/events/e1/check-in"] = () => ({ body: { ...mine, attended: true } });
  open("/check-in/e1#ABC234");
  await screen.findByRole("heading", { name: "Sign in" });
  type(/Organization/, "acme");
  type(/Email/, "a@example.com");
  type(/Password/, "secret");
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  fireEvent.click(await screen.findByRole("button", { name: "Check in" }));
  expect(await screen.findByText(/You are checked in/)).toBeTruthy();
  expect(calls.find((call) => call.path.endsWith("/check-in"))?.body).toEqual({ code: "ABC234" });
});

test("opening the online link during the event checks in", async () => {
  const online = { ...mine, venue: null, online_url: "https://meet.example.com/x" };
  let open_ = false;
  routes["GET /me/events/e1"] = () => ({ body: { ...online, check_in_open: open_ } });
  routes["POST /me/events/e1/join"] = () => ({
    body: { ...online, check_in_open: true, attended: true },
  });
  open("/events/e1");
  fireEvent.click(await screen.findByRole("link", { name: online.online_url }));
  expect(calls.some((call) => call.path.endsWith("/join"))).toBe(false);
  cleanup();
  open_ = true;
  open("/events/e1");
  fireEvent.click(await screen.findByRole("link", { name: online.online_url }));
  expect(await screen.findByText("You are checked in.")).toBeTruthy();
});

test("the attendance page marks people and reports unknown names in an import", async () => {
  const person = {
    user_id: "u2",
    name: "Sam",
    email: "sam@example.com",
    department: null,
    response: "going",
    attended_at: null as string | null,
    method: null as string | null,
  };
  routes["POST /events/e1/check-in-code"] = () => ({ body: { code: "ABC234" } });
  routes["GET /events/e1/attendance"] = () => ({
    body: { items: [person], total: 1, attended: 0, going: 1, walk_ins: 0 },
  });
  routes["PUT /events/e1/attendance"] = () => {
    person.attended_at = "2099-07-15T17:00:00Z";
    person.method = "manual";
    return { status: 204 };
  };
  routes["POST /events/e1/attendance/import"] = () => ({
    body: { added: 1, already: 0, unknown_count: 1, unknown: ["who@example.com"] },
  });
  open("/admin/events/e1/attendance");
  expect(await screen.findByText("ABC234")).toBeTruthy();
  fireEvent.click(await screen.findByLabelText("Sam attended"));
  expect(await screen.findByText("Marked by hand")).toBeTruthy();
  const file = new File(["Email\nwho@example.com"], "list.csv", { type: "text/csv" });
  fireEvent.change(screen.getByLabelText(/CSV file/), { target: { files: [file] } });
  expect(await screen.findByText(/1 not found: who@example.com/)).toBeTruthy();
  expect(calls.find((call) => call.path.endsWith("/import"))?.body).toEqual({
    csv: "Email\nwho@example.com",
  });
});

test("suggested tags are added only when clicked, and recommending explains its choices", async () => {
  routes["POST /events/suggest-tags"] = () => ({ body: { tags: ["Python", "SQL"], source: "similar" } });
  routes["POST /events/audience-preview"] = () => ({
    body: {
      count: 2,
      sample: [
        { name: "Pia", department: null, tags: ["Python"], basis: "tags" },
        { name: "Hal", department: null, tags: [], basis: "history" },
      ],
      unknown_tags: [],
      without_ai: true,
    },
  });
  open("/admin/events/e1");
  fireEvent.click(await screen.findByRole("button", { name: "Suggest tags" }));
  expect(screen.queryByRole("button", { name: "+ Python" })).toBeNull(); // used already
  const add = await screen.findByRole("button", { name: "+ SQL" });
  expect(screen.getByText(/simple guesses/)).toBeTruthy();
  fireEvent.click(add);
  expect((screen.getByLabelText(/^Tags/) as HTMLInputElement).value).toBe("Python, SQL");
  expect(await screen.findByText("All suggestions are added.")).toBeTruthy();

  fireEvent.click(screen.getByLabelText(/liked similar events/));
  expect(await screen.findByText(/Pia \(Python\), Hal \(liked similar events\)/)).toBeTruthy();
  expect(await screen.findByText(/AI model is not available/)).toBeTruthy();
  await waitFor(() =>
    expect(calls.at(-1)?.body).toMatchObject({ title: "Python meetup", tags: ["Python", "SQL"] }),
  );
});

test("the feed says why an event is suggested", async () => {
  const items = [
    { ...mine, id: "a", title: "A", basis: "related", matching_tags: ["SQL"] },
    { ...mine, id: "b", title: "B", basis: "history", matching_tags: [] },
  ];
  routes["GET /me/events"] = () => ({ body: { items, total: 2 } });
  open("/events");
  expect(await screen.findByText("Related to your profile: SQL")).toBeTruthy();
  expect(screen.getByText("Similar to events you showed interest in")).toBeTruthy();
});

const figures = {
  told: 40,
  clicked: 10,
  interested: 8,
  told_attended: 3,
  going: 5,
  going_held: 4,
  kept: 3,
  attended: 5,
  walk_ins: 2,
  unsubscribed: 1,
};
const overview = {
  event_count: 2,
  total: figures,
  events: [
    { id: "e1", title: "Big", category: null, starts_at_local: "2026-05-01T10:00:00", status: "completed", figures },
    { id: "e2", title: "Small", category: null, starts_at_local: "2026-05-01T10:00:00", status: "completed", figures: null },
  ],
  departments: [{ name: "Data", figures }],
  hidden_departments: 1,
  tags: [{ name: "Python", events: 1, figures }],
  period: "month",
  trend: [
    { start: "2026-04-01", events: 0, figures: null },
    { start: "2026-05-01", events: 2, figures },
  ],
  channels: [{ channel: "email", delivered: 20, clicked: 10 }],
  unsubscribed_topics: { all: 1 },
};

test("analytics shows rates, hides small groups and filters everything at once", async () => {
  routes["GET /analytics/overview"] = () => ({ body: overview });
  open("/admin/analytics");
  expect((await screen.findByText("Interest rate", { selector: "dt" })).nextSibling?.textContent).toBe("20%");
  expect(screen.getByText("Attendance rate", { selector: "dt" }).nextSibling?.textContent).toBe("75%");
  expect(screen.getByText("10 of 20")).toBeTruthy();
  expect(screen.getByText(/1 department is hidden/)).toBeTruthy();
  expect(screen.getByRole("row", { name: /Small/ }).textContent).toContain("fewer than 5 people");

  fireEvent.keyDown(screen.getByRole("img"), { key: "ArrowRight" });
  expect((await screen.findByRole("status")).textContent).toContain("25%Click rate");

  await screen.findByRole("option", { name: "Data" });
  fireEvent.change(screen.getByLabelText("Department"), { target: { value: "Data" } });
  await waitFor(() => expect(calls.at(-1)?.path).toContain("department=Data"));
});

test("analytics says so when a selection covers too few people", async () => {
  const none = { departments: [], tags: [], channels: [], trend: [], unsubscribed_topics: {} };
  routes["GET /analytics/overview"] = () => ({ body: { ...overview, ...none, total: null } });
  open("/admin/analytics?period=custom&from=2026-05-01&to=2026-05-02&department=Data");
  expect((await screen.findByRole("status")).textContent).toContain("fewer than 5 people");
  expect(calls.find((call) => call.path.startsWith("/analytics"))?.path).toBe(
    "/analytics/overview?from=2026-05-01&to=2026-05-02&department=Data",
  );
});

test("a live signal updates the unread count", async () => {
  let unread = 0;
  routes["GET /me/notifications"] = () => ({ body: { items: [], total: 0, unread } });
  open("/notifications");
  await screen.findByText(/Nothing yet/);
  expect(screen.queryByText("unread", { exact: false })).toBeNull();
  unread = 3;
  socket.listeners["changed"]?.();
  expect((await screen.findByRole("link", { name: /Notifications/ })).textContent).toBeTruthy();
  await waitFor(() =>
    expect(screen.getByRole("link", { name: /Notifications/ }).textContent).toContain("3 unread"),
  );
});

test("switching off a kind of email", async () => {
  const preferences = {
    email_off: [],
    push_off: [],
    muted_tags: [],
    muted: [],
    quiet_start: null,
    quiet_end: null,
  };
  const python = { id: "t1", kind: "skill", name: "Python" };
  routes["GET /me/profile"] = () => ({
    body: { timezone: "Europe/London", workday_tags: [python], interests: [], suggestions: [] },
  });
  routes["GET /me/preferences"] = () => ({ body: preferences });
  routes["PUT /me/preferences"] = ({ body }) => ({ body });
  open("/preferences");
  fireEvent.click(await screen.findByLabelText("Reminders of events you said yes to by email"));
  fireEvent.click(screen.getByLabelText("Python"));
  fireEvent.click(screen.getByLabelText(/quiet hours/));
  fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
  expect(await screen.findByText("Settings saved.")).toBeTruthy();
  expect(calls.find((call) => call.method === "PUT")?.body).toMatchObject({
    email_off: ["reminders"],
    push_off: [],
    muted_tags: ["t1"],
    quiet_start: "20:00",
    quiet_end: "08:00",
  });
  expect(screen.getByText(/cannot receive push messages/)).toBeTruthy(); // jsdom has no push
});

test("unsubscribing needs a click but no sign-in", async () => {
  routes["GET /unsubscribe/tok"] = () => ({ body: { organization: "Acme", topic: "reminders" } });
  routes["POST /unsubscribe/tok"] = () => ({ status: 204 });
  open("/unsubscribe#tok");
  const button = await screen.findByRole("button", { name: "Stop emails about reminders" });
  expect(calls.some((call) => call.method === "POST")).toBe(false);
  fireEvent.click(button);
  expect(await screen.findByText(/^Done/)).toBeTruthy();
  expect(calls.some((call) => call.path === "/auth/me")).toBe(false);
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

test("single sign-on needs the organization and then leaves for the provider", async () => {
  routes["GET /auth/me"] = () => ({ status: 401 });
  routes["POST /auth/refresh"] = () => ({ status: 401 });
  const assign = vi.fn();
  vi.stubGlobal("location", { ...window.location, assign });
  open("/login?sso_error=account");

  expect(await screen.findByText(/no active account here/)).toBeTruthy();
  const button = screen.getByRole("button", { name: "Use single sign-on" });
  fireEvent.click(button);
  expect(screen.getByText("Enter your organization first.")).toBeTruthy();
  fireEvent.change(screen.getByLabelText(/Organization/), { target: { value: "acme" } });
  fireEvent.click(button);
  expect(assign).toHaveBeenCalledWith("/api/v1/auth/sso/start?organization=acme");
  vi.unstubAllGlobals();
});

test("a remembered page is only ever one of ours", () => {
  const stored = (value: string) => {
    localStorage.setItem("return-to", value);
    return rememberedPlace();
  };
  expect(stored("not json")).toBeNull();
  expect(stored(JSON.stringify({ path: "//evil.example", at: Date.now() }))).toBeNull();
  expect(stored(JSON.stringify({ path: "https://evil.example", at: Date.now() }))).toBeNull();
  expect(stored(JSON.stringify({ path: "/events/e1", at: Date.now() }))).toBe("/events/e1");
});

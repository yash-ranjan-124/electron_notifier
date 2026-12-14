export type Role = "platform_admin" | "org_admin" | "event_manager" | "employee";

export type Me = { id: string; name: string; email: string; role: Role; organization: string };

export type Organization = {
  id: string;
  name: string;
  slug: string;
  timezone: string;
  default_reminder_minutes: number[];
  weekly_announcements: number;
  retention_months: number;
};

export type SsoSettings = {
  configured: boolean;
  issuer: string;
  client_id: string;
  required: boolean;
  redirect_uri: string;
};

export type Person = {
  id: string;
  name: string;
  email: string;
  role: Role;
  active: boolean;
  department: string | null;
  location: string | null;
  job_title: string | null;
  from_workday: boolean;
  can_delete: boolean;
  tags: { kind: TagKind; name: string }[];
};

export type PersonPage = { items: Person[]; total: number };

export type TagKind = "skill" | "interest" | "group";

export type Tag = { id: string; kind: TagKind; name: string; aliases: string[]; people: number };

export type WorkdayConnection = {
  token_url: string;
  report_url: string;
  client_id: string;
  scheduled: boolean;
  incremental: boolean;
  last_sync_at: string | null;
};

export type SyncRun = {
  id: string;
  kind: "full" | "incremental";
  status: "running" | "succeeded" | "needs_review" | "failed";
  counts: Record<"received" | "created" | "updated" | "unchanged" | "deactivated" | "failed", number>;
  problems: { row: number; external_id: string | null; message: string }[];
  message: string | null;
  started_at: string;
  finished_at: string | null;
};

export type SyncHistory = { active: boolean; items: SyncRun[] };

export type Category = { id: string; name: string };

export type EventStatus = "draft" | "published" | "completed" | "cancelled";

export type Audience = {
  mode: "matching" | "recommended" | "everyone";
  departments: string[];
  locations: string[];
};

export type AudienceOptions = { departments: string[]; locations: string[]; tags: string[] };

export type AudiencePreview = {
  count: number;
  sample: { name: string; department: string | null; tags: string[]; basis: Basis }[];
  unknown_tags: string[];
  without_ai: boolean;
};

export type Activity = {
  announced: number;
  responses: Record<Response, number>;
  deliveries: Record<"email" | "push", Record<"pending" | "sent" | "skipped" | "failed", number>>;
  clicked: number | null; // null when too few people were told to show it
  attended: number;
};

export type EventFields = {
  title: string;
  description: string;
  category_id: string | null;
  tags: string[];
  venue: string | null;
  online_url: string | null;
  /** Wall-clock times in `timezone`, without an offset. */
  starts_at_local: string;
  ends_at_local: string;
  timezone: string;
  capacity: number | null;
  audience: Audience;
  reminder_minutes: number[];
  notify_at_start: boolean;
};

export type Event = EventFields & { id: string; status: EventStatus; version: number };

export type EventPage = { items: Event[]; total: number };

export type Response = "interested" | "going" | "declined";

export type MyEvent = {
  id: string;
  title: string;
  description: string;
  category: string | null;
  tags: string[];
  venue: string | null;
  online_url: string | null;
  starts_at: string;
  ends_at: string;
  starts_at_local: string;
  ends_at_local: string;
  timezone: string;
  status: EventStatus;
  places_left: number | null;
  response: Response | null;
  matching_tags: string[]; // the person's tags behind the suggestion
  basis: Basis | null;
  attended: boolean;
  check_in_open: boolean;
};

export type MyEventPage = { items: MyEvent[]; total: number };

export type Notification = {
  id: string;
  event_id: string;
  title: string;
  body: string;
  reason: string;
  created_at: string;
  read: boolean;
};

export type NotificationPage = { items: Notification[]; total: number; unread: number };

export type ProfileTag = { id: string; kind: TagKind; name: string };

export type Profile = {
  timezone: string;
  workday_tags: ProfileTag[];
  interests: ProfileTag[];
  suggestions: string[];
};

export type Topic = "announcements" | "reminders" | "updates";

export type Preferences = {
  email_off: Topic[];
  push_off: Topic[];
  muted_tags: string[];
  muted: { id: string; name: string }[];
  quiet_start: string | null;
  quiet_end: string | null;
};

export type AttendancePage = {
  items: {
    user_id: string;
    name: string;
    email: string;
    department: string | null;
    response: Response | null;
    attended_at: string | null;
    method: "code" | "online" | "manual" | "import" | null;
  }[];
  total: number;
  attended: number;
  going: number;
  walk_ins: number;
};

export type ImportResult = {
  added: number;
  already: number;
  unknown_count: number;
  unknown: string[];
};

/** Described at Figures in backend/app/services/analytics.py. */
export type Figures = {
  told: number;
  clicked: number;
  interested: number;
  told_attended: number;
  going: number;
  going_held: number;
  kept: number;
  attended: number;
  walk_ins: number;
  unsubscribed: number;
};

/** Where figures is null, the group is too small to show. */
export type Overview = {
  event_count: number;
  total: Figures | null;
  events: {
    id: string;
    title: string;
    category: string | null;
    starts_at_local: string;
    status: EventStatus;
    figures: Figures | null;
  }[];
  departments: { name: string | null; figures: Figures }[];
  hidden_departments: number;
  tags: { name: string; events: number; figures: Figures }[];
  period: "week" | "month";
  trend: { start: string; events: number; figures: Figures | null }[];
  channels: { channel: "email" | "push" | "in_app"; delivered: number; clicked: number }[];
  unsubscribed_topics: Record<string, number>;
};

/** Why an event was chosen for someone. */
export type Basis = "tags" | "related" | "history" | "explore";

export type TagSuggestions = { tags: string[]; source: "model" | "similar" | "words" };

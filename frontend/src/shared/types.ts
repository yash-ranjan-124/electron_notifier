export type Role = "platform_admin" | "org_admin" | "event_manager" | "employee";

export type Me = { id: string; name: string; email: string; role: Role; organization: string };

export type Organization = {
  id: string;
  name: string;
  slug: string;
  timezone: string;
  default_reminder_minutes: number[];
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
  reminder_minutes: number[];
  notify_at_start: boolean;
};

export type Event = EventFields & { id: string; status: EventStatus; version: number };

export type EventPage = { items: Event[]; total: number };

export type Role = "platform_admin" | "org_admin" | "event_manager" | "employee";

export type Me = { id: string; name: string; email: string; role: Role; organization: string };

export type Organization = {
  id: string;
  name: string;
  slug: string;
  timezone: string;
  default_reminder_minutes: number[];
};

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

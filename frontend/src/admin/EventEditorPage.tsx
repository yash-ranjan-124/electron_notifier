import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { request } from "../shared/api";
import { Reminders } from "../shared/Reminders";
import type {
  AudiencePreview,
  Category,
  Event,
  EventFields,
  Organization,
} from "../shared/types";
import { Button, ErrorNote, Field, StatusBadge, TimezoneSelect, inputClass } from "../shared/ui";
import { ActivitySummary } from "./ActivitySummary";
import { AudienceFields, countPeople } from "./AudienceFields";
import { SuggestTags } from "./SuggestTags";

function toFields(event: Event): EventFields {
  const { id: _id, status: _status, version: _version, ...fields } = event;
  return {
    ...fields,
    // datetime-local inputs want minutes, not seconds.
    starts_at_local: event.starts_at_local.slice(0, 16),
    ends_at_local: event.ends_at_local.slice(0, 16),
  };
}

function emptyFields(org: Organization): EventFields {
  return {
    title: "",
    description: "",
    category_id: null,
    tags: [],
    venue: null,
    online_url: null,
    starts_at_local: "",
    ends_at_local: "",
    timezone: org.timezone,
    capacity: null,
    audience: { mode: "matching", departments: [], locations: [] },
    reminder_minutes: org.default_reminder_minutes,
    notify_at_start: false,
  };
}

export function EventEditorPage() {
  const { id } = useParams();
  const client = useQueryClient();
  const event = useQuery({
    queryKey: ["event", id],
    queryFn: () => request<Event>("GET", `/events/${id}`),
    enabled: id !== undefined,
    // A background refetch must not replace what someone is typing.
    staleTime: Infinity,
    gcTime: 0,
  });
  const org = useQuery({
    queryKey: ["org"],
    queryFn: () => request<Organization>("GET", "/org"),
  });
  const categories = useQuery({
    queryKey: ["categories"],
    queryFn: () => request<Category[]>("GET", "/categories"),
  });

  const error = event.error ?? org.error ?? categories.error;
  if (error) return <ErrorNote error={error} />;
  if (!org.data || !categories.data || (id !== undefined && !event.data)) {
    return <p>Loading event…</p>;
  }
  return (
    <EventForm
      // Start again from the saved state after each save or reload.
      key={event.data ? `${event.data.id}:${event.data.version}` : "new"}
      event={event.data ?? null}
      initial={event.data ? toFields(event.data) : emptyFields(org.data)}
      categories={categories.data}
      onReload={() => client.refetchQueries({ queryKey: ["event", id] })}
    />
  );
}

type Action = "save" | "publish" | "cancel" | "delete";

const CONFIRM: Partial<Record<Action, string>> = {
  cancel: "Cancel this event? Everyone who is interested or going will be told. This cannot be undone.",
  delete: "Delete this draft? This cannot be undone.",
};

export function EventForm({
  event,
  initial,
  categories,
  onReload,
}: {
  event: Event | null;
  initial: EventFields;
  categories: Category[];
  onReload: () => void;
}) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const [fields, setFields] = useState(initial);
  const [tags, setTags] = useState(initial.tags.join(", "));
  const [dirty, setDirty] = useState(false);

  const tagList = tags.split(",").map((tag) => tag.trim()).filter(Boolean);

  const about = {
    title: fields.title,
    description: fields.description,
    category_id: fields.category_id,
  };

  function set<K extends keyof EventFields>(name: K, value: EventFields[K]) {
    setFields((current) => ({ ...current, [name]: value }));
    setDirty(true);
  }

  const run = useMutation({
    mutationFn: async (action: Action) => {
      const url = event ? `/events/${event.id}` : "/events";
      const version = event?.version;
      if (action === "delete") return request<null>("DELETE", url);
      if (action !== "save") return request<Event>("POST", `${url}/${action}`, { version });
      const body = { ...fields, tags: tagList };
      return event
        ? request<Event>("PUT", url, { ...body, version })
        : request<Event>("POST", url, body);
    },
    onSuccess: (saved) => {
      void client.invalidateQueries({ queryKey: ["events"] });
      if (!saved) {
        navigate("/admin/events");
        return;
      }
      client.setQueryData(["event", saved.id], saved);
      if (!event) navigate(`/admin/events/${saved.id}`, { replace: true });
    },
  });

  // Counting first lets the question say how many people are about to be told.
  const preview = useMutation({
    mutationFn: () =>
      request<AudiencePreview>("POST", "/events/audience-preview", {
        ...about,
        tags: tagList,
        audience: fields.audience,
      }),
    onSuccess: ({ count }) => {
      const question =
        count === 0
          ? "Nobody matches this event, so nobody will be told. Publish anyway?"
          : `Publish this event and notify ${countPeople(count)}?`;
      if (window.confirm(question)) run.mutate("publish");
    },
  });
  const busy = run.isPending || preview.isPending;

  function start(action: Action) {
    const question = CONFIRM[action];
    if (!question || window.confirm(question)) run.mutate(action);
  }

  const editable = !event || event.status === "draft" || event.status === "published";

  return (
    <>
      <Link to="/admin/events" className="text-sm text-indigo-700 hover:underline">
        ← All events
      </Link>
      <div className="mt-2 mb-5 flex items-center gap-3">
        <h1 className="text-2xl font-semibold">{event ? event.title : "New event"}</h1>
        {event && <StatusBadge status={event.status} />}
        {(event?.status === "published" || event?.status === "completed") && (
          <Link
            to={`/admin/events/${event.id}/attendance`}
            className="ml-auto text-sm text-indigo-700 underline"
          >
            Attendance and check-in
          </Link>
        )}
      </div>
      {event && event.status !== "draft" && <ActivitySummary eventId={event.id} />}
      <form
        className="space-y-5 rounded-lg border border-slate-200 bg-white p-6"
        onSubmit={(submitted) => {
          submitted.preventDefault();
          start("save");
        }}
      >
        <fieldset disabled={!editable} className="space-y-5">
          <Field label="Title">
            <input
              className={inputClass}
              value={fields.title}
              onChange={(e) => set("title", e.target.value)}
              maxLength={200}
              required
            />
          </Field>
          <Field label="Description">
            <textarea
              className={inputClass}
              rows={5}
              value={fields.description}
              onChange={(e) => set("description", e.target.value)}
              maxLength={10000}
            />
          </Field>
          <div className="grid gap-5 sm:grid-cols-3">
            <Field label="Starts">
              <input
                className={inputClass}
                type="datetime-local"
                value={fields.starts_at_local}
                onChange={(e) => set("starts_at_local", e.target.value)}
                required
              />
            </Field>
            <Field label="Ends">
              <input
                className={inputClass}
                type="datetime-local"
                value={fields.ends_at_local}
                min={fields.starts_at_local}
                onChange={(e) => set("ends_at_local", e.target.value)}
                required
              />
            </Field>
            <Field label="Time zone">
              <TimezoneSelect value={fields.timezone} onChange={(zone) => set("timezone", zone)} />
            </Field>
          </div>
          <div className="grid gap-5 sm:grid-cols-2">
            <Field label="Venue" hint="Needs a venue or an online link before publishing">
              <input
                className={inputClass}
                value={fields.venue ?? ""}
                onChange={(e) => set("venue", e.target.value || null)}
                maxLength={300}
              />
            </Field>
            <Field label="Online link">
              <input
                className={inputClass}
                type="url"
                placeholder="https://"
                value={fields.online_url ?? ""}
                onChange={(e) => set("online_url", e.target.value || null)}
              />
            </Field>
            <Field label="Category">
              <select
                className={inputClass}
                value={fields.category_id ?? ""}
                onChange={(e) => set("category_id", e.target.value || null)}
              >
                <option value="">None</option>
                {categories.map((category) => (
                  <option key={category.id} value={category.id}>
                    {category.name}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Capacity" hint="Leave empty for no limit">
              <input
                className={inputClass}
                type="number"
                min={1}
                value={fields.capacity ?? ""}
                onChange={(e) => set("capacity", e.target.value ? Number(e.target.value) : null)}
              />
            </Field>
          </div>
          <Field label="Tags" hint="Separate with commas, for example: Python, Leadership">
            <input
              className={inputClass}
              value={tags}
              onChange={(e) => {
                setTags(e.target.value);
                setDirty(true);
              }}
            />
          </Field>
          <SuggestTags
            title={fields.title}
            description={fields.description}
            used={tagList}
            onAdd={(tag) => {
              setTags([...tagList, tag].join(", "));
              setDirty(true);
            }}
          />
          <AudienceFields
            value={fields.audience}
            tags={tagList}
            about={about}
            announced={event !== null && event.status !== "draft"}
            onChange={(value) => set("audience", value)}
          />
          <Reminders
            value={fields.reminder_minutes}
            onChange={(value) => set("reminder_minutes", value)}
          />
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={fields.notify_at_start}
              onChange={(e) => set("notify_at_start", e.target.checked)}
            />
            Also notify people who are going when the event starts
          </label>
        </fieldset>

        <ErrorNote error={run.error ?? preview.error} />
        {event && run.error && (
          <Button look="secondary" onClick={onReload}>
            Discard my changes and reload
          </Button>
        )}
        {editable && (
          <div className="flex flex-wrap items-center gap-3 border-t border-slate-200 pt-5">
            <Button type="submit" disabled={busy || (event !== null && !dirty)}>
              {event ? "Save changes" : "Save draft"}
            </Button>
            {event?.status === "draft" && (
              <>
                <Button
                  look="secondary"
                  disabled={busy || dirty}
                  onClick={() => preview.mutate()}
                >
                  Publish
                </Button>
                <Button look="danger" disabled={busy} onClick={() => start("delete")}>
                  Delete draft
                </Button>
              </>
            )}
            {event?.status === "published" && (
              <Button
                look="danger"
                disabled={busy || dirty}
                onClick={() => start("cancel")}
              >
                Cancel event
              </Button>
            )}
            {event && dirty && (
              <span className="text-sm text-slate-600">You have unsaved changes</span>
            )}
          </div>
        )}
      </form>
    </>
  );
}

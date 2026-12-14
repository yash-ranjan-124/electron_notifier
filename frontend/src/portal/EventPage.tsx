import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router";

import { request } from "../shared/api";
import type { MyEvent, Response } from "../shared/types";
import { Button, ErrorNote, formatLocal } from "../shared/ui";
import { CheckInForm, eventKey } from "./CheckIn";
import { Why } from "./Why";

const CHOICES: { value: Response; label: string }[] = [
  { value: "going", label: "Going" },
  { value: "interested", label: "Interested" },
  { value: "declined", label: "Not for me" },
];

export function EventPage() {
  const { id } = useParams();
  const client = useQueryClient();
  const key = eventKey(id);
  const event = useQuery({
    queryKey: key,
    queryFn: () => request<MyEvent>("GET", `/me/events/${id}`),
  });
  const respond = useMutation({
    mutationFn: (response: Response | null) =>
      request<MyEvent>("PUT", `/me/events/${id}/response`, { response }),
    onSuccess: (saved) => {
      client.setQueryData(key, saved);
      return client.invalidateQueries({ queryKey: ["my-events", "list"] });
    },
    // It may have filled up or been cancelled in the meantime.
    onError: () => client.invalidateQueries({ queryKey: key }),
  });

  const join = useMutation({
    mutationFn: () => request<MyEvent>("POST", `/me/events/${id}/join`),
    onSuccess: (saved) => client.setQueryData(key, saved),
  });

  if (event.error) return <ErrorNote error={event.error} />;
  if (!event.data) return <p>Loading event…</p>;
  const item = event.data;
  const open = item.status === "published" && new Date(item.ends_at) > new Date();

  return (
    <article className="max-w-2xl space-y-5">
      <Link to="/events" className="text-sm text-indigo-700 hover:underline">
        ← Upcoming events
      </Link>
      <h1 className="text-2xl font-semibold">{item.title}</h1>
      {item.status === "cancelled" && (
        <p role="status" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-900">
          This event has been cancelled.
        </p>
      )}
      <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 rounded-lg border border-slate-200 bg-white p-5 text-sm">
        <dt className="text-slate-600">Starts</dt>
        <dd>
          {formatLocal(item.starts_at_local)} ({item.timezone})
        </dd>
        <dt className="text-slate-600">Ends</dt>
        <dd>{formatLocal(item.ends_at_local)}</dd>
        {item.venue && (
          <>
            <dt className="text-slate-600">Venue</dt>
            <dd>{item.venue}</dd>
          </>
        )}
        {item.online_url && (
          <>
            <dt className="text-slate-600">Online</dt>
            <dd>
              <a
                href={item.online_url}
                target="_blank"
                rel="noreferrer"
                onClick={() => item.check_in_open && !item.attended && join.mutate()}
                className="break-all text-indigo-700 underline"
              >
                {item.online_url}
              </a>
              {item.check_in_open && !item.attended && (
                <span className="block text-slate-600">Opening the link checks you in.</span>
              )}
            </dd>
          </>
        )}
        {item.category && (
          <>
            <dt className="text-slate-600">Category</dt>
            <dd>{item.category}</dd>
          </>
        )}
        {item.places_left !== null && (
          <>
            <dt className="text-slate-600">Places left</dt>
            <dd>{item.places_left}</dd>
          </>
        )}
        {(item.basis === "history" || item.matching_tags.length > 0) && (
          <>
            <dt className="text-slate-600">Why you see this</dt>
            <dd>
              <Why event={item} />
            </dd>
          </>
        )}
      </dl>
      {item.attended && (
        <p role="status" className="rounded-md bg-green-50 px-3 py-2 text-sm text-green-900">
          You are checked in.
        </p>
      )}
      {item.check_in_open && !item.attended && item.venue && <CheckInForm eventId={item.id} />}
      {item.description && <p className="whitespace-pre-wrap">{item.description}</p>}
      {open && (
        <div>
          <div className="flex flex-wrap gap-3" role="group" aria-label="Your response">
            {CHOICES.map(({ value, label }) => (
              <Button
                key={value}
                look={item.response === value ? "primary" : "secondary"}
                aria-pressed={item.response === value}
                disabled={
                  respond.isPending ||
                  (value === "going" && item.places_left === 0 && item.response !== "going")
                }
                onClick={() => respond.mutate(item.response === value ? null : value)}
              >
                {label}
              </Button>
            ))}
          </div>
          <p className="mt-2 text-sm text-slate-600">
            Choose Going or Interested to get reminders and hear about changes.
          </p>
        </div>
      )}
      <ErrorNote error={respond.error ?? join.error} />
    </article>
  );
}

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router";

import { request } from "../shared/api";
import type { EventPage } from "../shared/types";
import { Button, ErrorNote, StatusBadge, inputClass } from "../shared/ui";

const PAGE_SIZE = 20;

/** The value is already a wall-clock time, so format it without converting zones. */
export function formatLocal(local: string): string {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "UTC",
  }).format(new Date(`${local}Z`));
}

export function EventListPage() {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const page = Math.max(1, Number(params.get("page")) || 1);

  const events = useQuery({
    queryKey: ["events", status, page],
    queryFn: () => {
      const query = new URLSearchParams({ page: String(page), size: String(PAGE_SIZE) });
      if (status) query.set("status", status);
      return request<EventPage>("GET", `/events?${query}`);
    },
    placeholderData: keepPreviousData,
  });

  const go = (next: number) =>
    setParams({ ...(status ? { status } : {}), page: String(next) });

  return (
    <>
      <div className="mb-5 flex flex-wrap items-center gap-4">
        <h1 className="mr-auto text-2xl font-semibold">Events</h1>
        <div className="w-44">
          <select
            aria-label="Filter by status"
            className={inputClass}
            value={status}
            onChange={(event) => setParams(event.target.value ? { status: event.target.value } : {})}
          >
            <option value="">All statuses</option>
            <option value="draft">Draft</option>
            <option value="published">Published</option>
            <option value="completed">Completed</option>
            <option value="cancelled">Cancelled</option>
          </select>
        </div>
        <Link
          to="/admin/events/new"
          className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700"
        >
          New event
        </Link>
      </div>
      <ErrorNote error={events.error} />
      {events.isPending && <p>Loading events…</p>}
      {events.data?.total === 0 && (
        <p className="rounded-lg border border-dashed border-slate-300 p-10 text-center text-slate-600">
          {status ? `No ${status} events.` : "No events yet. Create the first one."}
        </p>
      )}
      {events.data && events.data.items.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-slate-600">
              <tr>
                <th className="px-4 py-3 font-medium">Event</th>
                <th className="px-4 py-3 font-medium">Starts</th>
                <th className="px-4 py-3 font-medium">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {events.data.items.map((event) => (
                <tr key={event.id}>
                  <td className="px-4 py-3">
                    <Link to={`/admin/events/${event.id}`} className="font-medium text-indigo-700 hover:underline">
                      {event.title}
                    </Link>
                    <div className="text-slate-500">{event.venue ?? event.online_url ?? "No venue yet"}</div>
                  </td>
                  <td className="px-4 py-3">
                    {formatLocal(event.starts_at_local)}
                    <div className="text-slate-500">{event.timezone}</div>
                  </td>
                  <td className="px-4 py-3">
                    <StatusBadge status={event.status} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {events.data && events.data.total > PAGE_SIZE && (
        <div className="mt-4 flex items-center gap-3 text-sm">
          <Button look="secondary" disabled={page === 1} onClick={() => go(page - 1)}>
            Previous
          </Button>
          <span>
            Page {page} of {Math.ceil(events.data.total / PAGE_SIZE)}
          </span>
          <Button
            look="secondary"
            disabled={page * PAGE_SIZE >= events.data.total}
            onClick={() => go(page + 1)}
          >
            Next
          </Button>
        </div>
      )}
    </>
  );
}

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router";

import { request } from "../shared/api";
import type { MyEventPage } from "../shared/types";
import { ErrorNote, Pager, formatLocal } from "../shared/ui";

const PAGE_SIZE = 20;

const VIEWS = {
  for_you: { label: "For you", empty: "Nothing matches your interests right now." },
  mine: { label: "My events", empty: "You have not said yes to an upcoming event." },
  all: { label: "All events", empty: "There are no upcoming events." },
};
type View = keyof typeof VIEWS;

const ANSWERS = { going: "You are going", interested: "You are interested", declined: "Not going" };

export function FeedPage() {
  const [params, setParams] = useSearchParams();
  const asked = params.get("view") ?? "";
  const view: View = asked in VIEWS ? (asked as View) : "for_you";
  const page = Math.max(1, Number(params.get("page")) || 1);
  const events = useQuery({
    queryKey: ["my-events", "list", view, page],
    queryFn: () =>
      request<MyEventPage>("GET", `/me/events?view=${view}&page=${page}&size=${PAGE_SIZE}`),
    placeholderData: keepPreviousData,
  });

  return (
    <>
      <h1 className="mb-4 text-2xl font-semibold">Upcoming events</h1>
      <div className="mb-5 flex gap-2" role="group" aria-label="Which events to show">
        {Object.entries(VIEWS).map(([name, { label }]) => (
          <button
            key={name}
            type="button"
            aria-pressed={name === view}
            className={`rounded-full px-4 py-1.5 text-sm ${
              name === view ? "bg-indigo-600 text-white" : "border border-slate-300 bg-white"
            }`}
            onClick={() => setParams({ view: name })}
          >
            {label}
          </button>
        ))}
      </div>
      <ErrorNote error={events.error} />
      {events.isPending && <p>Loading events…</p>}
      {events.data?.total === 0 && (
        <div className="rounded-lg border border-dashed border-slate-300 p-10 text-center text-slate-600">
          <p>{VIEWS[view].empty}</p>
          {view === "for_you" && (
            <Link to="/preferences" className="text-indigo-700 underline">
              Add an interest
            </Link>
          )}
        </div>
      )}
      <ul className="space-y-3">
        {events.data?.items.map((event) => (
          <li key={event.id} className="rounded-lg border border-slate-200 bg-white p-5">
            <Link
              to={`/events/${event.id}`}
              className="text-lg font-medium text-indigo-700 hover:underline"
            >
              {event.title}
            </Link>
            <p className="text-sm text-slate-700">
              {formatLocal(event.starts_at_local)} ({event.timezone}) · {event.venue ?? "Online"}
            </p>
            <p className="mt-2 flex flex-wrap gap-x-4 text-sm text-slate-600">
              {event.response && (
                <strong className="text-slate-900">{ANSWERS[event.response]}</strong>
              )}
              {event.matching_tags.length > 0 && (
                <span>Matches your profile: {event.matching_tags.join(", ")}</span>
              )}
              {event.places_left === 0 && <span>Full</span>}
            </p>
          </li>
        ))}
      </ul>
      {events.data && (
        <Pager
          page={page}
          size={PAGE_SIZE}
          total={events.data.total}
          onPage={(next) => setParams({ view, page: String(next) })}
        />
      )}
    </>
  );
}

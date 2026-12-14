import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { QRCodeSVG } from "qrcode.react";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { request } from "../shared/api";
import type { AttendancePage as Page, Event, ImportResult } from "../shared/types";
import { Button, ErrorNote, Field, Pager, inputClass } from "../shared/ui";

const PAGE_SIZE = 50;

const METHODS = {
  code: "Checked in",
  online: "Joined online",
  manual: "Marked by hand",
  import: "Imported",
};
const ANSWERS = { going: "Going", interested: "Interested", declined: "Not going" };

export function AttendancePage() {
  const { id } = useParams();
  const event = useQuery({
    queryKey: ["event-title", id],
    queryFn: () => request<Event>("GET", `/events/${id}`),
  });
  if (event.error) return <ErrorNote error={event.error} />;
  if (!event.data) return <p>Loading event…</p>;
  return (
    <div className="space-y-6">
      <div>
        <Link to={`/admin/events/${id}`} className="text-sm text-indigo-700 hover:underline">
          ← {event.data.title}
        </Link>
        <h1 className="mt-2 text-2xl font-semibold">Attendance</h1>
      </div>
      <CheckInCode eventId={event.data.id} />
      <People eventId={event.data.id} />
      <Import eventId={event.data.id} />
    </div>
  );
}

function CheckInCode({ eventId }: { eventId: string }) {
  const client = useQueryClient();
  const key = ["check-in-code", eventId];
  const path = `/events/${eventId}/check-in-code`;
  const code = useQuery({
    queryKey: key,
    queryFn: () => request<{ code: string }>("POST", path),
    staleTime: Infinity,
  });
  const replace = useMutation({
    mutationFn: () => request<{ code: string }>("POST", `${path}?replace=true`),
    onSuccess: (next) => client.setQueryData(key, next),
  });
  return (
    <section className="flex flex-wrap items-center gap-8 rounded-lg border border-slate-200 bg-white p-6">
      <ErrorNote error={code.error ?? replace.error} />
      {code.data && (
        <>
          <QRCodeSVG
            // After '#', so the code does not end up in server logs.
            value={`${window.location.origin}/check-in/${eventId}#${code.data.code}`}
            size={200}
            marginSize={2}
            title="QR code for checking in"
          />
          <div className="max-w-md space-y-3">
            <h2 className="text-lg font-semibold">Check in at the venue</h2>
            <p className="text-sm text-slate-700">
              Show this on a screen. People scan it, or type the code on the event’s page. It works
              from one hour before the event until one hour after it.
            </p>
            <p className="font-mono text-4xl font-semibold tracking-widest">{code.data.code}</p>
            <Button
              look="secondary"
              disabled={replace.isPending}
              onClick={() => {
                if (window.confirm("Make a new code? The current one stops working at once.")) {
                  replace.mutate();
                }
              }}
            >
              Make a new code
            </Button>
          </div>
        </>
      )}
    </section>
  );
}

function People({ eventId }: { eventId: string }) {
  const client = useQueryClient();
  const [typed, setTyped] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const path = `/events/${eventId}/attendance`;
  const people = useQuery({
    queryKey: ["attendance", eventId, search, page],
    queryFn: () => {
      const query = new URLSearchParams({ search, page: String(page), size: String(PAGE_SIZE) });
      return request<Page>("GET", `${path}?${query}`);
    },
    placeholderData: keepPreviousData,
    refetchInterval: 10_000, // people are checking in meanwhile
  });
  const mark = useMutation({
    mutationFn: (body: { user_id: string; attended: boolean }) => request("PUT", path, body),
    onSettled: () => client.invalidateQueries({ queryKey: ["attendance", eventId] }),
  });

  function find(text: string) {
    setSearch(text.trim());
    setPage(1);
  }

  return (
    <section className="space-y-4">
      {people.data && (
        <p role="status" className="font-medium">
          {people.data.attended} attended, {people.data.walk_ins} of them without having answered
          Going. {people.data.going} answered Going in all.
        </p>
      )}
      <form
        className="flex items-end gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          find(typed);
        }}
      >
        <div className="w-80">
          <Field label="Find anyone by name or email">
            <input
              className={inputClass}
              type="search"
              value={typed}
              onChange={(event) => setTyped(event.target.value)}
            />
          </Field>
        </div>
        <Button type="submit" look="secondary">
          Search
        </Button>
        {search && (
          <Button
            look="secondary"
            onClick={() => {
              setTyped("");
              find("");
            }}
          >
            Show the list
          </Button>
        )}
      </form>
      <ErrorNote error={people.error ?? mark.error} />
      {people.data?.total === 0 && (
        <p className="text-slate-600">
          {search ? "Nobody by that name." : "Nobody has said yes or checked in yet."}
        </p>
      )}
      {people.data && people.data.items.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-slate-600">
              <tr>
                <th className="px-4 py-3 font-medium">Attended</th>
                <th className="px-4 py-3 font-medium">Name</th>
                <th className="px-4 py-3 font-medium">Department</th>
                <th className="px-4 py-3 font-medium">Response</th>
                <th className="px-4 py-3 font-medium">How</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {people.data.items.map((person) => (
                <tr key={person.user_id}>
                  <td className="px-4 py-3">
                    <input
                      type="checkbox"
                      aria-label={`${person.name} attended`}
                      checked={person.attended_at !== null}
                      disabled={mark.isPending}
                      onChange={(event) =>
                        mark.mutate({ user_id: person.user_id, attended: event.target.checked })
                      }
                    />
                  </td>
                  <td className="px-4 py-3">
                    {person.name}
                    <div className="text-slate-500">{person.email}</div>
                  </td>
                  <td className="px-4 py-3">{person.department}</td>
                  <td className="px-4 py-3">{person.response && ANSWERS[person.response]}</td>
                  <td className="px-4 py-3">{person.method && METHODS[person.method]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {people.data && (
        <Pager page={page} size={PAGE_SIZE} total={people.data.total} onPage={setPage} />
      )}
    </section>
  );
}

function Import({ eventId }: { eventId: string }) {
  const client = useQueryClient();
  const upload = useMutation({
    mutationFn: async (file: File) =>
      request<ImportResult>("POST", `/events/${eventId}/attendance/import`, {
        csv: await file.text(),
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: ["attendance", eventId] }),
  });
  return (
    <section className="space-y-3 rounded-lg border border-slate-200 bg-white p-6">
      <h2 className="text-lg font-semibold">Import a list</h2>
      <Field
        label="CSV file"
        hint="The first row must name a column Email or Worker_ID. Everyone in the file is marked as attended."
      >
        <input
          type="file"
          accept=".csv,text/csv"
          className="block text-sm file:mr-3 file:cursor-pointer file:rounded-md file:border file:border-slate-300 file:bg-white file:px-4 file:py-2 file:font-medium"
          disabled={upload.isPending}
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) upload.mutate(file);
            event.target.value = ""; // so the corrected file can be chosen again
          }}
        />
      </Field>
      <ErrorNote error={upload.error} />
      {upload.data && (
        <div role="status" className="text-sm">
          <p>
            {upload.data.added} added, {upload.data.already} already on the list
          </p>
          {upload.data.unknown_count > 0 && (
            <p className="text-amber-800">
              {upload.data.unknown_count} not found: {upload.data.unknown.join(", ")}
              {upload.data.unknown_count > upload.data.unknown.length && "…"}
            </p>
          )}
        </div>
      )}
    </section>
  );
}

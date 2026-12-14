import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useLocation, useParams } from "react-router";

import { request } from "../shared/api";
import type { MyEvent } from "../shared/types";
import { Button, ErrorNote, Field, inputClass } from "../shared/ui";

export const eventKey = (id: string | undefined) => ["my-events", "one", id];

function useCheckIn(id: string | undefined) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (code: string) =>
      request<MyEvent>("POST", `/me/events/${id}/check-in`, { code }),
    onSuccess: (saved) => client.setQueryData(eventKey(id), saved),
  });
}

/** Where the QR code at the venue leads: /check-in/<event>#<code> */
export function CheckInPage() {
  const { id } = useParams();
  const code = useLocation().hash.slice(1);
  const event = useQuery({
    queryKey: eventKey(id),
    queryFn: () => request<MyEvent>("GET", `/me/events/${id}`),
  });
  const checkIn = useCheckIn(id);
  if (event.error) return <ErrorNote error={event.error} />;
  if (!event.data) return <p>Loading event…</p>;
  return (
    <div className="max-w-md space-y-5">
      <h1 className="text-2xl font-semibold">{event.data.title}</h1>
      {event.data.attended ? (
        <p role="status" className="rounded-md bg-green-50 px-4 py-3 text-green-900">
          You are checked in. Enjoy the event!
        </p>
      ) : (
        <Button
          className="w-full py-4 text-base"
          disabled={checkIn.isPending}
          onClick={() => checkIn.mutate(code)}
        >
          Check in
        </Button>
      )}
      <ErrorNote error={checkIn.error} />
      <Link to={`/events/${id}`} className="block text-sm text-indigo-700 underline">
        See the event
      </Link>
    </div>
  );
}

/** On the event's page, for people who cannot scan. */
export function CheckInForm({ eventId }: { eventId: string }) {
  const [code, setCode] = useState("");
  const checkIn = useCheckIn(eventId);
  return (
    <form
      className="space-y-3 rounded-lg border border-slate-200 bg-white p-5"
      onSubmit={(event) => {
        event.preventDefault();
        checkIn.mutate(code);
      }}
    >
      <div className="flex items-end gap-3">
        <Field label="Are you there? Enter the check-in code">
          <input
            className={`${inputClass} font-mono uppercase`}
            value={code}
            onChange={(event) => setCode(event.target.value)}
            autoComplete="off"
            maxLength={20}
            required
          />
        </Field>
        <Button type="submit" disabled={checkIn.isPending}>
          Check in
        </Button>
      </div>
      <ErrorNote error={checkIn.error} />
    </form>
  );
}

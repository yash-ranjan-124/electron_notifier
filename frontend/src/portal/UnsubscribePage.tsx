import { useMutation, useQuery } from "@tanstack/react-query";
import { useLocation } from "react-router";

import { AuthCard } from "../auth/AuthCard";
import { request } from "../shared/api";
import type { Topic } from "../shared/types";
import { Button, ErrorNote } from "../shared/ui";

const TOPIC_NAMES: Record<Topic, string> = {
  announcements: "new events",
  reminders: "reminders",
  updates: "changes and cancellations",
};

/** Needs a click, so email scanners that open links cannot unsubscribe anyone. */
export function UnsubscribePage() {
  const path = `/unsubscribe/${encodeURIComponent(useLocation().hash.slice(1))}`;
  const info = useQuery({
    queryKey: ["unsubscribe", path],
    queryFn: () => request<{ organization: string; topic: Topic }>("GET", path),
    retry: false,
  });
  const stop = useMutation({
    mutationFn: (all: boolean) => request("POST", `${path}?all_topics=${all}`),
  });
  return (
    <AuthCard title="Unsubscribe">
      <ErrorNote error={info.error ?? stop.error} />
      {info.isPending && <p>Loading…</p>}
      {info.data && !stop.isSuccess && (
        <>
          <p className="text-sm">Stop emails from {info.data.organization}?</p>
          <Button className="w-full" disabled={stop.isPending} onClick={() => stop.mutate(false)}>
            Stop emails about {TOPIC_NAMES[info.data.topic]}
          </Button>
          <Button
            look="secondary"
            className="w-full"
            disabled={stop.isPending}
            onClick={() => stop.mutate(true)}
          >
            Stop all event emails
          </Button>
        </>
      )}
      {stop.isSuccess && (
        <p role="status" className="text-sm text-green-800">
          Done. You can switch emails on again under Interests and settings in the app.
        </p>
      )}
    </AuthCard>
  );
}

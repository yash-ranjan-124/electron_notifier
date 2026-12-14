import { useQuery } from "@tanstack/react-query";

import { request } from "../shared/api";
import type { Activity } from "../shared/types";
import { ErrorNote } from "../shared/ui";

function sending({ pending, sent, skipped, failed }: Activity["deliveries"]["email"]): string {
  const rest = [
    pending > 0 && `${pending} waiting`,
    skipped > 0 && `${skipped} skipped`,
    failed > 0 && `${failed} failed`,
  ].filter(Boolean);
  return [`${sent} sent`, ...rest].join(", ");
}

export function ActivitySummary({ eventId }: { eventId: string }) {
  const activity = useQuery({
    queryKey: ["activity", eventId],
    queryFn: () => request<Activity>("GET", `/events/${eventId}/activity`),
    refetchInterval: 10_000,
  });
  if (activity.error) return <ErrorNote error={activity.error} />;
  if (!activity.data) return null;
  const { announced, responses, deliveries, clicked, attended } = activity.data;
  const items = [
    ["Told about it", announced],
    ["Opened a message", clicked ?? "Hidden (fewer than 5 told)"],
    ["Going", responses.going],
    ["Interested", responses.interested],
    ["Not going", responses.declined],
    ["Attended", attended],
    ["Emails", sending(deliveries.email)],
    ["Pushes", sending(deliveries.push)],
  ];
  return (
    <dl className="mb-5 flex flex-wrap gap-x-8 gap-y-3 rounded-lg border border-slate-200 bg-white px-6 py-4">
      {items.map(([label, value]) => (
        <div key={label}>
          <dt className="text-xs text-slate-600">{label}</dt>
          <dd className="font-semibold">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

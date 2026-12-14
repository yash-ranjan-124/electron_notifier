import type { MyEvent } from "../shared/types";

/** Why an event is suggested. Always something true about this person. */
export function Why({ event }: { event: MyEvent }) {
  const tags = event.matching_tags.join(", ");
  if (event.basis === "history") return <span>Similar to events you showed interest in</span>;
  if (!tags) return null;
  return <span>{event.basis === "related" ? `Related to your profile: ${tags}` : `Matches your profile: ${tags}`}</span>;
}

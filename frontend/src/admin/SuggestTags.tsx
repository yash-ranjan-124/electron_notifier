import { useMutation } from "@tanstack/react-query";

import { request } from "../shared/api";
import type { TagSuggestions } from "../shared/types";
import { Button, ErrorNote } from "../shared/ui";

/** Proposes existing tags. Nothing is added until someone clicks it. */
export function SuggestTags({
  title,
  description,
  used,
  onAdd,
}: {
  title: string;
  description: string;
  used: string[];
  onAdd: (tag: string) => void;
}) {
  const suggest = useMutation({
    mutationFn: () =>
      request<TagSuggestions>("POST", "/events/suggest-tags", { title, description }),
  });
  const known = new Set(used.map((tag) => tag.toLowerCase()));
  const left = suggest.data?.tags.filter((tag) => !known.has(tag.toLowerCase())) ?? [];
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <Button
        look="secondary"
        disabled={!title.trim() || suggest.isPending}
        onClick={() => suggest.mutate()}
      >
        {suggest.isPending ? "Reading the event…" : "Suggest tags"}
      </Button>
      {left.map((tag) => (
        <button
          key={tag}
          type="button"
          className="rounded-full border border-indigo-300 bg-indigo-50 px-3 py-1 text-indigo-900 hover:bg-indigo-100"
          onClick={() => onAdd(tag)}
        >
          + {tag}
        </button>
      ))}
      {suggest.data && left.length === 0 && (
        <span role="status" className="text-slate-600">
          {suggest.data.tags.length > 0 ? "All suggestions are added." : "No existing tag fits."}
        </span>
      )}
      {suggest.data && suggest.data.source !== "model" && (
        <span className="text-slate-600">The AI model did not answer, so these are simple guesses.</span>
      )}
      <ErrorNote error={suggest.error} />
    </div>
  );
}

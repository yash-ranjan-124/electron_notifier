import { keepPreviousData, useQuery } from "@tanstack/react-query";

import { request } from "../shared/api";
import type { Audience, AudienceOptions, AudiencePreview } from "../shared/types";
import { ErrorNote } from "../shared/ui";

export function countPeople(count: number): string {
  return count === 1 ? "1 person" : `${count} people`;
}

function Choices({
  label,
  options,
  value,
  onChange,
}: {
  label: string;
  options: string[];
  value: string[];
  onChange: (value: string[]) => void;
}) {
  // Keep saved values visible even if nobody has them any more.
  const all = [...new Set([...options, ...value])].sort();
  if (all.length === 0) return null;
  return (
    <details open={value.length > 0} className="text-sm">
      <summary className="cursor-pointer text-slate-800">
        {label}: {value.length === 0 ? "all" : value.join(", ")}
      </summary>
      <div className="mt-2 flex max-h-40 flex-wrap gap-x-5 gap-y-2 overflow-y-auto pl-4">
        {all.map((option) => (
          <label key={option} className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={value.includes(option)}
              onChange={(event) =>
                onChange(
                  event.target.checked
                    ? [...value, option]
                    : value.filter((other) => other !== option),
                )
              }
            />
            {option}
          </label>
        ))}
      </div>
    </details>
  );
}

export function AudienceFields({
  value,
  tags,
  announced,
  onChange,
}: {
  value: Audience;
  tags: string[];
  announced: boolean;
  onChange: (value: Audience) => void;
}) {
  const options = useQuery({
    queryKey: ["audience-options"],
    queryFn: () => request<AudienceOptions>("GET", "/events/audience-options"),
  });
  return (
    <fieldset className="space-y-3">
      <legend className="mb-1 text-sm font-medium text-slate-800">Who is notified</legend>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="radio"
          name="audience"
          checked={value.mode === "matching"}
          onChange={() => onChange({ ...value, mode: "matching" })}
        />
        People whose skills, interests or groups match a tag
      </label>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="radio"
          name="audience"
          checked={value.mode === "everyone"}
          onChange={() => onChange({ ...value, mode: "everyone" })}
        />
        Everyone
      </label>
      <Choices
        label="Departments"
        options={options.data?.departments ?? []}
        value={value.departments}
        onChange={(departments) => onChange({ ...value, departments })}
      />
      <Choices
        label="Locations"
        options={options.data?.locations ?? []}
        value={value.locations}
        onChange={(locations) => onChange({ ...value, locations })}
      />
      {announced ? (
        <p className="rounded-md bg-slate-50 px-3 py-2 text-sm">
          The announcement has already gone out. Changes here only affect who sees the event under
          “For you”.
        </p>
      ) : (
        <Preview audience={value} tags={tags} />
      )}
      <p className="text-xs text-slate-500">
        Everyone in the organization can still find the event in the app.
      </p>
    </fieldset>
  );
}

function Preview({ audience, tags }: { audience: Audience; tags: string[] }) {
  const preview = useQuery({
    queryKey: ["audience-preview", audience, tags],
    queryFn: async ({ signal }) => {
      // Wait for a pause in typing.
      await new Promise((resolve) => setTimeout(resolve, 400));
      signal.throwIfAborted();
      return request<AudiencePreview>("POST", "/events/audience-preview", { audience, tags });
    },
    placeholderData: keepPreviousData,
  });
  if (preview.error) return <ErrorNote error={preview.error} />;
  if (!preview.data) return <p className="text-sm text-slate-600">Counting people…</p>;
  const { count, sample, unknown_tags } = preview.data;
  return (
    <div className="rounded-md bg-slate-50 px-3 py-2 text-sm">
      <p role="status" className="font-medium">
        {audience.mode === "matching" && tags.length === 0
          ? "Add a tag to find matching people"
          : `${countPeople(count)} would be notified`}
      </p>
      {unknown_tags.length > 0 && (
        <p className="text-amber-800">Nobody has: {unknown_tags.join(", ")}</p>
      )}
      {sample.length > 0 && (
        <p className="text-slate-600">
          For example{" "}
          {sample
            .slice(0, 5)
            .map((person) =>
              person.tags.length > 0 ? `${person.name} (${person.tags.join(", ")})` : person.name,
            )
            .join(", ")}
        </p>
      )}
    </div>
  );
}

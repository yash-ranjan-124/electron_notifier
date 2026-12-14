import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { request } from "../shared/api";
import type { Tag, TagKind } from "../shared/types";
import { Button, ErrorNote, Field, inputClass } from "../shared/ui";

const KINDS: { kind: TagKind; title: string }[] = [
  { kind: "skill", title: "Skills" },
  { kind: "interest", title: "Interests" },
  { kind: "group", title: "Groups" },
];

const key = (name: string) => name.trim().replace(/\s+/g, " ").toLowerCase();

export function TagsPage() {
  const tags = useQuery({
    queryKey: ["tags"],
    queryFn: () => request<Tag[]>("GET", "/tags"),
  });
  const [editing, setEditing] = useState<string | null>(null);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Tags</h1>
        <p className="mt-1 text-slate-600">
          Workday skills, interests and groups. Give a tag aliases when the same thing is written in
          different ways, such as JavaScript and JS.
        </p>
      </div>
      <ErrorNote error={tags.error} />
      {tags.data?.length === 0 && <p>No tags yet. They appear after the first Workday sync.</p>}
      {KINDS.map(({ kind, title }) => {
        const group = tags.data?.filter((tag) => tag.kind === kind) ?? [];
        if (group.length === 0) return null;
        return (
          <section key={kind}>
            <h2 className="mb-2 text-lg font-semibold">{title}</h2>
            <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
              {group.map((tag) => (
                <li key={tag.id} className="px-4 py-3">
                  {editing === tag.id ? (
                    <TagForm tag={tag} others={group} onClose={() => setEditing(null)} />
                  ) : (
                    <div className="flex items-center gap-4">
                      <div className="mr-auto">
                        {tag.name}
                        {tag.aliases.length > 0 && (
                          <span className="text-sm text-slate-500">
                            {" "}
                            (also {tag.aliases.join(", ")})
                          </span>
                        )}
                      </div>
                      <span className="text-sm text-slate-600">{tag.people} people</span>
                      <Button
                        look="secondary"
                        aria-label={`Edit ${tag.name}`}
                        onClick={() => setEditing(tag.id)}
                      >
                        Edit
                      </Button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}

function TagForm({ tag, others, onClose }: { tag: Tag; others: Tag[]; onClose: () => void }) {
  const client = useQueryClient();
  const [name, setName] = useState(tag.name);
  const [aliases, setAliases] = useState(tag.aliases.join(", "));
  const list = aliases.split(",").map((alias) => alias.trim()).filter(Boolean);
  const keys = new Set([name, ...list].map(key));
  const merged = others.filter(
    (other) => other.id !== tag.id && [other.name, ...other.aliases].some((n) => keys.has(key(n))),
  );
  const save = useMutation({
    mutationFn: () => request("PUT", `/tags/${tag.id}`, { name, aliases: list }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["tags"] });
      onClose();
    },
  });
  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        const names = merged.map((other) => other.name).join(", ");
        if (merged.length === 0 || window.confirm(`Merge ${names} into ${name}? This cannot be undone.`)) {
          save.mutate();
        }
      }}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Name">
          <input
            className={inputClass}
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={200}
            required
          />
        </Field>
        <Field label="Aliases" hint="Separate with commas">
          <input
            className={inputClass}
            value={aliases}
            onChange={(event) => setAliases(event.target.value)}
          />
        </Field>
      </div>
      <ErrorNote error={save.error} />
      <div className="flex gap-3">
        <Button type="submit" disabled={save.isPending}>
          {merged.length > 0 ? "Save and merge" : "Save"}
        </Button>
        <Button look="secondary" onClick={onClose}>
          Close
        </Button>
      </div>
    </form>
  );
}

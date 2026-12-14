import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { request } from "../shared/api";
import type { Category } from "../shared/types";
import { Button, ErrorNote, Field, inputClass } from "../shared/ui";

export function CategoriesPage() {
  const client = useQueryClient();
  const [name, setName] = useState("");
  const categories = useQuery({
    queryKey: ["categories"],
    queryFn: () => request<Category[]>("GET", "/categories"),
  });
  const change = useMutation({
    mutationFn: ({ method, id, name }: { method: string; id?: string; name?: string }) =>
      request<unknown>(method, id ? `/categories/${id}` : "/categories", name ? { name } : undefined),
    onSuccess: (_, { method }) => {
      if (method === "POST") setName("");
      return client.invalidateQueries({ queryKey: ["categories"] });
    },
  });

  return (
    <div className="max-w-xl space-y-5">
      <h1 className="text-2xl font-semibold">Categories</h1>
      <form
        className="flex items-end gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          change.mutate({ method: "POST", name });
        }}
      >
        <div className="grow">
          <Field label="New category">
            <input
              className={inputClass}
              value={name}
              onChange={(event) => setName(event.target.value)}
              maxLength={200}
              required
            />
          </Field>
        </div>
        <Button type="submit" disabled={change.isPending}>
          Add
        </Button>
      </form>
      <ErrorNote error={change.error ?? categories.error} />
      {categories.data?.length === 0 && <p className="text-slate-600">No categories yet.</p>}
      {categories.data && categories.data.length > 0 && (
        <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
          {categories.data.map((category) => (
            <li key={category.id} className="flex items-center gap-3 px-4 py-3">
              <span className="mr-auto">{category.name}</span>
              <Button
                look="secondary"
                aria-label={`Rename ${category.name}`}
                disabled={change.isPending}
                onClick={() => {
                  const next = window.prompt("Category name", category.name)?.trim();
                  if (next && next !== category.name) {
                    change.mutate({ method: "PUT", id: category.id, name: next });
                  }
                }}
              >
                Rename
              </Button>
              <Button
                look="danger"
                aria-label={`Delete ${category.name}`}
                disabled={change.isPending}
                onClick={() => {
                  if (window.confirm(`Delete "${category.name}"?`)) {
                    change.mutate({ method: "DELETE", id: category.id });
                  }
                }}
              >
                Delete
              </Button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

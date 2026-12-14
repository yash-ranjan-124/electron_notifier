import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useSearchParams } from "react-router";

import { download, request } from "../shared/api";
import { useMe } from "../shared/session";
import type { Person, PersonPage, Role } from "../shared/types";
import { Button, ErrorNote, Field, Pager, inputClass } from "../shared/ui";

const PAGE_SIZE = 25;

const ROLES: { value: Role; label: string }[] = [
  { value: "employee", label: "Employee" },
  { value: "event_manager", label: "Event manager" },
  { value: "org_admin", label: "Admin" },
];

export function EmployeesPage() {
  const me = useMe();
  const client = useQueryClient();
  const [params, setParams] = useSearchParams();
  const search = params.get("search") ?? "";
  const page = Math.max(1, Number(params.get("page")) || 1);

  const people = useQuery({
    queryKey: ["users", search, page],
    queryFn: () => {
      const query = new URLSearchParams({ search, page: String(page), size: String(PAGE_SIZE) });
      return request<PersonPage>("GET", `/users?${query}`);
    },
    placeholderData: keepPreviousData,
  });
  const update = useMutation({
    mutationFn: ({ id, role, active }: { id: string; role: Role; active: boolean }) =>
      request("PUT", `/users/${id}`, { role, active }),
    onSettled: () => client.invalidateQueries({ queryKey: ["users"] }),
  });

  const erase = useMutation({
    mutationFn: (id: string) => request("DELETE", `/users/${id}`),
    onSettled: () => client.invalidateQueries({ queryKey: ["users"] }),
  });
  const exportData = useMutation({
    mutationFn: (id: string) => download(`/users/${id}/export`),
  });

  return (
    <div className="space-y-5">
      <h1 className="text-2xl font-semibold">Employees</h1>
      <InviteForm />
      <form
        key={search}
        className="flex items-end gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          const text = String(new FormData(event.currentTarget).get("search")).trim();
          setParams(text ? { search: text } : {});
        }}
      >
        <div className="w-80">
          <Field label="Search" hint="Name, email or department">
            <input className={inputClass} name="search" type="search" defaultValue={search} />
          </Field>
        </div>
        <Button type="submit" look="secondary" className="mb-5">
          Search
        </Button>
      </form>
      <ErrorNote error={update.error ?? erase.error ?? exportData.error ?? people.error} />
      {people.data && <p className="text-sm text-slate-600">{people.data.total} people</p>}
      {people.data && people.data.items.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-slate-600">
              <tr>
                {["Name", "Department", "Skills, interests and groups", "Role", "Access"].map(
                  (title) => (
                    <th key={title} className="px-4 py-3 font-medium">
                      {title}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {people.data.items.map((person) => (
                <PersonRow
                  key={person.id}
                  person={person}
                  locked={person.id === me.data?.id || person.role === "platform_admin"}
                  busy={update.isPending || erase.isPending}
                  onExport={() => exportData.mutate(person.id)}
                  onErase={() => erase.mutate(person.id)}
                  onChange={(changes) =>
                    update.mutate({
                      id: person.id,
                      role: person.role,
                      active: person.active,
                      ...changes,
                    })
                  }
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
      {people.data && (
        <Pager
          page={page}
          size={PAGE_SIZE}
          total={people.data.total}
          onPage={(next) => setParams({ ...(search ? { search } : {}), page: String(next) })}
        />
      )}
    </div>
  );
}

function PersonRow({
  person,
  locked,
  busy,
  onChange,
  onExport,
  onErase,
}: {
  person: Person;
  locked: boolean;
  busy: boolean;
  onChange: (changes: { role?: Role; active?: boolean }) => void;
  onExport: () => void;
  onErase: () => void;
}) {
  return (
    <tr className={`align-top ${person.active ? "" : "text-slate-500"}`}>
      <td className="px-4 py-3">
        <div className="font-medium">{person.name}</div>
        <div className="text-slate-500">{person.email}</div>
      </td>
      <td className="px-4 py-3">
        {person.department ?? "–"}
        <div className="text-slate-500">{person.location}</div>
      </td>
      <td className="px-4 py-3">{person.tags.map((tag) => tag.name).join(", ") || "–"}</td>
      <td className="px-4 py-3">
        {locked ? (
          (ROLES.find((role) => role.value === person.role)?.label ?? "Platform admin")
        ) : (
          <select
            aria-label={`Role of ${person.name}`}
            className={`${inputClass} min-w-36`}
            value={person.role}
            disabled={busy}
            onChange={(event) => onChange({ role: event.target.value as Role })}
          >
            {ROLES.map((role) => (
              <option key={role.value} value={role.value}>
                {role.label}
              </option>
            ))}
          </select>
        )}
      </td>
      <td className="px-4 py-3">
        {locked ? (
          "Active"
        ) : (
          <Button
            look={person.active ? "danger" : "secondary"}
            aria-label={`${person.active ? "Deactivate" : "Activate"} ${person.name}`}
            disabled={busy}
            onClick={() => {
              const question = `Deactivate ${person.name}? They are signed out at once.`;
              if (!person.active || window.confirm(question)) onChange({ active: !person.active });
            }}
          >
            {person.active ? "Deactivate" : "Activate"}
          </Button>
        )}
        <div className="mt-2 flex gap-3 text-xs">
          <button
            type="button"
            className="text-indigo-700 underline"
            aria-label={`Download the data of ${person.name}`}
            onClick={onExport}
          >
            Data
          </button>
          {person.can_delete && !locked && (
            <button
              type="button"
              className="text-red-700 underline"
              aria-label={`Delete ${person.name}`}
              disabled={busy}
              onClick={() => {
                const question = `Delete ${person.name} and everything they did? This cannot be undone.`;
                if (window.confirm(question)) onErase();
              }}
            >
              Delete
            </button>
          )}
        </div>
      </td>
    </tr>
  );
}

function InviteForm() {
  const client = useQueryClient();
  const empty = { name: "", email: "", role: "event_manager" as Role };
  const [fields, setFields] = useState(empty);
  const invite = useMutation({
    mutationFn: () => request<Person>("POST", "/users", fields),
    onSuccess: () => {
      setFields(empty);
      return client.invalidateQueries({ queryKey: ["users"] });
    },
  });
  return (
    <details className="rounded-lg border border-slate-200 bg-white px-5 py-4">
      <summary className="cursor-pointer font-medium">Add someone who is not in Workday</summary>
      <form
        className="mt-4 space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          invite.mutate();
        }}
      >
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Name">
            <input
              className={inputClass}
              value={fields.name}
              onChange={(event) => setFields({ ...fields, name: event.target.value })}
              maxLength={200}
              required
            />
          </Field>
          <Field label="Email">
            <input
              className={inputClass}
              type="email"
              value={fields.email}
              onChange={(event) => setFields({ ...fields, email: event.target.value })}
              required
            />
          </Field>
          <Field label="Role">
            <select
              className={inputClass}
              value={fields.role}
              onChange={(event) => setFields({ ...fields, role: event.target.value as Role })}
            >
              {ROLES.map((role) => (
                <option key={role.value} value={role.value}>
                  {role.label}
                </option>
              ))}
            </select>
          </Field>
        </div>
        <p className="text-xs text-slate-500">
          Admins and event managers get an email to set a password. Employees sign in with an
          emailed link.
        </p>
        <ErrorNote error={invite.error} />
        {invite.data && (
          <p role="status" className="text-sm text-green-800">
            Added {invite.data.name}.
          </p>
        )}
        <Button type="submit" disabled={invite.isPending}>
          Add person
        </Button>
      </form>
    </details>
  );
}

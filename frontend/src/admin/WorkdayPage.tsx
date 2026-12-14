import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { request } from "../shared/api";
import type { SyncHistory, SyncRun, WorkdayConnection } from "../shared/types";
import { Button, ErrorNote, Field, inputClass } from "../shared/ui";

export function WorkdayPage() {
  const connection = useQuery({
    queryKey: ["workday"],
    queryFn: () => request<WorkdayConnection | null>("GET", "/workday/connection"),
  });
  if (connection.error) return <ErrorNote error={connection.error} />;
  if (connection.data === undefined) return <p>Loading Workday settings…</p>;
  return (
    <div className="space-y-8">
      <h1 className="text-2xl font-semibold">Workday</h1>
      {connection.data && <SyncPanel />}
      <ConnectionForm
        key={connection.data ? "connected" : "new"}
        connection={connection.data}
      />
    </div>
  );
}

function ConnectionForm({ connection }: { connection: WorkdayConnection | null }) {
  const client = useQueryClient();
  const [fields, setFields] = useState({
    token_url: connection?.token_url ?? "",
    report_url: connection?.report_url ?? "",
    client_id: connection?.client_id ?? "",
    client_secret: "",
    refresh_token: "",
    scheduled: connection?.scheduled ?? true,
    incremental: connection?.incremental ?? false,
  });
  const set = (changes: Partial<typeof fields>) => setFields({ ...fields, ...changes });

  const save = useMutation({
    mutationFn: () =>
      request<WorkdayConnection>("PUT", "/workday/connection", {
        ...fields,
        client_secret: fields.client_secret || null,
        refresh_token: fields.refresh_token || null,
      }),
    onSuccess: (saved) => {
      set({ client_secret: "", refresh_token: "" });
      client.setQueryData(["workday"], saved);
    },
  });
  const test = useMutation({
    mutationFn: () =>
      request<{ ok: boolean; message: string; missing_columns: string[] }>("POST", "/workday/test"),
  });
  const disconnect = useMutation({
    mutationFn: () => request("DELETE", "/workday/connection"),
    onSuccess: () => client.setQueryData(["workday"], null),
  });
  const busy = save.isPending || test.isPending || disconnect.isPending;
  const secretHint = connection ? "Saved. Leave empty to keep it." : undefined;

  return (
    <form
      className="max-w-2xl space-y-5 rounded-lg border border-slate-200 bg-white p-6"
      onSubmit={(event) => {
        event.preventDefault();
        test.reset();
        save.mutate();
      }}
    >
      <h2 className="text-lg font-semibold">Connection</h2>
      <p className="text-sm text-slate-600">
        Your Workday administrator sets up a report and an API client first. The steps are in
        docs/workday-setup.md.
      </p>
      <Field label="Token address" hint="Ends in /token">
        <input
          className={inputClass}
          type="url"
          value={fields.token_url}
          onChange={(event) => set({ token_url: event.target.value })}
          required
        />
      </Field>
      <Field label="Report address" hint="The JSON address from Web Service → View URLs">
        <input
          className={inputClass}
          type="url"
          value={fields.report_url}
          onChange={(event) => set({ report_url: event.target.value })}
          required
        />
      </Field>
      <Field label="Client ID">
        <input
          className={inputClass}
          value={fields.client_id}
          onChange={(event) => set({ client_id: event.target.value })}
          required
        />
      </Field>
      <div className="grid gap-5 sm:grid-cols-2">
        <Field label="Client secret" hint={secretHint}>
          <input
            className={inputClass}
            type="password"
            autoComplete="off"
            value={fields.client_secret}
            onChange={(event) => set({ client_secret: event.target.value })}
            required={!connection}
          />
        </Field>
        <Field label="Refresh token" hint={secretHint}>
          <input
            className={inputClass}
            type="password"
            autoComplete="off"
            value={fields.refresh_token}
            onChange={(event) => set({ refresh_token: event.target.value })}
            required={!connection}
          />
        </Field>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={fields.scheduled}
          onChange={(event) => set({ scheduled: event.target.checked })}
        />
        Sync automatically every week
      </label>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={fields.incremental}
          onChange={(event) => set({ incremental: event.target.checked })}
        />
        Also fetch changes every day (the report needs an Updated_Since prompt)
      </label>

      <ErrorNote error={save.error ?? test.error ?? disconnect.error} />
      {save.isSuccess && !test.data && (
        <p role="status" className="text-sm text-green-800">
          Connection saved.
        </p>
      )}
      {test.data && (
        <p
          role="status"
          className={`rounded-md px-3 py-2 text-sm ${test.data.ok ? "bg-green-50 text-green-900" : "bg-red-50 text-red-800"}`}
        >
          {test.data.message}
          {test.data.missing_columns.length > 0 && `: ${test.data.missing_columns.join(", ")}`}
        </p>
      )}
      <div className="flex flex-wrap gap-3">
        <Button type="submit" disabled={busy}>
          Save connection
        </Button>
        {connection && (
          <>
            <Button look="secondary" disabled={busy} onClick={() => test.mutate()}>
              {test.isPending ? "Testing…" : "Test saved connection"}
            </Button>
            <Button
              look="danger"
              disabled={busy}
              onClick={() => {
                if (window.confirm("Forget the Workday credentials? People already copied stay.")) {
                  disconnect.mutate();
                }
              }}
            >
              Disconnect
            </Button>
          </>
        )}
      </div>
    </form>
  );
}

const statusText: Record<SyncRun["status"], string> = {
  running: "Running",
  succeeded: "Succeeded",
  needs_review: "Needs review",
  failed: "Failed",
};

function SyncPanel() {
  const client = useQueryClient();
  const history = useQuery({
    queryKey: ["sync-runs"],
    queryFn: () => request<SyncHistory>("GET", "/workday/sync-runs"),
    refetchInterval: (query) => (query.state.data?.active ? 2000 : 30_000),
  });
  const start = useMutation({
    mutationFn: (confirmRemovals: boolean) =>
      request("POST", "/workday/sync", { confirm_removals: confirmRemovals }),
    onSettled: () => client.invalidateQueries({ queryKey: ["sync-runs"] }),
  });
  const runs = history.data?.items ?? [];
  const latest = runs[0];
  const active = history.data?.active ?? false;

  return (
    <section className="space-y-4">
      <div className="flex items-center gap-4">
        <h2 className="text-lg font-semibold">Sync history</h2>
        <Button disabled={active || start.isPending} onClick={() => start.mutate(false)}>
          {active ? "Sync in progress…" : "Sync now"}
        </Button>
      </div>
      <ErrorNote error={start.error ?? history.error} />
      {latest?.status === "needs_review" && !active && (
        <div className="space-y-3 rounded-md bg-amber-50 p-4 text-sm text-amber-950">
          <p>{latest.message}</p>
          <Button
            look="danger"
            onClick={() => {
              if (window.confirm("Sync again and deactivate everyone missing from the report?")) {
                start.mutate(true);
              }
            }}
          >
            Confirm removal and sync
          </Button>
        </div>
      )}
      {history.data && runs.length === 0 && (
        <p className="text-slate-600">
          {active ? "The first sync is starting." : "No syncs yet."}
        </p>
      )}
      {runs.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-slate-600">
              <tr>
                {["Started", "Type", "Status", "New", "Updated", "Removed", "Problems"].map(
                  (title) => (
                    <th key={title} className="px-4 py-3 font-medium">
                      {title}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {runs.map((run) => (
                <tr key={run.id} className="align-top">
                  <td className="px-4 py-3">{new Date(run.started_at).toLocaleString()}</td>
                  <td className="px-4 py-3">{run.kind === "full" ? "Full" : "Changes"}</td>
                  <td className="px-4 py-3">
                    {statusText[run.status]}
                    {run.message && (
                      <div className="max-w-sm text-slate-600">{run.message}</div>
                    )}
                  </td>
                  <td className="px-4 py-3">{run.counts.created}</td>
                  <td className="px-4 py-3">{run.counts.updated}</td>
                  <td className="px-4 py-3">{run.counts.deactivated}</td>
                  <td className="px-4 py-3">
                    {run.problems.length === 0 ? (
                      run.counts.failed
                    ) : (
                      <details>
                        <summary className="cursor-pointer">{run.counts.failed}</summary>
                        <ul className="mt-1 text-slate-600">
                          {run.problems.map((problem) => (
                            <li key={problem.row}>
                              Row {problem.row}
                              {problem.external_id && ` (${problem.external_id})`}:{" "}
                              {problem.message}
                            </li>
                          ))}
                        </ul>
                      </details>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

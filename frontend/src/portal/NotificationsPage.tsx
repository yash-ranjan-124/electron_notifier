import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { request } from "../shared/api";
import { useNotifications } from "../shared/live";
import { Button, ErrorNote, Pager } from "../shared/ui";

const PAGE_SIZE = 20;

export function NotificationsPage() {
  const client = useQueryClient();
  const [page, setPage] = useState(1);
  const list = useNotifications(page, PAGE_SIZE);
  const markRead = useMutation({
    mutationFn: (id: string | null) =>
      request("POST", id ? `/me/notifications/${id}/read` : "/me/notifications/read"),
    onSettled: () => client.invalidateQueries({ queryKey: ["notifications"] }),
  });

  return (
    <div className="max-w-2xl">
      <div className="mb-5 flex items-center">
        <h1 className="mr-auto text-2xl font-semibold">Notifications</h1>
        {list.data && list.data.unread > 0 && (
          <Button
            look="secondary"
            disabled={markRead.isPending}
            onClick={() => markRead.mutate(null)}
          >
            Mark all as read
          </Button>
        )}
      </div>
      <ErrorNote error={list.error ?? markRead.error} />
      {list.isPending && <p>Loading notifications…</p>}
      {list.data?.total === 0 && (
        <p className="rounded-lg border border-dashed border-slate-300 p-10 text-center text-slate-600">
          Nothing yet. Events that match you will appear here.
        </p>
      )}
      <ul className="space-y-2">
        {list.data?.items.map((item) => (
          <li key={item.id}>
            <Link
              to={`/events/${item.event_id}`}
              onClick={() => !item.read && markRead.mutate(item.id)}
              className={`block rounded-lg border bg-white p-4 hover:border-indigo-400 ${
                item.read ? "border-slate-200" : "border-indigo-300"
              }`}
            >
              <p className={item.read ? "" : "font-semibold"}>
                {!item.read && <span className="sr-only">Unread: </span>}
                {item.title}
              </p>
              <p className="text-sm text-slate-700">{item.body}</p>
              <p className="mt-1 text-xs text-slate-500">
                {new Date(item.created_at).toLocaleString(undefined, {
                  dateStyle: "medium",
                  timeStyle: "short",
                })}{" "}
                · {item.reason}
              </p>
            </Link>
          </li>
        ))}
      </ul>
      {list.data && (
        <Pager page={page} size={PAGE_SIZE} total={list.data.total} onPage={setPage} />
      )}
    </div>
  );
}

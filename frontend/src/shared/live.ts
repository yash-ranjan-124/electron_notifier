import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { io } from "socket.io-client";

import { request } from "./api";
import type { NotificationPage } from "./types";

const RETRY_MS = 10_000;

/** Refetches when the server says there is news for this person. */
export function useLiveUpdates() {
  const client = useQueryClient();
  useEffect(() => {
    const socket = io({ path: "/api/socket.io", transports: ["websocket"] });
    let retry: number | undefined;
    const refetch = () => {
      void client.invalidateQueries({ queryKey: ["notifications"] });
      void client.invalidateQueries({ queryKey: ["my-events"] });
    };
    socket.on("changed", refetch);
    // Anything sent while the connection was down was missed.
    socket.io.on("reconnect", refetch);
    socket.on("connect_error", () => {
      // Network problems are retried automatically; a refusal is not. The session cookie may
      // have expired, and any API request renews it.
      if (socket.active) return;
      retry = window.setTimeout(() => {
        request("GET", "/auth/me").then(
          () => socket.connect(),
          () => client.invalidateQueries({ queryKey: ["me"] }),
        );
      }, RETRY_MS);
    });
    return () => {
      window.clearTimeout(retry);
      socket.disconnect();
    };
  }, [client]);
}

export function useNotifications(page: number, size: number) {
  return useQuery({
    queryKey: ["notifications", page, size],
    queryFn: () =>
      request<NotificationPage>("GET", `/me/notifications?page=${page}&size=${size}`),
    refetchInterval: 60_000, // in case live updates are blocked
  });
}

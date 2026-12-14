import { useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError, request } from "./api";
import type { Me } from "./types";

/** The signed-in user, or null. */
export function useMe() {
  return useQuery({
    queryKey: ["me"],
    queryFn: async () => {
      try {
        return await request<Me>("GET", "/auth/me");
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null;
        throw error;
      }
    },
    staleTime: 60_000,
  });
}

/** Drop everything cached for the previous user after signing in or out. */
export function useResetSession() {
  const client = useQueryClient();
  return () => client.resetQueries();
}

export function isEventManager(me: Me): boolean {
  return me.role !== "employee";
}

export function isAdmin(me: Me): boolean {
  return me.role === "platform_admin" || me.role === "org_admin";
}

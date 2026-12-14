import { useMutation } from "@tanstack/react-query";
import { NavLink, Outlet } from "react-router";

import { request } from "./api";
import { useLiveUpdates, useNotifications } from "./live";
import { turnPushOff } from "./push";
import { isEventManager, useResetSession } from "./session";
import type { Me } from "./types";
import { Button } from "./ui";

function SignOut() {
  const reset = useResetSession();
  const signOut = useMutation({
    mutationFn: async () => {
      // The next person at this browser must not see this person's notifications.
      await turnPushOff().catch(() => undefined);
      await request("POST", "/auth/logout");
    },
    onSettled: reset,
  });
  return (
    <Button look="secondary" disabled={signOut.isPending} onClick={() => signOut.mutate()}>
      Sign out
    </Button>
  );
}

const linkClass = ({ isActive }: { isActive: boolean }) =>
  `whitespace-nowrap ${isActive ? "font-semibold text-indigo-700" : "text-slate-600 hover:text-slate-900"}`;

export function Shell({
  me,
  links,
  admin = false,
}: {
  me: Me;
  links: { to: string; label: string }[];
  admin?: boolean;
}) {
  useLiveUpdates();
  const unread = useNotifications(1, 20).data?.unread ?? 0;
  return (
    <>
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-x-6 gap-y-2 px-6 py-3">
          <span className="font-semibold">{me.organization}</span>
          {/* Organizers have too many links to share a line with the account menu. */}
          <nav className={`flex flex-wrap gap-4 text-sm ${admin ? "order-last w-full pt-1" : ""}`}>
            {links.map(({ to, label }) => (
              <NavLink key={to} to={to} className={linkClass}>
                {label}
              </NavLink>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-4 text-sm">
            <NavLink to="/notifications" className={linkClass}>
              Notifications
              {unread > 0 && (
                <span className="ml-1.5 rounded-full bg-indigo-600 px-2 py-0.5 text-xs font-semibold text-white">
                  {unread}
                  <span className="sr-only"> unread</span>
                </span>
              )}
            </NavLink>
            {isEventManager(me) && (
              <NavLink to={admin ? "/events" : "/admin/events"} className={linkClass}>
                {admin ? "My events" : "Manage events"}
              </NavLink>
            )}
            <span className="text-slate-600">{me.name}</span>
            <SignOut />
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-6 py-8">
        <Outlet />
      </main>
    </>
  );
}

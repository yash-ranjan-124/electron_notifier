import { useMutation } from "@tanstack/react-query";
import { NavLink, Outlet } from "react-router";

import { request } from "../shared/api";
import { isAdmin, useResetSession } from "../shared/session";
import type { Me } from "../shared/types";
import { Button } from "../shared/ui";

export function SignOut() {
  const reset = useResetSession();
  const signOut = useMutation({
    mutationFn: () => request("POST", "/auth/logout"),
    onSettled: reset,
  });
  return (
    <Button look="secondary" disabled={signOut.isPending} onClick={() => signOut.mutate()}>
      Sign out
    </Button>
  );
}

export function AdminLayout({ me }: { me: Me }) {
  const links = [
    { to: "/admin/events", label: "Events" },
    { to: "/admin/categories", label: "Categories" },
    ...(isAdmin(me)
      ? [
          { to: "/admin/employees", label: "Employees" },
          { to: "/admin/tags", label: "Tags" },
          { to: "/admin/workday", label: "Workday" },
          { to: "/admin/settings", label: "Settings" },
        ]
      : []),
  ];
  return (
    <>
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-x-6 gap-y-2 px-6 py-3">
          <span className="font-semibold">{me.organization}</span>
          <nav className="flex gap-4 text-sm">
            {links.map(({ to, label }) => (
              <NavLink
                key={to}
                to={to}
                className={({ isActive }) =>
                  isActive ? "font-semibold text-indigo-700" : "text-slate-600 hover:text-slate-900"
                }
              >
                {label}
              </NavLink>
            ))}
          </nav>
          <span className="ml-auto text-sm text-slate-600">{me.name}</span>
          <SignOut />
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-6 py-8">
        <Outlet />
      </main>
    </>
  );
}

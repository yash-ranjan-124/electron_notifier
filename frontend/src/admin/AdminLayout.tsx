import { Shell } from "../shared/Shell";
import { isAdmin } from "../shared/session";
import type { Me } from "../shared/types";

export function AdminLayout({ me }: { me: Me }) {
  const links = [
    { to: "/admin/events", label: "Events" },
    { to: "/admin/analytics", label: "Analytics" },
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
  return <Shell me={me} links={links} admin />;
}

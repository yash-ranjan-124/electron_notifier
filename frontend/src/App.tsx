import { useEffect, useState } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router";

import { AdminLayout } from "./admin/AdminLayout";
import { AnalyticsPage } from "./admin/AnalyticsPage";
import { AttendancePage } from "./admin/AttendancePage";
import { CategoriesPage } from "./admin/CategoriesPage";
import { EmployeesPage } from "./admin/EmployeesPage";
import { EventEditorPage } from "./admin/EventEditorPage";
import { EventListPage } from "./admin/EventListPage";
import { SettingsPage } from "./admin/SettingsPage";
import { TagsPage } from "./admin/TagsPage";
import { WorkdayPage } from "./admin/WorkdayPage";
import { SetPasswordPage, VerifyPage } from "./auth/LinkPages";
import { LoginPage } from "./auth/LoginPage";
import { CheckInPage } from "./portal/CheckIn";
import { EventPage } from "./portal/EventPage";
import { FeedPage } from "./portal/FeedPage";
import { NotificationsPage } from "./portal/NotificationsPage";
import { PreferencesPage } from "./portal/PreferencesPage";
import { UnsubscribePage } from "./portal/UnsubscribePage";
import { forgetPlace, rememberPlace, rememberedPlace } from "./shared/returnTo";
import { isAdmin, isEventManager, useMe } from "./shared/session";
import { Shell } from "./shared/Shell";
import type { Me } from "./shared/types";
import { Button } from "./shared/ui";

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/verify" element={<VerifyPage />} />
      <Route path="/set-password" element={<SetPasswordPage />} />
      <Route path="/unsubscribe" element={<UnsubscribePage />} />
      <Route path="*" element={<SignedIn />} />
    </Routes>
  );
}

function SignedIn() {
  const me = useMe();
  const location = useLocation();
  if (me.isPending) return <p className="p-8">Loading…</p>;
  if (me.isError) {
    return (
      <main className="space-y-3 p-8">
        <p role="alert">The server is unreachable.</p>
        <Button onClick={() => me.refetch()}>Try again</Button>
      </main>
    );
  }
  if (!me.data) {
    rememberPlace(location.pathname + location.hash);
    return <Navigate to={`/login${location.search}`} replace />;
  }
  return <Pages me={me.data} />;
}

function Pages({ me }: { me: Me }) {
  const manager = isEventManager(me);
  const start = manager ? "/admin/events" : "/events";
  return (
    <Routes>
      {manager && (
        <Route path="/admin" element={<AdminLayout me={me} />}>
          <Route path="events" element={<EventListPage />} />
          <Route path="events/new" element={<EventEditorPage />} />
          <Route path="events/:id" element={<EventEditorPage />} />
          <Route path="events/:id/attendance" element={<AttendancePage />} />
          <Route path="analytics" element={<AnalyticsPage />} />
          <Route path="categories" element={<CategoriesPage />} />
          {isAdmin(me) && (
            <>
              <Route path="employees" element={<EmployeesPage />} />
              <Route path="tags" element={<TagsPage />} />
              <Route path="workday" element={<WorkdayPage />} />
              <Route path="settings" element={<SettingsPage />} />
            </>
          )}
        </Route>
      )}
      <Route element={<Shell me={me} links={PORTAL_LINKS} />}>
        <Route path="/events" element={<FeedPage />} />
        <Route path="/events/:id" element={<EventPage />} />
        <Route path="/check-in/:id" element={<CheckInPage />} />
        <Route path="/notifications" element={<NotificationsPage />} />
        <Route path="/preferences" element={<PreferencesPage />} />
      </Route>
      <Route path="/" element={<Home fallback={start} />} />
      <Route path="*" element={<Navigate to={start} replace />} />
    </Routes>
  );
}

/** Signing in ends here, then continues to the page that asked for it. */
function Home({ fallback }: { fallback: string }) {
  const [target] = useState(() => rememberedPlace() ?? fallback);
  useEffect(forgetPlace, []);
  return <Navigate to={target} replace />;
}

const PORTAL_LINKS = [
  { to: "/events", label: "Events" },
  { to: "/preferences", label: "Interests and settings" },
];

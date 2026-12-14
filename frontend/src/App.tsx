import { Navigate, Route, Routes } from "react-router";

import { AdminLayout, SignOut } from "./admin/AdminLayout";
import { CategoriesPage } from "./admin/CategoriesPage";
import { EmployeesPage } from "./admin/EmployeesPage";
import { EventEditorPage } from "./admin/EventEditorPage";
import { EventListPage } from "./admin/EventListPage";
import { SettingsPage } from "./admin/SettingsPage";
import { TagsPage } from "./admin/TagsPage";
import { WorkdayPage } from "./admin/WorkdayPage";
import { SetPasswordPage, VerifyPage } from "./auth/LinkPages";
import { LoginPage } from "./auth/LoginPage";
import { isAdmin, isEventManager, useMe } from "./shared/session";
import { Button } from "./shared/ui";

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/verify" element={<VerifyPage />} />
      <Route path="/set-password" element={<SetPasswordPage />} />
      <Route path="*" element={<SignedIn />} />
    </Routes>
  );
}

function SignedIn() {
  const me = useMe();
  if (me.isPending) return <p className="p-8">Loading…</p>;
  if (me.isError) {
    return (
      <main className="space-y-3 p-8">
        <p role="alert">The server is unreachable.</p>
        <Button onClick={() => me.refetch()}>Try again</Button>
      </main>
    );
  }
  if (!me.data) return <Navigate to="/login" replace />;
  if (!isEventManager(me.data)) {
    return (
      <main className="space-y-3 p-8">
        <h1 className="text-xl font-semibold">Hello {me.data.name}</h1>
        <p>You are signed in. Your events will appear here in a later release.</p>
        <SignOut />
      </main>
    );
  }
  return (
    <Routes>
      <Route path="/admin" element={<AdminLayout me={me.data} />}>
        <Route path="events" element={<EventListPage />} />
        <Route path="events/new" element={<EventEditorPage />} />
        <Route path="events/:id" element={<EventEditorPage />} />
        <Route path="categories" element={<CategoriesPage />} />
        {isAdmin(me.data) && (
          <>
            <Route path="employees" element={<EmployeesPage />} />
            <Route path="tags" element={<TagsPage />} />
            <Route path="workday" element={<WorkdayPage />} />
            <Route path="settings" element={<SettingsPage />} />
          </>
        )}
      </Route>
      <Route path="*" element={<Navigate to="/admin/events" replace />} />
    </Routes>
  );
}

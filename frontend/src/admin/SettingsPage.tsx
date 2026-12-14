import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { request } from "../shared/api";
import { Reminders } from "../shared/Reminders";
import type { Organization } from "../shared/types";
import { Button, ErrorNote, Field, TimezoneSelect, inputClass } from "../shared/ui";
import { SingleSignOn } from "./SingleSignOn";

export function SettingsPage() {
  const org = useQuery({
    queryKey: ["org"],
    queryFn: () => request<Organization>("GET", "/org"),
  });
  if (org.error) return <ErrorNote error={org.error} />;
  if (!org.data) return <p>Loading settings…</p>;
  return (
    <div className="max-w-xl space-y-10">
      <SettingsForm org={org.data} />
      <SingleSignOn />
    </div>
  );
}

function SettingsForm({ org }: { org: Organization }) {
  const client = useQueryClient();
  const [name, setName] = useState(org.name);
  const [timezone, setTimezone] = useState(org.timezone);
  const [reminders, setReminders] = useState(org.default_reminder_minutes);
  const [weekly, setWeekly] = useState(org.weekly_announcements);
  const [retention, setRetention] = useState(org.retention_months);
  const save = useMutation({
    mutationFn: () =>
      request<Organization>("PUT", "/org", {
        name,
        timezone,
        default_reminder_minutes: reminders,
        weekly_announcements: weekly,
        retention_months: retention,
      }),
    onSuccess: (saved) => {
      client.setQueryData(["org"], saved);
      return client.invalidateQueries({ queryKey: ["me"] }); // the header shows the name
    },
  });

  return (
    <form
      className="space-y-5"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <h1 className="text-2xl font-semibold">Organization settings</h1>
      <Field label="Name">
        <input
          className={inputClass}
          value={name}
          onChange={(event) => setName(event.target.value)}
          maxLength={200}
          required
        />
      </Field>
      <Field label="Short name" hint="People type this to sign in. It cannot be changed.">
        <input className={inputClass} value={org.slug} disabled />
      </Field>
      <Field label="Default time zone" hint="Used for new events">
        <TimezoneSelect value={timezone} onChange={setTimezone} />
      </Field>
      <Reminders value={reminders} onChange={setReminders} />
      <Field
        label="New-event messages per person each week"
        hint="Further ones appear only in the app, without an email or push"
      >
        <input
          className={inputClass}
          type="number"
          min={0}
          max={100}
          value={weekly}
          onChange={(event) => setWeekly(Number(event.target.value))}
          required
        />
      </Field>
      <Field
        label="Months of history to keep"
        hint="Responses, attendance, messages and clicks are deleted this long after an event ends. Shortening it deletes older records within a day."
      >
        <input
          className={inputClass}
          type="number"
          min={1}
          max={120}
          value={retention}
          onChange={(event) => setRetention(Number(event.target.value))}
          required
        />
      </Field>
      <ErrorNote error={save.error} />
      {save.isSuccess && (
        <p role="status" className="text-sm text-green-800">
          Settings saved.
        </p>
      )}
      <Button type="submit" disabled={save.isPending}>
        Save settings
      </Button>
    </form>
  );
}

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

import { download, request } from "../shared/api";
import { readPushState, turnPushOff, turnPushOn } from "../shared/push";
import type { Preferences, Profile, ProfileTag, Topic } from "../shared/types";
import { Button, ErrorNote, Field, inputClass } from "../shared/ui";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-4 rounded-lg border border-slate-200 bg-white p-6">
      <h2 className="text-lg font-semibold">{title}</h2>
      {children}
    </section>
  );
}

export function PreferencesPage() {
  const profile = useQuery({
    queryKey: ["profile"],
    queryFn: () => request<Profile>("GET", "/me/profile"),
  });
  const preferences = useQuery({
    queryKey: ["preferences"],
    queryFn: () => request<Preferences>("GET", "/me/preferences"),
    staleTime: Infinity, // a background refetch must not undo unsaved choices
  });
  const error = profile.error ?? preferences.error;
  if (error) return <ErrorNote error={error} />;
  if (!profile.data || !preferences.data) return <p>Loading your settings…</p>;
  return (
    <div className="max-w-2xl space-y-6">
      <h1 className="text-2xl font-semibold">Interests and settings</h1>
      <Interests profile={profile.data} />
      <MessageSettings profile={profile.data} saved={preferences.data} />
      <BrowserPush />
      <YourData />
    </div>
  );
}

function Interests({ profile }: { profile: Profile }) {
  const client = useQueryClient();
  const [text, setText] = useState("");
  const names = profile.interests.map((tag) => tag.name);
  const save = useMutation({
    mutationFn: (next: string[]) => request<Profile>("PUT", "/me/interests", { names: next }),
    onSuccess: (saved) => {
      client.setQueryData(["profile"], saved);
      setText("");
      return client.invalidateQueries({ queryKey: ["my-events"] });
    },
  });
  return (
    <Section title="Your interests">
      <p className="text-sm text-slate-600">You hear about new events that match these.</p>
      {profile.interests.length > 0 && (
        <ul className="flex flex-wrap gap-2">
          {profile.interests.map((tag) => (
            <li key={tag.id} className="rounded-full bg-indigo-50 py-1 pr-1 pl-3 text-sm">
              {tag.name}
              <button
                type="button"
                aria-label={`Remove ${tag.name}`}
                className="ml-1 rounded-full px-2 hover:bg-indigo-100"
                disabled={save.isPending}
                onClick={() => save.mutate(names.filter((name) => name !== tag.name))}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
      <form
        className="flex items-end gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate([...names, text]);
        }}
      >
        <div className="grow">
          <Field label="Add an interest">
            <input
              className={inputClass}
              list="interest-suggestions"
              value={text}
              onChange={(event) => setText(event.target.value)}
              maxLength={60}
              required
            />
          </Field>
          <datalist id="interest-suggestions">
            {profile.suggestions.map((name) => (
              <option key={name} value={name} />
            ))}
          </datalist>
        </div>
        <Button type="submit" disabled={save.isPending}>
          Add
        </Button>
      </form>
      <ErrorNote error={save.error} />
      {profile.workday_tags.length > 0 && (
        <p className="text-sm text-slate-700">
          From Workday: {profile.workday_tags.map((tag) => tag.name).join(", ")}
        </p>
      )}
    </Section>
  );
}

const TOPICS: { value: Topic; label: string }[] = [
  { value: "announcements", label: "New events that match you" },
  { value: "reminders", label: "Reminders of events you said yes to" },
  { value: "updates", label: "Changes and cancellations" },
];

function toggle<T>(list: T[], value: T, present: boolean): T[] {
  const rest = list.filter((other) => other !== value);
  return present ? [...rest, value] : rest;
}

function MessageSettings({ profile, saved }: { profile: Profile; saved: Preferences }) {
  const client = useQueryClient();
  const [fields, setFields] = useState(saved);
  const set = (changes: Partial<Preferences>) =>
    setFields((current) => ({ ...current, ...changes }));
  const save = useMutation({
    mutationFn: () => request<Preferences>("PUT", "/me/preferences", fields),
    onSuccess: (next) => {
      client.setQueryData(["preferences"], next);
      return client.invalidateQueries({ queryKey: ["my-events"] });
    },
  });
  const own: Pick<ProfileTag, "id" | "name">[] = [...profile.workday_tags, ...profile.interests];
  const mutable = [...new Map([...own, ...saved.muted].map((tag) => [tag.id, tag])).values()];
  const quiet = fields.quiet_start !== null;

  return (
    <Section title="Messages">
      <form
        className="space-y-5"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <table className="w-full text-left text-sm">
          <thead className="text-slate-600">
            <tr>
              <th className="pb-2 font-medium">Tell me about</th>
              <th className="pb-2 font-medium">Email</th>
              <th className="pb-2 font-medium">Push</th>
            </tr>
          </thead>
          <tbody>
            {TOPICS.map(({ value, label }) => (
              <tr key={value}>
                <td className="py-1">{label}</td>
                {(["email_off", "push_off"] as const).map((channel) => (
                  <td key={channel}>
                    <input
                      type="checkbox"
                      aria-label={`${label} by ${channel === "email_off" ? "email" : "push"}`}
                      checked={!fields[channel].includes(value)}
                      onChange={(event) =>
                        set({ [channel]: toggle(fields[channel], value, !event.target.checked) })
                      }
                    />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        <p className="text-sm text-slate-600">Everything stays listed in the app.</p>

        <div className="space-y-3">
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={quiet}
              onChange={(event) =>
                set(
                  event.target.checked
                    ? { quiet_start: "20:00", quiet_end: "08:00" }
                    : { quiet_start: null, quiet_end: null },
                )
              }
            />
            Hold email and push during quiet hours
          </label>
          {quiet && (
            <div className="flex gap-4">
              <Field label="From">
                <input
                  className={inputClass}
                  type="time"
                  value={fields.quiet_start ?? ""}
                  onChange={(event) => set({ quiet_start: event.target.value })}
                  required
                />
              </Field>
              <Field label="Until" hint={`In ${profile.timezone}`}>
                <input
                  className={inputClass}
                  type="time"
                  value={fields.quiet_end ?? ""}
                  onChange={(event) => set({ quiet_end: event.target.value })}
                  required
                />
              </Field>
            </div>
          )}
        </div>

        {mutable.length > 0 && (
          <fieldset>
            <legend className="mb-1 text-sm font-medium text-slate-800">
              Stop new-event messages about
            </legend>
            <div className="flex flex-wrap gap-x-5 gap-y-2">
              {mutable.map((tag) => (
                <label key={tag.id} className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={fields.muted_tags.includes(tag.id)}
                    onChange={(event) =>
                      set({ muted_tags: toggle(fields.muted_tags, tag.id, event.target.checked) })
                    }
                  />
                  {tag.name}
                </label>
              ))}
            </div>
          </fieldset>
        )}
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
    </Section>
  );
}

const PUSH_HELP = {
  on: "This browser shows your notifications, even when the app is closed.",
  off: "Get notifications on this device, even when the app is closed.",
  blocked: "Notifications are blocked. Allow them for this site in your browser's settings.",
  unsupported:
    "This browser cannot receive push messages here. On an iPhone or iPad, add this site to the home screen and open it from there.",
  disabled: "Push messages are not set up on this server.",
};

function BrowserPush() {
  const client = useQueryClient();
  const state = useQuery({ queryKey: ["push-state"], queryFn: readPushState });
  const change = useMutation({
    mutationFn: (on: boolean) => (on ? turnPushOn() : turnPushOff()),
    onSettled: () => client.invalidateQueries({ queryKey: ["push-state"] }),
  });
  return (
    <Section title="Push on this device">
      <ErrorNote error={state.error ?? change.error} />
      {state.data && <p className="text-sm text-slate-600">{PUSH_HELP[state.data]}</p>}
      {(state.data === "on" || state.data === "off") && (
        <Button
          look={state.data === "on" ? "secondary" : "primary"}
          disabled={change.isPending}
          onClick={() => change.mutate(state.data === "off")}
        >
          {state.data === "on" ? "Turn push off" : "Enable push"}
        </Button>
      )}
    </Section>
  );
}

function YourData() {
  const save = useMutation({ mutationFn: () => download("/me/export") });
  return (
    <Section title="Your data">
      <p className="text-sm text-slate-600">
        A file with your profile, answers, attendance and messages. To have your account deleted,
        ask your administrator.
      </p>
      <ErrorNote error={save.error} />
      <Button look="secondary" disabled={save.isPending} onClick={() => save.mutate()}>
        Download my data
      </Button>
    </Section>
  );
}

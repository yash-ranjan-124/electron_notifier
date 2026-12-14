import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";

import { request } from "../shared/api";
import type { AudienceOptions, Category, Figures, Me, Overview } from "../shared/types";
import { Button, ErrorNote, Field, formatLocal, inputClass } from "../shared/ui";
import { Bars, Card, TrendChart, formatPercent, percent } from "./charts";

const PERIODS = {
  "30": "Last 30 days",
  "90": "Last 90 days",
  "365": "Last 12 months",
  upcoming: "Next 90 days",
  custom: "Choose days",
};
const CHANNELS = { email: "Email", push: "Push", in_app: "In the app" };
const TOPICS: Record<string, string> = {
  announcements: "new events",
  reminders: "reminders",
  updates: "changes",
  all: "everything",
};
const HIDDEN = "Hidden, because it covers fewer than 5 people.";

/** A calendar day in the browser's time zone, as YYYY-MM-DD. */
function day(offset: number): string {
  const date = new Date();
  date.setDate(date.getDate() + offset);
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function days(period: string, params: URLSearchParams): [string, string] {
  if (period === "upcoming") return [day(0), day(90)];
  if (period === "custom") return [params.get("from") ?? day(-89), params.get("to") ?? day(0)];
  return [day(1 - Number(period)), day(0)];
}

const clickRate = (figures: Figures) => percent(figures.clicked, figures.told);
const interestRate = (figures: Figures) => percent(figures.interested, figures.told);
const attendanceRate = (figures: Figures) => percent(figures.kept, figures.going_held);
const number = (value: number) => value.toLocaleString();

export function AnalyticsPage() {
  const [params, setParams] = useSearchParams();
  const asked = params.get("period") ?? "90";
  const period = asked in PERIODS ? asked : "90";
  const [from, to] = days(period, params);
  const category = params.get("category") ?? "";
  const department = params.get("department") ?? "";

  const query = new URLSearchParams({ from, to });
  if (category) query.set("category_id", category);
  if (department) query.set("department", department);
  const report = useQuery({
    queryKey: ["analytics", query.toString()],
    queryFn: () => request<Overview>("GET", `/analytics/overview?${query}`),
    placeholderData: keepPreviousData,
  });
  const categories = useQuery({
    queryKey: ["categories"],
    queryFn: () => request<Category[]>("GET", "/categories"),
  });
  const options = useQuery({
    queryKey: ["audience-options"],
    queryFn: () => request<AudienceOptions>("GET", "/events/audience-options"),
  });
  const download = useMutation({
    mutationFn: async () => {
      // Renews an expired sign-in first: a plain download cannot do that itself.
      await request<Me>("GET", "/auth/me");
      window.location.assign(`/api/v1/analytics/export?${query}`);
    },
  });

  function set(changes: Record<string, string>) {
    const next = new URLSearchParams(params);
    for (const [name, value] of Object.entries(changes)) {
      if (value) next.set(name, value);
      else next.delete(name);
    }
    setParams(next, { replace: true });
  }

  return (
    <div className="space-y-5">
      <h1 className="text-2xl font-semibold">Analytics</h1>
      <div className="flex flex-wrap items-end gap-4">
        <div className="w-44">
          <Field label="Events starting">
            <select
              className={inputClass}
              value={period}
              onChange={(event) =>
                set(
                  event.target.value === "custom"
                    ? { period: "custom", from, to }
                    : { period: event.target.value, from: "", to: "" },
                )
              }
            >
              {Object.entries(PERIODS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </Field>
        </div>
        {period === "custom" && (
          <Days key={`${from} ${to}`} from={from} to={to} onChange={set} />
        )}
        <div className="w-44">
          <Field label="Category">
            <select
              className={inputClass}
              value={category}
              onChange={(event) => set({ category: event.target.value })}
            >
              <option value="">All</option>
              {categories.data?.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </Field>
        </div>
        <div className="w-44">
          <Field label="Department">
            <select
              className={inputClass}
              value={department}
              onChange={(event) => set({ department: event.target.value })}
            >
              <option value="">All</option>
              {options.data?.departments.map((name) => (
                <option key={name}>{name}</option>
              ))}
            </select>
          </Field>
        </div>
        <Button
          look="secondary"
          className="ml-auto"
          disabled={download.isPending || !report.data?.event_count}
          onClick={() => download.mutate()}
        >
          Download CSV
        </Button>
      </div>
      <ErrorNote error={report.error ?? download.error} />
      {report.isPending && <p>Counting…</p>}
      {report.data && !report.error && (
        <div className={`space-y-5 ${report.isPlaceholderData ? "opacity-50" : ""}`}>
          <Results data={report.data} />
        </div>
      )}
    </div>
  );
}

/** Applies both days together, so half-typed ones are not looked up. */
function Days({
  from,
  to,
  onChange,
}: {
  from: string;
  to: string;
  onChange: (changes: { from: string; to: string }) => void;
}) {
  const [draft, setDraft] = useState({ from, to });
  return (
    <form
      className="flex items-end gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        onChange(draft);
      }}
    >
      <Field label="From">
        <input
          type="date"
          required
          className={inputClass}
          value={draft.from}
          onChange={(event) => setDraft({ ...draft, from: event.target.value })}
        />
      </Field>
      <Field label="To">
        <input
          type="date"
          required
          min={draft.from}
          className={inputClass}
          value={draft.to}
          onChange={(event) => setDraft({ ...draft, to: event.target.value })}
        />
      </Field>
      <Button type="submit" look="secondary">
        Show
      </Button>
    </form>
  );
}

function Results({ data }: { data: Overview }) {
  if (data.event_count === 0) {
    return (
      <p className="rounded-lg border border-dashed border-slate-300 p-10 text-center text-slate-600">
        No published events in this period.
      </p>
    );
  }
  const { total } = data;
  return (
    <>
      {total ? <Summary data={data} total={total} /> : <p role="status">{HIDDEN}</p>}
      <Events data={data} />
    </>
  );
}

function Summary({ data, total }: { data: Overview; total: Figures }) {
  const stopped = Object.entries(data.unsubscribed_topics)
    .map(([topic, count]) => `${count} from ${TOPICS[topic] ?? topic}`)
    .join(", ");
  const tiles = [
    ["Events", number(data.event_count), ""],
    ["Invitations", number(total.told), "people told, counted per event"],
    ["Click rate", formatPercent(clickRate(total)), "of those told opened a message"],
    ["Interest rate", formatPercent(interestRate(total)), "of those told answered Going or Interested"],
    [
      "Attendance rate",
      formatPercent(attendanceRate(total)),
      total.going_held
        ? `of those who said Going came; ${number(total.walk_ins)} more came without saying so`
        : "nobody has said Going to an event that has started",
    ],
    ["Unsubscribed", number(total.unsubscribed), stopped],
  ];
  const tagMax = Math.max(0, ...data.tags.map((tag) => tag.figures.interested));
  return (
    <>
      <dl className="grid grid-cols-2 gap-4 md:grid-cols-3">
        {tiles.map(([label, value, hint]) => (
          <div key={label} className="rounded-lg border border-slate-200 bg-white px-5 py-4">
            <dt className="text-sm text-slate-600">{label}</dt>
            <dd className="text-2xl font-semibold">{value}</dd>
            {hint && <dd className="text-xs text-slate-600">{hint}</dd>}
          </div>
        ))}
      </dl>
      <Card title="Trend" note={`By the ${data.period} in which events started`}>
        <TrendChart
          heading={data.period === "week" ? "Week from" : "Month"}
          series={["Click rate", "Interest rate", "Attendance rate"]}
          points={data.trend.map((item) => ({
            label: new Intl.DateTimeFormat(undefined, {
              month: "short",
              timeZone: "UTC",
              ...(data.period === "week" ? { day: "numeric" } : { year: "2-digit" }),
            }).format(new Date(item.start)),
            detail:
              (item.events === 1 ? "1 event" : `${item.events} events`) +
              (item.figures ? "" : ", hidden: fewer than 5 people"),
            values: item.figures
              ? [clickRate(item.figures), interestRate(item.figures), attendanceRate(item.figures)]
              : [null, null, null],
          }))}
        />
      </Card>
      <div className="grid gap-5 md:grid-cols-2">
        <Card title="From invitation to attendance" note="Each bar counts people out of those told">
          <Bars
            max={total.told}
            rows={[
              ["Told", total.told] as const,
              ["Opened a message", total.clicked] as const,
              ["Going or Interested", total.interested] as const,
              ["Attended", total.told_attended] as const,
            ].map(([label, value]) => ({
              label,
              value,
              text: number(value),
              detail: formatPercent(percent(value, total.told)),
            }))}
          />
        </Card>
        <Card title="Channels" note="Share of people reached who opened a message there">
          <Bars
            max={100}
            rows={data.channels.map((item) => {
              const rate = percent(item.clicked, item.delivered);
              return {
                label: CHANNELS[item.channel],
                value: rate,
                text: formatPercent(rate),
                detail: `${number(item.clicked)} of ${number(item.delivered)}`,
              };
            })}
          />
        </Card>
        <Card title="Departments" note="Share of people told who answered Going or Interested">
          <Bars
            max={100}
            rows={data.departments.map(({ name, figures }) => ({
              label: name ?? "No department",
              value: interestRate(figures),
              text: formatPercent(interestRate(figures)),
              detail: `${number(figures.interested)} of ${number(figures.told)}`,
            }))}
          />
          {data.hidden_departments > 0 && (
            <p className="mt-3 text-xs text-slate-600">
              {data.hidden_departments === 1
                ? "1 department is hidden"
                : `${data.hidden_departments} departments are hidden`}{" "}
              so that nobody can be singled out.
            </p>
          )}
        </Card>
        <Card title="Top tags" note="People who answered Going or Interested">
          {data.tags.length === 0 && <p className="text-sm text-slate-600">No tags to compare yet.</p>}
          <Bars
            max={tagMax}
            rows={data.tags.map(({ name, events, figures }) => ({
              label: name,
              value: figures.interested,
              text: number(figures.interested),
              detail: events === 1 ? "1 event" : `${events} events`,
            }))}
          />
        </Card>
      </div>
    </>
  );
}

function Events({ data }: { data: Overview }) {
  const heads = ["Told", "Click rate", "Interest rate", "Going", "Attended", "Attendance rate"];
  return (
    <Card
      title="Events"
      note={
        data.event_count > data.events.length
          ? `The latest ${data.events.length} of ${data.event_count}. The CSV file has all of them.`
          : undefined
      }
    >
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="border-b border-slate-200 text-slate-600">
            <tr>
              <th className="py-2 pr-4 font-medium">Event</th>
              {heads.map((head) => (
                <th key={head} className="px-3 py-2 text-right font-medium">
                  {head}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 tabular-nums">
            {data.events.map(({ id, title, category, starts_at_local, figures }) => (
              <tr key={id}>
                <td className="py-2 pr-4">
                  <Link to={`/admin/events/${id}`} className="font-medium text-indigo-700 hover:underline">
                    {title}
                  </Link>
                  <div className="text-slate-600">
                    {formatLocal(starts_at_local)}
                    {category && `, ${category}`}
                  </div>
                </td>
                {figures ? (
                  [
                    number(figures.told),
                    formatPercent(clickRate(figures)),
                    formatPercent(interestRate(figures)),
                    number(figures.going),
                    number(figures.attended),
                    formatPercent(attendanceRate(figures)),
                  ].map((value, index) => (
                    <td key={heads[index]} className="px-3 py-2 text-right">
                      {value}
                    </td>
                  ))
                ) : (
                  <td colSpan={heads.length} className="px-3 py-2 text-right text-slate-600">
                    {HIDDEN}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

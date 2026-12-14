import { useQuery } from "@tanstack/react-query";
import type { ButtonHTMLAttributes, ReactNode } from "react";

import { request } from "./api";
import type { EventStatus } from "./types";

export const inputClass =
  "block w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm " +
  "focus:outline-2 focus:outline-indigo-600 disabled:bg-slate-100 disabled:text-slate-500";

const buttonStyles = {
  primary: "bg-indigo-600 text-white hover:bg-indigo-700",
  secondary: "border border-slate-300 bg-white text-slate-800 hover:bg-slate-50",
  danger: "border border-red-300 bg-white text-red-700 hover:bg-red-50",
};

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { look?: keyof typeof buttonStyles };

export function Button({ look = "primary", type = "button", className = "", ...rest }: ButtonProps) {
  return (
    <button
      type={type}
      className={`rounded-md px-4 py-2 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50 ${buttonStyles[look]} ${className}`}
      {...rest}
    />
  );
}

/** Wraps one control, so the label needs no id. */
export function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <label className="block">
      <span className="mb-1 block text-sm font-medium text-slate-800">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-xs text-slate-500">{hint}</span>}
    </label>
  );
}

export function ErrorNote({ error }: { error: Error | null }) {
  if (!error) return null;
  return (
    <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-800">
      {error.message}
    </p>
  );
}

const statusStyles: Record<EventStatus, string> = {
  draft: "bg-slate-200 text-slate-800",
  published: "bg-green-100 text-green-900",
  completed: "bg-indigo-100 text-indigo-900",
  cancelled: "bg-red-100 text-red-900",
};

export function StatusBadge({ status }: { status: EventStatus }) {
  return (
    <span className={`rounded-full px-2 py-0.5 text-xs font-medium capitalize ${statusStyles[status]}`}>
      {status}
    </span>
  );
}

export function TimezoneSelect({
  value,
  onChange,
  disabled,
}: {
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}) {
  const { data = [] } = useQuery({
    queryKey: ["timezones"],
    queryFn: () => request<string[]>("GET", "/timezones"),
    staleTime: Infinity,
  });
  // Keep the saved zone selectable while loading, and if it has since been renamed.
  const zones = data.includes(value) ? data : [value, ...data];
  return (
    <select
      className={inputClass}
      value={value}
      disabled={disabled}
      onChange={(event) => onChange(event.target.value)}
    >
      {zones.map((zone) => (
        <option key={zone}>{zone}</option>
      ))}
    </select>
  );
}

/** The value is already a wall-clock time, so format it without converting zones. */
export function formatLocal(local: string): string {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "UTC",
  }).format(new Date(`${local}Z`));
}

export function Pager({
  page,
  size,
  total,
  onPage,
}: {
  page: number;
  size: number;
  total: number;
  onPage: (page: number) => void;
}) {
  if (total <= size) return null;
  return (
    <div className="mt-4 flex items-center gap-3 text-sm">
      <Button look="secondary" disabled={page === 1} onClick={() => onPage(page - 1)}>
        Previous
      </Button>
      <span>
        Page {page} of {Math.ceil(total / size)}
      </span>
      <Button look="secondary" disabled={page * size >= total} onClick={() => onPage(page + 1)}>
        Next
      </Button>
    </div>
  );
}

import { useState } from "react";
import type { ReactNode } from "react";

export const percent = (part: number, whole: number) => (whole ? (100 * part) / whole : null);

export const formatPercent = (value: number | null) =>
  value === null ? "–" : `${Math.round(value)}%`;

export function Card({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <section className="rounded-lg border border-slate-200 bg-white p-5">
      <h2 className="font-semibold">{title}</h2>
      {note && <p className="text-sm text-slate-600">{note}</p>}
      <div className="mt-4">{children}</div>
    </section>
  );
}

export type Bar = { label: string; detail?: string; value: number | null; text: string };

/** Every value is written out, so there is nothing to look up by hovering. */
export function Bars({ rows, max }: { rows: Bar[]; max: number }) {
  return (
    <ul className="space-y-3">
      {rows.map((row) => (
        <li key={row.label} className="text-sm">
          <div className="flex flex-wrap justify-between gap-x-3">
            <span>{row.label}</span>
            {row.detail && <span className="text-slate-600">{row.detail}</span>}
          </div>
          <div className="mt-1 flex items-center gap-2">
            <div className="flex-1">
              <div
                className="h-4 rounded-r bg-[#257de0]"
                style={{ width: `${max ? (100 * (row.value ?? 0)) / max : 0}%` }}
              />
            </div>
            <span className="w-12 text-right font-medium tabular-nums">{row.text}</span>
          </div>
        </li>
      ))}
    </ul>
  );
}

// Checked for colour blindness in this order. Two are pale, so the table below is needed too.
const COLORS = ["#257de0", "#f47230", "#00b894"];
const WIDTH = 900;
const HEIGHT = 240;
const LEFT = 44;
const RIGHT = 16;
const TOP = 12;
const BOTTOM = 28;

export type TrendPoint = { label: string; detail: string; values: (number | null)[] };

/** Lines from 0 to 100%. A missing value leaves a gap. */
export function TrendChart({
  series,
  points,
  heading,
}: {
  series: string[];
  points: TrendPoint[];
  heading: string;
}) {
  const [active, setActive] = useState<number | null>(null);
  const step = (WIDTH - LEFT - RIGHT) / Math.max(1, points.length - 1);
  const x = (index: number) =>
    points.length === 1 ? (LEFT + WIDTH - RIGHT) / 2 : LEFT + index * step;
  const y = (value: number) => TOP + (1 - value / 100) * (HEIGHT - TOP - BOTTOM);
  const labelEvery = Math.ceil(points.length / 8);
  const shown = active === null ? undefined : points[active];

  function path(which: number): string {
    let pen = "M";
    let found = "";
    points.forEach((point, index) => {
      const value = point.values[which] ?? null;
      if (value !== null) found += `${pen}${x(index)},${y(value)}`;
      pen = value === null ? "M" : "L";
    });
    return found;
  }

  function move(by: number) {
    const last = points.length - 1;
    setActive((now) => Math.min(last, Math.max(0, now === null ? last : now + by)));
  }

  return (
    <>
      <ul className="mb-2 flex flex-wrap gap-5 text-sm text-slate-600">
        {series.map((name, which) => (
          <li key={name} className="flex items-center gap-2">
            <span className="h-0.5 w-4" style={{ background: COLORS[which] }} />
            {name}
          </li>
        ))}
      </ul>
      <div className="overflow-x-auto">
        <div className="relative min-w-160">
          <svg
            viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
            className="block w-full"
            role="img"
            tabIndex={0}
            aria-label={`${series.join(", ")} over time. Use the arrow keys to read values, or open the table.`}
            onPointerMove={(event) => {
              const box = event.currentTarget.getBoundingClientRect();
              const at = ((event.clientX - box.left) / box.width) * WIDTH;
              const nearest = points.length === 1 ? 0 : Math.round((at - LEFT) / step);
              setActive(Math.min(points.length - 1, Math.max(0, nearest)));
            }}
            onPointerLeave={() => setActive(null)}
            onBlur={() => setActive(null)}
            onKeyDown={(event) => {
              if (event.key === "ArrowLeft") move(-1);
              else if (event.key === "ArrowRight") move(1);
              else return;
              event.preventDefault();
            }}
          >
            {[0, 50, 100].map((value) => (
              <g key={value}>
                <line
                  x1={LEFT}
                  x2={WIDTH - RIGHT}
                  y1={y(value)}
                  y2={y(value)}
                  stroke={value === 0 ? "#c2c2c2" : "#e7e7e7"}
                />
                <text x={LEFT - 8} y={y(value) + 4} textAnchor="end" fontSize={12} fill="#666666">
                  {value}%
                </text>
              </g>
            ))}
            {points.map(
              (point, index) =>
                index % labelEvery === 0 && (
                  <text
                    key={point.label}
                    x={x(index)}
                    y={HEIGHT - 8}
                    textAnchor="middle"
                    fontSize={12}
                    fill="#666666"
                  >
                    {point.label}
                  </text>
                ),
            )}
            {active !== null && (
              <line x1={x(active)} x2={x(active)} y1={TOP} y2={HEIGHT - BOTTOM} stroke="#c2c2c2" />
            )}
            {series.map((name, which) => (
              <path
                key={name}
                d={path(which)}
                fill="none"
                stroke={COLORS[which]}
                strokeWidth={2}
                strokeLinejoin="round"
                strokeLinecap="round"
              />
            ))}
            {points.map((point, index) =>
              point.values.map(
                (value, which) =>
                  value !== null && (
                    <circle
                      key={`${index}-${which}`}
                      cx={x(index)}
                      cy={y(value)}
                      r={index === active ? 5 : 4}
                      fill={COLORS[which]}
                      stroke="#ffffff"
                      strokeWidth={2}
                    />
                  ),
              ),
            )}
          </svg>
          {shown && active !== null && (
            <div
              role="status"
              className="pointer-events-none absolute top-0 rounded-md border border-slate-200 bg-white px-3 py-2 text-xs shadow"
              style={
                x(active) > WIDTH / 2
                  ? { right: `${100 - (100 * x(active)) / WIDTH + 1}%` }
                  : { left: `${(100 * x(active)) / WIDTH + 1}%` }
              }
            >
              <p className="font-medium">{shown.label}</p>
              <p className="mb-1 text-slate-600">{shown.detail}</p>
              {series.map((name, which) => (
                <p key={name} className="flex items-center gap-2 whitespace-nowrap">
                  <span className="h-0.5 w-3" style={{ background: COLORS[which] }} />
                  <strong>{formatPercent(shown.values[which] ?? null)}</strong>
                  <span className="text-slate-600">{name}</span>
                </p>
              ))}
            </div>
          )}
        </div>
      </div>
      <details className="mt-3 text-sm">
        <summary className="cursor-pointer text-slate-600">Show as a table</summary>
        <table className="mt-2 w-full text-left tabular-nums">
          <thead className="text-slate-600">
            <tr>
              <th className="py-1 font-medium">{heading}</th>
              <th className="py-1 font-medium">Events</th>
              {series.map((name) => (
                <th key={name} className="py-1 font-medium">
                  {name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {points.map((point) => (
              <tr key={point.label}>
                <td className="py-1">{point.label}</td>
                <td className="py-1">{point.detail}</td>
                {point.values.map((value, which) => (
                  <td key={which} className="py-1">
                    {formatPercent(value)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </>
  );
}

import type { ReactNode } from "react";

export function AuthCard({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="mx-auto mt-20 max-w-sm space-y-5 rounded-lg border border-slate-200 bg-white p-7">
      <h1 className="text-xl font-semibold">{title}</h1>
      {children}
    </main>
  );
}

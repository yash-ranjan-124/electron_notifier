import { useQuery } from "@tanstack/react-query";

type Readiness = { ready: boolean; dependencies: Record<string, boolean> };

async function fetchReadiness(): Promise<Readiness> {
  const response = await fetch("/api/v1/health/ready");
  // 503 still carries a body naming the unreachable dependency.
  if (!response.ok && response.status !== 503) {
    throw new Error(`Unexpected status ${response.status}`);
  }
  return response.json();
}

export function App() {
  const { data, isPending, isError } = useQuery({
    queryKey: ["readiness"],
    queryFn: fetchReadiness,
    retry: false,
    refetchInterval: 10_000,
  });

  return (
    <main className="mx-auto max-w-xl p-8">
      <h1 className="text-2xl font-semibold">Event Notifier</h1>
      <section aria-live="polite" className="mt-4">
        {isPending && <p>Checking services…</p>}
        {isError && <p>The API is unreachable.</p>}
        {data && (
          <ul>
            {Object.entries(data.dependencies).map(([name, ok]) => (
              <li key={name}>
                {name}: {ok ? "connected" : "unreachable"}
              </li>
            ))}
          </ul>
        )}
      </section>
    </main>
  );
}

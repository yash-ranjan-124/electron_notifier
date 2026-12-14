export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

type ValidationItem = { loc: (string | number)[]; msg: string };

function errorMessage(body: unknown, status: number): string {
  const detail = (body as { detail?: string | ValidationItem[] } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map(({ loc, msg }) => {
        const field = loc.slice(1).join(" ").replaceAll("_", " ");
        const text = msg.replace(/^Value error, /, "");
        return field ? `${field}: ${text}` : text;
      })
      .join("; ");
  }
  return `Something went wrong (${status}). Try again.`;
}

function csrfToken(): string {
  return /(?:^|; )csrf_token=([^;]*)/.exec(document.cookie)?.[1] ?? "";
}

function send(method: string, path: string, body?: unknown): Promise<Response> {
  return fetch(`/api/v1${path}`, {
    method,
    headers: {
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      ...(method === "GET" ? {} : { "X-CSRF-Token": csrfToken() }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

let refreshing: Promise<boolean> | null = null;

/** Parallel requests that all hit an expired token share one refresh. */
function refresh(): Promise<boolean> {
  refreshing ??= send("POST", "/auth/refresh")
    .then((response) => response.ok)
    .finally(() => {
      refreshing = null;
    });
  return refreshing;
}

export async function request<T = void>(method: string, path: string, body?: unknown): Promise<T> {
  let response = await send(method, path, body);
  if (response.status === 401 && path !== "/auth/login" && (await refresh())) {
    response = await send(method, path, body);
  }
  const text = await response.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    // A proxy error page, for example. The status decides what happens next.
  }
  if (!response.ok) throw new ApiError(response.status, errorMessage(data, response.status));
  return data as T;
}

/** Saves a file the server offers. */
export async function download(path: string): Promise<void> {
  // Renews an expired sign-in first: a plain download cannot do that itself.
  await request("GET", "/auth/me");
  window.location.assign(`/api/v1${path}`);
}

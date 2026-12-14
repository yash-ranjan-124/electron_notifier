const KEY = "return-to";
const MAX_AGE = 60 * 60 * 1000;

/** Local storage, because an emailed sign-in link opens in a new tab. */
export function rememberPlace(path: string) {
  if (path !== "/") localStorage.setItem(KEY, JSON.stringify({ path, at: Date.now() }));
}

/** The page that asked for signing in, if that was recent. */
export function rememberedPlace(): string | null {
  const saved = localStorage.getItem(KEY);
  if (!saved) return null;
  try {
    const { path, at } = JSON.parse(saved) as { path: unknown; at: number };
    // Only a page of this app: "//host" would name another site.
    const ours = typeof path === "string" && path.startsWith("/") && !path.startsWith("//");
    return ours && Date.now() - at < MAX_AGE ? path : null;
  } catch {
    return null; // something else wrote there
  }
}

export function forgetPlace() {
  localStorage.removeItem(KEY);
}

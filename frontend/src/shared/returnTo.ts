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
  const { path, at } = JSON.parse(saved) as { path: string; at: number };
  return Date.now() - at < MAX_AGE ? path : null;
}

export function forgetPlace() {
  localStorage.removeItem(KEY);
}

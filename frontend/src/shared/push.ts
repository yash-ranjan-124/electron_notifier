import { request } from "./api";

export type PushState = "on" | "off" | "blocked" | "unsupported" | "disabled";

export function pushSupported(): boolean {
  return "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
}

async function currentSubscription(): Promise<PushSubscription | null> {
  const registration = await navigator.serviceWorker.getRegistration();
  return (await registration?.pushManager.getSubscription()) ?? null;
}

async function publicKey(): Promise<string | null> {
  return (await request<{ public_key: string | null }>("GET", "/me/push-key")).public_key;
}

async function save(subscription: PushSubscription) {
  const { endpoint, keys } = subscription.toJSON();
  await request("POST", "/me/push-subscriptions", { endpoint, keys });
}

export async function readPushState(): Promise<PushState> {
  if (!pushSupported()) return "unsupported";
  if ((await publicKey()) === null) return "disabled";
  if (Notification.permission === "denied") return "blocked";
  const subscription = await currentSubscription();
  if (!subscription) return "off";
  // The server may have lost it, or it may belong to whoever used this browser before.
  await save(subscription);
  return "on";
}

/** Call only from a click: browsers reject or punish unprompted permission requests. */
export async function turnPushOn(): Promise<void> {
  if ((await Notification.requestPermission()) !== "granted") {
    throw new Error("Your browser did not allow notifications.");
  }
  await navigator.serviceWorker.register("/sw.js");
  const registration = await navigator.serviceWorker.ready;
  const subscription = await registration.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: await publicKey(),
  });
  await save(subscription);
}

export async function turnPushOff(): Promise<void> {
  if (!pushSupported()) return;
  const subscription = await currentSubscription();
  if (!subscription) return;
  await request("DELETE", "/me/push-subscriptions", { endpoint: subscription.endpoint });
  await subscription.unsubscribe();
}

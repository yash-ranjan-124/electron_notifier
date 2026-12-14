// Shows push messages and opens the event when one is clicked.

self.addEventListener("push", (event) => {
  const { title, body, url, track, tag } = event.data.json();
  event.waitUntil(
    self.registration.showNotification(title, { body, tag, icon: "/icon.svg", data: { url, track } }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const { data } = event.notification;
  const url = new URL(data.url, self.location.origin).href;
  // Counts the click. A failure must not stop the event from opening.
  event.waitUntil(self.fetch(data.track, { method: "POST" }).catch(() => undefined));
  event.waitUntil(
    self.clients.matchAll({ type: "window" }).then((windows) => {
      const open = windows.find((client) => client.url === url);
      return open ? open.focus() : self.clients.openWindow(url);
    }),
  );
});

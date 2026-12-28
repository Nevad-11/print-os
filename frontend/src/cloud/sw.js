// What stays awake for PRINT OS Cloud when no page is open: shows the notifications that the service pushes (see
// backend/printos_cloud/push.py) and opens the right page. It keeps nothing and answers no request in place of the server.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("push", (e) => {
  let m = {};
  try { m = e.data.json(); } catch { /* shown all the same: a browser that is told nothing withdraws its permission */ }
  e.waitUntil(self.registration.showNotification(m.title || "PRINT OS", {
    body: [m.body, m.name].filter(Boolean).join("\n"), icon: "/icon-192.png", data: { page: m.space ? `open/${m.space}${m.id ? `/${m.id}` : ""}` : "notifications" },
    tag: m.id ? `${m.space}/${m.id}` : undefined,      // sent twice, shown once
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const { page } = e.notification.data || {};
  e.waitUntil((async () => {
    const [open] = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    if (!open) return self.clients.openWindow(`/#/${page}`);
    open.postMessage({ page });
    return open.focus();
  })());
});

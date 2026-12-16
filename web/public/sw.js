// Minimal service worker: makes the app installable (and a share target on Android). No fetch handler, no cache —
// recipes and sign-in always come from the network, so there's no stale data to reason about.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

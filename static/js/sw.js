/* Karghahyar service worker: app-shell cache, offline page, Web Push and the offline write queue. */
importScripts("/static/js/kh-queue.js");
const VERSION = "kh-shell-v4";
const SHELL = [
  "/offline/",
  "/static/css/tokens.css",
  "/static/css/app.css",
  "/static/js/htmx.min.js",
  "/static/js/alpine.min.js",
  "/static/js/kh-queue.js",
  "/static/js/offline.js",
  "/static/fonts/Vazirmatn-Regular.woff2",
  "/static/fonts/Vazirmatn-Medium.woff2",
  "/static/fonts/Vazirmatn-Bold.woff2",
  "/static/icons/icon-192.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(VERSION).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  // Static files: network first, so an update reaches everyone at once; the cached shell copy
  // (refreshed on every successful fetch) is only the offline fallback.
  if (url.pathname.startsWith("/static/")) {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok && SHELL.includes(url.pathname)) {
            const copy = res.clone();
            caches.open(VERSION).then((cache) => cache.put(req, copy));
          }
          return res;
        })
        .catch(() => caches.match(req))
    );
    return;
  }
  // Pages: network first (never cache private pages), offline page as fallback.
  if (req.mode === "navigate") {
    event.respondWith(fetch(req).catch(() => caches.match("/offline/")));
  }
});

// Web Push: the payload holds only a fixed title and a link (no content).
self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (e) { data = {}; }
  event.waitUntil(
    self.registration.showNotification(data.title || "کارگاه‌یار", {
      body: data.body || "",
      tag: data.tag,
      data: { url: data.url || "/notifications/" },
      silent: !!data.silent,
      dir: "rtl",
      lang: "fa",
      icon: "/static/icons/icon-192.png",
    })
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || "/";
  const target = new URL(url, self.location.origin);
  if (target.origin !== self.location.origin) return;
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((wins) => {
      for (const w of wins) { if ("focus" in w) { w.navigate(target.href); return w.focus(); } }
      return self.clients.openWindow(target.href);
    })
  );
});

// Offline queue: Background Sync sends what was queued while offline, and tells the open pages.
self.addEventListener("sync", (event) => {
  if (event.tag !== "kh-offline") return;
  event.waitUntil(
    self.KhQueue.flush((item, data) =>
      self.clients.matchAll({ type: "window" }).then((wins) =>
        wins.forEach((w) => w.postMessage({ type: "kh-offline-result", item: item, data: data }))
      )
    )
  );
});

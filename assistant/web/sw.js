// Service worker: lets the app be installed on the phone's home screen and
// lets its screens open even when the laptop is briefly unreachable.
// It never stores answers from the assistant: /api and /ws always go to the laptop.

const CACHE = "assistant-shell-v4";
const SHELL = ["./", "app.css", "scene.css", "app.js", "scene.js", "character.js", "capture.js",
  "fonts/inter-latin-wght-normal.woff2", "fonts/space-grotesk-latin-wght-normal.woff2",
  "icon.svg", "icon-192.png", "manifest.webmanifest"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((names) => Promise.all(
      names.filter((name) => name !== CACHE).map((name) => caches.delete(name)))));
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.pathname.startsWith("/api") || url.pathname === "/ws") return;
  // Newest files first; the saved copy is only a fallback.
  event.respondWith(
    fetch(event.request)
      .then((response) => {
        const copy = response.clone();
        caches.open(CACHE).then((cache) => cache.put(event.request, copy));
        return response;
      })
      .catch(() => caches.match(event.request)));
});

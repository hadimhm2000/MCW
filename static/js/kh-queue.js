/* Offline write queue (IndexedDB), shared by the pages and the service worker.
   Each item: {client_uuid, kind, payload, client_at, csrf, key}. The server is idempotent on
   client_uuid, so sending an item twice is harmless. */
(function (g) {
  "use strict";
  const DB = "kh-offline";
  const STORE = "queue";

  function openDb() {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open(DB, 1);
      req.onupgradeneeded = () => req.result.createObjectStore(STORE, { keyPath: "client_uuid" });
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  }

  async function run(mode, action) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(STORE, mode);
      const req = action(tx.objectStore(STORE));
      tx.oncomplete = () => resolve(req.result);
      tx.onerror = () => reject(tx.error);
    });
  }

  let flushing = false;
  const KhQueue = {
    add: (item) => run("readwrite", (s) => s.put(item)),
    all: () => run("readonly", (s) => s.getAll()),
    remove: (id) => run("readwrite", (s) => s.delete(id)),
    /* Send in the order the actions were made. Stops at the first network problem. */
    async flush(onResult) {
      if (flushing) return;
      flushing = true;
      try {
        const items = (await KhQueue.all()).sort((a, b) => (a.client_at < b.client_at ? -1 : 1));
        for (const item of items) {
          let res;
          try {
            res = await fetch("/api/offline/", {
              method: "POST",
              credentials: "same-origin",
              headers: { "Content-Type": "application/json", "X-CSRFToken": item.csrf },
              body: JSON.stringify({
                client_uuid: item.client_uuid, kind: item.kind, payload: item.payload, client_at: item.client_at,
              }),
            });
          } catch (e) {
            return; // still offline
          }
          const json = (res.headers.get("content-type") || "").indexOf("json") !== -1;
          if (!json || !(res.ok || res.status === 400)) return; // logged out or server busy: try later
          const data = await res.json();
          await KhQueue.remove(item.client_uuid);
          if (onResult) onResult(item, data);
        }
      } finally {
        flushing = false;
      }
    },
  };
  g.KhQueue = KhQueue;
})(self);

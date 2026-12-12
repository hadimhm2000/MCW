/* Offline-first forms: a form with data-offline="<kind>" is queued when there is no connection,
   shows «در انتظار ارسال», and is sent automatically when the connection is back («ارسال شد»). */
(function () {
  "use strict";
  if (!("indexedDB" in window) || !window.KhQueue) return;
  const bar = document.getElementById("kh-offline-bar");

  function uuid4() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    const b = crypto.getRandomValues(new Uint8Array(16));
    b[6] = (b[6] & 0x0f) | 0x40; b[8] = (b[8] & 0x3f) | 0x80;
    const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
    return h.slice(0, 8) + "-" + h.slice(8, 12) + "-" + h.slice(12, 16) + "-" + h.slice(16, 20) + "-" + h.slice(20);
  }

  function say(text) {
    if (!bar) return;
    bar.textContent = text;
    bar.hidden = !text;
  }

  function markPending(key) {
    if (!key) return;
    document.querySelectorAll('[data-offline-key="' + key + '"]').forEach((el) => {
      if (el.querySelector(".kh-pending")) return;
      const badge = document.createElement("span");
      badge.className = "kh-badge kh-badge--warn kh-pending";
      badge.textContent = "در انتظار ارسال";
      el.prepend(badge);
    });
  }

  async function refresh() {
    const items = await KhQueue.all();
    items.forEach((i) => markPending(i.key));
    say(items.length ? items.length.toLocaleString("fa-IR") + " مورد در انتظار ارسال" : "");
  }

  function onResult(item, data) {
    document.querySelectorAll('[data-offline-key="' + item.key + '"] .kh-pending').forEach((b) => {
      b.className = "kh-badge " + (data.status === "applied" ? "kh-badge--ok" : "kh-badge--late");
      b.textContent = data.status === "applied" ? "ارسال شد" : data.message || "ثبت نشد";
    });
    say(data.status === "applied" ? "ارسال شد" : data.message || "ثبت نشد");
  }

  async function sync() {
    await KhQueue.flush(onResult);
    const left = await KhQueue.all();
    if (left.length) say(left.length.toLocaleString("fa-IR") + " مورد در انتظار ارسال");
  }

  document.addEventListener("submit", async (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || !form.dataset.offline || navigator.onLine) return;
    event.preventDefault();
    const payload = {};
    new FormData(form).forEach((value, name) => {
      if (typeof value === "string" && !["csrfmiddlewaretoken", "client_uuid", "next"].includes(name)) payload[name] = value;
    });
    if (event.submitter && event.submitter.name) payload[event.submitter.name] = event.submitter.value;
    Object.keys(form.dataset).forEach((k) => {
      if (k !== "offline" && k !== "offlineKey") payload[k.replace(/[A-Z]/g, (c) => "_" + c.toLowerCase())] = form.dataset[k];
    });
    const csrf = form.querySelector("input[name=csrfmiddlewaretoken]");
    const existing = form.querySelector("input[name=client_uuid]");
    const key = form.dataset.offlineKey || (form.closest("[data-offline-key]") || {}).dataset?.offlineKey || "";
    await KhQueue.add({
      client_uuid: existing && existing.value ? existing.value : uuid4(),
      kind: form.dataset.offline,
      payload: payload,
      client_at: new Date().toISOString(),
      csrf: csrf ? csrf.value : "",
      key: key,
    });
    if (existing) existing.value = uuid4(); // a second, different action gets its own id
    markPending(key);
    await refresh();
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.ready.then((r) => r.sync && r.sync.register("kh-offline")).catch(() => {});
    }
  });

  window.addEventListener("online", sync);
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.addEventListener("message", (e) => {
      if (e.data && e.data.type === "kh-offline-result") onResult(e.data.item, e.data.data);
    });
  }
  refresh().then(() => { if (navigator.onLine) sync(); });
})();

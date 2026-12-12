/* Web Push opt-in on the bell page. Sends only the browser's endpoint and keys to our server. */
(function () {
  "use strict";
  const box = document.getElementById("kh-push");
  if (!box || !("serviceWorker" in navigator) || !("PushManager" in window)) return;
  const state = document.getElementById("kh-push-state");
  const csrf = (document.querySelector("input[name=csrfmiddlewaretoken]") || {}).value || "";

  function keyBytes(base64) {
    const pad = "=".repeat((4 - (base64.length % 4)) % 4);
    const raw = atob((base64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from(raw, (c) => c.charCodeAt(0));
  }

  fetch("/notifications/push/key/", { credentials: "same-origin" })
    .then((r) => r.json())
    .then(async (data) => {
      if (!data.key) return;
      const reg = await navigator.serviceWorker.ready;
      const existing = await reg.pushManager.getSubscription();
      box.hidden = false;
      if (existing) { state.textContent = "اعلان گوشی روشن است."; return; }
      document.getElementById("kh-push-on").addEventListener("click", async () => {
        try {
          const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(data.key) });
          await fetch("/notifications/push/subscribe/", {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
            body: JSON.stringify(sub.toJSON()),
          });
          state.textContent = "اعلان گوشی روشن شد.";
        } catch (e) {
          state.textContent = "اجازه اعلان داده نشد.";
        }
      });
    })
    .catch(() => {});
})();

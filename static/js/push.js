/* Web Push opt-in (bell page and /install/). Sends only the browser's endpoint and keys to our server.
   When the phone cannot do it, says why (no secure address, iPhone not installed yet, push off). */
(function () {
  "use strict";
  const box = document.getElementById("kh-push");
  if (!box) return;
  const state = document.getElementById("kh-push-state");
  const why = (text) => { box.hidden = false; state.textContent = text; const b = document.getElementById("kh-push-on"); if (b) b.hidden = true; };
  const ios = /iPhone|iPad|iPod/.test(navigator.userAgent);
  const standalone = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  if (!window.isSecureContext || !("serviceWorker" in navigator)) { why("اعلان گوشی فقط روی آدرس امن (https با گواهی معتبر) کار می‌کند؛ به ادمین خبر دهید."); return; }
  if (!("PushManager" in window)) { why(ios && !standalone ? "در آیفون، اول برنامه را به صفحه اصلی اضافه کنید و از همان آیکون باز کنید؛ بعد اعلان را روشن کنید." : "این مرورگر اعلان گوشی را پشتیبانی نمی‌کند."); return; }
  const csrf = (document.querySelector("input[name=csrfmiddlewaretoken]") || {}).value || "";

  function keyBytes(base64) {
    const pad = "=".repeat((4 - (base64.length % 4)) % 4);
    const raw = atob((base64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from(raw, (c) => c.charCodeAt(0));
  }

  fetch("/notifications/push/key/", { credentials: "same-origin" })
    .then((r) => r.json())
    .then(async (data) => {
      if (!data.key) { why("اعلان گوشی هنوز روی سرور فعال نشده است (کلید VAPID)."); return; }
      const reg = await Promise.race([navigator.serviceWorker.ready, new Promise((r) => setTimeout(() => r(null), 4000))]);
      if (!reg) { why("سرویس برنامه روی این آدرس ثبت نشد؛ معمولاً یعنی گواهی امنیتی سایت معتبر نیست."); return; }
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

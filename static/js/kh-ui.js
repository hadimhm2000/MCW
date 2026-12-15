/* Small UI behaviours shared by every page (vanilla, no build step):
   - the "+" of the bottom bar opens the quick-request sheet (falls back to the /quick/ page)
   - toasts and notices can be dismissed
   - skeleton placeholders while an HTMX request is running (hx-indicator="… .kh-skel-slot") */
(function () {
  "use strict";

  /* ---- quick-request sheet ---- */
  var sheet = null;
  function closeSheet() {
    if (!sheet || !sheet.open) return;
    sheet.close();
  }
  document.addEventListener("click", function (e) {
    var fab = e.target.closest("[data-kh-quick]");
    if (fab) {
      sheet = document.getElementById("kh-qsheet");
      if (!sheet || typeof sheet.showModal !== "function") return; /* plain link to /quick/ */
      e.preventDefault();
      sheet.showModal();
      fab.setAttribute("aria-expanded", "true");
      sheet.addEventListener("close", function () { fab.setAttribute("aria-expanded", "false"); fab.focus(); }, { once: true });
      var body = document.getElementById("kh-qsheet-body");
      if (body && !body.dataset.loaded) {
        fetch(fab.getAttribute("href"), { headers: { "HX-Request": "true" }, credentials: "same-origin" })
          .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.text(); })
          .then(function (html) {
            body.innerHTML = html;
            body.dataset.loaded = "1";
            var first = body.querySelector("a, button");
            if (first) first.focus();
          })
          .catch(function () { window.location.href = fab.getAttribute("href"); });
      }
      return;
    }
    if (e.target.closest("[data-kh-qclose]")) { closeSheet(); return; }
    if (sheet && e.target === sheet) closeSheet(); /* a tap on the backdrop */

    /* ---- dismiss a toast / notice ---- */
    var x = e.target.closest("[data-kh-dismiss]");
    if (x) {
      var box = x.closest(".kh-note, .kh-toast, .kh-alert");
      if (box) {
        box.classList.add("is-leaving");
        window.setTimeout(function () {
          var list = box.parentElement;
          box.remove();
          if (list && list.matches("[data-kh-notes]") && !list.querySelector(".kh-note")) {
            var empty = list.querySelector(".kh-notes__empty");
            if (empty) empty.hidden = false;
          }
        }, 220);
      }
    }
  });

  /* toasts leave by themselves after a while (errors stay until dismissed) */
  function autoHide(root) {
    (root || document).querySelectorAll(".kh-toast:not(.kh-toast--error):not([data-timed])").forEach(function (t) {
      t.setAttribute("data-timed", "");
      window.setTimeout(function () {
        t.classList.add("is-leaving");
        window.setTimeout(function () { t.remove(); }, 240);
      }, 6000);
    });
  }
  document.addEventListener("DOMContentLoaded", function () { autoHide(); });

  /* toasts raised by scripts: window.dispatchEvent(new CustomEvent("kh-toast", {detail: {text, ok}})) */
  var TOAST_IC = {
    ok: '<path d="M12 22c5.523 0 10-4.477 10-10S17.523 2 12 2S2 6.477 2 12s4.477 10 10 10m5.457-12.543L11 15.914l-4.207-4.207l1.414-1.414L11 13.086l5.043-5.043z"/>',
    err: '<path d="m12.866 3l9.526 16.5a1 1 0 0 1-.866 1.5H2.474a1 1 0 0 1-.866-1.5L11.134 3a1 1 0 0 1 1.732 0M11 16v2h2v-2zm0-7v5h2V9z"/>',
    x: '<path d="m12 10.587l4.95-4.95l1.414 1.414l-4.95 4.95l4.95 4.95l-1.415 1.414l-4.95-4.95l-4.949 4.95l-1.414-1.415l4.95-4.95l-4.95-4.95L7.05 5.638z"/>'
  };
  function ic(p, s) { return '<svg width="' + s + '" height="' + s + '" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">' + p + "</svg>"; }
  window.addEventListener("kh-toast", function (e) {
    var d = e.detail || {}, ok = d.ok !== false, host = document.getElementById("kh-toasts");
    if (!host || !d.text) return;
    var t = document.createElement("div");
    t.className = "kh-toast kh-toast--" + (ok ? "success" : "error");
    t.setAttribute("role", ok ? "status" : "alert");
    t.innerHTML = '<span class="kh-toast__ic">' + ic(ok ? TOAST_IC.ok : TOAST_IC.err, 18) + '</span>' +
      '<span class="kh-toast__text"><strong>' + (ok ? "انجام شد" : "انجام نشد") + "</strong><span></span></span>" +
      '<button class="kh-toast__x" type="button" data-kh-dismiss aria-label="بستن">' + ic(TOAST_IC.x, 16) + "</button>";
    t.querySelector(".kh-toast__text span").textContent = d.text;
    host.appendChild(t);
    autoHide(host);
  });
  document.addEventListener("htmx:afterSwap", function (e) { autoHide(e.target); });

  /* ---- loading: mark the target busy so its skeleton shows ---- */
  document.addEventListener("htmx:beforeRequest", function (e) {
    var t = e.detail && e.detail.target;
    if (t && t.setAttribute) t.setAttribute("aria-busy", "true");
  });
  document.addEventListener("htmx:afterRequest", function (e) {
    var t = e.detail && e.detail.target;
    if (t && t.removeAttribute) t.removeAttribute("aria-busy");
  });
})();

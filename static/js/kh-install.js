/* Install MCW on the phone (PWA). Android/Chrome: the browser's own install prompt; iPhone/iPad:
   Safari's Share > «Add to Home Screen». A phone user who has not installed it sees a small invitation
   (again after 7 days when closed). Also drives the /install/ page. Vanilla and small on purpose. */
(function () {
  "use strict";
  var KEY = "kh_install_later";
  var deferred = null;
  var ua = navigator.userAgent || "";
  var ios = /iPhone|iPad|iPod/.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  var android = /Android/.test(ua);
  var standalone = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  var phone = ios || android || window.matchMedia("(pointer: coarse)").matches;

  window.KhInstall = { ios: ios, android: android, standalone: standalone, prompt: function () { return ask(); } };

  window.addEventListener("beforeinstallprompt", function (e) {
    e.preventDefault();
    deferred = e;
    document.querySelectorAll("[data-install-now]").forEach(function (b) { b.hidden = false; });
    document.documentElement.classList.add("kh-can-install");
  });
  window.addEventListener("appinstalled", function () {
    deferred = null;
    hideBanner();
    document.querySelectorAll("[data-install-done]").forEach(function (el) { el.hidden = false; });
  });

  function ask() {
    if (!deferred) { location.href = "/install/"; return Promise.resolve(false); }
    var d = deferred;
    deferred = null;
    d.prompt();
    return d.userChoice.then(function (c) { if (c.outcome === "accepted") hideBanner(); return c.outcome === "accepted"; });
  }
  function hideBanner() {
    var b = document.getElementById("kh-install");
    if (b) b.hidden = true;
  }
  function later() {
    try { localStorage.setItem(KEY, String(Date.now())); } catch (e) { /* private mode */ }
    hideBanner();
  }
  function recentlyClosed() {
    try { return Date.now() - Number(localStorage.getItem(KEY) || 0) < 7 * 864e5; } catch (e) { return false; }
  }

  document.addEventListener("click", function (e) {
    if (e.target.closest("[data-install-now]")) { e.preventDefault(); ask(); }
    else if (e.target.closest("[data-install-later]")) { e.preventDefault(); later(); }
  });

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-install-os]").forEach(function (el) {
      var os = el.dataset.installOs;
      el.hidden = !((os === "ios" && ios) || (os === "android" && !ios) || (os === "installed" && standalone));
    });
    if (deferred) document.querySelectorAll("[data-install-now]").forEach(function (b) { b.hidden = false; });
    var banner = document.getElementById("kh-install");
    // only on the home page: elsewhere it could cover a button the person is about to press
    if (!banner || standalone || !phone || recentlyClosed() || location.pathname !== "/") return;
    banner.querySelector("[data-install-ios]").hidden = !ios;
    banner.hidden = false;
  });
})();

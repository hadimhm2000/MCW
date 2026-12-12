/* Shared kiosk: log out after the idle time set by the admin (kiosk.idle_seconds). */
(function () {
  "use strict";
  var body = document.body;
  var seconds = parseInt(body.getAttribute("data-kiosk-idle") || "0", 10);
  if (!seconds) return;
  var timer;
  function logout() {
    var form = document.getElementById("kh-kiosk-logout");
    if (form) form.submit();
  }
  function reset() {
    clearTimeout(timer);
    timer = setTimeout(logout, seconds * 1000);
  }
  ["pointerdown", "keydown", "touchstart", "scroll"].forEach(function (name) {
    window.addEventListener(name, reset, { passive: true });
  });
  reset();
})();

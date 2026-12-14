/* Branch chart: pan by dragging (mouse/pen) or arrow keys; zoom in and out; when a branch opens, bring it into view.
   Small and vanilla on purpose (AGENTS.md section 2). */
(function () {
  "use strict";
  function init(view) {
    var drag = null;
    view.addEventListener("pointerdown", function (e) {
      if (e.pointerType === "touch" || e.button !== 0 || e.target.closest("a, button, input")) return;
      drag = { x: e.clientX, y: e.clientY, l: view.scrollLeft, t: view.scrollTop };
      view.setPointerCapture(e.pointerId);
      view.classList.add("is-dragging");
    });
    view.addEventListener("pointermove", function (e) {
      if (!drag) return;
      view.scrollLeft = drag.l - (e.clientX - drag.x);
      view.scrollTop = drag.t - (e.clientY - drag.y);
    });
    function stop() { drag = null; view.classList.remove("is-dragging"); }
    view.addEventListener("pointerup", stop);
    view.addEventListener("pointercancel", stop);
    view.addEventListener("keydown", function (e) {
      if (e.target !== view) return;
      var s = 80, map = { ArrowLeft: [-s, 0], ArrowRight: [s, 0], ArrowUp: [0, -s], ArrowDown: [0, s] };
      if (map[e.key]) { view.scrollBy({ left: map[e.key][0], top: map[e.key][1], behavior: "smooth" }); e.preventDefault(); }
    });
    function bring(el, center) {
      var v = view.getBoundingClientRect(), r = el.getBoundingClientRect();
      var dx = center ? (r.left + r.width / 2) - (v.left + v.width / 2)
        : r.left < v.left ? r.left - v.left - 24 : r.right > v.right ? Math.min(r.right - v.right + 24, r.left - v.left - 24) : 0;
      var dy = r.bottom > v.bottom ? Math.min(r.bottom - v.bottom + 24, r.top - v.top - 80) : 0;
      view.scrollBy({ left: dx, top: center ? r.top - v.top - 40 : dy, behavior: center ? "auto" : "smooth" });
    }
    // a branch was opened: show its new children (the card that was clicked has focus)
    view.addEventListener("kh-oc-opened", function (e) {
      var li = e.target.closest("li");
      var kids = li && li.querySelector(":scope > ul");
      if (kids) bring(kids, false);
    });
    // zoom: the +/- buttons, Ctrl + wheel, or two fingers; the point in the middle stays put
    var chart = view.querySelector(".kh-oc"), zoom = 1, MIN = 0.4, MAX = 1.6;
    var bar = view.parentElement.querySelector(".kh-oc__zoom");
    var level = bar && bar.querySelector(".kh-oc__zoom-level");
    var rtl = getComputedStyle(view).direction === "rtl";
    var faDigits = function (n) { return String(n).replace(/\d/g, function (d) { return "۰۱۲۳۴۵۶۷۸۹"[d]; }); };
    function setZoom(next) {
      next = Math.round(Math.min(MAX, Math.max(MIN, next)) * 100) / 100;
      if (!chart || next === zoom) return;
      var ratio = next / zoom, w = view.clientWidth / 2, h = view.clientHeight / 2;
      var x = Math.abs(view.scrollLeft) + w, y = view.scrollTop + h;
      zoom = next;
      chart.style.zoom = String(zoom);
      view.scrollLeft = (rtl ? -1 : 1) * Math.max(0, x * ratio - w);
      view.scrollTop = Math.max(0, y * ratio - h);
      if (level) level.textContent = faDigits(Math.round(zoom * 100)) + "٪";
      if (bar) {
        bar.querySelector("[data-kh-zoom=in]").disabled = zoom >= MAX;
        bar.querySelector("[data-kh-zoom=out]").disabled = zoom <= MIN;
      }
    }
    if (bar) bar.addEventListener("click", function (e) {
      var b = e.target.closest("[data-kh-zoom]");
      if (!b) return;
      var kind = b.getAttribute("data-kh-zoom");
      setZoom(kind === "in" ? zoom + 0.1 : kind === "out" ? zoom - 0.1 : 1);
    });
    view.addEventListener("wheel", function (e) {
      if (!e.ctrlKey) return;  // a plain wheel scrolls; Ctrl + wheel (and a trackpad pinch) zooms
      e.preventDefault();
      setZoom(zoom * (e.deltaY < 0 ? 1.1 : 1 / 1.1));
    }, { passive: false });
    view.addEventListener("keydown", function (e) {
      if (e.key === "+" || e.key === "=") { setZoom(zoom + 0.1); e.preventDefault(); }
      else if (e.key === "-") { setZoom(zoom - 0.1); e.preventDefault(); }
    });
    var pinch = null;
    function gap(t) { return Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY); }
    view.addEventListener("touchstart", function (e) {
      if (e.touches.length === 2) pinch = { d: gap(e.touches), z: zoom };
    }, { passive: true });
    view.addEventListener("touchmove", function (e) {
      if (!pinch || e.touches.length !== 2) return;
      e.preventDefault();
      setZoom(pinch.z * gap(e.touches) / pinch.d);
    }, { passive: false });
    view.addEventListener("touchend", function (e) { if (e.touches.length < 2) pinch = null; });
    var focus = view.querySelector("[data-kh-flow-focus]");
    var top = view.querySelector(".kh-oc__card--top");
    if (focus || top) bring(focus || top, true);
  }
  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-kh-flow]").forEach(init);
  });
})();

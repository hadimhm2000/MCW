/* Branch chart: pan by dragging or arrow keys, zoom, fit, find a post, and step through long columns.
   Small and vanilla on purpose (AGENTS.md section 2). */
(function () {
  "use strict";
  var FA = "۰۱۲۳۴۵۶۷۸۹";
  var STEPS = [0.35, 0.5, 0.6, 0.75, 0.9, 1, 1.15, 1.3];
  function fa(n) { return String(n).replace(/[0-9]/g, function (d) { return FA[d]; }); }

  function init(view) {
    var chart = view.querySelector(".kh-flow");
    var tools = document.querySelector("[data-kh-flow-tools]");
    var root = view.querySelector("[data-kh-flow-root]");
    var out = tools && tools.querySelector("[data-kh-flow-zoom-val]");
    var zoom = 1;

    function setZoom(z, keepCenter) {
      // RTL scroll offsets count from the right edge and are negative in current browsers
      var sign = view.scrollLeft <= 0 && getComputedStyle(view).direction === "rtl" ? -1 : 1;
      var cx = sign * view.scrollLeft + view.clientWidth / 2, cy = view.scrollTop + view.clientHeight / 2;
      var ratio = z / zoom;
      zoom = z;
      chart.style.zoom = String(z);
      if (out) out.textContent = fa(Math.round(z * 100)) + "٪";
      if (keepCenter) {
        view.scrollLeft = sign * (cx * ratio - view.clientWidth / 2);
        view.scrollTop = cy * ratio - view.clientHeight / 2;
      }
    }
    function centerRoot() {
      if (!root) return;
      var v = view.getBoundingClientRect(), r = root.getBoundingClientRect();
      view.scrollLeft += (r.left + r.width / 2) - (v.left + v.width / 2);
      view.scrollTop = 0;
    }
    function fit() {
      setZoom(1, false);
      var z = Math.min(1, view.clientWidth / chart.scrollWidth, Math.max(0.35, view.clientHeight / chart.scrollHeight));
      setZoom(Math.max(0.35, Math.floor(z * 100) / 100), false);
      centerRoot();
    }

    // drag to pan (mouse and pen; touch already scrolls natively)
    var drag = null;
    view.addEventListener("pointerdown", function (e) {
      if (e.pointerType === "touch" || e.button !== 0 || e.target.closest("a, button, input")) return;
      drag = { x: e.clientX, y: e.clientY, l: view.scrollLeft, t: view.scrollTop, moved: false };
      view.setPointerCapture(e.pointerId);
      view.classList.add("is-dragging");
    });
    view.addEventListener("pointermove", function (e) {
      if (!drag) return;
      var dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
      view.scrollLeft = drag.l - dx;
      view.scrollTop = drag.t - dy;
    });
    function stop() { drag = null; view.classList.remove("is-dragging"); }
    view.addEventListener("pointerup", stop);
    view.addEventListener("pointercancel", stop);
    view.addEventListener("keydown", function (e) {
      if (e.target !== view) return;
      var step = 80, map = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
      if (map[e.key]) { view.scrollBy({ left: map[e.key][0], top: map[e.key][1], behavior: "smooth" }); e.preventDefault(); }
      if (e.key === "+" || e.key === "=") { tools.querySelector('[data-kh-flow-zoom="1"]').click(); e.preventDefault(); }
      if (e.key === "-") { tools.querySelector('[data-kh-flow-zoom="-1"]').click(); e.preventDefault(); }
    });

    // long columns: show up/down steppers only when the list scrolls
    var cols = view.querySelectorAll("[data-kh-flow-col]");
    function refreshCol(col) {
      var list = col.querySelector("[data-kh-flow-list]");
      var up = col.querySelector('[data-kh-flow-step="-1"]'), down = col.querySelector('[data-kh-flow-step="1"]');
      var scrolls = list.scrollHeight > list.clientHeight + 2;
      up.hidden = !scrolls || list.scrollTop <= 2;
      down.hidden = !scrolls || list.scrollTop + list.clientHeight >= list.scrollHeight - 2;
    }
    cols.forEach(function (col) {
      var list = col.querySelector("[data-kh-flow-list]");
      list.addEventListener("scroll", function () { refreshCol(col); }, { passive: true });
      col.querySelectorAll("[data-kh-flow-step]").forEach(function (b) {
        b.addEventListener("click", function () {
          list.scrollBy({ top: Number(b.getAttribute("data-kh-flow-step")) * 124, behavior: "smooth" });
        });
      });
      refreshCol(col);
    });

    if (tools) {
      tools.querySelectorAll("[data-kh-flow-zoom]").forEach(function (b) {
        b.addEventListener("click", function () {
          var dir = Number(b.getAttribute("data-kh-flow-zoom"));
          var i = STEPS.indexOf(zoom);
          if (i < 0) i = STEPS.findIndex(function (s) { return s >= zoom; });
          var next = STEPS[Math.min(STEPS.length - 1, Math.max(0, i + dir))];
          setZoom(next, true);
        });
      });
      tools.querySelector("[data-kh-flow-fit]").addEventListener("click", fit);
      tools.querySelector("[data-kh-flow-center]").addEventListener("click", function () { setZoom(1, false); centerRoot(); });
      var expand = tools.querySelector("[data-kh-flow-expand]");
      expand.addEventListener("click", function () {
        var on = expand.getAttribute("aria-pressed") !== "true";
        expand.setAttribute("aria-pressed", String(on));
        expand.textContent = on ? "ستون‌ها کوتاه شوند" : "باز کردن همه ستون‌ها";
        view.classList.toggle("is-expanded", on);
        cols.forEach(refreshCol);
      });
      var find = tools.querySelector("[data-kh-flow-find]");
      find.addEventListener("input", function () {
        var q = find.value.trim();
        var first = null;
        view.querySelectorAll("[data-kh-flow-item]").forEach(function (el) {
          var hit = q && el.textContent.indexOf(q) >= 0;
          el.classList.toggle("is-hit", !!hit);
          if (hit && !first) first = el;
        });
        view.classList.toggle("is-finding", !!q);
        if (first) {
          var list = first.closest("[data-kh-flow-list]");
          if (list) { list.style.scrollBehavior = "auto"; list.scrollTop = first.offsetTop - 8; list.style.scrollBehavior = ""; }
          var v = view.getBoundingClientRect(), r = first.getBoundingClientRect();
          view.scrollBy({ left: (r.left + r.width / 2) - (v.left + v.width / 2), top: (r.top + r.height / 2) - (v.top + v.height / 2), behavior: "smooth" });
        }
      });
    }
    centerRoot();
  }
  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-kh-flow]").forEach(init);
  });
})();

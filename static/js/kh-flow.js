/* Branch chart: pan by dragging (mouse/pen) or arrow keys; when a branch opens, bring it into view.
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
    var focus = view.querySelector("[data-kh-flow-focus]");
    var top = view.querySelector(".kh-oc__card--top");
    if (focus || top) bring(focus || top, true);
  }
  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-kh-flow]").forEach(init);
  });
})();

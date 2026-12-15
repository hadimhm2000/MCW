/* Login page (reference 3): a dotted map with routes that travel between points, and the
   show/hide button of the password. Decorative only; stays still when reduced motion is asked. */
(function () {
  "use strict";

  document.addEventListener("click", function (e) {
    var b = e.target.closest("[data-kh-eye]");
    if (!b) return;
    var input = document.getElementById(b.getAttribute("data-kh-eye"));
    if (!input) return;
    var show = input.type === "password";
    input.type = show ? "text" : "password";
    b.setAttribute("aria-pressed", show ? "true" : "false");
    b.setAttribute("aria-label", show ? "پنهان کردن رمز" : "نمایش رمز");
    input.focus();
  });

  function start(canvas) {
    var ctx = canvas.getContext("2d");
    if (!ctx) return;
    var still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    var w = 0, h = 0, dots = [], routes = [], t0 = performance.now(), raf = 0;
    var GAP = 14;

    function seeded(i) { var x = Math.sin(i * 12.9898) * 43758.5453; return x - Math.floor(x); }
    function layout() {
      var r = canvas.parentElement.getBoundingClientRect(), dpr = Math.min(window.devicePixelRatio || 1, 2);
      w = r.width; h = r.height;
      canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
      canvas.style.width = w + "px"; canvas.style.height = h + "px";
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      dots = [];
      var i = 0;
      for (var x = GAP / 2; x < w; x += GAP) {
        for (var y = GAP / 2; y < h; y += GAP) {
          i += 1;
          /* soft land masses: a few blobs keep the map from being a plain grid */
          var nx = x / w, ny = y / h;
          var v = Math.sin(nx * 6.2) * Math.cos(ny * 5.1) + Math.sin((nx + ny) * 7.3) * .6;
          if (v > -.15 && seeded(i) > .25) dots.push([x, y, .12 + seeded(i + 7) * .28]);
        }
      }
      var pts = [[.18, .62], [.36, .3], [.55, .48], [.78, .26], [.7, .74], [.3, .82], [.88, .55]];
      routes = [[0, 1, 0], [1, 2, 1.6], [2, 3, 3.2], [2, 4, 4.4], [4, 6, 5.8], [0, 5, 2.4], [3, 6, 6.6]].map(function (r) {
        return { a: [pts[r[0]][0] * w, pts[r[0]][1] * h], b: [pts[r[1]][0] * w, pts[r[1]][1] * h], delay: r[2] };
      });
    }
    function draw(now) {
      var t = still ? 99 : (now - t0) / 1000;
      if (t > 12) { t0 = now; t = 0; }
      ctx.clearRect(0, 0, w, h);
      for (var i = 0; i < dots.length; i += 1) {
        ctx.beginPath();
        ctx.arc(dots[i][0], dots[i][1], 1.3, 0, Math.PI * 2);
        ctx.fillStyle = "rgba(227, 231, 246," + dots[i][2] + ")";
        ctx.fill();
      }
      routes.forEach(function (r) {
        var p = Math.max(0, Math.min(1, (t - r.delay) / 2.4));
        if (p <= 0) return;
        var x = r.a[0] + (r.b[0] - r.a[0]) * p, y = r.a[1] + (r.b[1] - r.a[1]) * p;
        ctx.beginPath(); ctx.moveTo(r.a[0], r.a[1]); ctx.lineTo(x, y);
        ctx.strokeStyle = "rgba(199, 154, 59, .85)"; ctx.lineWidth = 1.5; ctx.stroke();
        ctx.beginPath(); ctx.arc(r.a[0], r.a[1], 3, 0, Math.PI * 2); ctx.fillStyle = "#C79A3B"; ctx.fill();
        if (p < 1) {
          ctx.beginPath(); ctx.arc(x, y, 7, 0, Math.PI * 2); ctx.fillStyle = "rgba(243, 227, 188, .35)"; ctx.fill();
          ctx.beginPath(); ctx.arc(x, y, 3, 0, Math.PI * 2); ctx.fillStyle = "#F3E3BC"; ctx.fill();
        } else {
          ctx.beginPath(); ctx.arc(r.b[0], r.b[1], 3, 0, Math.PI * 2); ctx.fillStyle = "#C79A3B"; ctx.fill();
        }
      });
      if (!still) raf = window.requestAnimationFrame(draw);
    }
    layout();
    draw(performance.now());
    window.addEventListener("resize", function () { window.cancelAnimationFrame(raf); layout(); draw(performance.now()); });
    document.addEventListener("visibilitychange", function () {
      if (document.hidden) window.cancelAnimationFrame(raf);
      else if (!still) { t0 = performance.now(); raf = window.requestAnimationFrame(draw); }
    });
  }
  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-kh-dotmap]").forEach(start);
  });
})();

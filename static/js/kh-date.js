/* Jalali date picker: every date field (data-kh-date, or a ۱۴۰۵/.. placeholder) opens a calendar.
   The field keeps its text (۱۴۰۵/۰۹/۱۶), so typing still works on a keyboard; the server checks it.
   Small and vanilla on purpose (AGENTS.md section 2). */
(function () {
  "use strict";
  var SEL = "input[data-kh-date], input[placeholder^='۱۴۰۵/']";
  var MONTHS = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"];
  var DAYS = ["ش", "ی", "د", "س", "چ", "پ", "ج"];
  var FA = "۰۱۲۳۴۵۶۷۸۹";
  function fa(n, w) { var s = String(n); while (w && s.length < w) s = "0" + s; return s.replace(/\d/g, function (d) { return FA[d]; }); }
  function en(s) { return String(s || "").replace(/[۰-۹]/g, function (d) { return FA.indexOf(d); }).replace(/[٠-٩]/g, function (d) { return d.charCodeAt(0) - 0x660; }); }

  /* --- Jalali <-> Gregorian (the jalaali algorithm, by day numbers) ---------------------------- */
  function div(a, b) { return ~~(a / b); }
  function mod(a, b) { return a - ~~(a / b) * b; }
  var BREAKS = [-61, 9, 38, 199, 426, 686, 756, 818, 1111, 1181, 1210, 1635, 2060, 2097, 2192, 2262, 2324, 2394, 2456, 3178];
  function jalCal(jy) {
    var bl = BREAKS.length, gy = jy + 621, leapJ = -14, jp = BREAKS[0], jm, jump = 0, leap, leapG, march, n, i;
    for (i = 1; i < bl; i += 1) {
      jm = BREAKS[i]; jump = jm - jp;
      if (jy < jm) break;
      leapJ = leapJ + div(jump, 33) * 8 + div(mod(jump, 33), 4);
      jp = jm;
    }
    n = jy - jp;
    leapJ = leapJ + div(n, 33) * 8 + div(mod(n, 33) + 3, 4);
    if (mod(jump, 33) === 4 && jump - n === 4) leapJ += 1;
    leapG = div(gy, 4) - div((div(gy, 100) + 1) * 3, 4) - 150;
    march = 20 + leapJ - leapG;
    if (jump - n < 6) n = n - jump + div(jump + 4, 33) * 33;
    leap = mod(mod(n + 1, 33) - 1, 4);
    if (leap === -1) leap = 4;
    return { leap: leap, gy: gy, march: march };
  }
  function g2d(gy, gm, gd) {
    var d = div((gy + div(gm - 8, 6) + 100100) * 1461, 4) + div(153 * mod(gm + 9, 12) + 2, 5) + gd - 34840408;
    return d - div(div(gy + 100100 + div(gm - 8, 6), 100) * 3, 4) + 752;
  }
  function d2g(jdn) {
    var j = 4 * jdn + 139361631;
    j = j + div(div(4 * jdn + 183187720, 146097) * 3, 4) * 4 - 3908;
    var i = div(mod(j, 1461), 4) * 5 + 308;
    var gd = div(mod(i, 153), 5) + 1, gm = mod(div(i, 153), 12) + 1, gy = div(j, 1461) - 100100 + div(8 - gm, 6);
    return { y: gy, m: gm, d: gd };
  }
  function j2d(jy, jm, jd) {
    var r = jalCal(jy);
    return g2d(r.gy, 3, r.march) + (jm - 1) * 31 - div(jm, 7) * (jm - 7) + jd - 1;
  }
  function d2j(jdn) {
    var gy = d2g(jdn).y, jy = gy - 621, r = jalCal(jy), k = jdn - g2d(gy, 3, r.march);
    if (k >= 0) {
      if (k <= 185) return { y: jy, m: 1 + div(k, 31), d: mod(k, 31) + 1 };
      k -= 186;
    } else { jy -= 1; k += 179; if (r.leap === 1) k += 1; }
    return { y: jy, m: 7 + div(k, 30), d: mod(k, 30) + 1 };
  }
  function monthLength(y, m) { return m <= 6 ? 31 : m <= 11 ? 30 : (jalCal(y).leap === 0 ? 30 : 29); }
  function today() { var t = new Date(); return d2j(g2d(t.getFullYear(), t.getMonth() + 1, t.getDate())); }
  function parse(text) {
    var m = en(text).match(/^\s*(\d{4})\D?(\d{1,2})\D?(\d{1,2})\s*$/);
    if (!m) return null;
    var y = +m[1], mo = +m[2], d = +m[3];
    if (y < 1300 || y > 1500 || mo < 1 || mo > 12 || d < 1 || d > monthLength(y, mo)) return null;
    return { y: y, m: mo, d: d };
  }

  /* --- the calendar ---------------------------------------------------------------------------- */
  var box = null, field = null, shown = null, openedAt = 0;
  function build() {
    box = document.createElement("div");
    box.className = "kh-cal";
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-label", "انتخاب تاریخ");
    box.hidden = true;
    box.innerHTML =
      '<div class="kh-cal__head"><button type="button" class="kh-cal__nav" data-step="-1" aria-label="ماه قبل"><svg width="22" height="22" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="m13.172 12l-4.95-4.95l1.414-1.413L16 12l-6.364 6.364l-1.414-1.415z"/></svg></button>' +
      '<div class="kh-cal__pick"><label class="kh-sr-only" for="kh-cal-m">ماه</label><select id="kh-cal-m" class="kh-cal__sel" data-month></select>' +
      '<label class="kh-sr-only" for="kh-cal-y">سال</label><select id="kh-cal-y" class="kh-cal__sel" data-year></select></div>' +
      '<strong class="kh-sr-only kh-cal__title" aria-live="polite"></strong>' +
      '<button type="button" class="kh-cal__nav" data-step="1" aria-label="ماه بعد"><svg width="22" height="22" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="m10.828 12l4.95 4.95l-1.414 1.415L8 12l6.364-6.364l1.414 1.414z"/></svg></button></div>' +
      '<div class="kh-cal__grid" role="grid"></div>' +
      '<div class="kh-cal__foot"><button type="button" class="kh-btn kh-btn--secondary" data-today>امروز</button>' +
      '<button type="button" class="kh-btn kh-btn--ghost" data-clear>پاک کردن</button>' +
      '<button type="button" class="kh-btn kh-btn--ghost" data-close>بستن</button></div>';
    document.body.appendChild(box);
    /* A phone sends mouse events ~300ms after the tap that opened the sheet; on a bottom sheet they
       would land on whatever now sits under the finger (often the year list). Swallow them. */
    ["mousedown", "click"].forEach(function (ev) {
      box.addEventListener(ev, function (e) {
        if (Date.now() - openedAt < 450) { e.preventDefault(); e.stopPropagation(); }
      }, true);
    });
    box.addEventListener("click", function (e) {
      var b = e.target.closest("button");
      if (b && b.closest(".kh-cal__pick")) return;
      if (!b) return;
      if (b.dataset.step) { var m = shown.m + (+b.dataset.step), y = shown.y; if (m < 1) { m = 12; y -= 1; } if (m > 12) { m = 1; y += 1; } shown = { y: y, m: m }; draw(); }
      else if (b.dataset.day) { if (!b.disabled) pick({ y: shown.y, m: shown.m, d: +b.dataset.day }); }
      else if (b.hasAttribute("data-today")) pick(today());
      else if (b.hasAttribute("data-clear")) set("");
      else if (b.hasAttribute("data-close")) close(true);
    });
    box.addEventListener("keydown", function (e) { if (e.key === "Escape") close(true); });
    box.addEventListener("change", function (e) {
      if (e.target.matches("[data-month]")) shown = { y: shown.y, m: +e.target.value };
      else if (e.target.matches("[data-year]")) shown = { y: +e.target.value, m: shown.m };
      else return;
      draw();
    });
  }
  function draw() {
    box.querySelector(".kh-cal__title").textContent = MONTHS[shown.m - 1] + " " + fa(shown.y);
    box.querySelector("[data-month]").innerHTML = MONTHS.map(function (name, i) {
      return '<option value="' + (i + 1) + '"' + (i + 1 === shown.m ? " selected" : "") + ">" + name + "</option>";
    }).join("");
    var years = "", y0 = today().y;
    for (var yy = Math.min(y0 - 80, shown.y); yy <= Math.max(y0 + 10, shown.y); yy += 1) {
      years += '<option value="' + yy + '"' + (yy === shown.y ? " selected" : "") + ">" + fa(yy) + "</option>";
    }
    box.querySelector("[data-year]").innerHTML = years;
    var chosen = parse(field.value), now = today(), grid = box.querySelector(".kh-cal__grid");
    var min = minDay();
    var first = j2d(shown.y, shown.m, 1), lead = mod(first + 2, 7);  // Saturday starts the week
    var html = DAYS.map(function (d) { return '<span class="kh-cal__wd" aria-hidden="true">' + d + "</span>"; }).join("");
    for (var i = 0; i < lead; i += 1) html += "<span></span>";
    for (var d = 1, n = monthLength(shown.y, shown.m); d <= n; d += 1) {
      var cls = "kh-cal__day";
      var isSel = chosen && chosen.y === shown.y && chosen.m === shown.m && chosen.d === d;
      if (isSel) cls += " is-selected";
      if (now.y === shown.y && now.m === shown.m && now.d === d) cls += " is-today";
      if (mod(lead + d - 1, 7) === 6) cls += " is-friday";
      var past = min !== null && j2d(shown.y, shown.m, d) < min;
      if (past) cls += " is-past";
      html += '<button type="button" class="' + cls + '" data-day="' + d + '"' + (isSel ? ' aria-pressed="true"' : "") + (past ? " disabled" : "") +
        ' aria-label="' + fa(d) + " " + MONTHS[shown.m - 1] + '">' + fa(d) + "</button>";
    }
    grid.innerHTML = html;
  }
  /* data-kh-min="today": days before today are grey and cannot be picked (the server checks too) */
  function minDay() {
    if (!field || field.dataset.khMin !== "today") return null;
    var t = today();
    return j2d(t.y, t.m, t.d);
  }
  function set(text) {
    field.value = text;
    field.dispatchEvent(new Event("input", { bubbles: true }));
    field.dispatchEvent(new Event("change", { bubbles: true }));
    close(true);
  }
  function pick(j) { set(fa(j.y) + "/" + fa(j.m, 2) + "/" + fa(j.d, 2)); }
  function place() {
    var r = field.getBoundingClientRect();
    if (window.innerWidth < 640) { box.classList.add("kh-cal--sheet"); box.style.top = box.style.left = ""; return; }
    box.classList.remove("kh-cal--sheet");
    var top = r.bottom + window.scrollY + 6, w = 320;
    var left = Math.min(Math.max(8, r.right + window.scrollX - w), window.scrollX + window.innerWidth - w - 8);
    var h = box.offsetHeight || 390;
    if (r.bottom + h + 12 > window.innerHeight && r.top - h - 12 > 0) top = r.top + window.scrollY - h - 6;  // no room below: open above
    box.style.top = top + "px";
    box.style.left = left + "px";
    if (top + h > window.scrollY + window.innerHeight) box.scrollIntoView({ block: "nearest" });
  }
  function open(input) {
    if (!box) build();
    field = input;
    var v = parse(input.value) || today();
    shown = { y: v.y, m: v.m };
    draw();
    if (box.hidden) openedAt = Date.now();
    box.hidden = false;
    place();
    input.setAttribute("aria-expanded", "true");
    /* Focus stays in the field: moving it during the tap made some phones drop the tap on the field
       itself (only a tap on its label opened the calendar). */
  }
  function close(refocus) {
    if (!box || box.hidden) return;
    box.hidden = true;
    if (field) { field.setAttribute("aria-expanded", "false"); if (refocus && window.innerWidth >= 640) field.focus(); }
  }
  function prep(input) {
    if (input.dataset.khDateReady) return;
    input.dataset.khDateReady = "1";
    input.setAttribute("autocomplete", "off");
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-haspopup", "dialog");
    input.setAttribute("aria-expanded", "false");
    if (window.matchMedia("(pointer: coarse)").matches) input.setAttribute("inputmode", "none");  // phones: the calendar, not the keyboard
    input.classList.add("kh-date-input");
  }
  document.addEventListener("focusin", function (e) {
    var input = e.target.closest && e.target.closest(SEL);
    if (input && !input.disabled && !input.readOnly) { prep(input); if (!box || field !== input || box.hidden) open(input); }
  });
  /* A tap on the field always opens it, even when the field already has focus (no new focusin)
     or the phone swallows the click after the keyboard decision. */
  document.addEventListener("pointerup", function (e) {
    var input = e.target.closest && e.target.closest(SEL);
    if (!input || input.disabled || input.readOnly) return;
    prep(input);
    if (!box || box.hidden || field !== input) open(input);
  });
  document.addEventListener("click", function (e) {
    var input = e.target.closest(SEL);
    if (input) { prep(input); if (!box || box.hidden || field !== input) open(input); return; }
    if (box && !box.hidden && !box.contains(e.target)) close(false);
  });
  document.addEventListener("input", function (e) {
    if (box && !box.hidden && e.target === field) { var v = parse(field.value); if (v) { shown = { y: v.y, m: v.m }; draw(); } }
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && box && !box.hidden) close(true);
    if (e.key === "Tab" && box && !box.hidden && e.target === field) close(false);
  });
  function prepAll(root) { (root || document).querySelectorAll(SEL).forEach(prep); }
  document.addEventListener("DOMContentLoaded", function () { prepAll(); });
  document.addEventListener("htmx:load", function (e) { if (e.target.querySelectorAll) prepAll(e.target); });
  window.addEventListener("resize", function () { if (box && !box.hidden) place(); });
  window.KhDate = { toJalali: d2j, fromJalali: j2d, toGregorian: d2g, fromGregorian: g2d, parse: parse };
})();

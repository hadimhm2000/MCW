/* One-time code cells (reference 5): one box per digit, a ring that travels to the box being typed,
   digits that drop in, paste of the whole code, Backspace and arrows. The real field stays in the
   form (visually hidden) and gets the digits, so the server sees the same `code` as before.
   data-kh-otp="6"        number of digits
   data-kh-otp-auto       send the form when the last digit is typed
   data-kh-otp-recovery   offer a plain box for a recovery code (Authenticator) */
(function () {
  "use strict";
  var FA = "۰۱۲۳۴۵۶۷۸۹";
  function toLatin(s) {
    return String(s || "").replace(/[۰-۹]/g, function (d) { return FA.indexOf(d); })
      .replace(/[٠-٩]/g, function (d) { return d.charCodeAt(0) - 0x660; });
  }
  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function mount(real) {
    if (real.dataset.khOtpReady) return;
    real.dataset.khOtpReady = "1";
    var n = parseInt(real.getAttribute("data-kh-otp"), 10) || 6;
    var form = real.form;
    var wrap = document.createElement("div");
    wrap.className = "kh-otp";
    wrap.setAttribute("data-state", "idle");
    var row = document.createElement("div");
    row.className = "kh-otp__row";
    row.setAttribute("role", "group");
    row.setAttribute("dir", "ltr");
    var label = real.id ? document.querySelector('label[for="' + real.id + '"]') : null;
    row.setAttribute("aria-label", (label ? label.textContent.trim() : "کد") + "، " + n + " رقم");
    var ring = document.createElement("span");
    ring.className = "kh-otp__ring";
    ring.setAttribute("aria-hidden", "true");
    row.appendChild(ring);
    var cells = [];
    for (var i = 0; i < n; i += 1) {
      var cell = document.createElement("label");
      cell.className = "kh-otp__cell";
      var inp = document.createElement("input");
      inp.className = "kh-otp__in";
      inp.type = "text";
      inp.inputMode = "numeric";
      inp.autocomplete = i === 0 ? "one-time-code" : "off";
      inp.maxLength = n;
      inp.setAttribute("aria-label", "رقم " + (i + 1) + " از " + n);
      var glyph = document.createElement("span");
      glyph.className = "kh-otp__digit";
      glyph.setAttribute("aria-hidden", "true");
      cell.appendChild(inp);
      cell.appendChild(glyph);
      row.appendChild(cell);
      cells.push({ cell: cell, input: inp, glyph: glyph });
    }
    wrap.appendChild(row);
    if (label) { cells[0].input.id = real.id + "-cells"; label.htmlFor = cells[0].input.id; }
    real.classList.add("kh-sr-only");
    real.tabIndex = -1;
    real.setAttribute("aria-hidden", "true");
    real.parentNode.insertBefore(wrap, real.nextSibling);

    var recovery = null;
    if (real.hasAttribute("data-kh-otp-recovery")) {
      recovery = document.createElement("button");
      recovery.type = "button";
      recovery.className = "kh-otp__alt";
      recovery.textContent = "کد بازیابی دارم";
      wrap.appendChild(recovery);
      recovery.addEventListener("click", function () {
        wrap.hidden = true;
        real.classList.remove("kh-sr-only");
        real.removeAttribute("aria-hidden");
        real.tabIndex = 0;
        real.removeAttribute("maxlength");
        real.value = "";
        real.placeholder = "کد بازیابی ۱۰ رقمی";
        real.classList.add("kh-input");
        if (label) label.htmlFor = real.id;
        real.focus();
      });
    }

    function values() { return cells.map(function (c) { return c.input.value; }); }
    function sync() {
      real.value = values().join("");
      var full = values().every(Boolean);
      wrap.setAttribute("data-state", full ? "full" : (real.value ? "filling" : "idle"));
      return full;
    }
    function moveRing(i) {
      var c = cells[i].cell;
      ring.style.inlineSize = c.offsetWidth + "px";
      ring.style.blockSize = c.offsetHeight + "px";
      ring.style.transform = "translate(" + c.offsetLeft + "px," + c.offsetTop + "px)";
      wrap.classList.add("has-focus");
    }
    function focusCell(i) {
      i = Math.max(0, Math.min(n - 1, i));
      cells[i].input.focus({ preventScroll: true });
      cells[i].input.select();
    }
    function show(i, ch) {
      cells[i].input.value = ch;
      cells[i].glyph.textContent = ch ? FA[+ch] : "";
      cells[i].cell.toggleAttribute("data-filled", !!ch);
      if (ch && !reduced && cells[i].glyph.animate) {
        cells[i].glyph.animate([{ transform: "translateY(-35%)", opacity: 0 }, { transform: "none", opacity: 1 }],
          { duration: 380, easing: "cubic-bezier(.22,1,.36,1)" });
        cells[i].cell.animate([{ boxShadow: "0 0 0 0 rgba(199,154,59,.55)" }, { boxShadow: "0 0 0 8px rgba(199,154,59,0)" }],
          { duration: 600, easing: "ease-out" });
      }
    }
    function firstEmpty() { var v = values(), k = v.indexOf(""); return k === -1 ? n - 1 : k; }
    function done() {
      if (!sync()) return;
      if (real.hasAttribute("data-kh-otp-auto") && form) {
        wrap.setAttribute("data-state", "checking");
        window.setTimeout(function () {
          var btn = form.querySelector('button[type="submit"]:not([name]), button:not([type]):not([name])');
          if (form.requestSubmit) form.requestSubmit(btn || undefined); else form.submit();
        }, reduced ? 0 : 280);
      }
    }
    function spread(text, from) {
      var digits = toLatin(text).replace(/\D/g, "").slice(0, n).split("");
      if (!digits.length) return;
      var start = digits.length >= n ? 0 : from;
      for (var k = 0; k < digits.length && start + k < n; k += 1) show(start + k, digits[k]);
      focusCell(Math.min(start + digits.length, n - 1));
      done();
    }

    cells.forEach(function (c, i) {
      c.input.addEventListener("focus", function () {
        var target = firstEmpty();
        if (!values()[i] && i > target) { focusCell(target); return; }
        c.input.select();
        moveRing(i);
      });
      c.input.addEventListener("blur", function () {
        window.setTimeout(function () { if (!row.contains(document.activeElement)) wrap.classList.remove("has-focus"); }, 0);
      });
      c.input.addEventListener("input", function () {
        if (wrap.getAttribute("data-state") === "error") wrap.setAttribute("data-state", "filling");
        var typed = toLatin(c.input.value).replace(/\D/g, "");
        if (typed.length > 1) { spread(typed, i); return; }
        show(i, typed);
        sync();
        if (typed) { if (i < n - 1) focusCell(i + 1); done(); }
      });
      c.input.addEventListener("keydown", function (e) {
        if (e.key === "Backspace") {
          e.preventDefault();
          if (c.input.value) show(i, "");
          else if (i > 0) { show(i - 1, ""); focusCell(i - 1); }
          sync();
        } else if (e.key === "ArrowLeft") { e.preventDefault(); focusCell(i - 1); }
        else if (e.key === "ArrowRight") { e.preventDefault(); focusCell(i + 1); }
        else if (e.key === "Home") { e.preventDefault(); focusCell(0); }
        else if (e.key === "End") { e.preventDefault(); focusCell(firstEmpty()); }
        else if (e.key === "Enter") { if (!sync()) { e.preventDefault(); focusCell(firstEmpty()); } }
      });
      c.input.addEventListener("paste", function (e) {
        var text = (e.clipboardData || window.clipboardData).getData("text");
        if (!text) return;
        e.preventDefault();
        spread(text, i);
      });
    });

    /* a wrong code from the server: shake once and start again */
    var err = form && form.querySelector(".kh-alert--error");
    if (err) {
      wrap.setAttribute("data-state", "error");
      if (!reduced && row.animate) {
        row.animate([{ transform: "translateX(0)" }, { transform: "translateX(-8px)" }, { transform: "translateX(7px)" },
          { transform: "translateX(-4px)" }, { transform: "translateX(0)" }], { duration: 420, easing: "ease-in-out" });
      }
    }
    if (real.value) spread(real.value, 0);
    if (real.hasAttribute("autofocus")) window.setTimeout(function () { focusCell(0); }, 60);
    window.addEventListener("resize", function () {
      var a = cells.findIndex(function (c) { return c.input === document.activeElement; });
      if (a > -1) moveRing(a);
    });
  }
  function prepAll(root) { (root || document).querySelectorAll("input[data-kh-otp]").forEach(mount); }
  document.addEventListener("DOMContentLoaded", function () { prepAll(); });
  document.addEventListener("htmx:load", function (e) { if (e.target.querySelectorAll) prepAll(e.target); });
})();

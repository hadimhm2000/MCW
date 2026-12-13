/* Live password strength meter. Rules mirror identity/pins.py strength(); keep the two in step. */
(function () {
  "use strict";
  var SEQ = ["0123456789", "abcdefghijklmnopqrstuvwxyz", "qwertyuiop", "asdfghjkl", "zxcvbnm"];
  var COMMON = ["password", "passw0rd", "p@ssw0rd", "qwerty123", "admin123", "iloveyou", "12345678a"];
  var SYMBOLS = "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~";
  var FA = "۰۱۲۳۴۵۶۷۸۹";
  var LABELS = { empty: "رمز عبور را وارد کنید", weak: "ضعیف", medium: "متوسط — قابل قبول", strong: "قوی" };
  function norm(pw) {
    return pw.trim().replace(/[۰-۹]/g, function (d) { return String(FA.indexOf(d)); });
  }
  function rev(s) { return s.split("").reverse().join(""); }
  function tooSimple(pw) {
    var low = pw.toLowerCase();
    if (new Set(low).size <= 2 || COMMON.indexOf(low) >= 0) return true;
    return SEQ.some(function (s) { return s.indexOf(low) >= 0 || rev(s).indexOf(low) >= 0; });
  }
  function strength(raw, min) {
    var pw = norm(raw);
    var k = {
      lower: /[a-z]/.test(pw), upper: /[A-Z]/.test(pw), digit: /[0-9]/.test(pw),
      symbol: pw.split("").some(function (c) { return SYMBOLS.indexOf(c) >= 0; })
    };
    var missing = [];
    if (pw.length < min) missing.push("دست‌کم " + String(min).replace(/[0-9]/g, function (d) { return FA[d]; }) + " نویسه");
    if (!(k.lower || k.upper)) missing.push("حرف انگلیسی");
    if (!k.digit) missing.push("عدد");
    if (!k.symbol) missing.push("نماد مثل ! یا @");
    if (!(k.lower && k.upper)) missing.push("حرف بزرگ و کوچک");
    if (!pw) return { level: "empty", score: 0, missing: missing };
    if (/[^\x21-\x7e]/.test(pw)) return { level: "weak", score: 1, missing: ["فقط حروف انگلیسی، عدد و نماد؛ بدون فاصله"] };
    if (pw.length < min || tooSimple(pw)) return { level: "weak", score: 1, missing: missing };
    var variety = [k.lower, k.upper, k.digit, k.symbol].filter(Boolean).length;
    if (variety < 2) return { level: "weak", score: 1, missing: missing };
    var score = Math.min(4, variety + (pw.length >= min + 4 ? 1 : 0));
    return { level: score >= 4 ? "strong" : "medium", score: score, missing: missing };
  }
  function bind(box) {
    var input = box.querySelector("input");
    var label = box.querySelector("[data-kh-password-label]");
    var hints = box.querySelector("[data-kh-password-hints]");
    var eye = box.querySelector("[data-kh-password-toggle]");
    var min = parseInt(box.getAttribute("data-min"), 10) || 8;
    function update() {
      var r = strength(input.value, min);
      box.setAttribute("data-level", r.level);
      box.style.setProperty("--kh-pw-score", r.score);
      label.textContent = LABELS[r.level];
      hints.replaceChildren();
      if (r.level !== "strong" && input.value) {
        r.missing.slice(0, 3).forEach(function (m) {
          var li = document.createElement("li");
          li.textContent = "افزودن " + m;
          hints.appendChild(li);
        });
      }
      input.setCustomValidity(r.level === "weak" ? "رمز عبور ضعیف است" : "");
    }
    input.addEventListener("input", update);
    if (eye) {
      eye.addEventListener("click", function () {
        var show = input.type === "password";
        input.type = show ? "text" : "password";
        eye.setAttribute("aria-pressed", String(show));
        eye.setAttribute("aria-label", show ? "پنهان کردن رمز" : "نمایش رمز");
      });
    }
    update();
  }
  window.khPasswordStrength = strength;
  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-kh-password]").forEach(bind);
    document.querySelectorAll("[data-kh-password-repeat]").forEach(function (box) {
      var input = box.querySelector("input");
      var first = document.getElementById(box.getAttribute("data-kh-password-repeat"));
      var out = box.querySelector("[data-kh-password-match]");
      function check() {
        var ok = input.value && input.value === first.value;
        box.setAttribute("data-match", !input.value ? "" : ok ? "yes" : "no");
        out.textContent = !input.value ? "" : ok ? "دو رمز یکسان است" : "دو رمز هنوز یکسان نیست";
      }
      input.addEventListener("input", check);
      first.addEventListener("input", check);
    });
  });
})();

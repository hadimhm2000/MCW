/* Filling a form (map 11.4, 11.5): conditional fields, media uploads, person pick, offline autosave
   and the signature pad (pointer events: finger, pen and mouse). The server checks everything again. */
(function () {
  "use strict";
  var SHORT = "امضا خالی یا خیلی کوتاه است؛ دوباره امضا کنید.";

  function csrf() {
    var el = document.querySelector("input[name=csrfmiddlewaretoken]");
    return el ? el.value : "";
  }

  /* --- signature pad ----------------------------------------------------------------------- */
  function pad(canvas) {
    var ctx = canvas.getContext("2d"), drawing = false, last = null, length = 0;
    function size() {
      var r = canvas.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
      if (!r.width) return;
      canvas.width = r.width * dpr;
      canvas.height = r.height * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.lineWidth = 3;
      ctx.lineCap = ctx.lineJoin = "round";
      ctx.strokeStyle = "#0F172A";
      length = 0;
    }
    function at(e) {
      var r = canvas.getBoundingClientRect();
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    }
    canvas.addEventListener("pointerdown", function (e) {
      if (!canvas.width) size();
      drawing = true;
      last = at(e);
      canvas.setPointerCapture(e.pointerId);
      e.preventDefault();
    });
    canvas.addEventListener("pointermove", function (e) {
      if (!drawing) return;
      var p = at(e);
      ctx.beginPath();
      ctx.moveTo(last.x, last.y);
      ctx.lineTo(p.x, p.y);
      ctx.stroke();
      length += Math.hypot(p.x - last.x, p.y - last.y);
      last = p;
      e.preventDefault();
    });
    ["pointerup", "pointercancel", "pointerleave"].forEach(function (t) {
      canvas.addEventListener(t, function () { drawing = false; });
    });
    return {
      clear: function () { ctx.clearRect(0, 0, canvas.width, canvas.height); size(); },
      long: function () { return length >= 60; },
      data: function () { return canvas.toDataURL("image/png"); },
      size: size,
    };
  }

  /* Alpine component of the bottom sheet. */
  window.khSignSheet = function () {
    return {
      pin: "", err: "", p: null,
      init: function () {
        var self = this;
        this.p = pad(this.$refs.pad);
        this.$watch("stage", function (v) { if (v === "sign") setTimeout(function () { self.p.size(); }, 50); });
        if (this.stage === "sign") setTimeout(function () { self.p.size(); }, 50);  // opened on page load
      },
      clear: function () { this.p.clear(); this.err = ""; },
      fill: function (e) {
        if (!this.p.long()) { this.err = SHORT; e.preventDefault(); return false; }
        this.$refs.data.value = this.p.data();
        return true;
      },
    };
  };

  /* --- the filling page -------------------------------------------------------------------- */
  function setup() {
    var form = document.getElementById("kh-fill");
    if (!form) return;
    var stored = JSON.parse((document.getElementById("kh-answers") || {}).textContent || "{}");

    function value(key) {
      var inputs = form.querySelectorAll('[name="' + key + '"]');
      if (!inputs.length) return stored[key];
      var out = [];
      inputs.forEach(function (i) {
        if ((i.type === "radio" || i.type === "checkbox")) { if (i.checked) out.push(i.value); }
        else out.push(i.value);
      });
      return out;
    }
    function conditions() {
      form.querySelectorAll("[data-cond-field]").forEach(function (box) {
        var v = value(box.dataset.condField), want = box.dataset.condValue;
        var ok = Array.isArray(v) ? v.indexOf(want) >= 0 : (v === true ? "1" : String(v || "")) === want;
        box.hidden = !ok;
      });
    }
    form.addEventListener("change", conditions);
    conditions();

    /* number fields with data-days-between="from,to": the day count of the two dates, both counted */
    var FA = "۰۱۲۳۴۵۶۷۸۹";
    function dayNo(key) {
      var input = form.querySelector('[name="' + key + '"]');
      var j = input && window.KhDate && window.KhDate.parse(input.value);
      return j ? window.KhDate.fromJalali(j.y, j.m, j.d) : null;
    }
    function dayCounts(e) {
      form.querySelectorAll("[data-days-between]").forEach(function (out) {
        var keys = out.dataset.daysBetween.split(",");
        if (e && e.target && keys.indexOf(e.target.name) < 0) return;
        var a = dayNo(keys[0]), b = dayNo(keys[1]);
        var text = a !== null && b !== null && b >= a ? String(b - a + 1).replace(/\d/g, function (d) { return FA[d]; }) : "";
        if (out.value === text) return;
        out.value = text;
        out.dispatchEvent(new Event("change", { bubbles: true }));
      });
    }
    form.addEventListener("change", dayCounts);
    dayCounts();

    /* photo / video / voice / file: upload first, then the answer is the stored file id */
    form.querySelectorAll("[data-upload]").forEach(function (input) {
      input.addEventListener("change", function () {
        if (!input.files.length) return;
        var body = new FormData();
        body.append("kind", input.dataset.kind);
        body.append("file", input.files[0]);
        fetch("/files/upload", { method: "POST", body: body, credentials: "same-origin", headers: { "X-CSRFToken": csrf() } })
          .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
          .then(function (res) {
            if (!res.ok) { window.dispatchEvent(new CustomEvent("kh-toast", { detail: { text: res.j.error, ok: false } })); return; }
            form.querySelector('input[type=hidden][name="' + input.dataset.upload + '"]').value = res.j.id;
            form.dispatchEvent(new Event("change", { bubbles: true }));
          });
      });
    });

    /* person: the radio of the search result fills the hidden answer */
    form.addEventListener("change", function (e) {
      var box = e.target.closest("[data-pick]");
      if (box && e.target.type === "radio") form.querySelector('input[type=hidden][name="' + box.dataset.pick + '"]').value = e.target.value;
    }, true);

    /* a signature field inside the form (not the final signature) */
    form.querySelectorAll("[data-signpad]").forEach(function (canvas) {
      var key = canvas.dataset.signpad, p = pad(canvas);
      form.querySelector('[data-signclear="' + key + '"]').addEventListener("click", function () { p.clear(); });
      form.querySelector('[data-signsave="' + key + '"]').addEventListener("click", function () {
        if (!p.long()) { window.dispatchEvent(new CustomEvent("kh-toast", { detail: { text: SHORT, ok: false } })); return; }
        fetch(p.data()).then(function (r) { return r.blob(); }).then(function (blob) {
          var body = new FormData();
          body.append("kind", "signature");
          body.append("file", blob, "signature.png");
          return fetch("/files/upload", { method: "POST", body: body, credentials: "same-origin", headers: { "X-CSRFToken": csrf() } });
        }).then(function (r) { return r.json(); }).then(function (j) {
          if (!j.id) return;
          form.querySelector('input[type=hidden][name="' + key + '"]').value = j.id;
          form.dispatchEvent(new Event("change", { bubbles: true }));
        });
      });
    });

    /* after each autosave the server sends the list of empty required fields again */
    document.body.addEventListener("htmx:afterSettle", function () {
      var gate = document.getElementById("kh-missing"), start = document.getElementById("kh-sign-start");
      if (gate && start) start.disabled = gate.dataset.missing !== "0";
    });

    /* offline: keep the answers in the queue; the server applies them once (submission_uuid) */
    form.addEventListener("htmx:sendError", function () {
      if (!window.KhQueue) return;
      var answers = {};
      new FormData(form).forEach(function (v, k) {
        if (k === "csrfmiddlewaretoken" || k === "page" || k === "kh_last" || k.indexOf("present_") === 0) return;
        if (answers[k] === undefined) answers[k] = v;
        else answers[k] = [].concat(answers[k], v);
      });
      window.KhQueue.add({
        client_uuid: (self.crypto && crypto.randomUUID) ? crypto.randomUUID() : String(Date.now()),
        kind: "form_save",
        payload: { form: form.dataset.form, submission_uuid: form.dataset.subUuid, answers: answers },
        client_at: new Date().toISOString(),
        csrf: csrf(),
        key: "form-" + form.dataset.subUuid,
      });
      document.getElementById("kh-saved").textContent = "بدون اینترنت؛ پس از اتصال ذخیره می‌شود.";
    });
  }
  document.addEventListener("DOMContentLoaded", setup);
})();

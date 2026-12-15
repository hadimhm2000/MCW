/* File and photo fields (reference 4): a single row with a file-type tile, the name, the state and
   the size, a glowing border, drag and drop, and a progress line while the form is being sent.
   The real <input type="file"> stays inside (visually hidden), so forms post exactly as before.
   Media buttons (camera / voice / video labels) show the chosen file on the button. */
(function () {
  "use strict";
  var FA = "۰۱۲۳۴۵۶۷۸۹";
  function fa(s) { return String(s).replace(/\d/g, function (d) { return FA[d]; }); }
  function size(bytes) {
    if (bytes < 1024) return fa(bytes) + " بایت";
    if (bytes < 1048576) return fa((bytes / 1024).toFixed(0)) + " کیلوبایت";
    return fa((bytes / 1048576).toFixed(1)).replace(".", "٫") + " مگابایت";
  }
  var ICON = {
    image: "M2.992 21A.993.993 0 0 1 2 20.007V3.993A1 1 0 0 1 2.992 3h18.016c.548 0 .992.445.992.993v16.014a1 1 0 0 1-.992.993zM20 15V5H4v14L14 9zm0 2.828l-6-6L6.828 19H20zM8 11a2 2 0 1 1 0-4a2 2 0 0 1 0 4",
    sheet: "m2.859 2.877l12.57-1.795a.5.5 0 0 1 .571.494v20.848a.5.5 0 0 1-.57.494L2.858 21.123a1 1 0 0 1-.859-.99V3.867a1 1 0 0 1 .859-.99M4 4.735v14.53l10 1.429V3.306zM17 19h3V5h-3V3h4a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1h-4zm-6.8-7l2.8 4h-2.4L9 13.714L7.4 16H5l2.8-4L5 8h2.4L9 10.286L10.6 8H13z",
    doc: "M21 8v12.993A1 1 0 0 1 20.007 22H3.993A.993.993 0 0 1 3 21.008V2.992C3 2.455 3.449 2 4.002 2h10.995zm-2 1h-5V4H5v16h14zM8 7h3v2H8zm0 4h8v2H8zm0 4h8v2H8z",
    media: "M2 3.993A1 1 0 0 1 2.992 3h18.016c.548 0 .992.445.992.993v16.014a1 1 0 0 1-.992.993H2.992A.993.993 0 0 1 2 20.007zM8 5v14h8V5zM4 5v2h2V5zm14 0v2h2V5zM4 9v2h2V9zm14 0v2h2V9zM4 13v2h2v-2zm14 0v2h2v-2zM4 17v2h2v-2zm14 0v2h2v-2z",
    file: "M21 8v12.993A1 1 0 0 1 20.007 22H3.993A.993.993 0 0 1 3 21.008V2.992C3 2.455 3.449 2 4.002 2h10.995zm-2 1h-5V4H5v16h14z",
    up: "M13 7.828V20h-2V7.828l-5.364 5.364l-1.414-1.414L12 4l7.778 7.778l-1.414 1.414z",
    x: "m12 10.587l4.95-4.95l1.414 1.414l-4.95 4.95l4.95 4.95l-1.415 1.414l-4.95-4.95l-4.949 4.95l-1.414-1.415l4.95-4.95l-4.95-4.95L7.05 5.638z"
  };
  function svg(name, s) { return '<svg width="' + s + '" height="' + s + '" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="' + ICON[name] + '"/></svg>'; }
  function kind(file, accept) {
    var t = (file && file.type) || "", ext = file ? (file.name.split(".").pop() || "").toLowerCase() : "";
    if (!file) {
      if (/image/.test(accept) && !/pdf|xls|csv|json|doc/.test(accept)) return "image";
      if (/xls|csv/.test(accept)) return "sheet";
      return "file";
    }
    if (t.indexOf("image/") === 0) return "image";
    if (/sheet|excel|csv/.test(t) || /^(xlsx?|csv)$/.test(ext)) return "sheet";
    if (/pdf|word|document|text|json/.test(t) || /^(pdf|docx?|txt|json)$/.test(ext)) return "doc";
    if (/audio|video/.test(t)) return "media";
    return "file";
  }
  function hint(accept) {
    if (!accept) return "هر نوع فایل";
    var parts = accept.split(",").map(function (a) { return a.trim(); });
    var names = [];
    parts.forEach(function (a) {
      var n = a === "image/*" || /^image\//.test(a) ? "عکس" : /pdf/.test(a) ? "PDF" : /xls/.test(a) ? "Excel" : /csv/.test(a) ? "CSV" :
        /json/.test(a) ? "JSON" : /doc/.test(a) ? "Word" : /audio/.test(a) ? "صدا" : /video/.test(a) ? "ویدیو" : "";
      if (n && names.indexOf(n) === -1) names.push(n);
    });
    return names.length ? names.join("، ") : "فایل";
  }

  function mount(input) {
    if (input.dataset.khUpReady) return;
    input.dataset.khUpReady = "1";
    var accept = input.getAttribute("accept") || "";
    var box = document.createElement("div");
    box.className = "kh-drop";
    box.innerHTML =
      '<span class="kh-drop__fill" aria-hidden="true"></span>' +
      '<span class="kh-drop__tile" aria-hidden="true"></span>' +
      '<span class="kh-drop__text"><strong class="kh-drop__name"></strong><span class="kh-drop__meta"></span></span>' +
      '<button type="button" class="kh-drop__act"></button>' +
      '<span class="kh-drop__bar" aria-hidden="true"><span></span></span>';
    input.parentNode.insertBefore(box, input);
    box.appendChild(input);
    input.classList.add("kh-sr-only");
    if (!input.labels || !input.labels.length) input.setAttribute("aria-label", hint(accept) === "عکس" ? "انتخاب عکس" : "انتخاب فایل");
    var name = box.querySelector(".kh-drop__name"), meta = box.querySelector(".kh-drop__meta");
    var tile = box.querySelector(".kh-drop__tile"), act = box.querySelector(".kh-drop__act");

    function paint() {
      var f = input.files && input.files[0];
      var k = kind(f, accept);
      tile.innerHTML = svg(k, 18) + "<small>" + (f ? (f.name.split(".").pop() || "").slice(0, 4).toUpperCase() : (k === "image" ? "IMG" : "FILE")) + "</small>";
      box.toggleAttribute("data-filled", !!f);
      if (f) {
        var n = input.files.length, total = 0;
        for (var i = 0; i < n; i++) total += input.files[i].size;
        name.textContent = n > 1 ? fa(n) + " فایل: " + f.name + "، …" : f.name;
        meta.textContent = "آماده ارسال · " + size(total);
        act.innerHTML = svg("x", 16);
        act.setAttribute("aria-label", "حذف فایل انتخاب‌شده");
      } else {
        name.textContent = /image/.test(accept) && kind(null, accept) === "image" ? "انتخاب عکس" : "انتخاب فایل";
        meta.textContent = hint(accept) + " · بکشید و رها کنید یا بزنید";
        act.innerHTML = svg("up", 16);
        act.setAttribute("aria-label", "انتخاب فایل");
      }
    }
    paint();
    input.addEventListener("change", paint);
    box.addEventListener("click", function (e) {
      if (e.target === input) return;
      if (e.target.closest(".kh-drop__act") && input.files && input.files.length) {
        input.value = "";
        input.dispatchEvent(new Event("change", { bubbles: true }));
        return;
      }
      input.click();
    });
    box.tabIndex = -1;
    ["dragenter", "dragover"].forEach(function (ev) {
      box.addEventListener(ev, function (e) { e.preventDefault(); box.setAttribute("data-drag", ""); });
    });
    ["dragleave", "drop"].forEach(function (ev) {
      box.addEventListener(ev, function () { box.removeAttribute("data-drag"); });
    });
    box.addEventListener("drop", function (e) {
      e.preventDefault();
      if (!e.dataTransfer || !e.dataTransfer.files.length) return;
      try { input.files = e.dataTransfer.files; } catch (err) { return; }
      input.dispatchEvent(new Event("change", { bubbles: true }));
    });
    if (input.form) {
      input.form.addEventListener("submit", function () {
        if (input.files && input.files.length) {
          box.setAttribute("data-sending", "");
          meta.textContent = "در حال ارسال… · " + size(input.files[0].size);
        }
      });
    }
  }

  /* media buttons: the chosen file shows on the button */
  document.addEventListener("change", function (e) {
    var input = e.target;
    if (!input.matches || !input.matches("label.kh-media__btn input[type=file], label.kh-btn input[type=file]")) return;
    var label = input.closest("label");
    var f = input.files && input.files[0];
    label.toggleAttribute("data-filled", !!f);
    var note = label.querySelector(".kh-media__chosen");
    if (!note) { note = document.createElement("small"); note.className = "kh-media__chosen"; label.appendChild(note); }
    note.textContent = f ? "✓ " + f.name + " · " + size(f.size) : "";
  });

  var SEL = "input[type=file]:not([hidden]):not(.kh-sr-only):not([data-chat-file]):not([data-kh-plain])";
  function prepAll(root) { (root || document).querySelectorAll(SEL).forEach(function (i) { if (!i.closest("label.kh-media__btn, label.kh-btn")) mount(i); }); }
  document.addEventListener("DOMContentLoaded", function () { prepAll(); });
  document.addEventListener("htmx:load", function (e) { if (e.target.querySelectorAll) prepAll(e.target); });
})();

/* Chat media: photo compression on the device, resumable chunked upload with progress (it waits
   offline and continues by itself), and voice recording with MediaRecorder. Vanilla, no libraries. */
(function () {
  "use strict";
  const root = document.querySelector("[data-chat]");
  const form = document.querySelector("[data-chat-composer]");
  const picker = document.querySelector("[data-chat-file]");
  if (!root || !form || !picker) return;
  const room = form.dataset.room;
  const list = document.getElementById("kh-messages");
  const limits = JSON.parse(document.getElementById("kh-chat-limits").textContent || "{}");
  const csrf = (form.querySelector("[name=csrfmiddlewaretoken]") || {}).value || "";
  const CHUNK = 512 * 1024;
  const fa = (n) => Number(n).toLocaleString("fa-IR");

  function uuid4() {
    if (crypto.randomUUID) return crypto.randomUUID();
    const b = crypto.getRandomValues(new Uint8Array(16));
    b[6] = (b[6] & 0x0f) | 0x40; b[8] = (b[8] & 0x3f) | 0x80;
    const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
    return h.slice(0, 8) + "-" + h.slice(8, 12) + "-" + h.slice(12, 16) + "-" + h.slice(16, 20) + "-" + h.slice(20);
  }

  function kindOf(file) {
    if (file.type.startsWith("image/")) return "photo";
    if (file.type.startsWith("video/")) return "video";
    if (file.type.startsWith("audio/")) return "voice";
    return "doc";
  }

  function card(name) {
    const el = document.createElement("div");
    el.className = "kh-upload";
    const title = document.createElement("span");
    title.textContent = name;
    const bar = document.createElement("progress");
    bar.max = 100; bar.value = 0;
    const state = document.createElement("span");
    state.className = "kh-badge kh-badge--warn";
    state.textContent = "در انتظار ارسال";
    el.append(title, bar, state);
    if (list) { list.appendChild(el); el.scrollIntoView({ block: "end" }); }
    return { el, bar, state };
  }

  async function compress(file) {
    if (!file.type.startsWith("image/") || file.type === "image/gif") return file;
    const max = 1600;
    const img = await createImageBitmap(file).catch(() => null);
    if (!img) return file;
    const scale = Math.min(1, max / Math.max(img.width, img.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(img.width * scale); canvas.height = Math.round(img.height * scale);
    canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((r) => canvas.toBlob(r, "image/jpeg", 0.8));
    return blob && blob.size < file.size ? new File([blob], file.name.replace(/\.\w+$/, ".jpg"), { type: "image/jpeg" }) : file;
  }

  function duration(file) {
    return new Promise((resolve) => {
      if (!/^(video|audio)\//.test(file.type)) return resolve(0);
      const el = document.createElement(file.type.startsWith("video/") ? "video" : "audio");
      el.preload = "metadata";
      el.onloadedmetadata = () => { resolve(isFinite(el.duration) ? el.duration : 0); URL.revokeObjectURL(el.src); };  // a recorder WebM reports Infinity
      el.onerror = () => resolve(0);
      el.src = URL.createObjectURL(file);
    });
  }

  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const online = () => navigator.onLine ? Promise.resolve() : new Promise((r) => window.addEventListener("online", r, { once: true }));

  async function send(file, kind) {
    const ui = card(file.name || "ویس");
    const lim = limits[kind] || {};
    if (lim.max_mb && file.size > lim.max_mb * 1024 * 1024) { fail(ui, "حجم فایل بیشتر از " + fa(lim.max_mb) + " مگابایت است."); return; }
    const secs = await duration(file);
    if (lim.max_seconds && secs > lim.max_seconds + 1) { fail(ui, "طول فایل بیشتر از " + fa(lim.max_seconds) + " ثانیه است."); return; }
    const id = uuid4();
    let tries = 0;
    for (;;) {
      try {
        await online();
        const start = new FormData();
        start.append("kind", kind); start.append("size", file.size); start.append("name", file.name || "voice");
        start.append("client_uuid", id);
        let res = await fetch("/chat/" + room + "/upload/", { method: "POST", body: start, headers: { "X-CSRFToken": csrf }, credentials: "same-origin" });
        let data = await res.json();
        if (!res.ok) { fail(ui, data.error); return; }
        while (!data.message && data.received < data.size) {
          const part = file.slice(data.received, data.received + CHUNK);
          res = await fetch("/chat/upload/" + id + "/?offset=" + data.received, { method: "POST", body: part, headers: { "X-CSRFToken": csrf, "Content-Type": "application/octet-stream" }, credentials: "same-origin" });
          data = await res.json();
          if (!res.ok) { fail(ui, data.error); return; }
          ui.bar.value = Math.round((100 * data.received) / data.size);
        }
        ui.state.className = "kh-badge kh-badge--ok"; ui.state.textContent = "ارسال شد";
        setTimeout(() => ui.el.remove(), 1500);
        return;
      } catch (err) {
        tries = Math.min(tries + 1, 6);
        ui.state.textContent = "در انتظار ارسال";
        await wait(1000 * 2 ** tries); // network dropped: ask the server where to continue
      }
    }
  }

  function fail(ui, text) {
    ui.state.className = "kh-badge kh-badge--late";
    ui.state.textContent = text || "ثبت نشد";
  }

  /* Picked files are shown first; nothing is sent until the user presses «ارسال» (or «انصراف»). */
  const attach = form.querySelector("[data-chat-attach]");
  const dialog = document.querySelector("[data-chat-preview]");
  const previewList = dialog && dialog.querySelector("[data-preview-list]");
  let chosen = [], urls = [];
  if (attach) attach.addEventListener("click", () => picker.click());
  function closePreview() {
    urls.forEach((u) => URL.revokeObjectURL(u));
    urls = []; chosen = [];
    if (previewList) previewList.textContent = "";
    if (dialog && dialog.open) dialog.close();
  }
  function preview(files) {
    if (!dialog || !dialog.showModal) { files.forEach(sendPicked); return; }  // very old browser
    chosen = files;
    previewList.textContent = "";
    files.forEach((f) => {
      const item = document.createElement("div");
      item.className = "kh-chat__preview-item";
      const kind = kindOf(f);
      if (kind === "photo" || kind === "video") {
        const url = URL.createObjectURL(f); urls.push(url);
        const media = document.createElement(kind === "photo" ? "img" : "video");
        media.src = url;
        if (kind === "photo") media.alt = f.name; else { media.muted = true; media.playsInline = true; media.controls = true; }
        item.appendChild(media);
      }
      const cap = document.createElement("span");
      cap.className = "kh-chat__preview-name";
      cap.textContent = f.name + " · " + fa(Math.max(1, Math.round(f.size / 1024))) + " کیلوبایت";
      item.appendChild(cap);
      previewList.appendChild(item);
    });
    dialog.showModal();
  }
  async function sendPicked(raw) {
    const kind = kindOf(raw);
    send(kind === "photo" ? await compress(raw) : raw, kind);
  }
  if (dialog) {
    dialog.querySelector("[data-preview-cancel]").addEventListener("click", closePreview);
    dialog.addEventListener("cancel", (e) => { e.preventDefault(); closePreview(); });
    dialog.querySelector("[data-preview-send]").addEventListener("click", () => {
      const files = chosen.slice();
      closePreview();
      files.forEach(sendPicked);
    });
  }
  picker.addEventListener("change", () => {
    const files = Array.from(picker.files || []);
    picker.value = "";
    if (files.length) preview(files);
  });

  /* Voice like Telegram: a recording bar (red dot, timer, level), stop shows a review with play,
     «ارسال ویس» and «انصراف»; the bin cancels while recording. */
  const mic = form.querySelector("[data-chat-voice]");
  const recBar = document.querySelector("[data-rec]");
  const review = document.querySelector("[data-rec-review]");
  if (!mic || !recBar || !review || !("MediaRecorder" in window) || !navigator.mediaDevices) { if (mic) mic.hidden = true; return; }
  const timeEl = recBar.querySelector("[data-rec-time]");
  const wave = recBar.querySelector("[data-rec-wave]");
  const audio = review.querySelector("[data-rec-audio]");
  let recorder = null, chunks = [], stream = null, started = 0, tick = null, limitTimer = null, keep = false;
  let recorded = null, recordedUrl = "", meter = null;

  function mmss(sec) { return fa(Math.floor(sec / 60)) + ":" + fa(Math.floor(sec % 60)).padStart(2, "۰"); }
  function showBars(which) {
    form.hidden = which !== "composer";
    recBar.hidden = which !== "rec";
    review.hidden = which !== "review";
  }
  function pickType() {
    const prefs = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus", "audio/webm"];
    for (const t of prefs) if (MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t)) return t;
    return "";
  }
  function drawLevel(analyser) {
    const ctx = wave.getContext("2d"), data = new Uint8Array(analyser.frequencyBinCount);
    const bars = [];
    (function frame() {
      if (!recorder || recorder.state !== "recording") return;
      analyser.getByteTimeDomainData(data);
      let peak = 0;
      for (let i = 0; i < data.length; i += 1) peak = Math.max(peak, Math.abs(data[i] - 128));
      bars.push(Math.max(2, (peak / 128) * wave.height));
      if (bars.length > wave.width / 4) bars.shift();
      ctx.clearRect(0, 0, wave.width, wave.height);
      ctx.fillStyle = getComputedStyle(wave).color || "#C0392B";
      bars.forEach((h, i) => ctx.fillRect(wave.width - (bars.length - i) * 4, (wave.height - h) / 2, 2, h));
      meter = requestAnimationFrame(frame);
    })();
  }
  function stopTracks() {
    clearInterval(tick); clearTimeout(limitTimer); cancelAnimationFrame(meter);
    if (stream) stream.getTracks().forEach((t) => t.stop());
    stream = null;
    mic.setAttribute("aria-pressed", "false");
  }
  function discard() {
    if (recordedUrl) URL.revokeObjectURL(recordedUrl);
    recorded = null; recordedUrl = ""; audio.removeAttribute("src");
    showBars("composer");
  }

  mic.addEventListener("click", async () => {
    if (recorder && recorder.state === "recording") return;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); } catch (e) {
      window.dispatchEvent(new CustomEvent("kh-toast", { detail: { text: "اجازه دسترسی به میکروفون داده نشد.", ok: false } }));
      return;
    }
    chunks = []; keep = false;
    const type = pickType();
    recorder = type ? new MediaRecorder(stream, { mimeType: type }) : new MediaRecorder(stream);
    recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    recorder.onstop = () => {
      stopTracks();
      const mime = (recorder.mimeType || "audio/webm").split(";")[0];
      const blob = new Blob(chunks, { type: mime });
      if (!keep || !blob.size) { showBars("composer"); return; }
      const ext = mime.includes("mp4") ? "m4a" : mime.includes("ogg") ? "ogg" : "webm";
      recorded = new File([blob], "voice." + ext, { type: mime });
      recordedUrl = URL.createObjectURL(recorded);
      audio.src = recordedUrl;
      showBars("review");
    };
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (AC) { const ac = new AC(), an = ac.createAnalyser(); an.fftSize = 512; ac.createMediaStreamSource(stream).connect(an); drawLevel(an); }
    } catch (e) { /* the level meter is only decoration */ }
    recorder.start(250);
    started = Date.now();
    timeEl.textContent = mmss(0);
    tick = setInterval(() => { timeEl.textContent = mmss((Date.now() - started) / 1000); }, 250);
    const max = ((limits.voice || {}).max_seconds || 180) * 1000;
    limitTimer = setTimeout(() => { keep = true; if (recorder.state === "recording") recorder.stop(); }, max);
    mic.setAttribute("aria-pressed", "true");
    showBars("rec");
  });
  recBar.querySelector("[data-rec-stop]").addEventListener("click", () => { keep = true; if (recorder && recorder.state === "recording") recorder.stop(); });
  recBar.querySelector("[data-rec-cancel]").addEventListener("click", () => { keep = false; if (recorder && recorder.state === "recording") recorder.stop(); });
  review.querySelector("[data-rec-discard]").addEventListener("click", discard);
  review.querySelector("[data-rec-send]").addEventListener("click", () => {
    if (recorded) send(recorded, "voice");
    recorded = null;
    if (recordedUrl) setTimeout(() => URL.revokeObjectURL(recordedUrl), 60000);
    recordedUrl = "";
    showBars("composer");
  });
})();

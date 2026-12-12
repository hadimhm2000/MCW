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
      el.onloadedmetadata = () => { resolve(el.duration || 0); URL.revokeObjectURL(el.src); };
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

  const attach = form.querySelector("[data-chat-attach]");
  if (attach) attach.addEventListener("click", () => picker.click());
  picker.addEventListener("change", async () => {
    for (const raw of Array.from(picker.files || [])) {
      const kind = kindOf(raw);
      send(kind === "photo" ? await compress(raw) : raw, kind);
    }
    picker.value = "";
  });

  // voice: press to start, press again to stop and send
  const mic = form.querySelector("[data-chat-voice]");
  if (!mic || !("MediaRecorder" in window) || !navigator.mediaDevices) { if (mic) mic.hidden = true; return; }
  mic.classList.add("kh-rec");
  let recorder = null, chunks = [], timer = null;
  mic.addEventListener("click", async () => {
    if (recorder && recorder.state === "recording") { recorder.stop(); return; }
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); } catch (e) { return; }
    chunks = [];
    recorder = new MediaRecorder(stream);
    recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    recorder.onstop = () => {
      clearTimeout(timer);
      stream.getTracks().forEach((t) => t.stop());
      mic.setAttribute("aria-pressed", "false");
      const type = recorder.mimeType || "audio/webm";
      const blob = new Blob(chunks, { type: type });
      if (blob.size) send(new File([blob], "voice." + (type.includes("ogg") ? "ogg" : "webm"), { type: type }), "voice");
    };
    recorder.start();
    mic.setAttribute("aria-pressed", "true");
    timer = setTimeout(() => recorder.state === "recording" && recorder.stop(), ((limits.voice || {}).max_seconds || 180) * 1000);
  });
})();

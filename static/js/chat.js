/* Messenger live client (vanilla). One WebSocket per page; on every (re)connect it asks for the
   messages it missed («sync» since the last id it saw). Sending uses a client_uuid, so a resend after
   a dropped connection is stored only once. Without a socket the form posts normally (or is queued
   by offline.js when there is no connection at all). Text is always set with textContent. */
(function () {
  "use strict";
  const root = document.querySelector("[data-chat]");
  if (!root || !("WebSocket" in window)) return;
  const room = root.dataset.room || "";
  const list = document.getElementById("kh-messages");
  const tpl = document.getElementById("kh-msg-tpl");
  const KEY = "kh_chat_last_id";
  let lastId = Math.max(Number(root.dataset.lastId || 0), Number(localStorage.getItem(KEY) || 0));
  let ws = null;
  let retry = 0;
  const pending = new Map(); // client_uuid -> element

  function uuid4() {
    if (crypto.randomUUID) return crypto.randomUUID();
    const b = crypto.getRandomValues(new Uint8Array(16));
    b[6] = (b[6] & 0x0f) | 0x40; b[8] = (b[8] & 0x3f) | 0x80;
    const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
    return h.slice(0, 8) + "-" + h.slice(8, 12) + "-" + h.slice(12, 16) + "-" + h.slice(16, 20) + "-" + h.slice(20);
  }
  const fa = (n) => Number(n).toLocaleString("fa-IR");
  const time = (iso) => new Date(iso).toLocaleTimeString("fa-IR", { hour: "2-digit", minute: "2-digit" });

  function remember(id) {
    if (id > lastId) { lastId = id; localStorage.setItem(KEY, String(id)); }
  }

  function build(m) {
    const el = tpl.content.firstElementChild.cloneNode(true);
    el.id = m.id ? "m" + m.id : "";
    el.dataset.id = m.id || "";
    el.querySelector(".kh-avatar").textContent = m.sender.initials || "";
    el.querySelector(".kh-msg__name").textContent = m.sender.name;
    el.querySelector("time").textContent = time(m.at);
    const text = el.querySelector(".kh-msg__text");
    text.textContent = m.deleted ? "این پیام حذف شد." : m.body;
    if (m.urgent) el.classList.add("kh-msg--urgent");
    (m.files || []).forEach((f) => {
      const tag = { photo: "img", video: "video", voice: "audio" }[f.kind];
      let media;
      if (tag) {
        media = document.createElement(tag);
        media.src = "/files/" + f.id + "/";
        if (tag !== "img") { media.controls = true; media.preload = "metadata"; } else { media.alt = "عکس"; }
      } else {
        media = document.createElement("a");
        media.href = "/files/" + f.id + "/";
        media.textContent = "فایل";
      }
      const box = document.createElement("div");
      box.className = "kh-media" + (f.kind === "voice" ? " kh-media--voice" : "");
      box.appendChild(media);
      el.querySelector(".kh-msg__body").appendChild(box);
    });
    return el;
  }

  function badge(key) {
    const link = document.querySelector('.kh-chat__item[href="/chat/' + key + '/"]');
    if (!link) return;
    let b = link.querySelector(".kh-chat__badge");
    if (!b) { b = document.createElement("span"); b.className = "kh-chat__badge"; b.dataset.n = "0"; link.appendChild(b); }
    b.dataset.n = String(Number(b.dataset.n || 0) + 1);
    b.textContent = fa(b.dataset.n);
  }

  function show(m) {
    remember(m.id);
    if (m.room !== room) { if (String(m.sender.id) !== root.dataset.me) badge(m.room); return; }
    if (m.parent) return; // replies live in the thread panel (reload shows the count)
    if (document.getElementById("m" + m.id)) return;
    const el = build(m);
    const waiting = pending.get(m.client_uuid);
    if (waiting) { waiting.replaceWith(el); pending.delete(m.client_uuid); }
    else if (list) list.appendChild(el);
    const empty = document.getElementById("kh-chat-empty");
    if (empty) empty.remove();
    el.scrollIntoView({ block: "end" });
    send({ type: "read", room: room, message_id: m.id });
  }

  function send(obj) {
    if (ws && ws.readyState === WebSocket.OPEN) { ws.send(JSON.stringify(obj)); return true; }
    return false;
  }

  function connect() {
    const proto = location.protocol === "https:" ? "wss://" : "ws://";
    ws = new WebSocket(proto + location.host + "/ws/chat/");
    ws.onopen = () => { retry = 0; send({ type: "sync", since: lastId }); resendPending(); };
    ws.onmessage = (event) => {
      const data = JSON.parse(event.data);
      if (data.type === "message") show(data.message);
      else if (data.type === "sync") data.messages.forEach(show);
      else if (data.type === "ack") {
        const el = pending.get(data.client_uuid);
        if (el) { el.dataset.id = data.id; el.querySelector(".kh-pending")?.remove(); }
        remember(data.id);
      } else if (data.type === "error") {
        const el = pending.get(data.client_uuid);
        if (el) { const p = el.querySelector(".kh-pending"); if (p) { p.className = "kh-badge kh-badge--late"; p.textContent = data.message; } pending.delete(data.client_uuid); }
      }
    };
    ws.onclose = () => {
      retry = Math.min(retry + 1, 6);
      setTimeout(connect, 1000 * 2 ** retry);
    };
  }

  function resendPending() {
    pending.forEach((el, cu) => send(JSON.parse(el.dataset.payload)));
  }

  document.querySelectorAll("[data-chat-composer]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (!navigator.onLine || !ws || ws.readyState !== WebSocket.OPEN) return; // normal post / offline queue
      event.preventDefault();
      const input = form.querySelector("[name=body]");
      const body = input.value.trim();
      if (!body) return;
      const cuField = form.querySelector("[name=client_uuid]");
      const cu = cuField.value || uuid4();
      const payload = { type: "send", room: form.dataset.room, body: body, client_uuid: cu, parent: form.dataset.parent || null };
      if (!payload.parent) {
        const el = build({ id: 0, sender: { name: "", initials: "" }, at: new Date().toISOString(), body: body });
        el.dataset.payload = JSON.stringify(payload);
        const tag = document.createElement("span");
        tag.className = "kh-badge kh-badge--warn kh-pending";
        tag.textContent = "در انتظار ارسال";
        el.querySelector(".kh-msg__meta").appendChild(tag);
        pending.set(cu, el);
        if (list) { list.appendChild(el); el.scrollIntoView({ block: "end" }); }
      }
      send(payload);
      input.value = "";
      cuField.value = uuid4();
      if (payload.parent) setTimeout(() => location.reload(), 300);
    });
  });

  if (list && list.lastElementChild) list.lastElementChild.scrollIntoView({ block: "end" });
  remember(Number(root.dataset.lastId || 0));
  connect();
})();

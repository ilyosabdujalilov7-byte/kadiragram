(() => {
  const paths = {
    send: '<path d="M21 3 10 14M21 3l-7 18-4-7-7-4Z"/>',
    image: '<rect x="3" y="3" width="18" height="18" rx="4"/><circle cx="9" cy="9" r="1.5"/><path d="m4 18 5-5 4 4 3-3 4 4"/>',
    camera: '<path d="M4 7h3l2-3h6l2 3h3a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1Z"/><circle cx="12" cy="13" r="4"/>',
    mic: '<rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
    stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
    flip: '<path d="M20 11a8 8 0 0 0-14-5L4 8m0-5v5h5M4 13a8 8 0 0 0 14 5l2-2m0 5v-5h-5"/>',
    users: '<circle cx="9" cy="8" r="4"/><path d="M2 21a7 7 0 0 1 14 0M16 4a4 4 0 0 1 0 8M18 15a6 6 0 0 1 4 6"/>',
    back: '<path d="M20 12H4m7-7-7 7 7 7"/>',
    video: '<rect x="2" y="6" width="13" height="12" rx="3"/><path d="m15 10 7-4v12l-7-4"/>',
    edit: '<path d="M4 20h4L19 9l-4-4L4 16ZM13 7l4 4"/>',
  };
  window.kgIcon = (name) => `<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name]}</svg>`;
  const $ = (s) => document.querySelector(s);
  const base = ["5500", "5501"].includes(location.port) ? "https://kadiragram.onrender.com" : "";
  const el = (tag, cls, text) => Object.assign(document.createElement(tag), { className: cls || "", textContent: text || "" });
  const button = (cls, text, fn) => Object.assign(el("button", cls, text), { type: "button", onclick: fn });

  async function call(path, options = {}) {
    const headers = { Authorization: `Bearer ${localStorage.getItem("pixgram_token") || ""}` };
    if (typeof options.body === "string") headers["Content-Type"] = "application/json";
    const res = await fetch(base + path, { ...options, headers });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Xatolik yuz berdi.");
    return data;
  }

  function sheet(onClose) {
    const box = el("div", "insta-sheet");
    const close = () => { onClose?.(); box.remove(); };
    const back = button("insta-close", "", close);
    back.innerHTML = kgIcon("back");
    back.ariaLabel = "Orqaga";
    box.append(back);
    document.body.append(box);
    return { box, close };
  }

  function editNote(current, src) {
    const vv = window.visualViewport;
    let box;
    // tugmalar klaviatura ustida qolishi uchun
    const fit = () => { if (vv) Object.assign(box.style, { height: `${vv.height}px`, top: `${vv.offsetTop}px` }); };
    const opened = sheet(() => vv?.removeEventListener("resize", fit));
    box = opened.box;
    box.classList.add("insta-editor");
    const close = opened.close;
    const x = box.querySelector(".insta-close");
    x.textContent = "✕";
    x.ariaLabel = "Yopish";

    const input = Object.assign(el("textarea"), { maxLength: 60, rows: 2, value: current, placeholder: "Zametka qoldiring..." });
    const error = el("p");
    const privacy = el("div", "insta-close-friends-row"); privacy.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 0";
    const closeOnly = el("input", "kg-close-friends-checkbox"); closeOnly.type = "checkbox";
    const privacyLabel = el("label", "kg-close-friends-choice");
    const closeIcon = el("span", "kg-close-friends-icon", "★"); closeIcon.setAttribute("aria-hidden", "true");
    privacyLabel.append(closeOnly, closeIcon, el("span", "", "Faqat yaqin do‘stlar"));
    const manageFriends = button("insta-friends-manage", "Ro‘yxatni tanlash", () => window.kgChooseCloseFriends && window.kgChooseCloseFriends());
    privacy.append(privacyLabel, manageFriends);
    const share = button("insta-share", "Ulashish", async () => {
      share.disabled = true;
      try { await call("/api/notes", { method: "PUT", body: JSON.stringify({ body: input.value, close_friends_only: closeOnly.checked }) }); close(); refresh(); }
      catch (e) { error.textContent = e.message; share.disabled = false; }
    });
    // bo‘sh matn faqat eski zametkani o‘chirish uchun yuboriladi
    input.oninput = () => { share.disabled = !input.value.trim() && !current; };
    input.oninput();

    const person = el("div", "insta-person");
    person.append(input, Object.assign(el("img"), { src, alt: "" }));
    const footer = el("div", "insta-footer");
    footer.append(el("span", "", "Do‘stlar bilan ulashish"), share);
    box.append(person, privacy, error, footer);
    vv?.addEventListener("resize", fit);
    fit();
    input.focus();
  }


  function replyNote(note) {
    const { box, close } = sheet();
    box.classList.add("insta-note-reply");
    const title = el("strong", "", "Zametkaga javob");
    const quote = el("div", "insta-note-quote", note.body || "");
    const input = Object.assign(el("textarea", "insta-note-reply-input"), {
      rows: 3, maxLength: 600, placeholder: "Javobingizni yozing..."
    });
    const status = el("small", "insta-note-reply-status");
    const send = button("insta-main", "Yuborish", async () => {
      const body = input.value.trim();
      if (!body) { status.textContent = "Javob matnini yozing."; return; }
      send.disabled = true;
      try {
        await call("/api/messages/" + Number(note.id), {
          method: "POST", body: JSON.stringify({ body: "Zametkangizga javob: " + body })
        });
        status.textContent = "Javob chatga yuborildi.";
        setTimeout(close, 450);
      } catch (error) {
        status.textContent = error.message;
        send.disabled = false;
      }
    });
    box.append(title, quote, input, status, send);
    input.focus();
  }

  const avatar = (url) => (url?.startsWith("/") ? base + url : url || "favicon.svg");

  const reactionChoices = ["❤️", "😍", "😂", "🔥", "👏", "😮"];

  function reactionList(items) {
    const list = el("div", "insta-reaction-list");
    if (!items || !items.length) { list.textContent = "Hali reaksiya yo‘q."; return list; }
    list.append(el("strong", "", "Reaksiyalar (" + items.length + ")"));
    items.forEach((r) => {
      const person = el("div", "insta-reaction-person");
      person.append(Object.assign(el("img"), { src: avatar(r.avatar_url), alt: "" }), el("span", "", r.username), el("b", "", r.emoji));
      list.append(person);
    });
    return list;
  }

  function card(data, name, own = false) {
    const video = data.media.startsWith("data:video");
    const media = Object.assign(el(video ? "video" : "img", "insta-card"), { src: data.media });
    if (video) Object.assign(media, { controls: true, autoplay: true, playsInline: true });
    const wrap = el("div", "insta-center");
    const who = el("strong", "", name || "Sizning momentingiz"), text = el("p", "", data.caption);
    who.dataset.userContent = text.dataset.userContent = "";
    wrap.append(who, media, text);
    if (own) {
      wrap.append(reactionList(data.reactions || []));
    } else if (data.id) {
      const bar = el("div", "insta-reaction-bar");
      const label = el("span", "", "Reaksiya bildiring");
      bar.append(label);
      const buttons = reactionChoices.map((emoji) => button("insta-reaction-btn", emoji, async (event) => {
        event.stopPropagation();
        try {
          const result = await call("/api/instants/" + data.id + "/react", { method: "POST", body: JSON.stringify({ emoji }) });
          data.my_reaction = result.my_reaction;
          buttons.forEach((b) => b.classList.toggle("selected", b.textContent === data.my_reaction));
          label.textContent = data.my_reaction ? "Reaksiyangiz yuborildi" : "Reaksiya bekor qilindi";
        } catch (e) { label.textContent = e.message; }
      }));
      buttons.forEach((b) => b.classList.toggle("selected", b.textContent === data.my_reaction));
      bar.append(...buttons);
      wrap.append(bar);
    }
    return wrap;
  }

  function viewer(queue) {
    const { box, close } = sheet(refresh);
    const stage = el("div", "insta-center");
    const tools = el("div", "insta-tools");
    const open = (fn) => () => { close(); fn(); };
    const gallery = button("", "", open(mine)), cam = button("", "", open(camera));
    gallery.innerHTML = kgIcon("image");
    cam.innerHTML = kgIcon("camera");
    gallery.ariaLabel = "Mening suratlarim";
    cam.ariaLabel = "Suratga olish";
    tools.append(gallery, cam);
    let busy = false;
    async function next() {
      if (busy) return;
      const item = queue.shift();
      if (!item) return stage.replaceChildren(el("p", "", "Yangi surat yo‘q."));
      busy = true;
      try { stage.replaceChildren(card(await call(`/api/instants/${item.id}/open`, { method: "POST" }), item.username)); }
      catch (e) { stage.replaceChildren(el("p", "", e.message)); }
      busy = false;
    }
    stage.onclick = next;
    box.append(tools, stage);
    next();
  }

  async function mine() {
    const { box } = sheet();
    const heading = el("strong", "insta-gallery-heading", "Mening momentlarim");
    const toolbar = el("div", "insta-gallery-toolbar");
    const selectBtn = button("insta-gallery-select", "Tanlash", () => {
      selecting = !selecting;
      selected.clear();
      renderToolbar();
      renderTiles();
    });
    const deleteBtn = button("insta-gallery-delete-selected", "Tanlanganlarni o‘chirish", async () => {
      if (!selected.size) return;
      if (!confirm(selected.size + " ta moment o‘chirilsinmi?")) return;
      deleteBtn.disabled = true;
      try {
        for (const id of [...selected]) await call("/api/instants/" + id, { method: "DELETE" });
        items = items.filter((item) => !selected.has(Number(item.id)));
        selected.clear();
        if (!items.length) list.replaceChildren(el("p", "insta-gallery-empty", "Oxirgi 24 soatda surat yo‘q."));
        else renderTiles();
        selecting = false;
        renderToolbar();
      } catch (e) {
        alert(e.message || "Momentlarni o‘chirib bo‘lmadi.");
        deleteBtn.disabled = false;
      }
    });
    const list = el("div", "insta-gallery-grid");
    let items = [];
    let selecting = false;
    const selected = new Set();
    function renderToolbar() {
      toolbar.replaceChildren(selectBtn);
      selectBtn.textContent = selecting ? "Bekor qilish" : "Tanlash";
      if (selecting) {
        const count = el("span", "insta-gallery-selected-count", selected.size + " ta tanlandi");
        toolbar.append(count, deleteBtn);
        deleteBtn.disabled = selected.size === 0;
      }
    }
    function renderTiles() {
      list.replaceChildren();
      items.forEach((item) => {
        const tile = el("div", "insta-gallery-tile");
        tile.tabIndex = 0;
        tile.setAttribute("role", "button");
        const video = String(item.media || "").startsWith("data:video") || /\\.(mp4|webm|mov|m4v)(?:[?#]|$)/i.test(item.media || "");
        const media = Object.assign(el(video ? "video" : "img", "insta-gallery-thumb"), { src: item.media, alt: "Moment" });
        if (video) Object.assign(media, { muted: true, playsInline: true, preload: "metadata" });
        tile.append(media);
        const reactions = item.reactions || [];
        if (reactions.length) tile.append(el("span", "insta-gallery-reaction-count", (reactions[reactions.length - 1].emoji || "❤️") + " " + reactions.length));
        if (selecting) {
          tile.classList.toggle("is-selected", selected.has(Number(item.id)));
          const mark = el("span", "insta-gallery-select-mark", selected.has(Number(item.id)) ? "✓" : "");
          tile.append(mark);
        }
        const toggle = () => {
          const id = Number(item.id);
          if (selected.has(id)) selected.delete(id); else selected.add(id);
          renderToolbar();
          renderTiles();
        };
        tile.addEventListener("click", (event) => {
          if (selecting) { event.preventDefault(); toggle(); }
          else showMoment(item);
        });
        tile.addEventListener("keydown", (event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            if (selecting) toggle(); else showMoment(item);
          }
        });
        list.append(tile);
      });
    }
    box.append(heading, toolbar, list);
    try {
      const { instants = [], unavailable_count = 0 } = await call("/api/instants/mine");
      items = instants;
      renderToolbar();
      renderTiles();
      if (!items.length && !unavailable_count) list.append(el("p", "insta-gallery-empty", "Oxirgi 24 soatda surat yo‘q."));
      if (unavailable_count) list.append(el("p", "insta-gallery-empty", unavailable_count + " ta eski surat fayli serverda topilmadi."));
      function showMoment(item) {
        heading.textContent = "Moment";
        toolbar.hidden = true;
        list.className = "insta-moment-detail-list";
        const back = button("insta-gallery-back", "‹  Orqaga", () => {
          heading.textContent = "Mening momentlarim";
          toolbar.hidden = false;
          list.className = "insta-gallery-grid";
          renderTiles();
        });
        const detail = card(item, "", true);
        detail.classList.add("insta-moment-detail");
        list.replaceChildren(back, detail);
      }
    } catch (e) { list.append(el("p", "insta-gallery-empty", e.message)); }
  }
  async function camera() {
    let stream, recorder, timer, limit, facing = "user", closed = false, pressed = false;
    const stop = () => stream?.getTracks().forEach((t) => t.stop());
    const { box, close } = sheet(() => {
  const paths = {
    send: '<path d="M21 3 10 14M21 3l-7 18-4-7-7-4Z"/>',
    image: '<rect x="3" y="3" width="18" height="18" rx="4"/><circle cx="9" cy="9" r="1.5"/><path d="m4 18 5-5 4 4 3-3 4 4"/>',
    camera: '<path d="M4 7h3l2-3h6l2 3h3a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1Z"/><circle cx="12" cy="13" r="4"/>',
    mic: '<rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
    stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
    flip: '<path d="M20 11a8 8 0 0 0-14-5L4 8m0-5v5h5M4 13a8 8 0 0 0 14 5l2-2m0 5v-5h-5"/>',
    users: '<circle cx="9" cy="8" r="4"/><path d="M2 21a7 7 0 0 1 14 0M16 4a4 4 0 0 1 0 8M18 15a6 6 0 0 1 4 6"/>',
    back: '<path d="M20 12H4m7-7-7 7 7 7"/>',
    edit: '<path d="M4 20h4L19 9l-4-4L4 16ZM13 7l4 4"/>',
  };
  window.kgIcon = (name) => `<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name]}</svg>`;
      closed = true;
      clearTimeout(timer); clearTimeout(limit);
      if (recorder?.state === "recording") { recorder.onstop = null; recorder.stop(); }
      stop();
    });
    const video = Object.assign(el("video", "insta-card"), { autoplay: true, muted: true, playsInline: true });
    const caption = Object.assign(el("input"), { maxLength: 100, placeholder: "Izoh (ixtiyoriy)" });
    const status = el("p", "", "Bir marta bosing: surat. Bosib turing: video.");

    async function start() {
      stop();
      const constraints = { video: { facingMode: facing }, audio: true };
      try {
        const next = await navigator.mediaDevices.getUserMedia(constraints).catch(() => navigator.mediaDevices.getUserMedia({ video: constraints.video }));
        if (closed) return next.getTracks().forEach((t) => t.stop());
        stream = video.srcObject = next;
        video.classList.toggle("mirror", facing === "user");
      } catch (_) { status.textContent = "Kameraga ruxsat bering (HTTPS kerak)."; }
    }
    async function send(blob) {
      const form = new FormData();
      form.append("file", blob, "instant");
      form.append("caption", caption.value);
      shoot.disabled = true;
      status.textContent = "Yuborilmoqda...";
      try { status.textContent = `${(await call("/api/instants", { method: "POST", body: form })).sent} kishiga yuborildi.`; setTimeout(close, 1200); }
      catch (e) { status.textContent = e.message; shoot.disabled = false; }
    }
    function photo() {
      if (!video.videoWidth) return;
      const canvas = Object.assign(el("canvas"), { width: video.videoWidth, height: video.videoHeight });
      canvas.getContext("2d").drawImage(video, 0, 0);
      canvas.toBlob(send, "image/jpeg", 0.85);
    }
    function record() {
      timer = null;
      if (!stream) return;
      const chunks = [];
      try { recorder = new MediaRecorder(stream, { videoBitsPerSecond: 2500000 }); }
      catch (_) { status.textContent = "Bu brauzerda video yozib bo‘lmaydi."; return; }
      recorder.ondataavailable = (e) => chunks.push(e.data);
      recorder.onstop = () => send(new Blob(chunks, { type: recorder.mimeType.split(";")[0] }));
      recorder.start();
      shoot.classList.add("recording");
      flip.disabled = true;
      limit = setTimeout(finish, 15000);
    }
    function finish() {
      clearTimeout(limit);
      shoot.classList.remove("recording");
      flip.disabled = false;
      if (recorder?.state === "recording") recorder.stop();
    }

    const shoot = button("insta-shutter", "");
    shoot.ariaLabel = "Suratga olish";
    shoot.onpointerdown = (e) => { pressed = true; shoot.setPointerCapture(e.pointerId); timer = setTimeout(record, 350); };
    shoot.onpointerup = () => {
      if (!pressed) return;
      pressed = false;
      if (timer) { clearTimeout(timer); timer = null; photo(); }
      else finish();
    };
    shoot.onpointercancel = () => { pressed = false; clearTimeout(timer); timer = null; finish(); };
    shoot.oncontextmenu = (e) => e.preventDefault();
    const flip = button("insta-flip", "", () => { facing = facing === "user" ? "environment" : "user"; start(); });
    flip.innerHTML = kgIcon("flip");
    flip.ariaLabel = "Old yoki orqa kamera";
    const controls = el("div", "insta-controls");
    controls.append(shoot, flip);
    box.append(video, caption, controls, status);
    start();
  }

  function stack(instants) {
    const side = $(".chat-sidebar");
    if (!side) return;
    let pile = $("#insta-stack");
    if (!pile) { pile = button("", "", null); pile.id = "insta-stack"; pile.ariaLabel = "Momental suratlar"; side.append(pile); }
    pile.onclick = () => viewer([...instants]);
    const cards = instants.slice(0, 3).filter((i) => i.preview).map((i) => Object.assign(el("img"), { src: i.preview, alt: "Moment rasmi" }));
    const empty = el("span");
    empty.innerHTML = kgIcon("camera");
    pile.replaceChildren(...(cards.length ? cards : [empty]));
  }

  async function refresh() {
    const header = $(".chat-sidebar-header");
    if (!header || $("#view-chat").classList.contains("hidden") || !localStorage.getItem("pixgram_token")) return;
    let row = $("#insta-notes");
    if (!row) { row = el("div"); row.id = "insta-notes"; header.after(row); }
    try {
      const [{ me, notes }, { instants }] = await Promise.all([call("/api/notes"), call("/api/instants")]);
      notes.sort((a, b) => (b.id === me) - (a.id === me));
      row.replaceChildren(...notes.map((n) => {
        const mine = n.id === me;
        const item = button("insta-note", "", () => mine ? editNote(n.body || "", item.querySelector("img").src) : replyNote(n));
        const src = n.avatar_url?.startsWith("/") ? base + n.avatar_url : n.avatar_url || "favicon.svg";
        const bubble = el("span", "insta-bubble", n.body || "Zametka...");
        const name = el("small", "", mine ? "Sizning zametkangiz" : n.username);
        if (n.body) bubble.dataset.userContent = "";
        if (!mine) name.dataset.userContent = "";
        item.append(bubble, Object.assign(el("img"), { src, alt: "" }), name);
        return item;
      }));
      stack(instants);
    } catch (_) { /* keyingi ochilishda qayta urinadi */ }
  }

  const chat = $("#view-chat");
  if (chat) new MutationObserver(() => refresh()).observe(chat, { attributes: true, attributeFilter: ["class"] });
  setInterval(() => !document.hidden && refresh(), 30000);
  refresh();

  // Profil tablari ikonkaga aylanadi
  document.querySelectorAll("#profile-tabs .profile-tab").forEach((tab) => {
    const icon = { posts: "▦", reels: "▷", saved: "⚑" }[tab.dataset.profileTab];
    if (!icon) return;
    tab.ariaLabel = tab.title = tab.textContent.trim();
    tab.textContent = icon;
  });
})();

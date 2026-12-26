(() => {
  const $ = (s) => document.querySelector(s);
  const base = ["5500", "5501"].includes(location.port) ? "https://kadiragram.onrender.com" : "";
  const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };
  const btn = (text, onclick, className = "insta-snap") => el("button", { type: "button", textContent: text, onclick, className });
  const user = (tag, text) => { const n = el(tag, { textContent: text }); n.dataset.userContent = ""; return n; };

  async function request(path, body) {
    const res = await fetch(base + path, { method: body ? "POST" : "GET", body, headers: { Authorization: `Bearer ${localStorage.getItem("pixgram_token") || ""}` } });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || "Xatolik yuz berdi.");
    return res;
  }
  const json = async (path, body) => (await request(path, body)).json();
  const formData = (fields) => { const f = new FormData(); Object.entries(fields).forEach(([k, v]) => v && f.append(k, v)); return f; };

  function icon(name, label, onclick, className = "group-icon") {
    const b = btn("", onclick, className);
    b.innerHTML = window.kgIcon(name);
    b.ariaLabel = b.title = label;
    return b;
  }

  function sheet(onClose) {
    const box = el("div", { className: "insta-sheet" });
    const close = () => { onClose?.(); box.remove(); };
    box.append(btn("✕", close, "insta-close"));
    document.body.append(box);
    return { box, close };
  }

  async function form(group) {
    const { box, close } = sheet();
    const error = el("p");
    const name = el("input", { maxLength: 40, placeholder: "Guruh nomi", value: group?.name || "" });
    const photo = el("input", { type: "file", accept: "image/*" });
    const list = el("div", { className: "group-friends" });
    box.append(el("label", {}, el("span", { textContent: "Guruh rasmi" }), photo), name, list);
    box.append(btn(group ? "Saqlash" : "Guruh yaratish", async () => {
      try {
        const members = [...list.querySelectorAll("input:checked")].map((i) => i.value).join(",");
        await json(group ? `/api/groups/${group.id}/edit` : "/api/groups", formData({ name: name.value, avatar: photo.files[0], members }));
        close(); refresh();
      } catch (e) { error.textContent = e.message; }
    }, "insta-share"), error);
    if (group) return box.append(btn("Guruhdan chiqish", async () => { await json(`/api/groups/${group.id}/leave`, new FormData()); close(); refresh(); }));
    try {
      const { friends } = await json("/api/friends");
      list.append(...friends.map((f) => el("label", {}, el("input", { type: "checkbox", value: f.id }), user("span", f.username))));
      if (!friends.length) error.textContent = "Hozircha o‘zaro obunachingiz yo‘q.";
    } catch (e) { error.textContent = e.message; }
  }

  function chat(group) {
    let timer, recorder, open = true;
    const seen = new Set(), urls = [];
    const { box, close } = sheet(() => {
      open = false;
      clearTimeout(timer);
      if (recorder?.state === "recording") { recorder.onstop = null; recorder.stop(); recorder.stream.getTracks().forEach((t) => t.stop()); }
      urls.forEach(URL.revokeObjectURL);
      refresh();
    });
    box.classList.add("group-chat");
    const log = el("div", { className: "group-log" });
    const status = el("small");
    const input = el("input", { placeholder: "Xabar yozing...", maxLength: 2000 });

    async function send(fields) {
      try { status.textContent = "Yuborilmoqda..."; await json(`/api/groups/${group.id}/messages`, formData(fields)); status.textContent = ""; await load(); return true; }
      catch (e) { status.textContent = e.message; return false; }
    }
    const picker = (capture) => {
      const file = el("input", { type: "file", accept: "image/*,video/*", hidden: true, onchange: () => { if (file.files[0]) send({ file: file.files[0] }); file.value = ""; } });
      if (capture) file.setAttribute("capture", "environment");
      return file;
    };
    const gallery = picker(false), live = picker(true);
    const mic = icon("mic", "Ovozli xabar", async () => {
      if (recorder?.state === "recording") return recorder.stop();
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        if (!open) return stream.getTracks().forEach((t) => t.stop());
        const chunks = [];
        recorder = new MediaRecorder(stream);
        recorder.ondataavailable = (e) => chunks.push(e.data);
        recorder.onstop = () => {
          stream.getTracks().forEach((t) => t.stop());
          mic.innerHTML = window.kgIcon("mic");
          send({ file: new File(chunks, "voice", { type: recorder.mimeType }) });
        };
        recorder.start();
        mic.innerHTML = window.kgIcon("stop");
      } catch (_) { status.textContent = "Mikrofonga ruxsat bering."; }
    });

    async function media(m, holder) {
      try {
        const url = URL.createObjectURL(await (await request(`/api/group-media/${m.id}`)).blob());
        urls.push(url);
        const kind = m.mime.split("/")[0];
        holder.append(el(kind === "image" ? "img" : kind, { src: url, controls: kind !== "image", playsInline: true }));
        log.scrollTop = log.scrollHeight;
      } catch (_) { holder.append("Fayl ochilmadi."); }
    }

    async function load() {
      const { me, messages } = await json(`/api/groups/${group.id}/messages`);
      messages.filter((m) => !seen.has(m.id)).forEach((m) => {
        seen.add(m.id);
        const item = el("div", { className: m.sender_id === me ? "group-msg mine" : "group-msg" }, user("small", m.username));
        if (m.body) item.append(user("div", m.body));
        if (m.mime) media(m, item);
        log.append(item);
        log.scrollTop = log.scrollHeight;
      });
    }
    async function poll() {
      try { await load(); } catch (e) { status.textContent = e.message; }
      if (open) timer = setTimeout(poll, 3000);
    }

    const submit = async () => { const text = input.value.trim(); if (text && await send({ body: text })) input.value = ""; };
    input.onkeydown = (e) => { e.stopPropagation(); if (e.key === "Enter") submit(); };
    const vv = window.visualViewport;
    // klaviatura ochilganda input uning ustida qoladi
    const fit = () => { if (!box.isConnected) return vv.removeEventListener("resize", fit); Object.assign(box.style, { height: `${vv.height}px`, top: `${vv.offsetTop}px` }); log.scrollTop = log.scrollHeight; };
    vv?.addEventListener("resize", fit);
    const title = btn("", () => { close(); form(group); }, "group-title");
    title.append(user("strong", group.name), " ");
    title.insertAdjacentHTML("beforeend", window.kgIcon("edit"));
    box.append(title, log, status, el("div", { className: "group-bar" }, input, icon("send", "Yuborish", submit), icon("image", "Rasm yoki video", () => gallery.click()), icon("camera", "Suratga olish", () => live.click()), mic, gallery, live));
    poll();
  }

  async function refresh() {
    const list = $("#chat-conversations-list");
    if (!list || $("#view-chat").classList.contains("hidden")) return;
    let area = $("#group-area");
    if (!area) { area = el("div", { id: "group-area" }); list.before(area); }
    try {
      const { groups } = await json("/api/groups");
      const add = btn("", () => form(), "insta-snap group-add");
      add.innerHTML = window.kgIcon("users");
      add.append(el("span", { textContent: "Guruh yaratish" }));
      area.replaceChildren(add, ...groups.map((g) => {
        const row = btn("", () => chat(g), "group-row");
        row.append(el("img", { src: g.avatar || "favicon.svg", alt: "" }), user("span", g.name));
        return row;
      }));
    } catch (_) { /* keyingi ochilishda qayta urinadi */ }
  }

  const view = $("#view-chat");
  if (view) new MutationObserver(refresh).observe(view, { attributes: true, attributeFilter: ["class"] });
  setInterval(() => !document.hidden && refresh(), 30000);
  refresh();
})();

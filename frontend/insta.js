(() => {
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
    box.append(button("insta-close", "Yopish", close));
    document.body.append(box);
    return { box, close };
  }

  function editNote(current) {
    const { box, close } = sheet();
    const input = Object.assign(el("input"), { maxLength: 60, value: current, placeholder: "Fikringizni yozing..." });
    const error = el("p");
    box.append(input, el("p", "", "Faqat o‘zaro obunachilar 24 soat davomida ko‘radi."),
      button("insta-main", "Ulashish", async () => {
        try { await call("/api/notes", { method: "PUT", body: JSON.stringify({ body: input.value }) }); close(); refresh(); }
        catch (e) { error.textContent = e.message; }
      }), error);
    input.focus();
  }

  async function camera() {
    let stream, closed = false;
    const { box, close } = sheet(() => { closed = true; stream?.getTracks().forEach((t) => t.stop()); });
    const video = Object.assign(el("video"), { autoplay: true, muted: true, playsInline: true });
    const caption = Object.assign(el("input"), { maxLength: 100, placeholder: "Izoh (ixtiyoriy)" });
    const status = el("p", "", "O‘zaro obunachilarga yuboriladi, bir marta ko‘rinadi.");
    const shoot = button("insta-shutter", "", () => {
      if (!video.videoWidth) return;
      const canvas = Object.assign(el("canvas"), { width: video.videoWidth, height: video.videoHeight });
      canvas.getContext("2d").drawImage(video, 0, 0);
      shoot.disabled = true;
      canvas.toBlob(async (blob) => {
        const form = new FormData();
        form.append("file", blob, "instant.jpg");
        form.append("caption", caption.value);
        try { status.textContent = `${(await call("/api/instants", { method: "POST", body: form })).sent} kishiga yuborildi.`; setTimeout(close, 1200); }
        catch (e) { status.textContent = e.message; shoot.disabled = false; }
      }, "image/jpeg", 0.85);
    });
    shoot.ariaLabel = "Suratga olish";
    box.append(video, caption, shoot, status);
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "user" } });
      if (closed) stream.getTracks().forEach((t) => t.stop());
      else video.srcObject = stream;
    } catch (_) { status.textContent = "Kameraga ruxsat bering (HTTPS kerak)."; }
  }

  async function view(item) {
    try {
      const data = await call(`/api/instants/${item.id}/open`, { method: "POST" });
      const { box } = sheet(refresh);
      const name = el("strong", "", item.username), text = el("p", "", data.caption);
      name.dataset.userContent = text.dataset.userContent = "";
      box.append(name, Object.assign(el("img"), { src: data.image, alt: "" }), text);
    } catch (_) { refresh(); }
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
        const item = button("insta-note", "", () => mine && editNote(n.body || ""));
        const src = n.avatar_url?.startsWith("/") ? base + n.avatar_url : n.avatar_url || "favicon.svg";
        const bubble = el("span", "insta-bubble", n.body || "Zametka...");
        const name = el("small", "", mine ? "Sizning zametkangiz" : n.username);
        if (n.body) bubble.dataset.userContent = "";
        if (!mine) name.dataset.userContent = "";
        item.append(bubble, Object.assign(el("img"), { src, alt: "" }), name);
        return item;
      }), button("insta-snap", instants.length ? `Ochish (${instants.length})` : "Momental surat", () => instants.length ? view(instants[0]) : camera()));
      if (instants.length) row.append(button("insta-snap", "Surat olish", camera));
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

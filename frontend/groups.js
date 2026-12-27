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
    box.append(icon("back", "Orqaga", close, "insta-close"));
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

  async function members(group, onClose) {
    const { box, close } = sheet(onClose);
    box.classList.add("group-members-sheet");
    const head = el("div", { className: "group-members-head" });
    const title = user("strong", group.name);
    const subtitle = el("small", { className: "group-members-subtitle", textContent: "A'zolar" });
    const edit = btn("Tahrir", () => { close(); form(group); }, "group-members-edit");
    const list = el("div", { className: "group-members-list" });
    const tabs = el("div", { className: "group-members-tabs" }, btn("A'zolar", () => setTab("members"), "active"), btn("Media", () => setTab("media")), btn("Ovozlar", () => setTab("audio")), btn("Havolalar", () => setTab("links")));
    head.append(el("div", { className: "group-members-title-wrap" }, title, subtitle));
    box.append(head, tabs, list);
    let dataCache = null;
    function setTab(tab) {
      [...tabs.children].forEach((b, i) => b.classList.toggle("active", ["members", "media", "audio", "links"][i] === tab));
      if (tab === "members") return renderMembers();
      list.replaceChildren(el("p", { className: "group-members-empty", textContent: "Bu bo'lim hozircha bo'sh." }));
    }
    function renderMembers() {
      if (!dataCache) return;
      edit.hidden = dataCache.me !== dataCache.admin;
      list.replaceChildren(...dataCache.members.map((m) => {
        const row = el("div", { className: "group-member-card" });
        const avatar = el("img", { className: "group-member-avatar", src: m.avatar_url || "favicon.svg", alt: "" });
        const info = el("div", { className: "group-member-info" }, user("strong", m.username), el("small", { textContent: m.id === dataCache.admin ? "Guruh admini" : "A'zo" }));
        const remove = btn("Chiqarish", async (event) => {
          event.stopPropagation();
          if (!confirm(m.username + " guruhdan chiqarilsinmi?")) return;
          remove.disabled = true;
          try {
            await json(`/api/groups/${group.id}/remove/${m.id}`, new FormData());
            await load();
          } catch (e) { remove.disabled = false; alert(e.message); }
        }, "group-member-remove");
        remove.hidden = true;
        row.append(avatar, info);
        if (m.id === dataCache.admin) row.append(el("span", { className: "group-member-owner", textContent: "Admin" }));
        else if (dataCache.me === dataCache.admin) row.append(remove);
        row.addEventListener("click", () => {
          if (dataCache.me !== dataCache.admin || m.id === dataCache.admin) return;
          const wasOpen = !remove.hidden;
          list.querySelectorAll(".group-member-remove").forEach((b) => { b.hidden = true; });
          remove.hidden = wasOpen;
          row.classList.toggle("selected", !wasOpen);
        });
        return row;
      }));
    }
    async function load() {
      try {
        dataCache = await json(`/api/groups/${group.id}/members`);
        subtitle.textContent = dataCache.members.length + " ta a'zo";
        if (dataCache.me === dataCache.admin && !head.contains(edit)) head.append(edit);
        renderMembers();
      } catch (e) { list.textContent = e.message; }
    }
    load();
  }

  function voice(url) {
    const audio = el("audio", { src: url, preload: "metadata", className: "chat-media-audio" });
    const bars = [8, 13, 19, 11, 24, 16, 9, 20, 27, 14, 8, 18, 25, 12, 21, 29, 15, 9, 23, 17, 27, 12, 20, 14];
    const wave = el("div", { className: "chat-audio-wave" }, ...bars.map((h) => { const b = el("span", { className: "chat-wave-bar" }); b.style.setProperty("--bar-height", `${h}px`); return b; }));
    const time = el("span", { className: "chat-audio-duration", textContent: "0:00" });
    const play = btn("▶", () => (audio.paused ? audio.play() : audio.pause()), "chat-audio-play");
    const wrap = el("div", { className: "chat-audio-wrap" }, play, el("div", { className: "chat-audio-main" }, wave, el("div", { className: "chat-audio-details" }, time)), audio);
    audio.onplay = () => { play.textContent = "❚❚"; };
    audio.onpause = () => { play.textContent = "▶"; };
    audio.ontimeupdate = () => {
      const s = Math.floor(audio.currentTime);
      time.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
      const done = audio.duration ? (audio.currentTime / audio.duration) * bars.length : 0;
      [...wave.children].forEach((b, i) => { b.style.opacity = i < done ? 1 : 0.45; });
    };
    return wrap;
  }

  async function videoCall(group) {
    const session = Math.random().toString(36).slice(2), peers = new Map();
    let stream, timer, config, outbox = [], open = true;
    const hang = () => {
      if (!open) return;
      open = false;
      clearTimeout(timer);
      stream?.getTracks().forEach((t) => t.stop());
      peers.forEach((p) => { p.pc.close(); p.tile.remove(); });
      json(`/api/groups/${group.id}/call`, formData({ session, leave: "1" })).catch(() => {});
    };
    const { box, close } = sheet(hang);
    const grid = el("div", { className: "call-grid" });
    const status = el("small", { textContent: "Ulanmoqda..." });
    const toggle = (kind, label) => btn(label, (e) => stream?.getTracks().filter((t) => t.kind === kind).forEach((t) => { t.enabled = !t.enabled; e.currentTarget.classList.toggle("off", !t.enabled); }));
    box.append(grid, status, el("div", { className: "call-bar" }, toggle("audio", "Mikrofon"), toggle("video", "Kamera"), btn("Yakunlash", close, "insta-snap call-end")));
    const tile = (src, name, muted) => {
      const video = el("video", { autoplay: true, playsInline: true, muted, srcObject: src });
      const t = el("div", { className: "call-tile" }, video, user("small", name));
      grid.append(t);
      return t;
    };
    function peer(info) {
      const old = peers.get(info.id);
      if (old?.session === info.session) return old;
      if (old) { old.pc.close(); old.tile.remove(); }
      const pc = new RTCPeerConnection(config), remote = new MediaStream();
      stream.getTracks().forEach((t) => pc.addTrack(t, stream));
      pc.ontrack = (e) => { remote.addTrack(e.track); p.tile.querySelector("video").play().catch(() => {}); };
      const p = { pc, session: info.session, tile: tile(remote, info.username, false) };
      peers.set(info.id, p);
      return p;
    }
    // barcha ICE manzillari yig'ilgach bitta xabar yuboriladi
    async function describe(pc, to, desc) {
      await pc.setLocalDescription(desc);
      await new Promise((done) => {
        if (pc.iceGatheringState === "complete") return done();
        pc.onicegatheringstatechange = () => pc.iceGatheringState === "complete" && done();
        setTimeout(done, 2500);
      });
      outbox.push({ to, data: { type: pc.localDescription.type, sdp: pc.localDescription.sdp, session } });
    }
    async function tick() {
      const sending = outbox.splice(0);
      try {
        const data = await json(`/api/groups/${group.id}/call`, formData({ session, signals: JSON.stringify(sending) }));
        if (!open) return;
        for (const [id, p] of peers) if (!data.peers.some((x) => x.id === id)) { p.pc.close(); p.tile.remove(); peers.delete(id); }
        for (const info of data.peers) {
          const known = peers.get(info.id)?.session === info.session;
          const p = peer(info);
          // juftlikda bitta tomon taklif yuboradi
          if (!known && data.me > info.id) describe(p.pc, info.id, await p.pc.createOffer()).catch(() => {});
        }
        for (const { from, data: msg } of data.signals) {
          const p = peers.get(from);
          if (!p || p.session !== msg.session) continue;
          await p.pc.setRemoteDescription({ type: msg.type, sdp: msg.sdp });
          if (msg.type === "offer") describe(p.pc, from, await p.pc.createAnswer()).catch(() => {});
        }
        status.textContent = `${data.peers.length + 1} kishi`;
      } catch (e) { outbox.unshift(...sending); status.textContent = e.message; }
      if (open) timer = setTimeout(tick, 1500);
    }
    try {
      config = { iceServers: (await json("/api/call-config")).ice_servers };
      const media = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "user" }, audio: true });
      if (!open) return media.getTracks().forEach((t) => t.stop());
      stream = media;
      tile(stream, "Siz", true);
      tick();
    } catch (_) { status.textContent = "Kamera va mikrofonga ruxsat bering."; }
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

    let sendButton = null;
    let sendingMessage = false;
    async function send(fields) {
      if (sendingMessage) return false;
      sendingMessage = true;
      if (sendButton) sendButton.disabled = true;
      status.textContent = "Yuborilmoqda...";
      try {
        await json(`/api/groups/${group.id}/messages`, formData(fields));
        status.textContent = "";
        try { await load(); } catch (refreshError) { status.textContent = "Xabar yuborildi. Ro‘yxat yangilanmoqda..."; }
        return true;
      } catch (e) {
        status.textContent = e.message || "Xabar yuborilmadi. Qayta urinib ko‘ring.";
        return false;
      } finally {
        sendingMessage = false;
        if (sendButton) sendButton.disabled = false;
        input.focus();
      }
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
        holder.append(kind === "audio" ? voice(url) : el(kind === "image" ? "img" : "video", { src: url, className: `chat-media-${kind}`, controls: kind !== "image", playsInline: true }));
        log.scrollTop = log.scrollHeight;
      } catch (_) { holder.append("Fayl ochilmadi."); }
    }

    const rows = new Map();
    const messagesById = new Map();
    const groupQuickReactions = ["❤️", "😂", "😮", "😢", "🔥", "👍"];
    let holdTimer = null;
    function showGroupReactionPeople(m, row, emoji) {
      if (!m || !row) return;
      document.querySelector(".group-reaction-people-layer")?.remove();
      const layer = el("div", { className: "group-reaction-people-layer" });
      const card = el("div", { className: "group-reaction-people-card" });
      const preview = row.querySelector(".chat-message-bubble")?.cloneNode(true);
      preview?.querySelector(".group-reaction-strip")?.remove();
      if (preview) card.append(preview);
      const people = (m.reactions || []).filter((item) => item.emoji === emoji);
      card.append(el("strong", { className: "group-reaction-people-title", textContent: "Reaksiyalar" }));
      const list = el("div", { className: "group-reaction-people-list" });
      if (!people.length) list.append(el("small", { textContent: "Hozircha reaksiya yo‘q." }));
      people.forEach((person) => list.append(el("div", { className: "group-reaction-person" },
        el("span", { className: "group-reaction-person-emoji", textContent: person.emoji }),
        user("span", person.username))));
      card.append(list, btn("Yopish", () => layer.remove(), "group-reaction-people-close"));
      layer.append(card);
      layer.addEventListener("click", (event) => { if (event.target === layer) layer.remove(); });
      document.body.append(layer);
    }
    function showGroupMessageFocus(m, row, mine, admin) {
      document.querySelector(".group-focus-layer")?.remove();
      const layer = el("div", { className: "group-focus-layer" });
      const card = el("div", { className: "group-focus-card" });
      const bubble = row.querySelector(".chat-message-bubble").cloneNode(true);
      bubble.classList.add("group-focus-bubble");
      card.append(bubble);
      const reactions = el("div", { className: "group-focus-reactions" });
      groupQuickReactions.forEach((emoji) => {
        const b = btn(emoji, async () => {
          try {
            await applyGroupReaction(m, row, emoji);
            layer.remove();
          } catch (e) { status.textContent = e.message; }
        }, "group-reaction-choice");
        reactions.append(b);
      });
      card.append(reactions);
      const actions = el("div", { className: "group-focus-actions" });
      if (mine && !m.mime && m.body) actions.append(btn("Tahrirlash", async () => {
        const next = prompt("Xabarni tahrirlash:", m.body);
        if (next === null || !next.trim() || next.trim() === m.body) return layer.remove();
        try { await json(`/api/group-messages/${m.id}/edit`, formData({ body: next.trim() })); layer.remove(); row.remove(); rows.delete(m.id); seen.delete(m.id); await load(); }
        catch (e) { status.textContent = e.message; }
      }));
      if (mine || admin) actions.append(btn("O‘chirish", async () => {
        if (!confirm("Bu xabar o‘chirilsinmi?")) return;
        try { await json(`/api/group-messages/${m.id}/delete`, new FormData()); layer.remove(); await load(); }
        catch (e) { status.textContent = e.message; }
      }, "group-focus-delete"));
      actions.append(btn("Yopish", () => layer.remove()));
      card.append(actions);
      layer.append(card);
      layer.addEventListener("click", (e) => { if (e.target === layer) layer.remove(); });
      document.body.append(layer);
    }
    async function applyGroupReaction(m, row, emoji) {
      const result = await json(`/api/group-messages/${m.id}/reaction`, formData({ emoji }));
      m.reactions = result.reactions || [];
      m.my_reaction = result.my_reaction || null;
      messagesById.set(m.id, m);
      renderGroupReactions(row, m.reactions, m.my_reaction);
      if (emoji === "❤️" && result.my_reaction === "❤️") {
        const bubble = row.querySelector(".chat-message-bubble");
        if (bubble) {
          let burst = bubble.querySelector(".group-heart-burst");
          if (!burst) { burst = el("span", { className: "group-heart-burst", textContent: "❤️", "aria-hidden": "true" }); bubble.append(burst); }
          burst.classList.remove("animate");
          void burst.offsetWidth;
          burst.classList.add("animate");
          burst.addEventListener("animationend", () => { burst.classList.remove("animate"); }, { once: true });
        }
      }
      return result;
    }
    function renderGroupReactions(row, reactions = [], mine = null) {
      const bubble = row.querySelector(".chat-message-bubble");
      if (!bubble) return;
      let strip = bubble.querySelector(".group-reaction-strip");
      if (!strip) { strip = el("div", { className: "group-reaction-strip" }); bubble.append(strip); }
      const grouped = new Map();
      reactions.forEach((reaction) => {
        const current = grouped.get(reaction.emoji) || [];
        current.push(reaction);
        grouped.set(reaction.emoji, current);
      });
      strip.replaceChildren(...[...grouped.entries()].map(([emoji, people]) => {
        const chip = btn(emoji + (people.length > 1 ? " " + people.length : ""), () => {
          showGroupReactionPeople(messagesById.get(row.dataset.messageId), row, emoji);
        }, "group-reaction-chip" + (emoji === mine ? " mine-reaction" : ""));
        chip.setAttribute("aria-label", `${emoji}, ${people.length} ta reaksiya. Bosib kimlar reaksiya bildirganini ko‘ring.`);
        let longPress = null;
        chip.addEventListener("pointerdown", () => {
          clearTimeout(longPress);
          longPress = setTimeout(() => showGroupReactionPeople(messagesById.get(row.dataset.messageId), row, emoji), 420);
        });
        ["pointerup", "pointerleave", "pointercancel"].forEach((eventName) => chip.addEventListener(eventName, () => clearTimeout(longPress)));
        return chip;
      }));
    }
    async function load() {
      const data = await json(`/api/groups/${group.id}/messages`);
      const ids = new Set(data.messages.map((m) => m.id));
      rows.forEach((row, id) => { if (!ids.has(id)) { row.remove(); rows.delete(id); seen.delete(id); messagesById.delete(id); } });
      join.hidden = !data.live;
      data.messages.forEach((m) => {
        messagesById.set(m.id, m);
        const mine = m.sender_id === data.me;
        let row = rows.get(m.id);
        if (row) { renderGroupReactions(row, m.reactions || [], m.my_reaction); return; }
        seen.add(m.id);
        const bubble = el("div", { className: "chat-message-bubble" });
        if (!mine) bubble.append(user("small", m.username));
        if (m.body) bubble.append(user("div", m.body));
        if (m.mime) media(m, bubble);
        row = el("div", { className: `chat-message-row group-message-row ${mine ? "mine" : "theirs"}` }, bubble);
        row.dataset.messageId = String(m.id);
        let holdTriggered = false;
        let lastTouchTapAt = 0;
        bubble.addEventListener("pointerdown", (e) => {
          if (e.target.closest("button,video,audio")) return;
          holdTriggered = false;
          clearTimeout(holdTimer);
          holdTimer = setTimeout(() => {
            holdTriggered = true;
            lastTouchTapAt = 0;
            showGroupMessageFocus(m, row, mine, data.me === data.admin);
          }, 520);
        });
        bubble.addEventListener("pointerup", (e) => {
          clearTimeout(holdTimer);
          if (e.pointerType !== "touch" || holdTriggered || e.target.closest("button,video,audio")) return;
          const now = Date.now();
          if (lastTouchTapAt && now - lastTouchTapAt < 340) {
            lastTouchTapAt = 0;
            applyGroupReaction(m, row, "❤️").catch((error) => { status.textContent = error.message; });
          } else {
            lastTouchTapAt = now;
          }
        });
        ["pointerleave", "pointercancel"].forEach((event) => bubble.addEventListener(event, () => clearTimeout(holdTimer)));
        bubble.addEventListener("dblclick", (e) => {
          if (!window.matchMedia("(hover: hover) and (pointer: fine)").matches || e.target.closest("button,video,audio")) return;
          e.preventDefault();
          applyGroupReaction(m, row, "❤️").catch((error) => { status.textContent = error.message; });
        });
        bubble.addEventListener("contextmenu", (e) => { e.preventDefault(); showGroupMessageFocus(m, row, mine, data.me === data.admin); });
        rows.set(m.id, row);
        log.append(row);
        renderGroupReactions(row, m.reactions || [], m.my_reaction);
        log.scrollTop = log.scrollHeight;
      });
    }    async function poll() {
      try { await load(); } catch (e) { status.textContent = e.message; }
      if (open) timer = setTimeout(poll, 3000);
    }

    const submit = async () => {
      const sticker = input.dataset.sticker;
      delete input.dataset.sticker;
      const text = sticker || input.value.trim();
      if (!text || sendingMessage) return;
      if (await send({ body: text }) && !sticker) input.value = "";
    };
    input.onkeydown = (e) => {
      e.stopPropagation();
      if (e.key === "Enter") { e.preventDefault(); submit(); }
    };
    const vv = window.visualViewport;
    // klaviatura ochilganda input uning ustida qoladi
    const fit = () => { if (!box.isConnected) return vv.removeEventListener("resize", fit); Object.assign(box.style, { height: `${vv.height}px`, top: `${vv.offsetTop}px` }); log.scrollTop = log.scrollHeight; };
    vv?.addEventListener("resize", fit);
    const who = btn("", () => members(group), "group-title");
    who.append(el("img", { src: group.avatar || "favicon.svg", alt: "" }), user("strong", group.name));
    const editGroup = icon("edit", "Guruhni tahrirlash", () => { close(); form(group); });
    editGroup.hidden = true;
    json(`/api/groups/${group.id}/members`).then((data) => { editGroup.hidden = data.me !== data.admin; }).catch(() => {});
    const title = el("div", { className: "group-head" }, who,
      editGroup,
      icon("video", "Video qo‘ng‘iroq", () => videoCall(group)));
    const join = btn("Video qo‘ng‘iroqqa qo‘shilish", () => videoCall(group));
    join.hidden = true;
    const sendControl = icon("send", "Yuborish", (event) => { event?.preventDefault?.(); submit(); });
    sendButton = sendControl;
    const groupBar = el("div", { className: "group-bar" }, input, sendControl, icon("image", "Rasm yoki video", () => gallery.click()), icon("camera", "Suratga olish", () => live.click()), mic, gallery, live);
    box.append(title, join, log, status, groupBar);
    poll();
  }

  async function refresh() {
    const list = $("#chat-conversations-list");
    if (!list || $("#view-chat").classList.contains("hidden")) return;
    let scroll = $("#chat-list-scroll");
    if (!scroll) {
      scroll = el("div", { id: "chat-list-scroll", className: "chat-list-scroll" });
      list.before(scroll);
    }
    let notes = $("#insta-notes");
    let area = $("#group-area");
    if (!area) area = el("div", { id: "group-area" });

    // Keep notes, group controls and conversations in one vertical scroll region.
    if (notes) scroll.append(notes);
    scroll.append(area, list);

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
  const sidebar = $("#view-chat .chat-sidebar");
  if (sidebar) new MutationObserver(() => {
    const scroll = $("#chat-list-scroll");
    const notes = $("#insta-notes");
    if (notes && notes.parentElement !== scroll) refresh();
  }).observe(sidebar, { childList: true });
  setInterval(() => !document.hidden && refresh(), 30000);
  refresh();
})();

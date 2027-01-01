/* Kadiragram — Frontend SPA (Vanilla JS + REST API + WebSocket) */


(() => {
  "use strict";

  // Automatically translate interface text into the device's preferred language.
  // User-generated content (posts, comments, messages, names) is deliberately excluded.
  const deviceLanguage = (() => {
    const candidates = [...(navigator.languages || []), navigator.language || "uz"];
    const preferred = candidates.find((value) => String(value).trim());
    const code = String(preferred || "uz").toLowerCase().split(/[-_]/)[0];
    return /^[a-z]{2,3}$/.test(code) ? code : "uz";
  })();
  const supportedLanguages = new Set(["uz", "ru", "en"]);
  let savedInterfaceLanguage = "";
  try { savedInterfaceLanguage = localStorage.getItem("kadiragram_language") || ""; } catch (_) {}
  const interfaceLanguage = supportedLanguages.has(savedInterfaceLanguage) ? savedInterfaceLanguage : (supportedLanguages.has(deviceLanguage) ? deviceLanguage : "uz");
  try { localStorage.setItem("kadiragram_language", interfaceLanguage); } catch (_) {}
  document.documentElement.lang = interfaceLanguage;
  const translationCacheKey = `kadiragram_ui_translations_v3_${interfaceLanguage}`;
  let translationCache = {};
  try {
    translationCache = JSON.parse(localStorage.getItem(translationCacheKey) || "{}") || {};
  } catch (_) {
    translationCache = {};
  }
  const translatedNodes = new WeakSet();
  const translatingNodes = new WeakSet();
  const pendingTranslations = new Map();
  let translationFlushTimer = null;
  let translationWorkers = 0;

  function isUserContentNode(node) {
    const parent = node.parentElement;
    if (!parent) return true;
    return Boolean(parent.closest(
      'script,style,noscript,textarea,input,select,option,[contenteditable="true"],' +
      '.post-caption,.comment-text,.comment-body,.comment-content,.message-text,' +
      '.message-body,.message-content,.message-bubble,.chat-bubble,.chat-message,' +
      '.profile-bio,.reel-caption,.story-caption,.username,.user-name,.display-name,' +
      '.user-handle,.hashtag-link,.activity-user-content,[data-user-content],[data-no-translate],' +
      '.caption-author,.follow-request-user,.post-location,.post-username,.profile-bio-name,.profile-bio-text,.profile-username,' +
      '.reel-author-name,.reel-comment-body,.story-name,.user-row-sub,.user-row-username,#chat-user-name,' +
      '.logo,.logo-box,.brand-bottom,.foot-note,.mobile-brand-title,.sidebar-brand,.sidebar-brand-text,.desktop-brand-logo,.chat-mobile-header strong,#chat-messages'
    ));
  }

  async function requestUiTranslation(value) {
    if (interfaceLanguage === "uz" || !value.trim()) return value;
    if (Object.prototype.hasOwnProperty.call(translationCache, value)) return translationCache[value];

    // Protect the product name wherever it appears, including inside longer labels.
    const brandParts = [];
    const protectedValue = value.replace(/kadiragram/gi, (brand) => {
      const marker = `KADIRAGRAMBRANDTOKEN${brandParts.length}X`;
      brandParts.push({ marker, brand: "Kadiragram" });
      return marker;
    });
    if (!protectedValue.trim() || /^KADIRAGRAMBRANDTOKEN0X$/i.test(protectedValue.trim())) {
      return value.replace(/kadiragram/gi, "Kadiragram");
    }

    const url = new URL("https://translate.googleapis.com/translate_a/single");
    url.searchParams.set("client", "gtx");
    url.searchParams.set("sl", "uz");
    url.searchParams.set("tl", interfaceLanguage);
    url.searchParams.set("dt", "t");
    url.searchParams.set("q", protectedValue);
    try {
      const response = await fetch(url.toString());
      if (!response.ok) return value;
      const data = await response.json();
      let translated = Array.isArray(data?.[0])
        ? data[0].map((part) => part?.[0] || "").join("")
        : "";
      if (!translated) return value;
      brandParts.forEach(({ marker, brand }) => {
        translated = translated.replace(new RegExp(marker, "gi"), brand);
      });
      // If the translation service altered a protected marker, fail safely rather than
      // ever displaying a translated or corrupted version of the brand.
      if (/KADIRAGRAMBRANDTOKEN\\d+X/i.test(translated)) return value;
      translationCache[value] = translated;
      try {
        localStorage.setItem(translationCacheKey, JSON.stringify(translationCache));
      } catch (_) {
        // Keep the current session working if browser storage is full or unavailable.
      }
      return translated;
    } catch (_) {
      return value;
    }
  }

  function queueUiTranslation(node) {
    if (interfaceLanguage === "uz" || translatedNodes.has(node) ||
        translatingNodes.has(node) || isUserContentNode(node)) return;
    const originalText = node.nodeValue;
    if (!originalText || !originalText.trim()) return;
    const cleanText = originalText.trim();
    // Keep the Kadiragram brand name unchanged in every interface language.
    if (/^kadiragram$/i.test(cleanText)) {
      translatedNodes.add(node);
      return;
    }
    if (!/[А-Яа-яЁёЎўҚқҒғҲҳA-Za-z]/.test(cleanText)) return;
    translatingNodes.add(node);
    pendingTranslations.set(node, originalText);
    if (!translationFlushTimer) {
      translationFlushTimer = setTimeout(flushUiTranslations, 100);
    }
  }

  async function flushUiTranslations() {
    translationFlushTimer = null;
    const batch = [...pendingTranslations.entries()];
    pendingTranslations.clear();
    for (const [node, originalText] of batch) {
      if (translationWorkers >= 4) {
        pendingTranslations.set(node, originalText);
        continue;
      }
      translationWorkers += 1;
      requestUiTranslation(originalText).then((translated) => {
        if (node.isConnected && node.nodeValue === originalText && translated !== originalText) {
          translatedNodes.add(node);
          node.nodeValue = translated;
        }
      }).finally(() => {
        translatingNodes.delete(node);
        translationWorkers -= 1;
        if (pendingTranslations.size && !translationFlushTimer) {
          translationFlushTimer = setTimeout(flushUiTranslations, 100);
        }
      });
    }
  }

  function translateUiAttributes(root) {
    if (!(root instanceof Element)) return;
    const elements = [root, ...root.querySelectorAll(
      '[placeholder],[title],[aria-label],[data-tooltip]'
    )];
    elements.forEach((element) => {
      if (isUserContentNode(element.firstChild || element)) return;
      ["placeholder", "title", "aria-label", "data-tooltip"].forEach((attribute) => {
        const value = element.getAttribute(attribute);
        if (!value || element.getAttribute(`data-i18n-${attribute}`)) return;
        element.setAttribute(`data-i18n-${attribute}`, "pending");
        requestUiTranslation(value).then((translated) => {
          if (element.isConnected && element.getAttribute(attribute) === value) {
            element.setAttribute(attribute, translated);
            element.setAttribute(`data-i18n-${attribute}`, "done");
          }
        });
      });
    });
  }

  function scanUiForTranslation(root = document.body) {
    if (!root || interfaceLanguage === "uz") return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) queueUiTranslation(node);
    if (root instanceof Element) translateUiAttributes(root);
  }

  if (interfaceLanguage !== "uz") {
    const startUiTranslation = () => {
      scanUiForTranslation();
      const observer = new MutationObserver((records) => {
        records.forEach((record) => {
          if (record.type === "characterData") queueUiTranslation(record.target);
          record.addedNodes?.forEach((added) => {
            if (added.nodeType === Node.TEXT_NODE) queueUiTranslation(added);
            else if (added.nodeType === Node.ELEMENT_NODE) scanUiForTranslation(added);
          });
        });
      });
      observer.observe(document.body, { childList: true, subtree: true, characterData: true });
    };
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", startUiTranslation, { once: true });
    } else {
      startUiTranslation();
    }
  }

  // Winter decorations are enabled only in December, January and February.
  const winterMonth = new Date().getMonth();
  document.documentElement.classList.toggle("seasonal-winter", [11, 0, 1].includes(winterMonth));

  const LIVE_SERVER_PORTS = new Set(["5500", "5501", "5502", "5503", "5504", "5505", "5506", "5507", "5508", "5509"]);
  const RENDER_API_URL = "https://kadiragram.onrender.com";
  const LOCAL_API_URL = "http://127.0.0.1:8000";

  const isLocalHost = ["127.0.0.1", "localhost"].includes(location.hostname);
  const API_BASE_URL = LIVE_SERVER_PORTS.has(location.port)
    ? RENDER_API_URL
    : location.origin;

  function backendUrl(path) {
    return `${API_BASE_URL}${path}`;
  }

  function resolveBackendMedia(value) {
    if (typeof value === "string" && value.startsWith("/uploads/")) {
      return backendUrl(value);
    }
    if (Array.isArray(value)) {
      return value.map(resolveBackendMedia);
    }
    if (value && typeof value === "object") {
      Object.keys(value).forEach((key) => {
        value[key] = resolveBackendMedia(value[key]);
      });
    }
    return value;
  }

  const ICONS = {
    home: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M3 10.5L12 3l9 7.5V20a1 1 0 0 1-1 1h-5.5v-6.5h-5V21H4a1 1 0 0 1-1-1v-9.5z"/></svg>`,
    search: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7.2"/><path d="M20 20l-4.2-4.2"/></svg>`,
    compass: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><circle cx="12" cy="12" r="9.2"/><polygon points="15.8 8.2 13.8 13.8 8.2 15.8 10.2 10.2 15.8 8.2"/></svg>`,
    heart: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M12 20.5s-7.5-4.7-9.4-9C1.1 8 3 4.5 6.8 4.5c2.2 0 3.9 1.2 5.2 2.8 1.3-1.6 3-2.8 5.2-2.8 3.8 0 5.7 3.5 4.2 7-1.9 4.3-9.4 9-9.4 9z"/></svg>`,
    heartFilled: `<svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 21.1s-7.8-4.9-9.8-9.3C.6 8 2.7 4 6.8 4c2.2 0 4 1.2 5.2 2.9C13.2 5.2 15 4 17.2 4c4.1 0 6.2 4 4.6 7.8-2 4.4-9.8 9.3-9.8 9.3z"/></svg>`,
    comment: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M20.6 11.8c0 4.5-3.9 8.2-8.6 8.2-1.2 0-2.4-.2-3.4-.7L3.5 21l1.4-4.2a7.8 7.8 0 0 1-1.5-5c0-4.5 3.9-8.2 8.6-8.2s8.6 3.7 8.6 8.2z"/></svg>`,
    messages: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20.5 11.5a7.5 7.5 0 0 1-7.8 7.3 8.7 8.7 0 0 1-3.2-.6L4 20l1.4-4a7 7 0 0 1-1.1-3.7A7.5 7.5 0 0 1 12 5a7.5 7.5 0 0 1 8.5 6.5z"/><path d="M7.5 3.5a8.6 8.6 0 0 1 13 4.2"/></svg>`,
    share: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M21.5 3.5L10.3 14.7"/><path d="M21.5 3.5l-7 17-4.2-5.8-5.8-4.2 17-7z"/></svg>`,
    bookmark: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7.5h16v13H4z"/><path d="M7 4h13v3.5M8 12h8M8 16h5"/></svg>`,
    reelBookmark: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 3.8h12a1.5 1.5 0 0 1 1.5 1.5V21L12 16.2 4.5 21V5.3A1.5 1.5 0 0 1 6 3.8Z"/></svg>`,
    reelBookmarkFilled: `<svg viewBox="0 0 24 24" fill="currentColor"><path d="M6 3.8h12a1.5 1.5 0 0 1 1.5 1.5V21L12 16.2 4.5 21V5.3A1.5 1.5 0 0 1 6 3.8Z"/></svg>`,
    bookmarkFilled: `<svg viewBox="0 0 24 24" fill="currentColor"><path d="M4 7.5h16v13H4z"/><path d="M7 4h13v3.5H7z" opacity=".72"/><path d="M8 12h8M8 16h5" stroke="var(--bg-card)" stroke-width="1.5" stroke-linecap="round"/></svg>`,
    repeat: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m17 2 4 4-4 4"/><path d="M3 11V9a3 3 0 0 1 3-3h15"/><path d="m7 22-4-4 4-4"/><path d="M21 13v2a3 3 0 0 1-3 3H3"/></svg>`,
    repeatFilled: `<svg viewBox="0 0 24 24" fill="currentColor"><path d="m17 2 4 4-4 4V7H6a2 2 0 0 0-2 2v2H2V9a4 4 0 0 1 4-4h11zM7 22l-4-4 4-4v3h11a2 2 0 0 0 2-2v-2h2v2a4 4 0 0 1-4 4H7z"/></svg>`,
    grid: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="5" height="5" rx=".8"/><rect x="9.5" y="3" width="5" height="5" rx=".8"/><rect x="16" y="3" width="5" height="5" rx=".8"/><rect x="3" y="9.5" width="5" height="5" rx=".8"/><rect x="9.5" y="9.5" width="5" height="5" rx=".8"/><rect x="16" y="9.5" width="5" height="5" rx=".8"/><rect x="3" y="16" width="5" height="5" rx=".8"/><rect x="9.5" y="16" width="5" height="5" rx=".8"/><rect x="16" y="16" width="5" height="5" rx=".8"/></svg>`,
    "plus-square": `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="3.2" y="3.2" width="17.6" height="17.6" rx="5"/><path d="M12 8v8M8 12h8"/></svg>`,
    grid: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>`,
    reels: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="4.5"/><path d="M3 8.5h18"/><path d="M8.5 3l3 5.5M14.5 3l3 5.5"/><polygon points="10.2 12.3 15.8 15.2 10.2 18.1 10.2 12.3" fill="currentColor" stroke="none"/></svg>`,
    moon: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M20.5 14.5A8.5 8.5 0 1 1 9.5 3.5a6.8 6.8 0 0 0 11 11z"/></svg>`,
    sun: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4.2"/><path d="M12 2.5v2M12 19.5v2M4.5 4.5l1.5 1.5M18 18l1.5 1.5M2.5 12h2M19.5 12h2M4.5 19.5L6 18M18 6l1.5-1.5"/></svg>`,
    bell: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9"/><path d="M10 21h4"/></svg>`,
    menu: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 6h16M4 12h16M4 18h16"/></svg>`,
    userPlus: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 20v-1.5a6.5 6.5 0 0 1 11-4.6M19 8v6M16 11h6"/></svg>`,
    logout: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="M16 17l5-5-5-5"/><path d="M21 12H9"/></svg>`,
    trash: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>`,
    image: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/></svg>`,
    camera: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h3l1.5-2h7L17 7h3a1 1 0 0 1 1 1v11H3V8a1 1 0 0 1 1-1z"/><circle cx="12" cy="13" r="3.5"/></svg>`,
    alert: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.3 3.9 2.7 17a2 2 0 0 0 1.7 3h15.2a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4m0 3h.01"/></svg>`,
    info: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8h.01"/></svg>`,
    check: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 4 4L19 6"/></svg>`,
    lock: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="10" width="16" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3m-4 5v2"/></svg>`,
    eye: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>`,
    eyeOff: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.94 17.94A10.94 10.94 0 0 1 12 19c-6.5 0-10-7-10-7a18.45 18.45 0 0 1 5.06-5.94"/><path d="M9.9 4.24A9.12 9.12 0 0 1 12 5c6.5 0 10 7 10 7a18.5 18.5 0 0 1-2.16 3.19"/><path d="M14.12 14.12a3 3 0 1 1-4.24-4.24"/><path d="m1 1 22 22"/></svg>`,
    volumeOn: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M11 5 6 9H3v6h3l5 4V5z"/><path d="M15.5 8.5a5 5 0 0 1 0 7m3-10a9 9 0 0 1 0 13"/></svg>`,
    volumeOff: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M11 5 6 9H3v6h3l5 4V5z"/><path d="m16 9 5 6m0-6-5 6"/></svg>`,
    music: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>`,
    link: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7.1 0l3-3A5 5 0 0 0 13 2.9l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.1 0l-3 3A5 5 0 0 0 11 21.1l1.7-1.7"/></svg>`,
    arrowUp: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5m-7 7 7-7 7 7"/></svg>`,
    arrowLeft: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m15 18-6-6 6-6M9 12h12"/></svg>`,
    chevronRight: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 18 6-6-6-6"/></svg>`,
    chevronDown: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>`,
    play: `<svg viewBox="0 0 24 24" fill="currentColor"><path d="M7 4.8a1 1 0 0 1 1.5-.86l11.2 7.2a1 1 0 0 1 0 1.72l-11.2 7.2A1 1 0 0 1 7 19.2z"/></svg>`,
    pause: `<svg viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="4" width="4.5" height="16" rx="1"/><rect x="13.5" y="4" width="4.5" height="16" rx="1"/></svg>`,
    plus: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>`,
    close: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="m18 6-12 12M6 6l12 12"/></svg>`,
  };

  const FILTERS = [
    { key: "normal", label: "Oddiy" },
    { key: "warm", label: "Issiq" },
    { key: "cool", label: "Sovuq" },
    { key: "vivid", label: "Yorqin" },
    { key: "vintage", label: "Vintage" },
    { key: "fade", label: "Mayin" },
    { key: "dramatic", label: "Keskin" },
    { key: "bw", label: "Oq-qora" },
  ];

  const state = {
    token: localStorage.getItem("pixgram_token") || "",
    user: (() => {
      try { return JSON.parse(localStorage.getItem("pixgram_user") || "null"); }
      catch (_) { return null; }
    })(),
    theme: localStorage.getItem("pixgram_theme_choice") === "1" ? (localStorage.getItem("pixgram_theme") || "dark") : "dark",
    authPhone: "",
    authEmail: "",
    currentView: "home",
    feedMode: "all",
    posts: [],
    reels: [],
    reelObserver: null,
    profileReelPressTimer: null,
    profileReelLongPressHandled: false,
    viewedReelIds: new Set(),
    storyGroups: [],
    suggested: [],
    onlineIds: new Set(),
    unreadNotifs: 0,
    unreadMessageSenders: 0,
    followRequests: [],
    settingsReturnUsername: null,
    activeProfileUsername: null,
    activeProfileUserId: null,
    profileTab: "posts",
    searchTab: "all",
    activeReelCommentId: null,
    activeChatUserId: null,
    activeChatUser: null,
    chatConversations: [],
    chatSearchTimer: null,
    activeCall: null,
    shareContent: null,
    shareSelectedUserIds: new Set(),
    shareSearchTimer: null,
    reelsMuted: false,
    reelMediaScale: 1,
    exploreTag: "",
    activePostId: null,
    createMode: "post",
    createFile: null,
    createPreviewUrl: null,
    createFilter: "sparkle",
    storyTextStyle: "classic",
    storyTextColor: "#ffffff",
    storyTextSize: 34,
    cameraStream: null,
    cameraRecorder: null,
    cameraChunks: [],
    cameraCanvasFrame: 0,
    cameraRecording: false,
    cameraFacingMode: "user",
    cameraFaceLandmarker: null,
    cameraFaceLandmarkerPromise: null,
    cameraFaceResults: null,
    cameraFaceOverlay: null,
    cameraFaceOverlayFrame: 0,
    cameraFaceLastDetectAt: 0,
    cameraTorchEnabled: false,
    cameraMode: "normal",
    cameraTextOverlay: "",
    cameraCollageFrames: [],
    cameraHoldTimer: null,
    cameraHoldStarted: false,
    cameraAutoStopTimer: null,
    ws: null,
    wsReconnectTimer: null,
    wsPingTimer: null,
    storyViewer: {
      groupIndex: 0,
      storyIndex: 0,
      timer: null,
      startedAt: 0,
      elapsed: 0,
      paused: false,
      duration: 5000,
      viewersOpen: false,
      pausedBeforeViewers: false,
    },
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(raw) {
    if (!raw || typeof raw !== "string") return "";
    const trimmed = raw.trim();
    try {
      const parsed = new URL(trimmed, window.location.origin);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.href;
      }
    } catch (_) {}
    return "";
  }

  function renderWebsiteLink(website) {
    const cleanWebsite = safeUrl(website);
    if (!cleanWebsite) return "";
    const label = cleanWebsite.replace(/^https?:\/\//, "");
    return `<div style="margin-top:4px;font-size:0.88rem;"><a href="${esc(cleanWebsite)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a></div>`;
  }

  function normalizePhone(raw) {
    const digits = String(raw || "").replace(/[^\d+]/g, "");
    if (!digits) return "";
    return digits.startsWith("+") ? digits : `+${digits}`;
  }

  function isVideoMedia(mediaType, mediaUrl) {
    return mediaType === "video" || /\.(mp4|webm|mov|m4v)(?:[?#]|$)/i.test(mediaUrl || "");
  }

  function reelScaleValue(reel) {
    const scale = Number(reel.media_scale);
    return Number.isFinite(scale) && scale >= 0.5 && scale <= 2 ? scale : 1;
  }

  setTimeout(() => {
// Previews, shared post cards and view counts.
(() => {
  const seen = new Set();
  const cardFor = (node) => {
    const match = node.textContent.match(/Postni ko‘ring: \S*[?&]post=(\d+)/);
    if (!match) return;
    node.dataset.kgPost = match[1];
    api("/api/posts/" + match[1]).then((data) => {
      const post = data.post || data;
      const media = renderMediaElement(post.image_url, post.media_type, { className: "chat-reel-preview-media", controls: false, muted: true });
      node.innerHTML = `<div class="chat-reel-preview">${media}<span class="chat-reel-preview-caption"><strong>Kadiragram Post</strong><a href="/?post=${Number(match[1])}">Postni ko‘rish ↗</a></span></div>`;
    }).catch(() => {});
  };
  const view = new IntersectionObserver((entries) => entries.forEach((entry) => {
    const id = entry.target.dataset.postId;
    if (!entry.isIntersecting || seen.has(id)) return;
    seen.add(id);
    api(`/api/posts/${id}/view`, { method: "POST" }).then((d) => label(entry.target, d.views_count)).catch(() => seen.delete(id));
  }), { threshold: 0.4 });
  const label = (el, count) => {
    let badge = el.querySelector(":scope > .kg-views");
    if (!badge) { badge = document.createElement("span"); badge.className = "kg-views"; el.appendChild(badge); }
    badge.textContent = "👁 " + count;
  };
  const scan = () => {
    // "#t=0.001" makes iPhones draw the first frame instead of a blank box
    document.querySelectorAll(".grid-tile video, video.chat-reel-preview-media, video.notif-thumb").forEach((v) => {
      const src = v.getAttribute("src");
      if (src && !src.includes("#") && !src.startsWith("blob:")) v.setAttribute("src", src + "#t=0.001");
    });
    // the message text is "Postni ko‘ring: <a href=…?post=ID>"
    document.querySelectorAll('#chat-messages a.chat-share-link[href*="?post="]').forEach((a) => {
      const box = a.parentElement;
      if (!box.dataset.kgPost && box.textContent.includes("Postni ko‘ring")) cardFor(box);
    });
    document.querySelectorAll(".post-card[data-post-id]").forEach((el) => view.observe(el));
    const tiles = [...document.querySelectorAll(".grid-tile[data-post-id]:not([data-kg-views])")];
    if (tiles.length) {
      tiles.forEach((t) => { t.dataset.kgViews = "1"; });
      api("/api/post-views?ids=" + tiles.map((t) => t.dataset.postId).join(",")).then((d) => tiles.forEach((t) => label(t, d.views[t.dataset.postId] || 0))).catch(() => {});
    }
  };
  let queued = false;
  new MutationObserver(() => {
    if (queued) return;
    queued = true;
    setTimeout(() => { queued = false; scan(); }, 150);
  }).observe(document.body, { childList: true, subtree: true });
})();
  }, 0);

  function renderMediaElement(mediaUrl, mediaType, options = {}) {
    const className = esc(options.className || "");
    const alt = esc(options.alt || "");
    const src = esc(mediaUrl);
    if (isVideoMedia(mediaType, mediaUrl)) {
      return `<video class="${className}" src="${src}" ${options.controls === false ? "" : "controls"} ${options.muted ? "muted" : ""} ${options.loop ? "loop" : ""} playsinline preload="metadata"></video>`;
    }
    return `<img class="${className}" src="${src}" alt="${alt}" loading="lazy" />`;
  }

  function avatarFallback(user) {
    return "https://encrypted-tbn0.gstatic.com/images?q=tbn:ANd9GcRaCbJiJlYNOkzdPWeD310eoRE4QhljVjXezNrCnYaoeg&s=10";
  }

  function avatarUrl(user) {
    return user?.avatar_url || avatarFallback(user);
  }

  function verifiedHtml(flag) {
    return flag ? `<span class="verified-badge" title="Tasdiqlangan">${ICONS.check}</span>` : "";
  }

  function onlineDotHtml(userId) {
    return state.onlineIds.has(Number(userId)) ? `<span class="online-indicator" title="Onlayn"></span>` : "";
  }

  function timeAgo(iso) {
    if (!iso) return "";
    const diff = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
    if (diff < 45) return "hozirgina";
    if (diff < 3600) return `${Math.floor(diff / 60)} daqiqa oldin`;
    if (diff < 86400) return `${Math.floor(diff / 3600)} soat oldin`;
    if (diff < 604800) return `${Math.floor(diff / 86400)} kun oldin`;
    const d = new Date(iso);
    return d.toLocaleDateString("uz-UZ", { day: "numeric", month: "short" });
  }

  function formatCaption(text) {
    const safe = esc(text || "");
    return safe
      .replace(/(^|\s)#([a-zA-Z0-9_\u0400-\u04FF]+)/g, `$1<span class="hashtag-link" data-tag="$2">#$2</span>`)
      .replace(/(^|\s)@([a-zA-Z0-9._]+)/g, `$1<span class="hashtag-link" data-user="$2">@$2</span>`);
  }

  const UPLOAD_TEXT = {
    uz: { uploading: "Yuklanmoqda...", sending: p => "Serverga yuborilmoqda: " + p + "%", processing: "Video qayta ishlanmoqda, biroz kuting...", keepOpen: "Yuklanmoqda… ilovani yopmang.", reel: "Reels yuklanmoqda...", post: "Post yuklanmoqda...", story: "Hikoya yuklanmoqda..." },
    ru: { uploading: "Загрузка...", sending: p => "Отправка на сервер: " + p + "%", processing: "Видео обрабатывается, подождите...", keepOpen: "Идёт загрузка… не закрывайте приложение.", reel: "Загрузка Reels...", post: "Загрузка публикации...", story: "Загрузка истории..." },
    en: { uploading: "Uploading...", sending: p => "Sending to server: " + p + "%", processing: "Processing video, please wait...", keepOpen: "Uploading… please keep the app open.", reel: "Uploading Reels...", post: "Uploading post...", story: "Uploading story..." },
  };
  function uploadText(key, value) {
    const pack = UPLOAD_TEXT[interfaceLanguage] || UPLOAD_TEXT.uz;
    const item = pack[key];
    return typeof item === "function" ? item(value) : (item || key);
  }

  function showToast(message, icon = "info") {
    const container = $("#toast-container");
    if (!container) return;
    const el = document.createElement("div");
    el.className = icon === "alert" ? "toast toast-error" : "toast";
    el.innerHTML = icon === "alert"
      ? `<span>${esc(message)}</span>`
      : `<span class="toast-icon">${ICONS[icon] || ICONS.info}</span><span>${esc(message)}</span>`;
    container.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transform = "translateY(-8px)";
      el.style.transition = "all 0.2s ease";
      setTimeout(() => el.remove(), 220);
    }, 3200);
  }

  function injectIcons() {
    $$("[data-icon]").forEach((el) => {
      const name = el.getAttribute("data-icon");
      if (ICONS[name]) el.innerHTML = ICONS[name];
    });
    updateThemeButtons();
  }

  function applyTheme(theme, saveChoice = false) {
    state.theme = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", state.theme);
    localStorage.setItem("pixgram_theme", state.theme);
    if (saveChoice) localStorage.setItem("pixgram_theme_choice", "1");
    updateThemeButtons();
  }

  function updateThemeButtons() {
    const isDark = state.theme === "dark";
    const desktopBtn = $("#desktop-theme-btn");
    if (desktopBtn) {
      desktopBtn.innerHTML = `<span class="nav-svg">${isDark ? ICONS.sun : ICONS.moon}</span><span class="nav-label">${isDark ? "Yorug' rejim" : "Tungi rejim"}</span>`;
    }
    const mobileBtn = $("#mobile-theme-btn");
    if (mobileBtn) {
      mobileBtn.innerHTML = `<span class="nav-svg">${isDark ? ICONS.sun : ICONS.moon}</span>`;
    }
    const settingsBtn = $("#settings-theme-btn");
    if (settingsBtn) {
      settingsBtn.innerHTML = `<span class="settings-action-icon">${isDark ? ICONS.sun : ICONS.moon}</span><span>${isDark ? "Yorug' rejim" : "Tungi rejim"}</span>`;
      settingsBtn.setAttribute("aria-label", isDark ? "Yorug' rejimni yoqish" : "Tungi rejimni yoqish");
    }
  }

  async function api(path, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (state.token) {
      headers.Authorization = `Bearer ${state.token}`;
    }
    const isFormData = options.body instanceof FormData;
    if (options.body && !isFormData && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    const resp = await fetch(backendUrl(path), {
      ...options,
      headers,
      body: options.body && !isFormData && typeof options.body !== "string" ? JSON.stringify(options.body) : options.body,
    });
    let data = {};
    try {
      data = await resp.json();
    } catch (_) {
      data = {};
    }
    // A temporary 401 must not erase the saved login or force a logout.
    // Keep the local session intact; report the request error normally.
    if (!resp.ok) {
      const detail = Array.isArray(data.detail)
        ? data.detail.map((item) => item.msg || String(item)).join(" ")
        : data.detail;
      throw new Error(detail || "So'rovda xatolik yuz berdi.");
    }
    return resolveBackendMedia(data);
  }

  // Upload large media with real byte progress and a bounded timeout.
  async function apiUpload(path, formData, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", backendUrl(path), true);
      if (state.token) xhr.setRequestHeader("Authorization", "Bearer " + state.token);
      // Leave enough time for a 10-minute video plus server-side normalization.
      xhr.timeout = 1200000;
      xhr.upload.addEventListener("progress", (event) => {
        if (event.lengthComputable && typeof onProgress === "function") onProgress(Math.min(100, Math.round(event.loaded / event.total * 100)));
      });
      xhr.addEventListener("load", () => {
        let data = {}; try { data = JSON.parse(xhr.responseText || "{}"); } catch (_) {}
        if (xhr.status < 200 || xhr.status >= 300) {
          const detail = Array.isArray(data.detail) ? data.detail.map((item) => item.msg || String(item)).join(" ") : data.detail;
          reject(new Error(detail || "Yuklashda xatolik (HTTP " + xhr.status + ").")); return;
        }
        resolve(resolveBackendMedia(data));
      });
      xhr.addEventListener("error", () => reject(new Error("Tarmoqqa ulanib bo‘lmadi. Internetni tekshirib qayta urinib ko‘ring.")));
      xhr.addEventListener("timeout", () => reject(new Error("Yuklash vaqti tugadi. Videoni kichikroq qilib qayta urinib ko‘ring.")));
      xhr.addEventListener("abort", () => reject(new Error("Yuklash bekor qilindi.")));
      xhr.send(formData);
    });
  }

  function showAuth() {
    $("#app-view")?.classList.add("hidden");
    $("#auth-view")?.classList.remove("hidden");
    disconnectWs();
  }

  function showTelegramLinkStep(startLink, message) {
    const box = $("#telegram-link-box");
    const text = $("#telegram-link-text");
    const anchor = $("#telegram-bot-link");
    if (box) box.classList.remove("hidden");
    if (text) {
      text.textContent =
        message || "OTP kod olish uchun Telegram botda Start bosing, keyin 6 xonali kodni kiriting.";
    }
    if (anchor && startLink) {
      anchor.href = safeUrl(startLink) || "#";
    }
    $("#telegram-otp-form")?.classList.remove("hidden");
  }

  async function requestTelegramOtp(email, phone) {
    const normalizedEmail = String(email || "").trim().toLowerCase();
    const normalizedPhone = normalizePhone(phone);
    const payload = { email: normalizedEmail, phone: normalizedPhone };

    const data = await api("/api/auth/telegram/request-otp", {
      method: "POST",
      body: payload,
    });

    state.authEmail = normalizedEmail;
    state.authPhone = normalizedPhone;

    if (data?.status === "link_telegram") {
      showTelegramLinkStep(data.start_link, data.message);
      showToast("Telegram botda Start bosing va kodni kiriting.", "info");
      return data;
    }

    $("#telegram-link-box")?.classList.add("hidden");
    $("#telegram-otp-form")?.classList.remove("hidden");
    $("#login-otp-input")?.focus();
    showToast(data?.message || "Telegram’ga 6 xonali kod yuborildi!", "check");
    return data;
  }

  async function verifyTelegramOtp(phone, code) {
    const normalizedPhone = normalizePhone(phone || state.authPhone);
    const cleanCode = String(code || "").trim();
    const data = await api("/api/auth/telegram/verify-otp", {
      method: "POST",
      body: { phone: normalizedPhone, code: cleanCode },
    });
    if (!data?.token || !data?.user) {
      throw new Error("Kod noto'g'ri yoki muddati o'tgan.");
    }
    state.token = data.token;
    state.user = data.user;
    localStorage.setItem("pixgram_token", data.token);
    $("#telegram-link-box")?.classList.add("hidden");
    $("#telegram-otp-form")?.classList.add("hidden");
    showToast(`Xush kelibsiz, @${data.user.username}!`, "logout");
    showApp();
  }

  function showApp() {
    // Reveal the authenticated shell first. A failure in any secondary widget
    // must never leave the user stuck on the login form.
    const authView = $("#auth-view");
    const appView = $("#app-view");
    authView?.classList.add("hidden");
    appView?.classList.remove("hidden");
    try { syncMyAvatars(); } catch (error) { console.error("[Kadiragram] Avatar sync failed:", error); }
    try { updateNotifBadge(); } catch (error) { console.error("[Kadiragram] Notification badge failed:", error); }
    try { updateMessagesBadge(); } catch (error) { console.error("[Kadiragram] Message badge failed:", error); }
    try { loadChatConversations(); } catch (error) { console.error("[Kadiragram] Chat list failed:", error); }
    try { connectWs(); } catch (error) { console.error("[Kadiragram] WebSocket startup failed:", error); }
    const params = new URLSearchParams(location.search);
    const sharedProfile = params.get("profile");
    const sharedPostId = Number(params.get("post"));
    const sharedReelId = Number(params.get("reel"));
    try {
      if (sharedReelId) navigate("reels", sharedReelId);
      else navigate(sharedProfile ? "profile" : "home", sharedProfile);
    } catch (error) {
      console.error("[Kadiragram] Initial page navigation failed:", error);
      // Always provide a usable home screen even if a page-specific loader fails.
      $$(".page-view").forEach((el) => el.classList.add("hidden"));
      $("#view-home")?.classList.remove("hidden");
      $("#app-view")?.classList.remove("hidden");
    }
    if (sharedPostId) setTimeout(() => { try { openPostModal(sharedPostId); } catch (error) { console.error(error); } }, 300);
  }

  // Login credentials were already verified by POST /api/auth/login.
  // Open the account immediately; /api/auth/me refreshes profile data in the background
  // and a temporary network/API failure must never throw the user back to the login screen.
  window.addEventListener("kadiragram:login", (event) => {
    const data = event.detail || {};
    const finish = (result) => {
      try { data.onResult?.(result); } catch (_) {}
    };
    if (!data.token || !data.user) {
      finish({ ok: false, message: "Serverdan kirish ma'lumotlari to'liq kelmadi." });
      return;
    }
    state.token = data.token;
    state.user = data.user;
    try {
      localStorage.setItem("pixgram_token", data.token);
      localStorage.setItem("pixgram_user", JSON.stringify(data.user));
    } catch (error) {
      console.warn("[Kadiragram] Session storage unavailable:", error);
    }
    try {
      showApp();
      // Guarantee the authenticated shell is visible even if a page module
      // throws while initializing its first view.
      $("#auth-view")?.classList.add("hidden");
      $("#app-view")?.classList.remove("hidden");
      if ($("#view-home")) $("#view-home").classList.remove("hidden");
      finish({ ok: true });
    } catch (error) {
      console.error("[Kadiragram] Could not initialize home after login:", error);
      $("#auth-view")?.classList.add("hidden");
      $("#app-view")?.classList.remove("hidden");
      $("#view-home")?.classList.remove("hidden");
      finish({ ok: true });
    }
    api("/api/auth/me").then((session) => {
      if (session?.user?.id) {
        state.user = session.user;
        state.unreadNotifs = session.unread_notifications || 0;
        state.onlineIds = new Set((session.online_user_ids || []).map(Number));
        try { localStorage.setItem("pixgram_user", JSON.stringify(session.user)); } catch (_) {}
        syncMyAvatars();
      }
    }).catch((error) => {
      console.warn("[Kadiragram] Background session refresh failed; keeping signed-in session:", error);
    });
  });

  function syncMyAvatars() {
    if (!state.user) return;
    const url = avatarUrl(state.user);
    ["#sidebar-avatar", "#bottom-avatar", "#create-author-avatar", "#edit-avatar-preview"].forEach((id) => {
      const img = $(id);
      if (img) img.src = url;
    });
    const authorName = $("#create-author-name");
    if (authorName) authorName.textContent = `@${state.user.username}`;
    renderRailMe();
  }

  function updateNotifBadge() {
    const count = state.unreadNotifs || 0;
    const sb = $("#sidebar-notif-badge");
    const settingsCount = $("#settings-notif-count");
    if (sb) {
      sb.textContent = count > 99 ? "99+" : String(count);
      sb.classList.toggle("hidden", count === 0);
    }
    ["#mobile-notif-badge", "#mobile-profile-notif-badge"].forEach((selector) => {
      const badge = $(selector);
      if (!badge) return;
      badge.textContent = count > 99 ? "99+" : String(count);
      badge.classList.toggle("hidden", count === 0);
    });
    if (settingsCount) {
      settingsCount.textContent = count > 99 ? "99+" : String(count);
      settingsCount.classList.toggle("hidden", count === 0);
    }
  }

  function updateMessagesBadge() {
    const count = state.unreadMessageSenders || 0;
    const label = count > 99 ? "99+" : String(count);
    ["#sidebar-message-badge", "#mobile-message-badge", "#mobile-profile-message-badge"].forEach((selector) => {
      const badge = $(selector);
      if (!badge) return;
      badge.textContent = label;
      badge.classList.toggle("hidden", count === 0);
    });
  }

  function updatePrivacySetting() {
    const isPrivate = Boolean(state.user?.is_private);
    const toggle = $("#privacy-toggle");
    if (toggle) toggle.setAttribute("aria-pressed", String(isPrivate));
    const status = $("#privacy-toggle-status");
    if (status) status.textContent = isPrivate ? "Yopiq" : "Ochiq";
    $("#follow-requests-section")?.classList.toggle("hidden", !isPrivate || !state.followRequests.length);
  }

  async function loadFollowRequests() {
    const section = $("#follow-requests-section");
    const list = $("#follow-requests-list");
    if (!section || !list || !state.user?.is_private) {
      section?.classList.add("hidden");
      return;
    }
    try {
      const data = await api("/api/follow-requests");
      state.followRequests = data.requests || [];
      list.innerHTML = state.followRequests.length
        ? state.followRequests.map((request) => `
            <div class="follow-request-row">
              <img class="avatar sm" src="${esc(avatarUrl(request))}" alt="" />
              <span class="follow-request-user">${esc(request.username)}${verifiedHtml(request.is_verified)}</span>
              <span class="follow-request-actions">
                <button type="button" class="btn btn-primary btn-sm" data-action="accept-follow-request" data-request-id="${request.id}">Qabul qilish</button>
                <button type="button" class="btn btn-secondary btn-sm" data-action="reject-follow-request" data-request-id="${request.id}">Rad etish</button>
              </span>
            </div>
          `).join("")
        : `<p class="settings-muted">Hozircha so'rov yo'q.</p>`;
      updatePrivacySetting();
    } catch (err) {
      list.textContent = err.message;
      section.classList.remove("hidden");
    }
  }


  async function loadMyActivity(kind) {
    const list = $("#settings-activity-list");
    const title = $("#settings-activity-title");
    if (!list || !title) return;
    const isLikes = kind === "likes";
    title.textContent = isLikes ? "Like bosganlar" : "Komment yozganlar";
    list.innerHTML = '<p class="settings-muted">Yuklanmoqda...</p>';
    try {
      const data = await api(`/api/users/me/activity?kind=${encodeURIComponent(kind)}`);
      const items = data.items || [];
      list.innerHTML = items.length ? items.map((item) => {
        const isReel = item.content_kind === "reel";
        const media = esc(item.media_url || "");
        const detail = isLikes
          ? (isReel ? "Reelga like bosgansiz" : "Postga like bosgansiz")
          : (item.activity_text || "");
        return `
          <button type="button" class="follow-request-row settings-nav-btn" data-action="open-activity-content" data-content-kind="${isReel ? "reel" : "post"}" data-content-id="${Number(item.content_id)}">
            <img class="avatar sm" src="${media}" alt="" />
            <span class="follow-request-user">
              <strong data-user-content>@${esc(item.owner_username || "")}</strong>
              <small${isLikes ? "" : ' class="activity-user-content"'}>${esc(detail)}</small>
              <small>${esc(timeAgo(item.activity_at))}</small>
            </span>
          </button>
        `;
      }).join("") : '<p class="settings-muted">Hozircha bu yerda ma’lumot yo‘q.</p>';
    } catch (err) {
      list.innerHTML = `<p class="settings-muted">${esc(err.message)}</p>`;
    }
  }

  function openMyActivity(kind) {
    $("#settings-main-card")?.classList.add("hidden");
    $("#settings-activity-panel")?.classList.remove("hidden");
    loadMyActivity(kind);
  }

  function closeMyActivity() {
    $("#settings-activity-panel")?.classList.add("hidden");
    $("#settings-main-card")?.classList.remove("hidden");
  }

  function openSettingsPage() {
    $("#settings-username").textContent = state.user?.username ? `@${state.user.username}` : "";
    $("#settings-email").textContent = state.user?.email || "";
    state.settingsReturnUsername = state.activeProfileUsername || state.user?.username;
    updatePrivacySetting();
    navigate("settings");
    loadFollowRequests();
    loadLinkedAccounts();
  }

  async function loadLinkedAccounts() {
    const list = $("#linked-accounts-list");
    if (!list) return;
    list.innerHTML = `<p class="settings-muted">Akkauntlar yuklanmoqda...</p>`;
    try {
      const data = await api("/api/auth/accounts");
      const accounts = data.accounts || [];
      list.innerHTML = accounts.length
        ? accounts.map((account) => `
            <div class="linked-account-row">
              <span class="linked-account-info">
                <strong data-user-content>@${esc(account.username)}${verifiedHtml(account.is_verified)}</strong>
                <small>${esc(account.email)}</small>
              </span>
              <span class="linked-account-actions">
                <button type="button" class="btn btn-primary btn-sm" data-action="switch-linked-account" data-account-id="${account.id}">O'tish</button>
                <button type="button" class="btn btn-secondary btn-sm" data-action="unlink-account" data-account-id="${account.id}">Uzish</button>
              </span>
            </div>
          `).join("")
        : `<p class="settings-muted">Hali boshqa akkaunt ulanmagan.</p>`;
    } catch (err) {
      list.innerHTML = `<p class="form-error">${esc(err.message)}</p>`;
    }
  }

  async function switchLinkedAccount(accountId, button) {
    button.disabled = true;
    try {
      const data = await api(`/api/auth/accounts/${accountId}/switch`, { method: "POST" });
      state.token = data.token;
      localStorage.setItem("pixgram_token", data.token);
      window.location.reload();
    } catch (err) {
      button.disabled = false;
      showToast(err.message, "alert");
    }
  }

  async function unlinkAccount(accountId) {
    if (!confirm("Bu akkaunt bilan bog'lanishni uzmoqchimisiz?")) return;
    try {
      await api(`/api/auth/accounts/${accountId}`, { method: "DELETE" });
      await loadLinkedAccounts();
      showToast("Akkaunt bog'lanishi uzildi", "check");
    } catch (err) {
      showToast(err.message, "alert");
    }
  }

  async function toggleAccountPrivacy() {
    const isPrivate = !Boolean(state.user?.is_private);
    const toggle = $("#privacy-toggle");
    if (toggle) toggle.disabled = true;
    try {
      const result = await api(`/api/users/me/privacy?is_private=${isPrivate}`, { method: "PUT" });
      state.user = { ...state.user, ...result.user };
      state.followRequests = [];
      updatePrivacySetting();
      await loadFollowRequests();
      if (state.currentView === "profile") loadProfile(state.user.username);
      showToast(isPrivate ? "Akkauntingiz yopiq qilindi" : "Akkauntingiz ochiq qilindi", "lock");
    } catch (err) {
      showToast(err.message, "alert");
    } finally {
      if (toggle) toggle.disabled = false;
    }
  }

  async function respondToFollowRequest(requestId, accept) {
    try {
      await api(`/api/follow-requests/${requestId}${accept ? "/accept" : ""}`, {
        method: accept ? "POST" : "DELETE",
      });
      showToast(accept ? "Obuna so'rovi qabul qilindi" : "Obuna so'rovi rad etildi", accept ? "check" : "info");
      await loadFollowRequests();
      if (state.currentView === "profile" && state.activeProfileUsername === state.user?.username) {
        loadProfile(state.user.username);
      }
    } catch (err) {
      showToast(err.message, "alert");
    }
  }

  function logout(silent = false) {
    stopReelPlayback();
    state.token = "";
    state.user = null;
    state.posts = [];
    state.reels = [];
    state.viewedReelIds.clear();
    state.storyGroups = [];
    state.suggested = [];
    state.onlineIds.clear();
    state.followRequests = [];
    state.chatConversations = [];
    state.activeChatUserId = null;
    state.activeChatUser = null;
    state.activeReelCommentId = null;
    state.activePostId = null;
    state.unreadNotifs = 0;
    state.unreadMessageSenders = 0;
    updateNotifBadge();
    updateMessagesBadge();
    localStorage.removeItem("pixgram_token");
      localStorage.removeItem("pixgram_user");
    closeAllDrawers();
    $$(".modal-backdrop").forEach((m) => m.classList.add("hidden"));
    closeStoryViewer();
    showAuth();
    if (!silent) showToast("Tizimdan chiqdingiz.", "logout");
  }

  function connectWs() {
    disconnectWs();
    if (!state.token) return;
    const apiUrl = new URL(API_BASE_URL);
    const proto = apiUrl.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${apiUrl.host}/ws?token=${encodeURIComponent(state.token)}`);
    state.ws = ws;

    ws.onopen = () => {
      $("#live-status-pill")?.classList.add("connected");
      state.wsPingTimer = setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) ws.send("ping");
      }, 25000);
    };

    ws.onmessage = (event) => {
      try {
        const msg = resolveBackendMedia(JSON.parse(event.data));
        handleWsEvent(msg);
      } catch (_) {}
    };

    ws.onclose = () => {
      $("#live-status-pill")?.classList.remove("connected");
      if (state.wsPingTimer) {
        clearInterval(state.wsPingTimer);
        state.wsPingTimer = null;
      }
      if (state.token) {
        state.wsReconnectTimer = setTimeout(connectWs, 3500);
      }
    };
  }

  function disconnectWs() {
    if (state.wsReconnectTimer) {
      clearTimeout(state.wsReconnectTimer);
      state.wsReconnectTimer = null;
    }
    if (state.wsPingTimer) {
      clearInterval(state.wsPingTimer);
      state.wsPingTimer = null;
    }
    if (state.ws) {
      state.ws.onclose = null;
      state.ws.close();
      state.ws = null;
    }
    $("#live-status-pill")?.classList.remove("connected");
  }

  const CALL_ICE_SERVERS = [{ urls: "stun:stun.l.google.com:19302" }];
  let callIceConfigPromise = null;
  let callTurnEnabled = false;
  function normalizeCallIceServers(input) {
    if (!Array.isArray(input)) return CALL_ICE_SERVERS;
    const normalized = input.map((server) => {
      if (!server || typeof server !== "object") return null;
      const rawUrls = Array.isArray(server.urls) ? server.urls : [server.urls];
      const urls = rawUrls
        .flatMap((value) => typeof value === "string" ? value.split(",") : [])
        .map((value) => value.trim())
        .filter((value) => /^(stun|stuns|turn|turns):/i.test(value) && !/\\s/.test(value));
      if (!urls.length) return null;
      const item = { urls: urls.length === 1 ? urls[0] : urls };
      if (urls.some((url) => /^turns?:/i.test(url))) {
        if (typeof server.username === "string" && server.username.trim()) item.username = server.username.trim();
        if (typeof server.credential === "string" && server.credential.trim()) item.credential = server.credential.trim();
      }
      return item;
    }).filter(Boolean);
    return normalized.length ? normalized : CALL_ICE_SERVERS;
  }
  async function getCallIceServers() {
    if (!callIceConfigPromise) {
      callIceConfigPromise = api("/api/call-config").then((config) => {
        const servers = normalizeCallIceServers(config?.ice_servers);
        callTurnEnabled = Boolean(config?.turn_enabled) &&
          servers.some((server) => (Array.isArray(server.urls) ? server.urls : [server.urls])
            .some((url) => /^(turn|turns):/i.test(url)));
        if (!callTurnEnabled) console.warn("[Kadiragram] TURN sozlamalari yaroqli ICE URL bermadi; STUN zaxirasi ishlatiladi.");
        return servers;
      }).catch((error) => {
        callIceConfigPromise = null;
        console.warn("[Kadiragram] ICE config unavailable; STUN fallback:", error);
        callTurnEnabled = false;
        return CALL_ICE_SERVERS;
      });
    }
    return callIceConfigPromise;
  }
  let callToneContext = null;
  let callToneTimer = null;

  function stopCallTone() {
    if (callToneTimer) window.clearInterval(callToneTimer);
    callToneTimer = null;
    if (callToneContext) { try { callToneContext.close(); } catch (_) {} }
    callToneContext = null;
    try { window.speechSynthesis?.cancel(); } catch (_) {}
  }

  function startCallTone(kind = "incoming") {
    stopCallTone();
    if (kind === "incoming" && window.speechSynthesis && window.SpeechSynthesisUtterance) {
      try {
        const announcement = new SpeechSynthesisUtterance("Sizga Kadiragram orqali qo‘ng‘iroq qilishyapti");
        announcement.lang = document.documentElement.lang || navigator.language || "uz-UZ";
        announcement.rate = 0.92;
        announcement.pitch = 1;
        window.speechSynthesis.speak(announcement);
      } catch (_) {}
    }
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) return;
    try {
      callToneContext = new AudioContextClass();
      const ctx = callToneContext;
      const playBurst = () => {
        if (!callToneContext || ctx.state === "closed") return;
        const now = ctx.currentTime;
        // A repeating two-pulse telephone-style ring for incoming calls.
        const pulseTimes = kind === "incoming" ? [0, 0.34] : [0];
        pulseTimes.forEach((offset) => {
          const gain = ctx.createGain();
          gain.gain.setValueAtTime(0.0001, now + offset);
          gain.gain.exponentialRampToValueAtTime(0.16, now + offset + 0.025);
          gain.gain.setValueAtTime(0.16, now + offset + 0.20);
          gain.gain.exponentialRampToValueAtTime(0.0001, now + offset + 0.25);
          gain.connect(ctx.destination);
          [kind === "outgoing" ? 440 : 440, kind === "outgoing" ? 480 : 480].forEach((frequency) => {
            const oscillator = ctx.createOscillator();
            oscillator.type = "sine";
            oscillator.frequency.value = frequency;
            oscillator.connect(gain);
            oscillator.start(now + offset);
            oscillator.stop(now + offset + 0.26);
          });
        });
      };
      ctx.resume().then(() => {
        playBurst();
        callToneTimer = window.setInterval(playBurst, kind === "outgoing" ? 3000 : 2200);
      }).catch(() => {});
    } catch (error) { console.warn("[Kadiragram] Call tone unavailable:", error); }
  }

  function plainSessionDescription(description) {
    return description ? { type: description.type, sdp: description.sdp } : null;
  }

  function sendCallSignal(signal) {
    const call = state.activeCall;
    if (!call || !state.ws || state.ws.readyState !== WebSocket.OPEN) return false;
    state.ws.send(JSON.stringify({
      type: "call_signal",
      to_user_id: call.peerId,
      call_id: call.id,
      signal,
    }));
    return true;
  }

  function showCallOverlay() {
    const overlay = $("#call-overlay");
    if (!overlay) return;
    overlay.classList.remove("hidden");
    overlay.setAttribute("aria-hidden", "false");
    document.body.classList.add("call-open");
    const call = state.activeCall;
    $("#call-peer-name").textContent = call?.peerName || "Kadiragram foydalanuvchisi";
    $("#call-mode-label").textContent = call?.mode === "video" ? "Videoqo‘ng‘iroq" : "Ovozli qo‘ng‘iroq";
    $("#call-status").textContent = call?.incoming ? "Kiruvchi qo‘ng‘iroq…" : "Ulanmoqda…";
    $("#call-accept-btn").classList.toggle("hidden", !call?.incoming);
    $("#call-reject-btn").classList.toggle("hidden", !call?.incoming);
    $("#call-end-btn").classList.toggle("hidden", Boolean(call?.incoming));
    $("#call-toggle-camera-btn").classList.toggle("hidden", call?.mode !== "video" || Boolean(call?.incoming));
    $("#call-mute-btn").classList.toggle("hidden", Boolean(call?.incoming));
    $("#call-local-video").classList.toggle("hidden", call?.mode !== "video");
    $("#call-remote-video").classList.toggle("hidden", call?.mode !== "video");
    $("#call-remote-audio").classList.toggle("hidden", call?.mode === "video");
  }

  function updateCallStatus(message) {
    const status = $("#call-status");
    if (status) status.textContent = message;
  }

  async function createCallPeerConnection(call) {
    const iceServers = await getCallIceServers();
    const pc = new RTCPeerConnection({
      iceServers,
      iceCandidatePoolSize: 10,
      bundlePolicy: "max-bundle",
      rtcpMuxPolicy: "require",
    });
    call.pc = pc;
    pc.onicecandidate = (event) => {
      if (event.candidate && state.activeCall === call) {
        const candidateSignal = { kind: "ice", candidate: event.candidate.toJSON() };
        // Queue initial candidates until the offer has reached the remote peer.
        if (call.isInitiator && !call.offerSent) call.localIceQueue.push(candidateSignal);
        else sendCallSignal(candidateSignal);
      }
    };
    pc.ontrack = (event) => {
      if (state.activeCall !== call) return;
      if (!call.connectedAt) call.connectedAt = Date.now();
      if (!call.remoteStream) call.remoteStream = new MediaStream();
      if (!call.remoteStream.getTracks().some((track) => track.id === event.track.id)) {
        call.remoteStream.addTrack(event.track);
      }
      const remoteVideo = $("#call-remote-video");
      const remoteAudio = $("#call-remote-audio");
      if (remoteVideo) remoteVideo.srcObject = call.remoteStream;
      if (remoteAudio) remoteAudio.srcObject = call.remoteStream;
      remoteVideo?.play?.().catch(() => {});
      remoteAudio?.play?.().catch(() => {});
      updateCallStatus("Ulandi");
    };
    pc.onconnectionstatechange = () => {
      if (state.activeCall !== call) return;
      if (pc.connectionState === "connected") {
        if (!call.connectedAt) call.connectedAt = Date.now();
        updateCallStatus("Ulandi");
      }
      if (pc.connectionState === "failed") {
        updateCallStatus(callTurnEnabled
          ? "Tarmoq ulanishi muvaffaqiyatsiz. Qayta qo‘ng‘iroq qiling."
          : "Tarmoq to‘g‘ridan-to‘g‘ri ulanishga ruxsat bermadi. TURN server sozlanishi kerak.");
      }
      if (pc.connectionState === "disconnected") updateCallStatus("Aloqa uzildi, qayta ulanmoqda…");
    };
    return pc;
  }

  async function waitForCallSocket(timeoutMs = 8000) {
    const ws = state.ws;
    if (ws?.readyState === WebSocket.OPEN) return true;
    if (!ws || ws.readyState !== WebSocket.CONNECTING) return false;
    return new Promise((resolve) => {
      let settled = false;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        window.clearTimeout(timer);
        ws.removeEventListener("open", onOpen);
        ws.removeEventListener("close", onClose);
        ws.removeEventListener("error", onError);
        resolve(value && state.ws === ws && ws.readyState === WebSocket.OPEN);
      };
      const onOpen = () => finish(true);
      const onClose = () => finish(false);
      const onError = () => finish(false);
      const timer = window.setTimeout(() => finish(false), timeoutMs);
      ws.addEventListener("open", onOpen, { once: true });
      ws.addEventListener("close", onClose, { once: true });
      ws.addEventListener("error", onError, { once: true });
    });
  }

  async function startCall(mode) {
    const peerId = Number(state.activeChatUserId);
    if (!Number.isInteger(peerId) || peerId <= 0 || peerId === Number(state.user?.id)) {
      showToast("Avval suhbatni oching.", "alert");
      return;
    }
    if (state.activeCall) {
      showToast("Avval joriy qo‘ng‘iroqni yakunlang.", "info");
      return;
    }
    let socketReady = await waitForCallSocket(2500);
    if (!socketReady && state.token) {
      // Re-open the authenticated signaling socket instead of failing immediately
      // when the chat socket was still reconnecting or had gone stale.
      try { connectWs(); } catch (error) {
        console.warn("[Kadiragram] WebSocket reconnect failed:", error);
      }
      socketReady = await waitForCallSocket(12000);
    }
    if (!socketReady) {
      showToast("Server bilan aloqa yo‘q. Internetni tekshirib, chatni qayta oching.", "alert");
      return;
    }
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      showToast("Qo‘ng‘iroq uchun sayt HTTPS orqali ochilishi va brauzerda mikrofon/kamera ruxsati mavjud bo‘lishi kerak.", "alert");
      return;
    }
    const call = {
      id: (crypto.randomUUID?.() || `call-${Date.now()}-${Math.random().toString(36).slice(2)}`),
      peerId,
      peerName: state.activeChatUser?.username ? `@${state.activeChatUser.username}` : "Foydalanuvchi",
      mode: mode === "video" ? "video" : "audio",
      incoming: false,
      pc: null,
      localStream: null,
      remoteStream: null,
      pendingOffer: null,
      pendingIce: [],
      muted: false,
      cameraOff: false,
      isInitiator: true,
      offerSent: false,
      localIceQueue: [],
    };
    state.activeCall = call;
    showCallOverlay();
    updateCallStatus("Mikrofon va kamera ruxsati kutilmoqda…");
    try {
      if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
        throw new Error("Qo‘ng‘iroq uchun sayt HTTPS orqali ochilishi va brauzerda mikrofon/kamera mavjud bo‘lishi kerak.");
      }
      // Request the microphone first so a missing/blocked camera does not
      // prevent an otherwise valid voice call from being accepted.
      if (call.mode === "video") {
        try {
          call.localStream = await navigator.mediaDevices.getUserMedia({
            audio: true,
            video: { facingMode: { ideal: "user" }, width: { ideal: 1280 }, height: { ideal: 720 } },
          });
        } catch (videoError) {
          console.warn("[Kadiragram] Video permission/device unavailable; retrying as audio:", videoError);
          try {
            call.localStream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
            call.mode = "audio";
            updateCallStatus("Kamera mavjud emas yoki ruxsat berilmadi. Ovozli qo‘ng‘iroq davom etmoqda…");
          } catch (audioError) {
            throw audioError;
          }
        }
      } else {
        call.localStream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
      }
      if (state.activeCall !== call) {
        call.localStream.getTracks().forEach((track) => track.stop());
        return;
      }
      const localVideo = $("#call-local-video");
      if (localVideo) {
        localVideo.srcObject = call.localStream;
        localVideo.muted = true;
        localVideo.play().catch(() => {});
      }
      const pc = await createCallPeerConnection(call);
      call.localStream.getTracks().forEach((track) => pc.addTrack(track, call.localStream));
      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      if (!sendCallSignal({ kind: "offer", sdp: plainSessionDescription(pc.localDescription) })) {
        throw new Error("Qo‘ng‘iroq signalini yuborib bo‘lmadi.");
      }
      call.offerSent = true;
      for (const queuedCandidate of call.localIceQueue.splice(0)) sendCallSignal(queuedCandidate);
      call.historyCreatePromise = createCallHistoryMessage(call);
      updateCallStatus("Chaqirilmoqda…");
      startCallTone("outgoing");
    } catch (error) {
      console.error("[Kadiragram] Call start failed:", error);
      showToast(error?.message || "Qo‘ng‘iroqni boshlash imkoni bo‘lmadi. Mikrofon/kamera ruxsatini tekshiring.", "alert");
      finishCall(false);
    }
  }

  async function acceptIncomingCall() {
    const call = state.activeCall;
    if (!call?.incoming || !call.pendingOffer || call.accepting) return;
    call.accepting = true;
    stopCallTone();
    try {
      updateCallStatus("Mikrofon va kamera ruxsati kutilmoqda…");
      if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
        throw new Error("Qo‘ng‘iroq uchun Kadiragram HTTPS orqali ochilishi va mikrofon ruxsati yoqilgan bo‘lishi kerak.");
      }

      // A camera denial or missing camera must not prevent a video call from
      // connecting as voice. The original offer is retained; createAnswer()
      // will reject the unavailable video media section while accepting audio.
      if (call.mode === "video") {
        try {
          call.localStream = await navigator.mediaDevices.getUserMedia({
            audio: true,
            video: { facingMode: "user" },
          });
        } catch (videoError) {
          console.warn("[Kadiragram] Video permission/device unavailable; retrying as voice:", videoError);
          call.localStream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
          call.mode = "audio";
          $("#call-mode-label").textContent = "Ovozli qo‘ng‘iroq";
          $("#call-local-video").classList.add("hidden");
          $("#call-remote-video").classList.add("hidden");
          $("#call-remote-audio").classList.remove("hidden");
          updateCallStatus("Kamera ishlamadi — ovozli qo‘ng‘iroq orqali ulanmoqda…");
        }
      } else {
        call.localStream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
      }

      if (state.activeCall !== call) {
        call.localStream.getTracks().forEach((track) => track.stop());
        return;
      }
      const localVideo = $("#call-local-video");
      if (localVideo && call.mode === "video") {
        localVideo.srcObject = call.localStream;
        localVideo.muted = true;
        localVideo.play().catch(() => {});
      }

      const pc = await createCallPeerConnection(call);
      call.localStream.getTracks().forEach((track) => pc.addTrack(track, call.localStream));
      await pc.setRemoteDescription(new RTCSessionDescription(call.pendingOffer));
      for (const candidate of call.pendingIce.splice(0)) {
        try { await pc.addIceCandidate(new RTCIceCandidate(candidate)); } catch (iceError) {
          console.warn("[Kadiragram] Skipped an early ICE candidate:", iceError);
        }
      }
      const answer = await pc.createAnswer();
      await pc.setLocalDescription(answer);
      if (!sendCallSignal({ kind: "answer", sdp: plainSessionDescription(pc.localDescription) })) {
        throw new Error("Javob signalini yuborib bo‘lmadi. Chat serveriga ulanishni tekshiring.");
      }

      call.incoming = false;
      call.accepting = false;
      $("#call-accept-btn").classList.add("hidden");
      $("#call-reject-btn").classList.add("hidden");
      $("#call-end-btn").classList.remove("hidden");
      $("#call-mute-btn").classList.remove("hidden");
      $("#call-toggle-camera-btn").classList.toggle("hidden", call.mode !== "video");
      updateCallStatus(call.mode === "audio" ? "Ovozli qo‘ng‘iroq ulanmoqda…" : "Videoqo‘ng‘iroq ulanmoqda…");
    } catch (error) {
      console.error("[Kadiragram] Accept call failed:", error);
      const name = String(error?.name || "");
      let message = error?.message || "Qo‘ng‘iroqqa ulanib bo‘lmadi.";
      if (name === "NotAllowedError" || name === "PermissionDeniedError" || name === "SecurityError") {
        message = "Mikrofonga ruxsat berilmadi. Telefon/kompyuter brauzerida sayt ruxsatlaridan Mikrofon → Разрешить ni yoqing va qayta urinib ko‘ring.";
      } else if (name === "NotFoundError" || name === "DevicesNotFoundError") {
        message = "Mikrofon topilmadi. Qurilmada mikrofon borligini tekshiring.";
      } else if (name === "NotReadableError" || name === "TrackStartError") {
        message = "Mikrofon boshqa dasturda band. Uni ishlatayotgan dasturni yoping va qayta urinib ko‘ring.";
      } else if (name === "OverconstrainedError") {
        message = "Kamera yoki mikrofon qurilmaga mos kelmadi. Qayta urinib ko‘ring.";
      }
      showToast(message, "alert");
      const diagnostic = [name || "Error", error?.message || message]
        .join(": ").replace(/\s+/g, " ").slice(0, 180);
      finishCall(true, "reject", "accept_failed: " + diagnostic);
    }
  }

  function handleIncomingCallSignal(message) {
    const signal = message.signal || {};
    const kind = signal.kind;
    const fromId = Number(message.from_user_id);
    if (!fromId || fromId === Number(state.user?.id) || !message.call_id) return;

    if (kind === "offer") {
      if (state.activeCall) {
        state.ws?.readyState === WebSocket.OPEN && state.ws.send(JSON.stringify({
          type: "call_signal",
          to_user_id: fromId,
          call_id: message.call_id,
          signal: { kind: "busy" },
        }));
        return;
      }
      state.activeCall = {
        id: String(message.call_id),
        peerId: fromId,
        peerName: message.from_username ? `@${message.from_username}` : "Kadiragram foydalanuvchisi",
        mode: signal.sdp?.sdp?.includes("m=video") ? "video" : "audio",
        incoming: true,
        pc: null,
        localStream: null,
        remoteStream: null,
        pendingOffer: signal.sdp,
        pendingIce: [],
        muted: false,
        cameraOff: false,
        isInitiator: false,
        offerSent: false,
        localIceQueue: [],
      };
      showCallOverlay();
      updateCallStatus("Kiruvchi qo‘ng‘iroq…");
      startCallTone("incoming");
      return;
    }

    const call = state.activeCall;
    if (!call || call.id !== String(message.call_id) || call.peerId !== fromId) return;
    if (kind === "answer" && call.pc) {
      stopCallTone();
      call.pc.setRemoteDescription(new RTCSessionDescription(signal.sdp)).then(async () => {
        for (const candidate of call.pendingIce.splice(0)) {
          try { await call.pc.addIceCandidate(new RTCIceCandidate(candidate)); } catch (_) {}
        }
        updateCallStatus("Ulanmoqda…");
      }).catch((error) => {
        console.error("[Kadiragram] Call answer failed:", error);
        showToast("Qo‘ng‘iroq javobini qabul qilib bo‘lmadi.", "alert");
        finishCall(false);
      });
    } else if (kind === "ice" && signal.candidate) {
      if (call.pc?.remoteDescription) {
        call.pc.addIceCandidate(new RTCIceCandidate(signal.candidate)).catch(() => {});
      } else {
        call.pendingIce.push(signal.candidate);
      }
    } else if (kind === "reject") {
      const reason = String(signal.reason || "");
      if (reason.startsWith("accept_failed:")) {
        showToast("Qabul qiluvchi qurilmadagi xatolik: " + reason.slice("accept_failed:".length), "alert");
      } else {
        showToast("Foydalanuvchi qo‘ng‘iroqni rad etdi.", "info");
      }
      finishCall(false);
    } else if (kind === "busy") {
      showToast("Foydalanuvchi hozir boshqa qo‘ng‘iroqda.", "info");
      finishCall(false);
    } else if (kind === "end") {
      showToast("Qo‘ng‘iroq yakunlandi.", "info");
      finishCall(false);
    }
  }

  function callHistoryBody(call, status) {
    const durationSeconds = call.connectedAt
      ? Math.max(0, Math.floor((Date.now() - call.connectedAt) / 1000))
      : 0;
    return `__KADIRAGRAM_CALL__:${JSON.stringify({
      id: String(call.id || ""),
      mode: call.mode === "video" ? "video" : "audio",
      duration_seconds: durationSeconds,
      status: status || (durationSeconds > 0 ? "ended" : "missed"),
    })}`;
  }

  async function createCallHistoryMessage(call) {
    if (!call || !call.isInitiator || call.historyMessageId || !call.offerSent || !call.peerId || !state.token) return;
    try {
      const result = await api(`/api/messages/${Number(call.peerId)}`, {
        method: "POST",
        body: { body: callHistoryBody(call, "calling") },
      });
      call.historyMessageId = Number(result.message?.id) || null;
      if (Number(state.activeChatUserId) === Number(call.peerId) && result.message) {
        appendChatMessage(result.message);
      }
      loadChatConversations();
    } catch (error) {
      console.warn("[Kadiragram] Incoming call message could not be sent:", error);
    }
  }

  async function saveCallHistory(call) {
    if (!call || !call.isInitiator || call.historyLogged || !call.peerId || !state.token) return;
    call.historyLogged = true;
    try {
      if (call.historyCreatePromise) await call.historyCreatePromise;
      const hadHistoryMessage = Boolean(call.historyMessageId);
      const body = { body: callHistoryBody(call) };
      let result;
      if (call.historyMessageId) {
        result = await api(`/api/messages/${call.historyMessageId}`, { method: "PUT", body });
      } else if (call.offerSent) {
        result = await api(`/api/messages/${Number(call.peerId)}`, { method: "POST", body });
      }
      if (Number(state.activeChatUserId) === Number(call.peerId)) {
        if (hadHistoryMessage) loadChatThread(Number(call.peerId));
        else if (result?.message) appendChatMessage(result.message);
      }
      loadChatConversations();
    } catch (error) {
      call.historyLogged = false;
      console.warn("[Kadiragram] Call history could not be saved:", error);
    }
  }

  function finishCall(notifyPeer = true, signalKind = "end", reason = null) {
    const call = state.activeCall;
    if (!call) return;
    stopCallTone();
    if (notifyPeer && !call.incoming) sendCallSignal({ kind: signalKind });
    else if (notifyPeer && call.incoming) sendCallSignal({ kind: "reject", ...(reason ? { reason } : {}) });
    if (call.isInitiator && !String(reason || "").startsWith("accept_failed:")) {
      void saveCallHistory(call);
    }
    call.pc?.close();
    call.localStream?.getTracks().forEach((track) => track.stop());
    call.remoteStream?.getTracks().forEach((track) => track.stop());
    const localVideo = $("#call-local-video");
    const remoteVideo = $("#call-remote-video");
    const remoteAudio = $("#call-remote-audio");
    if (localVideo) localVideo.srcObject = null;
    if (remoteVideo) remoteVideo.srcObject = null;
    if (remoteAudio) remoteAudio.srcObject = null;
    state.activeCall = null;
    $("#call-overlay")?.classList.add("hidden");
    $("#call-overlay")?.setAttribute("aria-hidden", "true");
    document.body.classList.remove("call-open");
  }

  function toggleCallMute() {
    const call = state.activeCall;
    if (!call?.localStream) return;
    call.muted = !call.muted;
    call.localStream.getAudioTracks().forEach((track) => { track.enabled = !call.muted; });
    const button = $("#call-mute-btn");
    if (button) {
      button.classList.toggle("active", call.muted);
      button.textContent = call.muted ? "Mikrofonni yoqish" : "Mikrofonni o‘chirish";
    }
  }

  function toggleCallCamera() {
    const call = state.activeCall;
    if (!call?.localStream || call.mode !== "video") return;
    call.cameraOff = !call.cameraOff;
    call.localStream.getVideoTracks().forEach((track) => { track.enabled = !call.cameraOff; });
    const button = $("#call-toggle-camera-btn");
    if (button) {
      button.classList.toggle("active", call.cameraOff);
      button.textContent = call.cameraOff ? "Kamerani yoqish" : "Kamerani o‘chirish";
    }
  }

  function handleWsEvent(msg) {
    if (!msg || !msg.type) return;

    if (msg.type === "call_signal") {
      handleIncomingCallSignal(msg);
      return;
    }
    if (msg.type === "call_unavailable") {
      if (state.activeCall?.id === msg.call_id) {
        showToast("Foydalanuvchi hozir onlayn emas.", "alert");
        finishCall(false);
      }
      return;
    }

    if (msg.type === "presence") {
      state.onlineIds = new Set((msg.online_user_ids || []).map(Number));
      refreshPresenceDots();
      return;
    }

    if (msg.type === "like_updated") {
      const post = state.posts.find((p) => p.id === msg.post_id);
      if (post) {
        post.likes_count = msg.likes_count;
        if (msg.actor_id === state.user?.id) post.is_liked = msg.is_liked;
      }
      const card = document.querySelector(`.post-card[data-post-id="${msg.post_id}"]`);
      if (card) {
        const countEl = card.querySelector(".post-likes");
        if (countEl) countEl.textContent = `${msg.likes_count} ta like`;
        if (msg.actor_id === state.user?.id) {
          const btn = card.querySelector("[data-action='like']");
          if (btn) {
            btn.classList.toggle("liked", msg.is_liked);
            btn.innerHTML = msg.is_liked ? ICONS.heartFilled : ICONS.heart;
          }
        }
      }
      if (state.activePostId === msg.post_id) {
        const modalLikes = $("#pm-likes-count");
        if (modalLikes) modalLikes.textContent = `${msg.likes_count} ta like`;
      }
      return;
    }

    if (msg.type === "comment_added") {
      const post = state.posts.find((p) => p.id === msg.post_id);
      if (post) {
        post.comments_count = msg.comments_count;
        if (!post.recent_comments) post.recent_comments = [];
        if (!post.recent_comments.some((c) => c.id === msg.comment.id)) {
          post.recent_comments.push(msg.comment);
          if (post.recent_comments.length > 2) post.recent_comments = post.recent_comments.slice(-2);
        }
        rerenderPostMeta(post);
      }
      if (state.activePostId === msg.post_id) {
        appendModalComment(msg.comment);
      }
      return;
    }

    if (msg.type === "comment_deleted") {
      const post = state.posts.find((p) => p.id === msg.post_id);
      if (post) {
        post.comments_count = msg.comments_count;
        post.recent_comments = (post.recent_comments || []).filter((c) => c.id !== msg.comment_id);
        rerenderPostMeta(post);
      }
      if (state.activePostId === msg.post_id) {
        document.querySelector(`.comment-row[data-comment-id="${msg.comment_id}"]`)?.remove();
      }
      return;
    }

    if (msg.type === "post_created") {
      if (msg.author_id !== state.user?.id && state.currentView === "home") {
        $("#new-posts-banner").classList.remove("hidden");
        showToast(`@${msg.author_username} yangi post joyladi!`, "camera");
      }
      return;
    }

    if (msg.type === "post_deleted") {
      state.posts = state.posts.filter((p) => p.id !== msg.post_id);
      document.querySelector(`.post-card[data-post-id="${msg.post_id}"]`)?.remove();
      if (state.activePostId === msg.post_id) closeModal("post-modal");
      return;
    }

    if (msg.type === "story_created") {
      if (state.currentView === "home") loadStories();
      return;
    }

    if (msg.type === "reel_created") {
      if (msg.author_id !== state.user?.id) {
        showToast(`@${msg.author_username} yangi reel joyladi!`, "reels");
      }
      if (state.currentView === "reels") loadReels();
      return;
    }

    if (msg.type === "reel_like_updated") {
      const reel = state.reels.find((item) => Number(item.id) === Number(msg.reel_id));
      if (reel) {
        reel.likes_count = msg.likes_count;
        if (msg.actor_id === state.user?.id) reel.is_liked = Boolean(msg.is_liked);
      }
      const card = document.querySelector(`.reel-card[data-reel-id="${msg.reel_id}"]`);
      const count = card?.querySelector(".reel-like-count");
      if (count) count.textContent = String(msg.likes_count);
      if (msg.actor_id === state.user?.id && card) {
        const button = card.querySelector("[data-action='reel-like']");
        button?.classList.toggle("liked", Boolean(msg.is_liked));
        const icon = button?.querySelector(".reel-action-icon");
        if (icon) icon.innerHTML = msg.is_liked ? ICONS.heartFilled : ICONS.heart;
      }
      return;
    }

    if ((msg.type === "dm_message" || msg.type === "direct_message") && msg.message) {
      const message = msg.message;
      const senderId = Number(message.sender_id);
      if (state.currentView === "chat" && Number(state.activeChatUserId) === senderId) {
        loadChatThread(senderId);
        loadChatConversations();
      } else {
        loadChatConversations();
      }
      return;
    }
    if (msg.type === "dm_reaction_changed") {
      if (state.currentView === "chat" && Number(state.activeChatUserId) === Number(msg.other_user_id)) {
        loadChatThread(Number(msg.other_user_id));
      }
      return;
    }
    if (["dm_message_changed", "dm_message_deleted", "dm_message_hidden", "dm_chat_hidden"].includes(msg.type)) {
      const otherId = Number(msg.other_user_id);
      if (state.currentView === "chat" && Number(state.activeChatUserId) === otherId) {
        loadChatThread(otherId);
      }
      loadChatConversations();
      return;
    }
    if (msg.type === "dm_read" && Array.isArray(msg.message_ids)) {
      msg.message_ids.forEach((id) => {
        const row = document.querySelector(`.chat-message-row[data-message-id="${Number(id)}"]`);
        row?.querySelector(".chat-audio-wrap")?.classList.remove("is-unread");
        const meta = row?.querySelector(".chat-message-meta");
        if (meta) meta.textContent = `${timeAgo(row?.dataset.createdAt)} · ${readReceiptLabel(msg.read_at)} · ${formatReadAt(msg.read_at)}`;
      });
      return;
    }

    if (msg.type === "notification" && msg.notification) {
      state.unreadNotifs += 1;
      updateNotifBadge();
      const n = msg.notification;
      if (n.type === "follow_request" && state.currentView === "settings") loadFollowRequests();
      if (
        n.type === "follow_accepted" &&
        state.currentView === "profile" &&
        state.activeProfileUsername?.toLowerCase() === n.actor_username?.toLowerCase()
      ) {
        loadProfile(state.activeProfileUsername);
      }
      if (!$("#notifications-drawer").classList.contains("hidden")) {
        loadNotifications();
      }
    }
  }

  function refreshPresenceDots() {
    $$("[data-presence-user]").forEach((wrap) => {
      const uid = Number(wrap.getAttribute("data-presence-user"));
      const dot = wrap.querySelector(".online-indicator");
      const online = state.onlineIds.has(uid);
      if (online && !dot) {
        wrap.insertAdjacentHTML("beforeend", `<span class="online-indicator" title="Onlayn"></span>`);
      } else if (!online && dot) {
        dot.remove();
      }
    });
  }

  function updateBottomNavIndicator() {
    const nav = $(".bottom-nav");
    const activeItem = nav?.querySelector(".bottom-nav-item.active");
    if (!nav || !activeItem) return;

    const navRect = nav.getBoundingClientRect();
    const itemRect = activeItem.getBoundingClientRect();
    nav.style.setProperty("--nav-indicator-left", `${itemRect.left - navRect.left - nav.clientLeft}px`);
    nav.style.setProperty("--nav-indicator-width", `${itemRect.width}px`);
  }

  function navigate(view, param = null) {
    closeAllDrawers();
    if (state.currentView === "reels" && view !== "reels") {
      stopReelPlayback();
    }
    state.currentView = view;
    $("#app-view").classList.toggle("reels-active", view === "reels");
    const isProfileView = view === "profile";
    $("#mobile-header-default")?.classList.toggle("hidden", isProfileView);
    $("#mobile-profile-header")?.classList.toggle("hidden", !isProfileView);

    $$(".page-view").forEach((el) => el.classList.add("hidden"));
    $(`#view-${view}`)?.classList.remove("hidden");

    $$("[data-nav]").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-nav") === view);
    });
    updateBottomNavIndicator();

    if (view === "home") {
      loadHome();
    } else if (view === "search") {
      loadSearchPage($("#page-search-input")?.value || "");
      setTimeout(() => $("#page-search-input")?.focus(), 80);
    } else if (view === "explore") {
      state.exploreTag = param || "";
      loadExplore();
    } else if (view === "reels") {
      loadReels(param);
    } else if (view === "chat") {
      loadChatConversations();
      if (param) {
        openChatThread(Number(param));
      } else {
        state.activeChatUserId = null;
        state.activeChatUser = null;
        $("#chat-shell").classList.remove("has-active-chat");
        $("#chat-thread").classList.add("hidden");
        $("#chat-empty-state").classList.remove("hidden");
      }
    } else if (view === "profile") {
      state.activeProfileUsername = param || state.user?.username;
      state.activeProfileUserId = null;
      state.profileTab = "posts";
      loadProfile(state.activeProfileUsername);
    }
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  async function loadHome() {
    $("#new-posts-banner").classList.add("hidden");
    renderFeedSkeleton();
    await Promise.all([loadStories(), loadFeed(), loadSuggested()]);
  }

  function renderFeedSkeleton() {
    $("#feed-list").innerHTML = [1, 2]
      .map(
        () => `
        <div class="skeleton-card">
          <div class="skeleton-line" style="width: 42%;"></div>
          <div class="skeleton-box"></div>
          <div class="skeleton-line" style="width: 72%;"></div>
        </div>`
      )
      .join("");
  }


  window.kgChooseCloseFriends = async function () {
    const data = await api("/api/close-friends");
    const selected = new Set((data.selected_ids || []).map(Number));
    const overlay = document.createElement("div");
    overlay.style.cssText = "position:fixed;inset:0;z-index:10000;background:rgba(0,0,0,.65);display:grid;place-items:center;padding:16px";
    const panel = document.createElement("div");
    panel.style.cssText = "width:min(420px,100%);max-height:80vh;overflow:auto;background:var(--surface);color:var(--text);border:1px solid var(--border);border-radius:18px;padding:18px";
    const title = document.createElement("h3"); title.textContent = "Yaqin do‘stlar"; panel.append(title);
    (data.users || []).forEach(user => {
      const label = document.createElement("label");
      label.style.cssText = "display:flex;align-items:center;gap:10px;padding:10px 2px;border-bottom:1px solid var(--border)";
      const cb = document.createElement("input"); cb.type = "checkbox"; cb.className = "kg-close-friends-checkbox"; cb.value = user.id; cb.checked = selected.has(Number(user.id));
      const img = document.createElement("img"); img.src = avatarUrl(user); img.style.cssText = "width:34px;height:34px;border-radius:50%;object-fit:cover";
      const name = document.createElement("span"); name.textContent = "@" + user.username;
      label.append(cb, img, name); panel.append(label);
    });
    if (!(data.users || []).length) { const empty = document.createElement("p"); empty.textContent = "Ro‘yxatga qo‘shish uchun avval o‘zaro obuna bo‘ling."; panel.append(empty); }
    const actions = document.createElement("div"); actions.style.cssText = "display:flex;gap:8px;justify-content:flex-end;margin-top:16px";
    const cancel = document.createElement("button"); cancel.type = "button"; cancel.textContent = "Bekor qilish";
    const save = document.createElement("button"); save.type = "button"; save.textContent = "Saqlash"; save.className = "btn btn-primary";
    cancel.onclick = () => overlay.remove();
    save.onclick = async () => {
      save.disabled = true;
      try {
        const user_ids = Array.from(panel.querySelectorAll("input[type=checkbox]:checked")).map(cb => Number(cb.value));
        await api("/api/close-friends", { method: "PUT", body: JSON.stringify({ user_ids }) });
        overlay.remove(); showToast("Yaqin do‘stlar ro‘yxati saqlandi.", "check");
      } catch (err) { showToast(err.message, "alert"); save.disabled = false; }
    };
    actions.append(cancel, save); panel.append(actions); overlay.append(panel); document.body.append(overlay);
  };

  async function loadStories() {
    try {
      const data = await api("/api/stories");
      state.storyGroups = data.groups || [];
      renderStoriesBar();
    } catch (_) {}
  }

  function renderStoriesBar() {
    const bar = $("#stories-bar");
    const myGroupIdx = state.storyGroups.findIndex((g) => g.user.id === state.user?.id);
    const hasMyStory = myGroupIdx >= 0;

    let html = `
      <button type="button" class="story-item" data-story-action="${hasMyStory ? `open:${myGroupIdx}` : "add"}">
        <div class="story-ring ${hasMyStory && state.storyGroups[myGroupIdx].has_unseen ? "unseen" : ""}">
          <img src="${esc(avatarUrl(state.user))}" alt="Siz" />
          ${!hasMyStory ? `<span class="story-add-badge">${ICONS.plus}</span>` : ""}
        </div>
        <span class="story-name">${hasMyStory ? "Sizniki" : "Qo'shish"}</span>
      </button>
    `;

    state.storyGroups.forEach((group, idx) => {
      if (group.user.id === state.user?.id) return;
      html += `
        <button type="button" class="story-item" data-story-action="open:${idx}">
          <div class="story-ring ${group.has_unseen ? "unseen" : ""}">
            <img src="${esc(avatarUrl(group.user))}" alt="${esc(group.user.username)}" />
          </div>
          <span class="story-name">${esc(group.user.username)}</span>
        </button>
      `;
    });

    bar.innerHTML = html;
  }

  async function loadFeed() {
    try {
      const data = await api(`/api/posts/feed?mode=${encodeURIComponent(state.feedMode)}&limit=30`);
      state.posts = data.posts || [];
      renderFeed();
    } catch (err) {
      $("#feed-list").innerHTML = `<div class="empty-state"><span class="empty-icon">${ICONS.alert}</span><h3>Yuklab bo'lmadi</h3><p>${esc(err.message)}</p></div>`;
    }
  }

  function renderFeed() {
    const list = $("#feed-list");
    if (!state.posts.length) {
      list.innerHTML = `
        <div class="empty-state">
          <span class="empty-icon">${ICONS.camera}</span>
          <h3>Hozircha postlar yo'q</h3>
          <p>${state.feedMode === "following" ? "Boshqa foydalanuvchilarga obuna bo'ling yoki \"Tavsiyalar\" bo'limini oching." : "Birinchi bo'lib rasm joylang!"}</p>
          <button type="button" class="btn btn-primary btn-sm" data-action="open-create">Post yaratish</button>
        </div>
      `;
      return;
    }
    list.innerHTML = state.posts.map(renderPostCard).join("");
  }

  function renderPostCard(p) {
    const isOwner = p.user_id === state.user?.id;
    const fltClass = `flt-${esc(p.filter_name || "normal")}`;
    return `
      <article class="post-card" data-post-id="${p.id}">
        <header class="post-header">
          <div class="post-author" data-open-profile="${esc(p.username)}">
            <span class="avatar-wrap" data-presence-user="${p.user_id}">
              <img class="avatar sm" src="${esc(avatarUrl(p))}" alt="${esc(p.username)}" />
              ${onlineDotHtml(p.user_id)}
            </span>
            <div class="post-author-meta">
              <span class="post-username">
                ${esc(p.username)}${verifiedHtml(p.is_verified)}
                <span class="post-time-top">· ${timeAgo(p.created_at)}</span>
              </span>
              ${p.location ? `<span class="post-location">${esc(p.location)}</span>` : ""}
            </div>
          </div>
          ${
            isOwner
              ? `<button type="button" class="icon-btn" data-action="delete-post" data-post-id="${p.id}" title="Postni o'chirish">${ICONS.trash}</button>`
              : ""
          }
        </header>

        <div class="post-media" data-dbl-like="${p.id}">
          ${renderMediaElement(p.image_url, p.media_type, { className: fltClass, alt: p.caption || "Post" })}
          <div class="heart-burst" aria-hidden="true">${ICONS.heartFilled}</div>
        </div>

        <div class="post-actions">
          <div class="post-actions-left">
            <button type="button" class="action-btn ${p.is_liked ? "liked" : ""}" data-action="like" data-post-id="${p.id}" aria-label="Like">
              ${p.is_liked ? ICONS.heartFilled : ICONS.heart}
            </button>
            <button type="button" class="action-btn" data-action="open-post-comments" data-post-id="${p.id}" aria-label="Izohlar">
              ${ICONS.comment}
            </button>
            <button type="button" class="action-btn" data-action="share-post" data-post-id="${p.id}" aria-label="Ulashish">
              ${ICONS.share}
            </button>
            <button type="button" class="action-btn ${p.is_reposted ? "reposted" : ""}" data-action="repost-post" data-post-id="${p.id}" aria-label="Repost" title="Repost">
              ${p.is_reposted ? ICONS.repeatFilled : ICONS.repeat}
            </button>
          </div>
          <button type="button" class="action-btn ${p.is_bookmarked ? "bookmarked" : ""}" data-action="bookmark" data-post-id="${p.id}" aria-label="Saqlash">
            ${p.is_bookmarked ? ICONS.bookmarkFilled : ICONS.bookmark}
          </button>
        </div>

        <div class="post-body">
          <div class="post-likes">${p.likes_count} ta like</div>
          ${
            p.caption
              ? `<div class="post-caption"><span class="caption-author" data-open-profile="${esc(p.username)}">${esc(p.username)}</span>${formatCaption(p.caption)}</div>`
              : ""
          }
          <div class="post-comments-block">
            ${renderPostMetaComments(p)}
          </div>
        </div>

        <form class="post-comment-form" data-comment-form="${p.id}">
          <input type="text" placeholder="Izoh yozing..." maxlength="600" />
          <button type="submit">Yuborish</button>
        </form>
      </article>
    `;
  }

  function renderPostMetaComments(p) {
    const viewBtn =
      p.comments_count > 2
        ? `<button type="button" class="post-view-comments" data-action="open-post" data-post-id="${p.id}">Barcha ${p.comments_count} ta izohni ko'rish</button>`
        : "";
    const items = (p.recent_comments || [])
      .map((c) => `
        <div class="mini-comment" data-comment-id="${c.id}">
          <div class="mini-comment-line"><strong data-open-profile="${esc(c.username)}">${esc(c.username)}</strong>${esc(c.body)}</div>
          <div class="comment-meta">
            <span>${timeAgo(c.created_at)}</span>
            <button type="button" class="comment-like-btn ${c.is_liked ? "liked" : ""}" data-comment-like="${c.id}" aria-label="Kommentga like">${c.is_liked ? ICONS.heartFilled : ICONS.heart} <span>${c.likes_count || 0}</span></button>
            <button type="button" class="comment-reply-btn" data-comment-reply="${c.id}">Javob berish</button>
          </div>
          ${renderReplies(c.replies)}
          <form class="comment-reply-form hidden" data-reply-form="${c.id}">
            <input type="text" maxlength="600" placeholder="Javob yozing..." />
            <button type="submit">Yuborish</button>
          </form>
        </div>`
      )
      .join("");
    return `${viewBtn}<div class="post-mini-comments">${items}</div>`;
  }

  function rerenderPostMeta(post) {
    const card = document.querySelector(`.post-card[data-post-id="${post.id}"]`);
    const block = card?.querySelector(".post-comments-block");
    if (block) block.innerHTML = renderPostMetaComments(post);
  }

  function renderRailMe() {
    const el = $("#rail-me");
    if (!el || !state.user) return;
    el.innerHTML = `
      <span class="avatar-wrap" data-presence-user="${state.user.id}">
        <img class="avatar md" src="${esc(avatarUrl(state.user))}" alt="${esc(state.user.username)}" />
        ${onlineDotHtml(state.user.id)}
      </span>
      <div class="user-row-info" data-open-profile="${esc(state.user.username)}">
        <div class="user-row-username">${esc(state.user.username)}${verifiedHtml(state.user.is_verified)}</div>
        <div class="user-row-sub">${esc(state.user.full_name)}</div>
      </div>
      <button type="button" class="link-btn" data-open-profile="${esc(state.user.username)}">Profil</button>
    `;
  }

  async function loadSuggested() {
    try {
      const data = await api("/api/users/suggested?limit=5");
      state.suggested = data.users || [];
      const list = $("#suggested-users-list");
      list.innerHTML = state.suggested
        .map(
          (u) => `
          <div class="user-row">
            <span class="avatar-wrap" data-presence-user="${u.id}">
              <img class="avatar sm" src="${esc(avatarUrl(u))}" alt="${esc(u.username)}" />
              ${onlineDotHtml(u.id)}
            </span>
            <div class="user-row-info" data-open-profile="${esc(u.username)}">
              <div class="user-row-username">${esc(u.username)}${verifiedHtml(u.is_verified)}</div>
              <div class="user-row-sub">${esc(u.full_name)}</div>
            </div>
            <button type="button" class="link-btn" data-follow-btn="${esc(u.username)}">
              ${u.is_following ? "Obuna" : "Obuna bo'lish"}
            </button>
          </div>`
        )
        .join("");
    } catch (_) {}
  }

  async function loadExplore() {
    try {
      const query = state.exploreTag ? `?tag=${encodeURIComponent(state.exploreTag)}` : "";
      const data = await api(`/api/posts/explore${query}`);
      const tagsRow = $("#trending-tags");
      tagsRow.innerHTML = [
        `<button type="button" class="tag-chip ${!state.exploreTag ? "active" : ""}" data-explore-tag="">Hammasi</button>`,
        ...(data.trending_tags || []).map(
          (t) =>
            `<button type="button" class="tag-chip ${state.exploreTag === t.tag ? "active" : ""}" data-explore-tag="${esc(t.tag)}">#${esc(t.tag)} (${t.count})</button>`
        ),
      ].join("");

      const activeRow = $("#explore-active-filter");
      if (state.exploreTag) {
        activeRow.classList.remove("hidden");
        activeRow.innerHTML = `<span>Filtr: <strong>#${esc(state.exploreTag)}</strong></span><button type="button" class="link-btn" data-explore-tag="">Tozalash</button>`;
      } else {
        activeRow.classList.add("hidden");
      }

      renderMediaGrid($("#explore-grid"), data.posts || [], "Hech qanday post topilmadi");
    } catch (err) {
      showToast(err.message, "alert");
    }
  }

  function renderMediaGrid(container, posts, emptyText) {
    if (!posts.length) {
      container.innerHTML = `<div class="empty-state" style="grid-column: 1 / -1;"><span class="empty-icon">${ICONS.image}</span><h3>${esc(emptyText)}</h3></div>`;
      return;
    }
    container.innerHTML = posts
      .map(
        (p) => `
        <div class="grid-tile" data-action="open-post" data-post-id="${p.id}">
          ${renderMediaElement(p.image_url, p.media_type, { className: `flt-${p.filter_name || "normal"}`, alt: p.caption || "Post", controls: false, muted: true, loop: true })}
          <div class="grid-overlay">
            <span><span class="inline-icon">${ICONS.heartFilled}</span>${p.likes_count}</span>
            <span><span class="inline-icon">${ICONS.comment}</span>${p.comments_count}</span>
          </div>
        </div>`
      )
      .join("");
  }

  async function loadSearchPage(rawQuery) {
    const area = $("#page-search-results");
    const q = (rawQuery || "").trim();
    try {
      if (!q) {
        const [sug, reelsRes] = await Promise.all([
          api("/api/users/suggested?limit=8"),
          api(`/api/reels?limit=6&language=${encodeURIComponent(interfaceLanguage)}`),
        ]);
        const users = sug.users || [];
        const reels = reelsRes.reels || [];
        area.innerHTML = `
          <div class="search-section-card">
            <h3 class="search-section-title">Mashhur akkauntlar</h3>
            <div class="search-users-grid">
              ${users
                .map(
                  (u) => `
                  <div class="user-card">
                    <span class="avatar-wrap" data-presence-user="${u.id}">
                      <img class="avatar md" src="${esc(avatarUrl(u))}" alt="" />
                      ${onlineDotHtml(u.id)}
                    </span>
                    <div class="user-row-info" data-open-profile="${esc(u.username)}">
                      <div class="user-row-username">${esc(u.username)}${verifiedHtml(u.is_verified)}</div>
                      <div class="user-row-sub">${esc(u.full_name)}</div>
                    </div>
                  </div>`
                )
                .join("")}
            </div>
          </div>
          ${
            reels.length
              ? `<div class="search-section-card">
                  <h3 class="search-section-title">Tavsiya etilgan Reels</h3>
                  <div class="media-grid">
                    ${reels
                      .map(
                        (r) => `
                        <div class="grid-tile" data-nav="reels">
                          ${
                            r.media_type === "video"
                              ? `<video src="${esc(r.media_url)}" muted playsinline loop preload="metadata" style="--reel-media-scale:${reelScaleValue(r)}"></video>`
                              : `<img src="${esc(r.media_url)}" alt="" />`
                          }
                          <span class="reel-tile-badge"><span class="inline-icon">${ICONS.reels}</span>${r.views_count}</span>
                        </div>`
                      )
                      .join("")}
                  </div>
                </div>`
              : ""
          }
        `;
        return;
      }

      const data = await api(`/api/search?q=${encodeURIComponent(q)}`);
      const tab = state.searchTab;
      let html = "";

      if ((tab === "all" || tab === "users") && data.users?.length) {
        html += `
          <div class="search-section-card">
            <h3 class="search-section-title">Akkauntlar (${data.users.length})</h3>
            <div class="search-users-grid">
              ${data.users
                .map(
                  (u) => `
                  <div class="user-card">
                    <img class="avatar md" src="${esc(avatarUrl(u))}" alt="" />
                    <div class="user-row-info" data-open-profile="${esc(u.username)}">
                      <div class="user-row-username">${esc(u.username)}${verifiedHtml(u.is_verified)}</div>
                      <div class="user-row-sub">${esc(u.full_name)} · ${u.followers_count} obunachi</div>
                    </div>
                  </div>`
                )
                .join("")}
            </div>
          </div>`;
      }

      if ((tab === "all" || tab === "posts") && data.posts?.length) {
        html += `
          <div class="search-section-card">
            <h3 class="search-section-title">Postlar (${data.posts.length})</h3>
            <div class="media-grid">
              ${data.posts
                .map(
                  (p) => `
                  <div class="grid-tile" data-action="open-post" data-post-id="${p.id}">
                    ${renderMediaElement(p.image_url, p.media_type, { className: `flt-${p.filter_name || "normal"}`, controls: false, muted: true, loop: true })}
                    <div class="grid-overlay"><span><span class="inline-icon">${ICONS.heartFilled}</span>${p.likes_count}</span><span><span class="inline-icon">${ICONS.comment}</span>${p.comments_count}</span></div>
                  </div>`
                )
                .join("")}
            </div>
          </div>`;
      }

      if ((tab === "all" || tab === "reels") && data.reels?.length) {
        html += `
          <div class="search-section-card">
            <h3 class="search-section-title">Reels (${data.reels.length})</h3>
            <div class="media-grid">
              ${data.reels
                .map(
                  (r) => `
                  <div class="grid-tile" data-nav="reels">
                    ${
                      r.media_type === "video"
                        ? `<video src="${esc(r.media_url)}" muted playsinline loop preload="metadata" style="--reel-media-scale:${reelScaleValue(r)}"></video>`
                        : `<img src="${esc(r.media_url)}" alt="" />`
                    }
                    <span class="reel-tile-badge"><span class="inline-icon">${ICONS.reels}</span>${r.views_count}</span>
                  </div>`
                )
                .join("")}
            </div>
          </div>`;
      }

      area.innerHTML =
        html ||
        `<div class="empty-state"><span class="empty-icon">${ICONS.search}</span><h3>Hech narsa topilmadi</h3><p>"${esc(q)}" bo'yicha natija yo'q.</p></div>`;
    } catch (err) {
      area.innerHTML = `<div class="empty-state"><p>${esc(err.message)}</p></div>`;
    }
  }

  async function loadReels(startReelId = null) {
    const feed = $("#reels-feed");
    stopReelPlayback();
    feed.innerHTML = `<div class="skeleton-card" style="height:100%;"><div class="skeleton-box" style="height:100%;"></div></div>`;
    try {
      const data = await api(`/api/reels?limit=30&language=${encodeURIComponent(interfaceLanguage)}`);
      if (state.currentView !== "reels") return;
      state.reels = data.reels || [];
      if (!state.reels.length) {
        feed.innerHTML = `
          <div class="empty-state">
            <span class="empty-icon">${ICONS.reels}</span>
            <h3>Reels hozircha bo'sh</h3>
            <p>Birinchi bo'lib qisqa video yoki animatsiya joylang!</p>
            <button type="button" class="btn btn-primary btn-sm" id="empty-add-reel-btn"><span class="inline-icon">${ICONS.plus}</span>Reel joylash</button>
          </div>`;
        return;
      }
      feed.innerHTML = state.reels.map(renderReelCard).join("");
      const selectedReelId = Number(startReelId);
      if (Number.isInteger(selectedReelId) && selectedReelId > 0) {
        const selectedReel = feed.querySelector(`.reel-card[data-reel-id="${selectedReelId}"]`);
        if (selectedReel) {
          feed.scrollTop += selectedReel.getBoundingClientRect().top - feed.getBoundingClientRect().top;
        }
      }
      observeReelPlayback(feed);
    } catch (err) {
      feed.innerHTML = `<div class="empty-state"><p>${esc(err.message)}</p></div>`;
    }
  }

  function stopReelPlayback() {
    state.reelObserver?.disconnect();
    state.reelObserver = null;
    state.reelLazyObserver?.disconnect();
    state.reelLazyObserver = null;
    $("#reels-feed")?.querySelectorAll("video.reel-media").forEach((video) => video.pause());
  }

  function setReelsMuted(muted) {
    state.reelsMuted = muted;
    $$(".reel-card video.reel-media").forEach((video) => {
      video.muted = muted;
    });
    $$(".reel-card [data-action='toggle-reel-sound']").forEach((button) => {
      button.innerHTML = muted ? ICONS.volumeOff : ICONS.volumeOn;
      button.setAttribute("aria-label", muted ? "Ovozni yoqish" : "Ovozni o'chirish");
      button.title = muted ? "Ovozni yoqish" : "Ovozni o'chirish";
    });
  }

  function showReelPlaybackIndicator(video, icon) {
    const indicator = video.closest(".reel-card")?.querySelector(".reel-playback-indicator");
    if (!indicator) return;
    clearTimeout(video._reelIndicatorTimer);
    clearTimeout(video._reelIndicatorHideTimer);
    indicator.innerHTML = icon;
    indicator.classList.remove("hidden");
    indicator.style.opacity = "1";

    // Keep the pause symbol visible for as long as the reel is paused.
    if (video.paused) return;

    // The play symbol is only a brief confirmation when playback resumes.
    video._reelIndicatorTimer = setTimeout(() => {
      indicator.style.opacity = "0";
      video._reelIndicatorHideTimer = setTimeout(() => {
        if (!video.paused) indicator.classList.add("hidden");
      }, 180);
    }, 550);
  }

  function observeReelPlayback(feed) {
    feed.querySelectorAll("video.reel-media").forEach((video) => {
      video.pause();
      if (video.dataset.playbackIndicatorBound === "1") return;
      video.dataset.playbackIndicatorBound = "1";
      video.addEventListener("pause", () => showReelPlaybackIndicator(video, ICONS.pause));
      video.addEventListener("play", () => showReelPlaybackIndicator(video, ICONS.play));
    });
    // Load only the current Reel and nearby cards instead of starting metadata
    // requests for every video in the feed at once.
    state.reelLazyObserver?.disconnect();
    state.reelLazyObserver = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        const video = entry.target.querySelector("video.reel-media");
        if (!video) return;
        if (entry.isIntersecting) {
          if (!video.getAttribute("src") && video.dataset.reelSrc) {
            video.src = video.dataset.reelSrc;
            video.preload = "auto";
            video.load();
          }
        } else if (video.getAttribute("src")) {
          video.pause();
          video.removeAttribute("src");
          video.load();
          video.preload = "none";
        }
      });
    }, { root: feed, rootMargin: "120% 0px", threshold: 0.01 });
    feed.querySelectorAll(".reel-card").forEach((card) => state.reelLazyObserver.observe(card));
    state.reelObserver = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          const card = entry.target;
          const video = card.querySelector("video.reel-media");
          if (!entry.isIntersecting || entry.intersectionRatio < 0.75) {
            video?.pause();
            if (video?._recommendationWatchTimer) {
              clearTimeout(video._recommendationWatchTimer);
              video._recommendationWatchTimer = null;
            }
            return;
          }

          feed.querySelectorAll("video.reel-media").forEach((otherVideo) => {
            if (otherVideo !== video) otherVideo.pause();
          });
          if (video) {
            video.play().catch(() => {
              video.muted = true;
              video.play().catch(() => video.addEventListener("canplay", () => {
                const r = video.getBoundingClientRect();
                if (r.top < window.innerHeight / 2 && r.bottom > window.innerHeight / 2) video.play().catch(() => {});
              }, { once: true }));
            });
            if (!video._recommendationWatchTimer) {
              video._recommendationWatchTimer = setTimeout(() => {
                video._recommendationWatchTimer = null;
                if (!video.paused && document.visibilityState === "visible") {
                  api(`/api/reels/${Number(card.dataset.reelId)}/watch`, { method: "POST" }).catch(() => {});
                }
              }, 5000);
            }
          }

          const reelId = Number(card.dataset.reelId);
          if (!reelId || state.viewedReelIds.has(reelId)) return;
          state.viewedReelIds.add(reelId);
          api(`/api/reels/${reelId}/view`, { method: "POST" })
            .then((result) => {
              const reel = state.reels.find((item) => item.id === reelId);
              if (reel) reel.views_count = result.views_count;
              const viewCount = card.querySelector(".reel-view-count-value");
              if (viewCount) viewCount.textContent = String(result.views_count);
            })
            .catch((err) => {
              state.viewedReelIds.delete(reelId);
              showToast(err.message, "alert");
            });
        });
      },
      { root: feed, threshold: 0.75 }
    );
    feed.querySelectorAll(".reel-card").forEach((card) => state.reelObserver.observe(card));
  }

  function renderReelCard(r) {
    const isOwner = r.user_id === state.user?.id;
    const isVideo = r.media_type === "video";
    const mediaScale = reelScaleValue(r);
    return `
      <article class="reel-card" data-reel-id="${r.id}">
        ${
          isVideo
            ? `<video class="reel-media" data-reel-src="${esc(r.media_url)}" style="--reel-media-scale:${mediaScale}" loop playsinline muted preload="none"></video>`
            : `<img class="reel-media" src="${esc(r.media_url)}" alt="${esc(r.caption || "Reel")}" />`
        }
        <div class="reel-gradient-bottom"></div>
        <div class="heart-burst" aria-hidden="true">${ICONS.heartFilled}</div>
        ${isVideo ? `<div class="reel-playback-indicator hidden" aria-hidden="true" style="position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);z-index:8;width:68px;height:68px;border-radius:50%;display:flex;align-items:center;justify-content:center;background:rgba(20,22,30,.34);border:1px solid rgba(255,255,255,.32);box-shadow:0 8px 28px rgba(0,0,0,.22),inset 0 1px 0 rgba(255,255,255,.22);backdrop-filter:blur(18px) saturate(1.45);-webkit-backdrop-filter:blur(18px) saturate(1.45);color:#fff;opacity:0;transition:opacity .18s ease;pointer-events:none;">${ICONS.pause}</div>` : ""}
        <div class="reel-view-count" aria-label="Ko‘rishlar soni"><span class="inline-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg></span><span class="reel-view-count-value">${Number(r.views_count) || 0}</span></div>
        <div class="reel-actions">
          ${isVideo ? `<button type="button" class="reel-action-btn" data-action="toggle-reel-sound" aria-label="${state.reelsMuted ? "Ovozni yoqish" : "Ovozni o'chirish"}" title="${state.reelsMuted ? "Ovozni yoqish" : "Ovozni o'chirish"}">${state.reelsMuted ? ICONS.volumeOff : ICONS.volumeOn}</button>` : ""}
          <button type="button" class="reel-action-btn ${r.is_liked ? "liked" : ""}" data-action="reel-like" data-reel-id="${r.id}">
            <span class="reel-action-icon">${r.is_liked ? ICONS.heartFilled : ICONS.heart}</span>
            <span class="reel-like-count">${r.likes_count}</span>
          </button>
          <button type="button" class="reel-action-btn" data-action="reel-comments" data-reel-id="${r.id}">
            <span class="reel-action-icon">${ICONS.comment}</span>
            <span class="reel-comment-count">${r.comments_count}</span>
          </button>
          <button type="button" class="reel-action-btn" data-action="share-reel" data-reel-id="${r.id}" aria-label="Yuborish" title="Yuborish">
            <span class="reel-action-icon">${ICONS.share}</span><span>Yuborish</span>
          </button>
          <button type="button" class="reel-action-btn ${r.is_reposted ? "reposted" : ""}" data-action="repost-reel" data-reel-id="${r.id}" aria-label="Repost" title="Repost">
            <span class="reel-action-icon">${r.is_reposted ? ICONS.repeatFilled : ICONS.repeat}</span>
            <span class="reel-repost-count">${Number(r.reposts_count) || 0}</span>
          </button>
          <button type="button" class="reel-action-btn ${r.is_bookmarked ? "bookmarked" : ""}" data-action="reel-bookmark" data-reel-id="${r.id}">
            <span class="reel-action-icon">${r.is_bookmarked ? ICONS.reelBookmarkFilled : ICONS.reelBookmark}</span>
            <span>Saqlash</span>
          </button>
          ${
            isOwner
              ? `<button type="button" class="reel-action-btn" data-action="delete-reel" data-reel-id="${r.id}" title="O'chirish">
                  <span class="reel-action-icon">${ICONS.trash}</span>
                </button>`
              : `<div class="audio-disc">${ICONS.music}</div>`
          }
        </div>
        <div class="reel-info">
          <div class="reel-author-row">
            <img class="avatar sm" src="${esc(avatarUrl(r))}" alt="" data-open-profile="${esc(r.username)}" style="border:2px solid #fff;" />
            <span class="reel-author-name" data-open-profile="${esc(r.username)}">${esc(r.username)}${verifiedHtml(r.is_verified)}</span>
            ${
              !isOwner
                ? `<button type="button" class="reel-follow-pill" data-follow-btn="${esc(r.username)}">${r.is_following_author ? "Obuna" : "Obuna bo'lish"}</button>`
                : ""
            }
          </div>
          ${(() => {
            const text = String(r.caption || "").replace(/(^|\s)#[a-zA-Z0-9_\u0400-\u04FF]+/g, "$1").trim();
            return text ? `<div class="reel-caption">${formatCaption(text)}</div>` : "";
          })()}
          <div class="reel-under-actions">
            <button type="button" class="reel-under-action reel-under-comment" data-action="reel-comments" data-reel-id="${r.id}">
              ${ICONS.comment}<span>Kommentariyalar</span><span class="reel-under-count">${Number(r.comments_count) || 0}</span>
            </button>
            <button type="button" class="reel-under-action" data-action="copy-reel-link" data-reel-id="${r.id}" title="Reel havolasini nusxalash">
              ${ICONS.link}<span>Havolani nusxalash</span>
            </button>
          </div>
          <div class="reel-audio-row"><span class="inline-icon">${ICONS.music}</span>${esc(r.audio_name || "Original audio")}</div>
        </div>
      </article>
    `;
  }

  async function toggleReelLike(reelId, forceLike = false) {
    const reel = state.reels.find((item) => Number(item.id) === Number(reelId));
    if (forceLike && reel?.is_liked) return;
    try {
      const result = await api(`/api/reels/${reelId}/like`, { method: "POST" });
      if (reel) reel.is_liked = result.is_liked;
      if (reel) reel.likes_count = result.likes_count;
      const card = document.querySelector(`.reel-card[data-reel-id="${reelId}"]`);
      const button = card?.querySelector("[data-action='reel-like']");
      button?.classList.toggle("liked", result.is_liked);
      if (result.is_liked && button) {
        button.classList.remove("like-pop"); void button.offsetWidth; button.classList.add("like-pop");
        button.addEventListener("animationend", () => button.classList.remove("like-pop"), { once: true });
      }
      const icon = button?.querySelector(".reel-action-icon");
      if (icon) icon.innerHTML = result.is_liked ? ICONS.heartFilled : ICONS.heart;
      const count = button?.querySelector(".reel-like-count");
      if (count) count.textContent = String(result.likes_count);
      if (result.is_liked) {
        const burst = card?.querySelector(".heart-burst");
        if (burst) {
          burst.classList.remove("animate");
          void burst.offsetWidth;
          burst.classList.add("animate");
        }
      }
    } catch (err) {
      showToast(err.message, "alert");
    }
  }

  async function openReelComments(reelId) {
    state.activeReelCommentId = reelId;
    const list = $("#reel-comments-list");
    $("#reel-comment-avatar").src = avatarUrl(state.user);
    $("#reel-comment-avatar").alt = state.user?.username || "";
    $("#reel-comment-input").value = "";
    $("#reel-comment-submit").classList.add("hidden");
    list.innerHTML = `<div class="drawer-empty">Yuklanmoqda...</div>`;
    $("#reel-comments-modal").classList.remove("hidden");
    document.body.classList.add("reel-comments-open");
    try {
      const data = await api(`/api/reels/${reelId}/comments`);
      const items = data.comments || [];
      if (!items.length) {
        list.innerHTML = `<div class="drawer-empty"><span class="empty-icon">${ICONS.comment}</span>Birinchi izohni qoldiring</div>`;
        return;
      }
      list.innerHTML = items.map(renderReelComment).join("");
    } catch (err) {
      list.innerHTML = `<div class="drawer-empty">${esc(err.message)}</div>`;
    }
  }

  async function loadChatConversations() {
    try {
      const data = await api("/api/messages");
      state.chatConversations = data.conversations || [];
      state.unreadMessageSenders = state.chatConversations.filter(
        (conversation) => Number(conversation.unread_count) > 0,
      ).length;
      updateMessagesBadge();
      if (state.currentView === "chat" && !$("#chat-people-search").value.trim()) {
        renderChatConversations();
      }
    } catch (err) {
      if (state.currentView === "chat") {
        $("#chat-conversations-list").innerHTML = `<div class="drawer-empty">${esc(err.message)}</div>`;
      }
    }
  }

 function renderChatConversations() {
  const list = $("#chat-conversations-list");
  if (!list) return;

  const conversations = (state.chatConversations || []).filter((c) => c && c.user && c.user.id != null);
  if (!conversations.length) {
    list.innerHTML = `<div class="chat-empty-list">Hozircha suhbat yo'q. Qidiruv orqali foydalanuvchini toping.</div>`;
    return;
  }

  list.innerHTML = conversations
    .map((conversation) => {
      const user = conversation.user;
      const isActive = Number(state.activeChatUserId) === Number(user.id);
      return `
        <button type="button" class="chat-conversation-item ${isActive ? "active" : ""}" data-action="open-chat-user" data-user-id="${user.id}">
          <img class="avatar md" src="${esc(avatarUrl(user))}" alt="" />
          <span class="chat-conversation-info">
            <span class="chat-conversation-heading">
              <strong data-user-content>${esc(user.username || "user")}${verifiedHtml(user.is_verified)}</strong>
              <time>${timeAgo(conversation.last_message_at)}</time>
            </span>
            <span class="chat-conversation-preview">${esc(String(conversation.last_message || "").startsWith("__KADIRAGRAM_REEL__:") ? "🎬 Reels yuborildi" : String(conversation.last_message || "").startsWith("__KADIRAGRAM_MENTION__:") ? "📌 Sizni media ichida belgiladi" : (conversation.last_message || ""))}</span>
          </span>
          ${conversation.unread_count ? `<span class="chat-unread-pill">${conversation.unread_count}</span>` : ""}
        </button>
      `;
    })
    .join("");
}

  async function searchChatPeople(query) {
    const term = query.trim();
    if (!term) {
      $("#chat-people-results").classList.add("hidden");
      $("#chat-conversations-list").classList.remove("hidden");
      renderChatConversations();
      return;
    }
    $("#chat-conversations-list").classList.add("hidden");
    const results = $("#chat-people-results");
    results.classList.remove("hidden");
    results.innerHTML = `<div class="drawer-empty">Qidirilmoqda...</div>`;
    try {
      const data = await api(`/api/messages/people?q=${encodeURIComponent(term)}`);
      if ($("#chat-people-search").value.trim() !== term) return;
      const users = data.users || [];
      results.innerHTML = users.length
        ? users.map((user) => `
            <button type="button" class="chat-person-item" data-action="open-chat-user" data-user-id="${user.id}">
              <img class="avatar md" src="${esc(avatarUrl(user))}" alt="" />
              <span><strong data-user-content>${esc(user.username)}${verifiedHtml(user.is_verified)}</strong><small>${esc(user.full_name)}</small></span>
              <span class="chat-person-message">Xabar</span>
            </button>
          `).join("")
        : `<div class="chat-empty-list">Foydalanuvchi topilmadi.</div>`;
    } catch (err) {
      results.innerHTML = `<div class="drawer-empty">${esc(err.message)}</div>`;
    }
  }

  async function openChatThread(userId) {
    const id = Number(userId);
    if (!Number.isInteger(id) || id <= 0 || id === Number(state.user?.id)) return;
    state.activeChatUserId = id;
    $("#chat-shell").classList.add("has-active-chat");
    $("#chat-empty-state").classList.add("hidden");
    $("#chat-thread").classList.remove("hidden");
    $("#chat-user-name").textContent = "Yuklanmoqda...";
    $("#chat-user-status").textContent = "";
    $("#chat-messages").innerHTML = `<div class="chat-start-hint">Suhbat yuklanmoqda...</div>`;
    $("#chat-people-search").value = "";
    $("#chat-people-results").classList.add("hidden");
    $("#chat-conversations-list").classList.remove("hidden");
    await loadChatThread(id);
  }

  async function loadChatThread(userId) {
    const id = Number(userId);
    try {
      const data = await api(`/api/messages/${id}`);
      if (Number(state.activeChatUserId) !== id) return;
      state.activeChatUser = data.user;
      $("#chat-user-avatar").src = avatarUrl(data.user);
      $("#chat-user-avatar").alt = data.user.username;
      $("#chat-user-name").textContent = data.user.username;
      $("#chat-user-name").dataset.openProfile = data.user.username;
      $("#chat-user-name").setAttribute("aria-label", `@${data.user.username} profilini ochish`);
      $("#chat-user-status").textContent = data.user.is_online ? "Onlayn" : data.user.full_name;
      const messages = data.messages || [];
      $("#chat-messages").innerHTML = messages.length
        ? messages.map(renderChatMessage).join("")
        : `<div class="chat-start-hint">Suhbatni boshlash uchun xabar yozing.</div>`;
      const messageList = $("#chat-messages");
      messageList.scrollTop = messageList.scrollHeight;
      loadChatConversations();
    } catch (err) {
      if (Number(state.activeChatUserId) === id) {
        $("#chat-messages").innerHTML = `<div class="chat-start-hint">${esc(err.message)}</div>`;
      }
    }
  }

  function renderChatMessageBody(body, isRead = true, mine = false) {
    const mentionMatch = String(body || "").match(/^__KADIRAGRAM_MENTION__:(.+)$/s);
    if (mentionMatch) {
      let mention = {};
      try { mention = JSON.parse(mentionMatch[1]); } catch (_) {}
      const mediaUrl = String(mention.media_url || "");
      const safeMedia = mediaUrl.startsWith("/") || /^https:\/\//i.test(mediaUrl) ? mediaUrl : "";
      const isVideo = mention.kind === "reel" || /\.(mp4|webm|mov|m4v)(?:[?#]|$)/i.test(mediaUrl);
      const media = safeMedia
        ? (isVideo
          ? `<video class="chat-reel-preview-media" src="${esc(safeMedia)}" controls playsinline preload="metadata"></video>`
          : `<img class="chat-reel-preview-media" src="${esc(safeMedia)}" alt="Belgilangan media" loading="lazy" />`)
        : "";
      return `<div class="chat-reel-preview chat-mention-preview"><strong>@${esc(mention.username || "foydalanuvchi")} sizni belgiladi</strong>${media}<span>${esc(mention.text || "")}</span><small>${esc(mention.kind === "reel" ? "Reels" : mention.kind === "story" ? "Hikoya" : "Post")}</small></div>`;
    }
    const callMatch = String(body || "").match(/^__KADIRAGRAM_CALL__:(.+)$/);
    if (callMatch) {
      let event = {};
      try { event = JSON.parse(callMatch[1]); } catch (_) {}
      const video = event.mode === "video";
      const action = video ? "videoqo‘ng‘iroq" : "telefon";
      const heading = mine ? `Siz ${action} qildingiz` : `Sizga ${action} qildi`;
      const duration = Math.max(0, Number(event.duration_seconds) || 0);
      const durationLabel = `${Math.floor(duration / 60)}:${String(duration % 60).padStart(2, "0")}`;
      const detail = event.status === "calling"
        ? "Chaqirilmoqda…"
        : event.status === "missed"
          ? "Javobsiz qo‘ng‘iroq"
          : duration > 0 ? `Davomiyligi ${durationLabel}` : "Qo‘ng‘iroq yakunlandi";
      const callIcon = video
        ? '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="6" width="12" height="12" rx="2"/><path d="m15 10 6-3v10l-6-3z"/></svg>'
        : '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 4h4l2 5-2.5 1.5a15 15 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2C10 21 3 14 3 6a2 2 0 0 1 2-2Z"/></svg>';
      return `<div class="chat-call-event-card">
        <span class="chat-call-event-logo" aria-hidden="true">K</span>
        <span class="chat-call-event-copy"><strong>Kadiragram</strong><span>${esc(heading)}</span><small>${esc(detail)}</small></span>
        <span class="chat-call-event-type ${video ? "video" : "audio"}" aria-hidden="true">${callIcon}</span>
      </div>`;
    }
    if (String(body || "") === "__KADIRAGRAM_DELETED__") {
      return '<span class="chat-message-deleted">Bu xabar hammadan o‘chirildi</span>';
    }
    const sharedReel = String(body || "").match(/^__KADIRAGRAM_REEL__:(\d+):(.+)$/s);
    if (sharedReel) {
      const reelId = Number(sharedReel[1]);
      const mediaUrl = safeUrl(sharedReel[2]);
      if (!mediaUrl || !Number.isInteger(reelId) || reelId <= 0) return '<span class="chat-message-deleted">Reels havolasi yaroqsiz</span>';
      const mediaType = /\.(jpg|jpeg|png|webp|gif)(?:[?#]|$)/i.test(mediaUrl) ? "image" : "video";
      const preview = mediaType === "image"
        ? `<img class="chat-reel-preview-media" src="${esc(mediaUrl)}" alt="Reels rasmi" loading="lazy" />`
        : `<video class="chat-reel-preview-media" src="${esc(mediaUrl)}" controls playsinline preload="metadata"></video>`;
      return `<div class="chat-reel-preview">${preview}<span class="chat-reel-preview-caption"><strong>Kadiragram Reels</strong><a href="/?reel=${reelId}">Reelsni ko‘rish ↗</a></span></div>`;
    }
    const media = String(body || "").match(/^__KADIRAGRAM_MEDIA__:(image|video|audio):(.+)$/);
    if (media) {
      const kind = media[1];
      const url = esc(media[2]);
      if (kind === "image") return `<button class="chat-media-image-link" type="button" data-chat-image="${url}" aria-label="Rasmni kattalashtirish"><img class="chat-media-image" src="${url}" alt="Yuborilgan rasm" loading="lazy" /></button>`;
      if (kind === "video") return `<video class="chat-media-video" src="${url}" controls playsinline preload="metadata"></video>`;
      return `<div class="chat-audio-wrap ${isRead ? "" : "is-unread"}"><button class="chat-audio-play" type="button" aria-label="Ovozni tinglash"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.8c0-.8.9-1.3 1.6-.9l9.1 5.2a1 1 0 0 1 0 1.8l-9.1 5.2a1 1 0 0 1-1.6-.9V5.8Z"/></svg></button><div class="chat-audio-main"><div class="chat-audio-wave" style="--audio-progress:0%"><span class="chat-wave-bar" data-wave-index="0" style="--bar-height:8px"></span><span class="chat-wave-bar" data-wave-index="1" style="--bar-height:13px"></span><span class="chat-wave-bar" data-wave-index="2" style="--bar-height:19px"></span><span class="chat-wave-bar" data-wave-index="3" style="--bar-height:11px"></span><span class="chat-wave-bar" data-wave-index="4" style="--bar-height:24px"></span><span class="chat-wave-bar" data-wave-index="5" style="--bar-height:16px"></span><span class="chat-wave-bar" data-wave-index="6" style="--bar-height:9px"></span><span class="chat-wave-bar" data-wave-index="7" style="--bar-height:20px"></span><span class="chat-wave-bar" data-wave-index="8" style="--bar-height:27px"></span><span class="chat-wave-bar" data-wave-index="9" style="--bar-height:14px"></span><span class="chat-wave-bar" data-wave-index="10" style="--bar-height:8px"></span><span class="chat-wave-bar" data-wave-index="11" style="--bar-height:18px"></span><span class="chat-wave-bar" data-wave-index="12" style="--bar-height:25px"></span><span class="chat-wave-bar" data-wave-index="13" style="--bar-height:12px"></span><span class="chat-wave-bar" data-wave-index="14" style="--bar-height:21px"></span><span class="chat-wave-bar" data-wave-index="15" style="--bar-height:29px"></span><span class="chat-wave-bar" data-wave-index="16" style="--bar-height:15px"></span><span class="chat-wave-bar" data-wave-index="17" style="--bar-height:9px"></span><span class="chat-wave-bar" data-wave-index="18" style="--bar-height:23px"></span><span class="chat-wave-bar" data-wave-index="19" style="--bar-height:17px"></span><span class="chat-wave-bar" data-wave-index="20" style="--bar-height:27px"></span><span class="chat-wave-bar" data-wave-index="21" style="--bar-height:12px"></span><span class="chat-wave-bar" data-wave-index="22" style="--bar-height:20px"></span><span class="chat-wave-bar" data-wave-index="23" style="--bar-height:30px"></span><span class="chat-wave-bar" data-wave-index="24" style="--bar-height:14px"></span><span class="chat-wave-bar" data-wave-index="25" style="--bar-height:8px"></span><span class="chat-wave-bar" data-wave-index="26" style="--bar-height:22px"></span><span class="chat-wave-bar" data-wave-index="27" style="--bar-height:17px"></span><span class="chat-wave-bar" data-wave-index="28" style="--bar-height:26px"></span><span class="chat-wave-bar" data-wave-index="29" style="--bar-height:11px"></span><span class="chat-wave-bar" data-wave-index="30" style="--bar-height:19px"></span><span class="chat-wave-bar" data-wave-index="31" style="--bar-height:28px"></span><span class="chat-wave-bar" data-wave-index="32" style="--bar-height:13px"></span><span class="chat-wave-bar" data-wave-index="33" style="--bar-height:8px"></span><span class="chat-wave-bar" data-wave-index="34" style="--bar-height:21px"></span><span class="chat-wave-bar" data-wave-index="35" style="--bar-height:16px"></span><span class="chat-wave-bar" data-wave-index="36" style="--bar-height:25px"></span><span class="chat-wave-bar" data-wave-index="37" style="--bar-height:12px"></span><span class="chat-wave-bar" data-wave-index="38" style="--bar-height:18px"></span><span class="chat-wave-bar" data-wave-index="39" style="--bar-height:9px"></span><span class="chat-wave-bar" data-wave-index="40" style="--bar-height:22px"></span><span class="chat-wave-bar" data-wave-index="41" style="--bar-height:14px"></span></div><div class="chat-audio-details"><span class="chat-audio-duration">0:00</span><span class="chat-audio-size"></span></div></div><audio class="chat-media-audio" src="${url}" preload="metadata"></audio></div>`;
    }
    return esc(body).replace(/(https?:\/\/[^\s<]+)/g, (url) =>
      `<a class="chat-share-link" href="${url}" rel="noopener noreferrer">${url}</a>`,
    );
  }

  async function sendChatMedia(file) {
    const recipientId = state.activeChatUserId;
    if (!recipientId || !file) return false;
    const form = new FormData();
    form.append("file", file, file.name || (file.type.startsWith("audio/") ? "voice-message.webm" : "chat-media"));

    // Show the selected media immediately inside the conversation while it uploads.
    const list = $("#chat-messages");
    const pendingRow = document.createElement("div");
    pendingRow.className = "chat-message-row mine chat-upload-pending";
    const bubble = document.createElement("div");
    bubble.className = "chat-message-bubble chat-upload-bubble";
    let previewUrl = null;
    if (file.type.startsWith("image/") || file.type.startsWith("video/")) {
      previewUrl = URL.createObjectURL(file);
      const preview = document.createElement(file.type.startsWith("video/") ? "video" : "img");
      preview.className = "chat-upload-preview-media";
      preview.src = previewUrl;
      if (preview instanceof HTMLVideoElement) {
        preview.muted = true;
        preview.playsInline = true;
        preview.preload = "metadata";
      }
      const overlay = document.createElement("span");
      overlay.className = "chat-upload-overlay";
      overlay.innerHTML = '<span class="chat-upload-spinner" aria-hidden="true"></span><small>Yuklanmoqda...</small>';
      bubble.append(preview, overlay);
    } else {
      bubble.textContent = "Fayl yuborilmoqda...";
    }
    pendingRow.append(bubble);
    if (list) {
      list.querySelector(".chat-start-hint")?.remove();
      list.append(pendingRow);
      list.scrollTop = list.scrollHeight;
    }

    try {
      const result = await api(`/api/messages/${recipientId}/media`, { method: "POST", body: form });
      pendingRow.remove();
      if (Number(state.activeChatUserId) === Number(recipientId)) appendChatMessage(result.message);
      loadChatConversations();
      return true;
    } catch (err) {
      pendingRow.remove();
      showToast(err.message, "alert");
      return false;
    } finally {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
    }
  }

  let seasonalSnowRefreshTimer = null;

  function initSeasonalSnow() {
    const now = new Date();
    const isWinter = [11, 0, 1].includes(now.getMonth());
    document.documentElement.classList.toggle("seasonal-winter", isWinter);
    if (seasonalSnowRefreshTimer) window.clearTimeout(seasonalSnowRefreshTimer);
    const nextMidnight = new Date(now);
    nextMidnight.setHours(24, 0, 0, 50);
    seasonalSnowRefreshTimer = window.setTimeout(() => {
      seasonalSnowRefreshTimer = null;
      initSeasonalSnow();
      if (![11, 0, 1].includes(new Date().getMonth())) document.getElementById("seasonal-snow-layer")?.remove();
    }, Math.max(1000, nextMidnight.getTime() - now.getTime()));
    if (!isWinter || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      document.getElementById("seasonal-snow-layer")?.remove();
    } else {
      triggerSeasonalSnow();
    }
  }

  function triggerSeasonalSnow() {
    if (![11, 0, 1].includes(new Date().getMonth())) return;
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    if (document.getElementById("seasonal-snow-layer")) return;
    const layer = document.createElement("div");
    layer.id = "seasonal-snow-layer";
    layer.className = "seasonal-snow-layer";
    layer.setAttribute("aria-hidden", "true");
    const isMobile = window.matchMedia?.("(max-width: 860px)").matches;
    const flakeCount = isMobile ? 48 : 76;
    for (let i = 0; i < flakeCount; i += 1) {
      const flake = document.createElement("span");
      flake.className = "seasonal-snowflake";
      flake.textContent = i % 4 === 0 ? "❄" : "•";
      flake.style.left = (Math.random() * 100) + "%";
      flake.style.setProperty("--snow-duration", (4.5 + Math.random() * 4) + "s");
      flake.style.setProperty("--snow-delay", (Math.random() * -3) + "s");
      flake.style.setProperty("--snow-size", (7 + Math.random() * 12) + "px");
      flake.style.setProperty("--snow-drift", Math.round(Math.random() * 120 - 60) + "px");
      layer.appendChild(flake);
    }
    document.body.appendChild(layer);
    initSeasonalSnowCaps();
  }
  // Interactive snow caps for the wordmark, Notes, direct chats and group chats.
  let seasonalSnowCapObserver = null;
  function initSeasonalSnowCaps() {
    const winter = [11, 0, 1].includes(new Date().getMonth());
    if (!winter || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      document.querySelectorAll(".seasonal-snow-cap").forEach((cap) => cap.remove());
      seasonalSnowCapObserver?.disconnect();
      seasonalSnowCapObserver = null;
      return;
    }
    const selectors = [
      ".sidebar-brand", ".auth-brand-row", ".chat-mobile-header",
      "#insta-notes", ".insta-person", ".insta-note-reply",
      ".chat-form", "#group-area", "#group-create-form",
      ".group-create-form", ".group-chat-form",
      'form:has(input[placeholder*="xabar" i])',
      'form:has(textarea[placeholder*="xabar" i])'
    ];
    const attach = (root = document) => {
      if (!winter) return;
      const hosts = [];
      if (root instanceof Element && root.matches(selectors.join(","))) hosts.push(root);
      if (root.querySelectorAll) hosts.push(...root.querySelectorAll(selectors.join(",")));
      hosts.forEach((host) => {
        if (host.querySelector(":scope > .seasonal-snow-cap")) return;
        if (getComputedStyle(host).position === "static") host.style.position = "relative";
        host.classList.add("seasonal-snow-host");
        const cap = document.createElement("span");
        cap.className = "seasonal-snow-cap";
        cap.setAttribute("aria-hidden", "true");
        cap.innerHTML = '<i></i><i></i><i></i>';
        let startX = 0, startY = 0, dragging = false;
        cap.addEventListener("pointerdown", (event) => {
          if (event.button !== undefined && event.button !== 0) return;
          startX = event.clientX; startY = event.clientY; dragging = true;
          cap.setPointerCapture?.(event.pointerId);
          cap.classList.add("is-grabbed");
          event.preventDefault();
        });
        cap.addEventListener("pointermove", (event) => {
          if (!dragging) return;
          const dx = event.clientX - startX;
          cap.style.setProperty("--snow-push-x", Math.max(-130, Math.min(130, dx)) + "px");
        });
        const release = (event) => {
          if (!dragging) return;
          dragging = false;
          const dx = event.clientX - startX, dy = event.clientY - startY;
          cap.classList.remove("is-grabbed");
          if (dx > 22) {
            cap.classList.add("is-rolling");
            cap.style.setProperty("--snow-roll-x", Math.max(90, Math.min(190, dx + 70)) + "px");
            window.setTimeout(() => {
              cap.remove();
              if (host.isConnected && [11, 0, 1].includes(new Date().getMonth())) {
                window.setTimeout(() => attach(host), 900);
              }
            }, 3500);
          } else {
            cap.style.removeProperty("--snow-push-x");
          }
        };
        cap.addEventListener("pointerup", release);
        cap.addEventListener("pointercancel", release);
        host.appendChild(cap);
      });
    };
    attach();
    if (!seasonalSnowCapObserver) {
      seasonalSnowCapObserver = new MutationObserver((records) => {
        records.forEach((record) => record.addedNodes.forEach((node) => {
          if (node.nodeType === Node.ELEMENT_NODE) attach(node);
        }));
      });
      seasonalSnowCapObserver.observe(document.body, { childList: true, subtree: true });
    }
  }

  function openShareModal(type, contentId) {
    const isReel = type === "reel";
    state.shareSelectedUserIds = new Set();
    const selectedCount = $("#share-selected-count");
    if (selectedCount) selectedCount.textContent = "0";
    const selectedSendButton = $("#share-send-selected");
    if (selectedSendButton) selectedSendButton.disabled = true;
    const url = `${location.origin}/?${isReel ? "reel" : "post"}=${encodeURIComponent(contentId)}`;
    const reel = isReel ? state.reels.find((item) => Number(item.id) === Number(contentId)) : null;
    state.shareContent = { type: isReel ? "reel" : "post", id: Number(contentId), url, mediaUrl: reel?.media_url || "", mediaType: reel?.media_type || "video" };
    $("#share-modal").classList.toggle("share-reel-mode", isReel);
    $("#share-modal-title").textContent = isReel ? "Reelni yuborish" : "Postni yuborish";
    $("#share-modal-preview").innerHTML = `
      <span class="share-preview-type">${isReel ? "REELS" : "POST"}</span>
      <span class="share-preview-details"><strong>${isReel ? "Videoni ulashing" : "Postni ulashing"}</strong><a class="share-link-box" href="${esc(url)}" target="_blank" rel="noopener noreferrer"><span class="share-link-text">${esc(url)}</span><span class="share-link-open">Ochish ↗</span></a></span>
      <button type="button" class="btn btn-primary btn-sm share-copy-btn" data-action="copy-share-link"><span aria-hidden="true">⧉</span> Nusxalash</button>
      ${isReel && reel?.media_type === "video" ? '<button type="button" class="btn btn-secondary btn-sm share-copy-btn share-direct-link-btn" data-action="copy-reel-media-link"><span aria-hidden="true">⬇</span> Tarona bot uchun video linki</button>' : ""}
    `;
    $("#share-user-search").value = "";
    $("#share-modal").classList.remove("hidden");
    loadSharePeople("");
    setTimeout(() => $("#share-user-search")?.focus(), 80);
  }

  async function loadSharePeople(query = "") {
    const list = $("#share-user-list");
    if (!list) return;
    const term = String(query || "").trim();
    list.innerHTML = `<div class="drawer-empty">Foydalanuvchilar yuklanmoqda...</div>`;
    try {
      const data = await api(`/api/messages/people${term ? `?q=${encodeURIComponent(term)}` : ""}`);
      if ($("#share-user-search")?.value.trim() !== term) return;
      const users = data.users || [];
      list.innerHTML = users.length
        ? users.map((user) => `
            <div class="share-person-row">
              <img class="avatar md" src="${esc(avatarUrl(user))}" alt="" />
              <span class="share-person-info">
                <strong data-user-content>${esc(user.username)}${verifiedHtml(user.is_verified)}</strong>
                <small>${esc(user.full_name || "")}</small>
              </span>
              <button type="button" class="btn ${state.shareSelectedUserIds.has(Number(user.id)) ? "btn-primary is-selected" : "btn-secondary"} btn-sm share-send-btn" data-action="share-toggle-user" data-user-id="${user.id}" aria-pressed="${state.shareSelectedUserIds.has(Number(user.id))}">${state.shareSelectedUserIds.has(Number(user.id)) ? "Tanlandi" : "Tanlash"}</button>
            </div>
          `).join("")
        : `<div class="drawer-empty">${term ? "Foydalanuvchi topilmadi." : "Hozircha obuna yoki suhbatlaringizdagi odam yo‘q. Qidiruv orqali toping."}</div>`;
    } catch (err) {
      list.innerHTML = `<div class="drawer-empty">${esc(err.message)}</div>`;
    }
  }

  async function sendSharedContent(userId, button) {
    const shared = state.shareContent;
    const recipientId = Number(userId);
    if (!shared || !Number.isInteger(recipientId) || recipientId <= 0) return;
    button.disabled = true;
    const originalText = button.textContent;
    button.textContent = "Yuborilmoqda...";
    const messageBody = shared.type === "reel"
      ? `__KADIRAGRAM_REEL__:${shared.id}:${shared.mediaUrl}`
      : `🖼️ Postni ko‘ring: ${shared.url}`;
    try {
      await api(`/api/messages/${recipientId}`, {
        method: "POST",
        body: { body: messageBody },
      });
      button.textContent = "Yuborildi";
      button.classList.add("is-sent");
      loadChatConversations();
    } catch (err) {
      button.disabled = false;
      button.textContent = originalText || "Yuborish";
      showToast(err.message, "alert");
    }
  }

  async function sendSharedContentToSelected(button) {
    const ids = [...(state.shareSelectedUserIds || new Set())];
    if (!state.shareContent || !ids.length || button?.disabled) return;
    button.disabled = true;
    const original = button.textContent;
    button.textContent = "Yuborilmoqda...";
    const shared = state.shareContent;
    const messageBody = shared.type === "reel"
      ? `__KADIRAGRAM_REEL__:${shared.id}:${shared.mediaUrl}`
      : `🖼️ Postni ko‘ring: ${shared.url}`;
    const failures = [];
    for (const recipientId of ids) {
      try {
        await api(`/api/messages/${recipientId}`, {
          method: "POST",
          body: { body: messageBody },
        });
      } catch (error) {
        failures.push(error?.message || String(recipientId));
      }
    }
    button.disabled = false;
    button.textContent = original;
    if (failures.length) {
      showToast(`${ids.length - failures.length} ta yuborildi, ${failures.length} tasiga yuborilmadi.`, "alert");
    } else {
      closeModal("share-modal");
      state.shareSelectedUserIds.clear();
      loadChatConversations();
    }
  }

  function readReceiptLabel(readAt) {
    if (!readAt) return "";
    return String(navigator.language || "").toLowerCase().startsWith("ru") ? "Просмотрено" : "O‘qildi";
  }

  function formatReadAt(readAt) {
    if (!readAt) return "";
    const date = new Date(readAt);
    if (Number.isNaN(date.getTime())) return "";
    return new Intl.DateTimeFormat(navigator.language || "uz-UZ", {
      day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit"
    }).format(date);
  }
  function renderChatMessage(message) {
    const mine = Number(message.sender_id) === Number(state.user?.id);
    const mediaMessage = String(message.body || "").startsWith("__KADIRAGRAM_MEDIA__:");
    const callMessage = String(message.body || "").startsWith("__KADIRAGRAM_CALL__:");
    const deleted = Boolean(message.deleted_for_everyone) || message.body === "__KADIRAGRAM_DELETED__";
    const edited = Boolean(message.edited_at);
    const reactions = Array.isArray(message.reactions) ? message.reactions : [];
    const reactionHtml = reactions.length ? `<div class="chat-message-reactions">${reactions.map((item) =>
      `<button type="button" class="chat-reaction-chip ${item.reacted_by_me ? "selected" : ""}" data-reaction-emoji="${esc(item.emoji)}" aria-label="Reaksiya ${esc(item.emoji)}">${esc(item.emoji)}<small>${Number(item.count) > 1 ? Number(item.count) : ""}</small></button>`
    ).join("")}</div>` : "";
    return `
      <div class="chat-message-row ${mine ? "mine" : "theirs"}" data-message-id="${message.id}" data-created-at="${esc(message.created_at)}" data-message-body="${esc(message.body || "")}" data-message-media="${mediaMessage ? "1" : "0"}" data-message-call="${callMessage ? "1" : "0"}" data-message-deleted="${deleted ? "1" : "0"}">
        <div class="chat-message-bubble">
          <div class="chat-message-text">${renderChatMessageBody(message.body, Boolean(message.is_read), mine)}</div>
          <div class="chat-message-meta">${timeAgo(message.created_at)}${edited ? " · tahrirlangan" : ""}${mine && message.is_read ? ` · ${esc(readReceiptLabel(message.read_at))} · ${esc(formatReadAt(message.read_at))}` : ""}</div>
          ${reactionHtml}
        </div>
      </div>
    `;
  }

  function appendChatMessage(message) {
    const list = $("#chat-messages");
    if (list.querySelector(`.chat-message-row[data-message-id="${message.id}"]`)) return;
    list.querySelector(".chat-start-hint")?.remove();
    list.insertAdjacentHTML("beforeend", renderChatMessage(message));
    list.scrollTop = list.scrollHeight;
  }

  async function loadProfile(username) {
    try {
      const isOwnProfileRequest = String(username).toLowerCase() === String(state.user?.username || "").toLowerCase();
      const data = await api(isOwnProfileRequest
        ? "/api/users/me/profile"
        : `/api/profiles?username=${encodeURIComponent(username)}`);
      const u = data.user;
      if (!u) throw new Error("Profil ma'lumotlari topilmadi.");
      if (
        state.currentView !== "profile" ||
        state.activeProfileUsername?.toLowerCase() !== username.toLowerCase()
      ) {
        return;
      }
      const isMe = Number(u.id) === Number(state.user?.id);
      state.activeProfileUsername = u.username;
      state.activeProfileUserId = u.id;
      $("#mobile-profile-username").textContent = "Kadiragram";
      if (isMe) {
        state.user = { ...state.user, ...u };
        syncMyAvatars();
      }

      $("#profile-saved-tab").classList.toggle("hidden", !isMe);
      $$("[data-profile-tab]").forEach((t) => t.classList.toggle("active", t.getAttribute("data-profile-tab") === state.profileTab));

      $("#profile-header").innerHTML = `
        <div class="profile-avatar-col">
          <span class="avatar-wrap" data-presence-user="${u.id}">
            <img class="avatar xl" src="${esc(avatarUrl(u))}" alt="${esc(u.username)}" />
            ${onlineDotHtml(u.id)}
          </span>
          ${isMe ? `<button type="button" class="profile-story-add" data-action="open-create-story" aria-label="Hikoya qo'shish">${ICONS.plus}</button>` : ""}
        </div>
        <div class="profile-info-col">
          <div class="profile-top-row">
            <div class="profile-name-stack">
              <h2 class="profile-username">${esc(u.username)}${verifiedHtml(u.is_verified)}</h2>
              <div class="profile-bio-name">${esc(u.full_name || u.username)}</div>
            </div>
            <div class="profile-actions">
              ${
                isMe
                  ? `<button type="button" class="btn btn-secondary btn-sm" id="open-edit-profile-btn" data-action="open-edit-profile">Profilni tahrirlash</button><button type="button" class="btn btn-secondary btn-sm" data-action="share-profile">Profilni ulashish</button>`
                  : `<button type="button" class="btn btn-secondary btn-sm" data-action="open-chat-user" data-user-id="${u.id}">Xabar</button>
                     <button type="button" class="btn ${u.is_following || u.follow_request_pending ? "btn-secondary" : "btn-primary"} btn-sm" data-follow-btn="${esc(u.username)}" data-profile-follow="1">${u.is_following ? "Obuna bo'lingan" : u.follow_request_pending ? "So'rov yuborildi" : "Obuna bo'lish"}</button>`
              }
              <div class="profile-more-wrap">
                <button type="button" class="icon-btn profile-more-btn" data-action="toggle-profile-menu" aria-label="Qo‘shimcha amallar" aria-expanded="false" title="Qo‘shimcha amallar">
                  <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="1.8" fill="currentColor"/><circle cx="12" cy="12" r="1.8" fill="currentColor"/><circle cx="19" cy="12" r="1.8" fill="currentColor"/></svg>
                </button>
                <div class="profile-more-menu hidden" id="profile-more-menu">
                  ${isMe ? `<button type="button" data-action="open-settings">${ICONS.settings || ""} Sozlamalar</button>` : ""}
                  <button type="button" data-action="share-profile">Profilni ulashish</button>
                  ${!isMe ? `<button type="button" class="danger" data-action="block-user" data-user-id="${Number(u.id)}" data-username="${esc(u.username)}">Bloklash</button>` : ""}
                </div>
              </div>
              <button type="button" class="icon-btn profile-find-btn" data-nav="search" aria-label="Odamlarni topish" title="Odamlarni topish"><span class="nav-svg">${ICONS.userPlus}</span></button>
            </div>
          </div>
          <div class="profile-stats">
            <span><strong>${u.posts_count}</strong> post</span>
            <span><strong>${u.reels_count || 0}</strong> reels</span>
            <button type="button" class="stat-btn" data-open-list="followers" data-username="${esc(u.username)}"><strong id="profile-followers-count">${u.followers_count}</strong> obunachi</button>
            <button type="button" class="stat-btn" data-open-list="following" data-username="${esc(u.username)}"><strong>${u.following_count}</strong> obuna</button>
          </div>
          <div class="profile-bio-block">
            ${u.bio ? `<div class="profile-bio-text">${esc(u.bio)}</div>` : ""}
            ${renderWebsiteLink(u.website)}
          </div>
        </div>
      `;

      const completionSteps = [
        Boolean(u.avatar_url),
        Boolean(u.full_name && u.full_name !== u.username),
        Boolean(u.bio),
        Number(u.following_count) > 0,
      ];
      const completedSteps = completionSteps.filter(Boolean).length;
      const completion = $("#profile-completion");
      if (isMe && completedSteps < completionSteps.length) {
        completion.classList.remove("hidden");
        completion.innerHTML = `
          <div class="profile-completion-heading">
            <div><h3>Profilingizni to'ldiring</h3><p>${completedSteps} / ${completionSteps.length} qadam bajarildi</p></div>
            <span class="profile-completion-count">${Math.round((completedSteps / completionSteps.length) * 100)}%</span>
          </div>
          <div class="profile-completion-track"><span style="width:${(completedSteps / completionSteps.length) * 100}%"></span></div>
          <div class="profile-completion-cards">
            <article class="profile-completion-card">
              <span class="profile-completion-icon">${ICONS.userPlus}</span>
              <h4>Profilingizni taniting</h4>
              <p>Ism va qisqacha ma'lumot qo'shib, profilingizni boshqalarga tanishtiring.</p>
              <button type="button" class="btn btn-secondary btn-sm" data-action="settings-edit-profile">Profilni tahrirlash</button>
            </article>
            <article class="profile-completion-card">
              <span class="profile-completion-icon">${ICONS.search}</span>
              <h4>Do'stlaringizni toping</h4>
              <p>Qiziqarli akkauntlarni topib, ularga obuna bo'ling.</p>
              <button type="button" class="btn btn-secondary btn-sm" data-nav="search">Odamlarni topish</button>
            </article>
          </div>`;
      } else {
        completion.classList.add("hidden");
        completion.innerHTML = "";
      }

      const profileTabs = $("#profile-tabs");
      profileTabs.classList.toggle("hidden", !u.can_view_content);
      if (!u.can_view_content) {
        $("#profile-grid").innerHTML = `
          <div class="empty-state private-profile-notice" style="grid-column: 1 / -1;">
            <span class="empty-icon">${ICONS.lock}</span>
            <h3>Bu akkaunt yopiq</h3>
            <p>${u.follow_request_pending ? "Obuna so'rovingiz tasdiqlanishini kuting." : "Postlar va reelslarni ko'rish uchun obuna so'rovi yuboring."}</p>
          </div>
        `;
        return;
      }

      if (state.profileTab === "saved" && isMe) {
        const saved = await api("/api/posts/saved");
        renderMediaGrid($("#profile-grid"), saved.posts || [], "Saqlangan postlar hali yo'q");
      } else if (state.profileTab === "reposts") {
        const reposts = data.reposts || [];
        if (!reposts.length) {
          $("#profile-grid").innerHTML = `<div class="empty-state" style="grid-column:1/-1;"><span class="empty-icon">${ICONS.repeat}</span><h3>Hali repost yo'q</h3></div>`;
        } else {
          $("#profile-grid").innerHTML = reposts.map((item) => {
            const isReel = item.content_type === "reel";
            const mediaUrl = isReel ? item.media_url : item.image_url;
            const actionAttrs = isReel
              ? `data-nav="reels" data-nav-param="${item.id}"`
              : `data-action="open-post" data-post-id="${item.id}"`;
            const media = isReel
              ? (item.media_type === "video"
                ? `<video src="${esc(mediaUrl)}" muted playsinline loop preload="metadata" style="--reel-media-scale:${reelScaleValue(item)}"></video>`
                : `<img src="${esc(mediaUrl)}" alt="" />`)
              : renderMediaElement(mediaUrl, item.media_type, { muted: true, loop: true, controls: false, alt: item.caption || "Post" });
            return `<div class="grid-tile profile-repost-tile" ${actionAttrs}>
              ${media}
              <span class="profile-repost-mark" aria-label="Repost" title="Repost">${ICONS.repeat}</span>
              <div class="grid-overlay"><span><span class="inline-icon">${ICONS.heartFilled}</span>${item.likes_count || 0}</span><span><span class="inline-icon">${ICONS.comment}</span>${item.comments_count || 0}</span></div>
            </div>`;
          }).join("");
        }
      } else if (state.profileTab === "reels") {
        const reels = data.reels || [];
        if (!reels.length) {
          $("#profile-grid").innerHTML = `<div class="empty-state" style="grid-column: 1 / -1;"><span class="empty-icon">${ICONS.reels}</span><h3>Hali reels joylanmagan</h3></div>`;
        } else {
          $("#profile-grid").innerHTML = reels
            .map(
              (reel) => `
              <div class="grid-tile" data-nav="reels" data-nav-param="${reel.id}">
                ${
                  reel.media_type === "video"
                    ? `<video src="${esc(reel.media_url)}" muted playsinline loop preload="metadata" style="--reel-media-scale:${reelScaleValue(reel)}"></video>`
                    : `<img src="${esc(reel.media_url)}" alt="" />`
                }
                <span class="profile-reel-views" aria-label="Ko‘rishlar soni"><span class="inline-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg></span>${Number(reel.views_count) || 0}</span>
                <div class="grid-overlay"><span><span class="inline-icon">${ICONS.heartFilled}</span>${reel.likes_count}</span><span><span class="inline-icon">${ICONS.comment}</span>${reel.comments_count}</span></div>
              </div>`
            )
            .join("");
        }
      } else {
        renderMediaGrid($("#profile-grid"), data.posts || [], "Hali postlar joylanmagan");
      }
    } catch (err) {
      showToast(err.message, "alert");
    }
  }

  async function openPostModal(postId) {
    try {
      const data = await api(`/api/posts/${postId}`);
      const p = data.post;
      state.activePostId = p.id;
      const isOwner = p.user_id === state.user?.id;

      $("#post-modal-content").innerHTML = `
        <div class="pm-media" data-dbl-like="${p.id}">
          ${renderMediaElement(p.image_url, p.media_type, { className: `flt-${p.filter_name || "normal"}`, alt: p.caption || "Post" })}
          <div class="heart-burst" aria-hidden="true">${ICONS.heartFilled}</div>
        </div>
        <div class="pm-side">
          <header class="post-header" style="border-bottom:1px solid var(--border-subtle);">
            <div class="post-author" data-open-profile="${esc(p.username)}" data-close-first="post-modal">
              <img class="avatar sm" src="${esc(avatarUrl(p))}" alt="${esc(p.username)}" />
              <div class="post-author-meta">
                <span class="post-username">${esc(p.username)}${verifiedHtml(p.is_verified)}</span>
                ${p.location ? `<span class="post-location">${esc(p.location)}</span>` : ""}
              </div>
            </div>
            ${isOwner ? `<button type="button" class="icon-btn" data-action="delete-post" data-post-id="${p.id}" title="O'chirish">${ICONS.trash}</button>` : ""}
          </header>

          <div class="pm-comments" id="pm-comments-list">
            ${
              p.caption
                ? `<div class="comment-row">
                    <img class="avatar sm" src="${esc(avatarUrl(p))}" alt="" />
                    <div class="comment-content">
                      <strong data-user-content>${esc(p.username)}</strong> ${formatCaption(p.caption)}
                      <div class="comment-meta"><span>${timeAgo(p.created_at)}</span></div>
                    </div>
                  </div>`
                : ""
            }
            ${(p.comments || []).map(renderModalComment).join("")}
          </div>

          <div class="pm-footer">
            <div class="post-actions">
              <div class="post-actions-left">
                <button type="button" class="action-btn ${p.is_liked ? "liked" : ""}" id="pm-like-btn" data-action="like" data-post-id="${p.id}">
                  ${p.is_liked ? ICONS.heartFilled : ICONS.heart}
                </button>
                <button type="button" class="action-btn" data-action="share-post" data-post-id="${p.id}">
                  ${ICONS.share}
                </button>
                <button type="button" class="action-btn ${p.is_reposted ? "reposted" : ""}" data-action="repost-post" data-post-id="${p.id}" aria-label="Repost" title="Repost">
                  ${p.is_reposted ? ICONS.repeatFilled : ICONS.repeat}
                </button>
              </div>
              <button type="button" class="action-btn ${p.is_bookmarked ? "bookmarked" : ""}" id="pm-bookmark-btn" data-action="bookmark" data-post-id="${p.id}">
                ${p.is_bookmarked ? ICONS.bookmarkFilled : ICONS.bookmark}
              </button>
            </div>
            <div style="padding:0 14px 8px;">
              <div class="post-likes" id="pm-likes-count">${p.likes_count} ta like</div>
              <div style="font-size:0.75rem;color:var(--text-muted);margin-top:2px;">${timeAgo(p.created_at)}</div>
            </div>
            <form class="post-comment-form" data-comment-form="${p.id}" data-in-modal="1">
              <input type="text" placeholder="Izoh yozing..." maxlength="600" />
              <button type="submit">Yuborish</button>
            </form>
          </div>
        </div>
      `;
      $("#post-modal").classList.remove("hidden");
    } catch (err) {
      showToast(err.message, "alert");
    }
  }

  async function openPostCommentsSheet(postId) {
    const modal = $("#post-comments-modal");
    const list = $("#post-comments-list");
    if (!modal || !list) { showToast("Izohlar paneli topilmadi.", "alert"); return; }
    try {
      const data = await api("/api/posts/" + Number(postId));
      const post = data.post;
      state.activePostId = Number(post.id);
      list.innerHTML = (post.comments || []).map(renderModalComment).join("");
      $("#post-comments-form").dataset.commentForm = String(post.id);
      $("#post-comments-input").value = "";
      $("#post-comments-avatar").src = avatarUrl(state.user || {});
      modal.classList.remove("hidden");
      requestAnimationFrame(() => { list.scrollTop = list.scrollHeight; $("#post-comments-input")?.focus(); });
    } catch (error) { showToast(error?.message || "Izohlarni yuklashda xato.", "alert"); }
  }

  function replyHtml(r) {
    const avatar = r.is_owner ? `<img class="avatar xs" src="${esc(avatarUrl(r))}" alt="" style="vertical-align:middle;margin-right:6px;" />` : "";
    return `<div class="comment-reply" style="margin-top:6px;">${avatar}<strong data-open-profile="${esc(r.username)}">${esc(r.username)}</strong> ${formatCaption(r.body)}</div>`;
  }

  // Video egasining javobi ochiq turadi, qolganlari tugma ostida.
  function renderReplies(replies = []) {
    const owner = replies.filter((r) => r.is_owner);
    const others = replies.filter((r) => !r.is_owner);
    return `<div class="comment-replies">${owner.map(replyHtml).join("")}
      <button type="button" class="comment-reply-btn kg-more-replies${others.length ? "" : " hidden"}" style="display:block;margin-top:6px;">Yana ${others.length} ta javob ko'rish</button>
      <div class="kg-other-replies hidden">${others.map(replyHtml).join("")}</div></div>`;
  }

  function addReply(row, reply) {
    const box = row?.querySelector(".comment-replies");
    if (!box) return;
    if (reply.is_owner) {
      box.insertAdjacentHTML("afterbegin", replyHtml(reply));
      return;
    }
    box.querySelector(".kg-other-replies").insertAdjacentHTML("beforeend", replyHtml(reply));
    box.querySelector(".kg-other-replies").classList.remove("hidden");
    box.querySelector(".kg-more-replies").classList.add("hidden");
  }

  function renderReelComment(c) {
    return `
      <div class="comment-row reel-comment-row">
        <img class="avatar reel-comment-avatar" src="${esc(avatarUrl(c))}" alt="" />
        <div class="comment-content">
          <strong data-open-profile="${esc(c.username)}" data-close-first="reel-comments-modal">${esc(c.username)}${verifiedHtml(c.is_verified)}</strong>
          <div class="reel-comment-body">${formatCaption(c.body)}</div>
          <div class="comment-meta"><span>${timeAgo(c.created_at)}</span>
            <button type="button" class="comment-reply-btn" data-reel-reply="${c.id}" data-username="${esc(c.username)}">Javob berish</button></div>
          ${renderReplies(c.replies)}
          <form class="comment-reply-form hidden" data-reel-reply-form="${c.id}">
            <input type="text" maxlength="600" placeholder="Javob yozing..." />
            <button type="submit">Yuborish</button>
          </form>
        </div>
      </div>`;
  }

  document.addEventListener("click", (event) => {
    const more = event.target.closest(".kg-more-replies");
    if (more) {
      more.nextElementSibling.classList.remove("hidden");
      more.classList.add("hidden");
    }
    const reply = event.target.closest("[data-reel-reply]");
    if (reply) {
      const form = reply.closest(".comment-content").querySelector("[data-reel-reply-form]");
      form.classList.toggle("hidden");
      form.querySelector("input").focus();
    }
  }, true);

  document.addEventListener("submit", async (event) => {
    const form = event.target.closest("[data-reel-reply-form]");
    if (!form) return;
    event.preventDefault();
    const input = form.querySelector("input");
    const button = form.querySelector('[type="submit"]');
    const body = input.value.trim();
    if (!body || button.disabled) return;
    button.disabled = true;
    try {
      const result = await api(`/api/reel-comments/${form.dataset.reelReplyForm}/replies`, { method: "POST", body: { body } });
      addReply(form.closest(".comment-row"), result.reply);
      input.value = "";
      form.classList.add("hidden");
    } catch (error) { showToast(error.message, "alert"); }
    finally { button.disabled = false; }
  }, true);

  // "@" yozilganda foydalanuvchilar ro'yxati chiqadi.
  (() => {
    const fields = "#reel-comment-input, #post-comments-input, #create-caption, form[data-comment-form] input, [data-reply-form] input, [data-reel-reply-form] input, .insta-person textarea";
    const list = document.createElement("div");
    list.style.cssText = "position:fixed;z-index:2147483647;display:none;overflow-y:auto;max-height:220px;background:var(--surface,#16181d);color:var(--text,#fff);border:1px solid var(--border,#333);border-radius:12px;";
    let field = null, turn = 0;
    const hide = () => { list.style.display = "none"; turn++; };
    const pick = (username) => {
      const at = field.selectionStart;
      const before = field.value.slice(0, at).replace(/@[A-Za-z0-9._]*$/, `@${username} `);
      field.value = before + field.value.slice(at);
      field.focus();
      field.setSelectionRange(before.length, before.length);
      field.dispatchEvent(new Event("input", { bubbles: true }));
    };
    document.addEventListener("input", async (event) => {
      const target = event.target;
      if (!target.matches?.(fields)) return;
      const match = target.value.slice(0, target.selectionStart).match(/(^|\s)@([A-Za-z0-9._]*)$/);
      if (!match) return hide();
      field = target;
      const mine = ++turn;
      try {
        const data = await api(`/api/mention-users?q=${encodeURIComponent(match[2])}`);
        if (mine !== turn) return;
        if (!data.users.length) return hide();
        list.innerHTML = data.users.map((u) => `<button type="button" data-mention="${esc(u.username)}" style="display:flex;align-items:center;gap:10px;width:100%;padding:8px 12px;background:none;border:0;color:inherit;font:inherit;text-align:left;"><img class="avatar xs" src="${esc(avatarUrl(u))}" alt="" />${esc(u.username)}</button>`).join("");
        if (!list.isConnected) document.body.appendChild(list);
        const box = field.getBoundingClientRect();
        list.style.display = "block";
        list.style.left = `${box.left}px`;
        list.style.width = `${Math.max(box.width, 220)}px`;
        list.style.top = `${Math.max(8, box.top - list.offsetHeight - 6)}px`;
      } catch (_) { hide(); }
    }, true);
    list.addEventListener("pointerdown", (event) => event.preventDefault());
    window.addEventListener("click", (event) => {
      const item = event.target.closest?.("[data-mention]");
      if (item && list.contains(item)) {
        event.preventDefault(); event.stopImmediatePropagation();
        pick(item.dataset.mention);
        hide();
      } else if (event.target !== field) hide();
    }, true);
  })();

  function renderModalComment(c) {
    const canDelete = c.user_id === state.user?.id;
    return `
      <div class="comment-row" data-comment-id="${c.id}">
        <img class="avatar sm" src="${esc(avatarUrl(c))}" alt="${esc(c.username)}" />
        <div class="comment-content">
          <strong style="cursor:pointer;" data-open-profile="${esc(c.username)}" data-close-first="post-modal">${esc(c.username)}</strong>
          ${formatCaption(c.body)}
          <div class="comment-meta">
            <span>${timeAgo(c.created_at)}</span>
            <button type="button" class="comment-like-btn ${c.is_liked ? "liked" : ""}" data-comment-like="${c.id}" aria-label="Kommentga like">${c.is_liked ? ICONS.heartFilled : ICONS.heart} <span>${c.likes_count || 0}</span></button>
            <button type="button" class="comment-reply-btn" data-comment-reply="${c.id}">Javob berish</button>
            ${canDelete ? `<button type="button" class="comment-del-btn" data-action="delete-comment" data-comment-id="${c.id}">O'chirish</button>` : ""}
          </div>
          ${renderReplies(c.replies)}
          <form class="comment-reply-form hidden" data-reply-form="${c.id}">
            <input type="text" maxlength="600" placeholder="Javob yozing..." />
            <button type="submit">Yuborish</button>
          </form>
        </div>
      </div>
    `;
  }

  function appendModalComment(comment) {
    const list = $("#post-comments-modal:not(.hidden) #post-comments-list") || $("#pm-comments-list");
    if (!list || list.querySelector(`.comment-row[data-comment-id="${comment.id}"]`)) return;
    list.insertAdjacentHTML("beforeend", renderModalComment(comment));
    list.scrollTop = list.scrollHeight;
  }

  function closeAllDrawers() {
    $("#search-drawer")?.classList.add("hidden");
    $("#notifications-drawer")?.classList.add("hidden");
    $("#drawer-backdrop")?.classList.add("hidden");
  }

  function toggleDrawer(id) {
    const target = $(`#${id}`);
    const isHidden = target.classList.contains("hidden");
    closeAllDrawers();
    if (isHidden) {
      target.classList.remove("hidden");
      $("#drawer-backdrop").classList.remove("hidden");
      if (id === "search-drawer") {
        setTimeout(() => $("#drawer-search-input")?.focus(), 50);
      } else if (id === "notifications-drawer") {
        loadNotifications();
      }
    }
  }

  async function loadNotifications() {
    try {
      await api("/api/notifications/read", { method: "POST" });
      const data = await api("/api/notifications");
      state.unreadNotifs = 0;
      updateNotifBadge();
      const list = $("#notifications-list");
      const items = data.notifications || [];
      if (!items.length) {
        list.innerHTML = `<div class="drawer-empty">Bildirishnomalar hozircha yo'q 🔔</div>`;
        return;
      }
      list.innerHTML = items
        .map(
          (n) => `
          <div class="notif-item ${n.is_read ? "" : "unread"}" data-notif-post="${n.post_id || ""}" data-notif-reel="${n.reel_id || ""}" data-notif-user="${esc(n.actor_username)}">
            <img class="avatar sm" src="${esc(avatarUrl({ avatar_url: n.actor_avatar_url, username: n.actor_username, full_name: n.actor_full_name }))}" alt="" />
            <div class="notif-text">
              <strong data-user-content>${esc(n.actor_username)}</strong> ${esc(n.message)}
              <span class="notif-time">${timeAgo(n.created_at)}</span>
            </div>
            ${n.post_image_url ? renderMediaElement(n.post_image_url, null, { className: "notif-thumb", controls: false, muted: true }) : ""}
            ${n.reel_media_url ? renderMediaElement(n.reel_media_url, "video", { className: "notif-thumb", controls: false, muted: true }) : ""}
          </div>`
        )
        .join("");
    } catch (_) {}
  }

  let searchTimer = null;
  function handleDrawerSearch(query) {
    clearTimeout(searchTimer);
    const body = $("#drawer-search-results");
    if (!query.trim()) {
      body.innerHTML = `<div class="drawer-empty"><span class="empty-icon">${ICONS.search}</span>Qidirish uchun matn kiriting</div>`;
      return;
    }
    searchTimer = setTimeout(async () => {
      try {
        const data = await api(`/api/search?q=${encodeURIComponent(query.trim())}`);
        let html = "";
        if (data.hashtags?.length) {
          html += `<div class="tags-row" style="padding:4px 0 8px;">${data.hashtags
            .map((t) => `<button type="button" class="tag-chip" data-jump-tag="${esc(t.tag)}">#${esc(t.tag)} (${t.count})</button>`)
            .join("")}</div>`;
        }
        if (data.users?.length) {
          html += data.users
            .map(
              (u) => `
              <div class="user-row" style="padding:8px 4px;">
                <img class="avatar sm" src="${esc(avatarUrl(u))}" alt="" />
                <div class="user-row-info" data-open-profile="${esc(u.username)}">
                  <div class="user-row-username">${esc(u.username)}${verifiedHtml(u.is_verified)}</div>
                  <div class="user-row-sub">${esc(u.full_name)} · ${u.followers_count} obunachi</div>
                </div>
              </div>`
            )
            .join("");
        }
        if (data.posts?.length) {
          html += `<div class="media-grid" style="margin-top:10px;">${data.posts
            .slice(0, 9)
            .map(
              (p) =>
                `<div class="grid-tile" data-action="open-post" data-post-id="${p.id}">${renderMediaElement(p.image_url, p.media_type, { controls: false, muted: true, loop: true })}</div>`
            )
            .join("")}</div>`;
        }
        body.innerHTML = html || `<div class="drawer-empty">Hech narsa topilmadi 😕</div>`;
      } catch (_) {}
    }, 240);
  }

  async function openEditProfileModal() {
    const modal = $("#edit-profile-modal");
    if (!modal) { showToast("Profil tahrirlash oynasi topilmadi.", "alert"); return; }
    // Recover the signed-in user if the profile view rendered before auth state settled.
    if (!state.user) {
      try {
        const me = await api("/api/auth/me");
        state.user = me.user;
      } catch (error) {
        showToast(error?.message || "Profil ma'lumotlarini yuklab bo'lmadi. Qayta kiring.", "alert");
        return;
      }
    }
    if (!state.user) {
      showToast("Profil ma'lumotlari topilmadi. Qayta kiring.", "alert");
      return;
    }
    const setText = (selector, value) => { const el = $(selector); if (el) el.textContent = value; };
    const setValue = (selector, value) => { const el = $(selector); if (el) el.value = value || ""; };
    setText("#edit-username-label", `@${state.user.username}`);
    setValue("#edit-username", state.user.username);
    setValue("#edit-full-name", state.user.full_name);
    setValue("#edit-bio", state.user.bio);
    setValue("#edit-website", state.user.website);
    const avatar = $("#edit-avatar-preview");
    if (avatar) avatar.src = avatarUrl(state.user);
    $("#edit-profile-error")?.classList.add("hidden");
    modal.classList.remove("hidden");
  }

  async function shareProfile() {
    const username = state.activeProfileUsername || state.user?.username;
    if (!username) return;
    const url = new URL("/", location.origin);
    url.searchParams.set("profile", username);
    try {
      if (navigator.share) {
        await navigator.share({
          title: `@${username} · Kadiragram`,
          text: `@${username} profilini ko'ring`,
          url: url.href,
        });
      } else if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(url.href);
        showToast("Profil havolasi nusxalandi.", "link");
      } else {
        showToast(url.href, "link");
      }
    } catch (err) {
      if (err.name !== "AbortError") showToast(err.message, "alert");
    }
  }


  // Face-tracked story effects: these follow the user's face instead of acting as color filters only.
  const CAMERA_EFFECTS = [
    { key: "sparkle", label: "Glam", icon: "✨", filter: "brightness(1.06) saturate(1.08)", faceEffect: "sparkle", look: { smooth: 0.45, lips: '190,45,75', blush: '235,100,115', shadow: '150,95,60', lashes: true, glow: true } },
    { key: "lashes", label: "Kiprik", icon: "👁️", filter: "brightness(1.05)", faceEffect: "lashes", look: { smooth: 0.35, lips: '195,90,100', lashes: true } },
    { key: "cat", label: "Cat Eye", icon: "🖤", filter: "contrast(1.04)", faceEffect: "cat", look: { smooth: 0.4, lips: '165,25,45', shadow: '60,40,45', lashes: true, wing: true } },
    { key: "rose", label: "Rose", icon: "🌹", filter: "brightness(1.07) saturate(1.1)", faceEffect: "rose", look: { smooth: 0.45, lips: '180,25,65', blush: '240,80,125', shadow: '180,80,110', lashes: true } },
    { key: "doll", label: "Doll", icon: "🎀", filter: "brightness(1.1) contrast(.95)", faceEffect: "doll", look: { smooth: 0.6, lips: '230,75,125', blush: '255,120,155', shadow: '215,130,160', lashes: true, glow: true } },
    { key: "pink", label: "Pink", icon: "🌷", filter: "brightness(1.07) saturate(1.14)", faceEffect: "pink", look: { smooth: 0.45, lips: '225,55,115', blush: '255,105,150' } },
    { key: "pearl", label: "Pearl", icon: "🤍", filter: "brightness(1.1) saturate(.96)", faceEffect: "pearl", look: { smooth: 0.55, lips: '205,115,125', shadow: '205,185,215', glow: true } },
    { key: "soft", label: "Soft", icon: "☁️", filter: "brightness(1.08) contrast(.95)", faceEffect: "soft", look: { smooth: 0.65, lips: '200,95,105', blush: '240,130,130' } },
    { key: "natural", label: "Natural", icon: "✦", filter: "none", faceEffect: "none" },
  ];

  function selectedCameraEffect() {
    return CAMERA_EFFECTS.find((effect) => effect.key === state.createFilter) || CAMERA_EFFECTS[0];
  }

  function updateCameraSticker() {
    const sticker = $("#camera-sticker-overlay");
    if (!sticker) return;
    const effect = selectedCameraEffect();
    sticker.classList.toggle("is-sparkle", !!effect.glitter);
    if (effect.glitter) {
      sticker.innerHTML = '<span class="camera-glitter g1">✦</span><span class="camera-glitter g2">✧</span><span class="camera-glitter g3">✦</span><span class="camera-glitter g4">✧</span><span class="camera-glitter g5">✦</span><span class="camera-glitter g6">✧</span>';
    } else {
      sticker.textContent = effect.sticker || "";
    }
    sticker.classList.toggle("hidden", !effect.sticker && !effect.glitter);
  }

  function renderCameraEffects() {
    const strip = $("#camera-effect-strip");
    if (!strip) return;
    strip.innerHTML = CAMERA_EFFECTS.map((effect) => `
      <button type="button" class="camera-effect-option ${effect.key === state.createFilter ? "active" : ""}" data-camera-effect="${effect.key}">
        <span class="camera-effect-icon">${effect.icon}</span><span>${effect.label}</span>
      </button>`).join("");
  }

  // Move the live story/reel camera out of the creation dialog so it behaves like a real page.
  function openCameraCapturePage() {
    const panel = $("#camera-capture-panel");
    if (!panel) return;
    const createModal = $("#create-modal");
    if (!panel.__kgCameraHomeParent) {
      panel.__kgCameraHomeParent = panel.parentNode;
      panel.__kgCameraHomeNext = panel.nextSibling;
      panel.__kgCreateModalWasOpen = !!createModal && !createModal.classList.contains("hidden");
    }
    document.body.appendChild(panel);
    panel.classList.remove("hidden");
    createModal?.classList.add("hidden");
    document.body.classList.add("kg-camera-page-open");
  }

  function closeCameraCapturePage() {
    const panel = $("#camera-capture-panel");
    if (!panel) return;
    const parent = panel.__kgCameraHomeParent;
    const next = panel.__kgCameraHomeNext;
    const reopenModal = panel.__kgCreateModalWasOpen;
    if (parent) {
      if (next && next.parentNode === parent) parent.insertBefore(panel, next);
      else parent.appendChild(panel);
    }
    delete panel.__kgCameraHomeParent;
    delete panel.__kgCameraHomeNext;
    delete panel.__kgCreateModalWasOpen;
    panel.classList.remove("is-live");
    document.body.classList.remove("kg-camera-page-open");
    if (reopenModal) $("#create-modal")?.classList.remove("hidden");
  }

  function stopCameraStream() {
    if (state.cameraHoldTimer) clearTimeout(state.cameraHoldTimer);
    if (state.cameraAutoStopTimer) clearTimeout(state.cameraAutoStopTimer);
    state.cameraHoldTimer = null;
    state.cameraAutoStopTimer = null;
    state.cameraHoldStarted = false;
    if (state.cameraCanvasFrame) cancelAnimationFrame(state.cameraCanvasFrame);
    if (state.cameraFaceOverlayFrame) cancelAnimationFrame(state.cameraFaceOverlayFrame);
    state.cameraFaceOverlayFrame = 0;
    state.cameraFaceResults = null;
    state.cameraFaceOverlay?.remove();
    state.cameraFaceOverlay = null;
    state.cameraCanvasFrame = 0;
    if (state.cameraStream) state.cameraStream.getTracks().forEach((track) => track.stop());
    state.cameraStream = null;
    state.cameraRecorder = null;
    state.cameraChunks = [];
    state.cameraRecording = false;
    const preview = $("#camera-live-preview");
    if (preview) { preview.pause(); preview.srcObject = null; preview.classList.add("hidden"); }
    $("#camera-capture-panel")?.classList.remove("is-live");
    $("#camera-sticker-overlay")?.classList.add("hidden");
    $("#camera-record-btn")?.classList.remove("recording");
    $("#camera-record-btn")?.setAttribute("aria-label", "Yozishni boshlash");
    $("#camera-start-btn")?.classList.remove("hidden");
    $("#camera-record-btn")?.classList.add("hidden");
    $("#camera-switch-btn")?.classList.add("hidden");
    state.cameraTorchEnabled = false;
    $("#camera-flash-btn")?.classList.remove("is-on");
    $("#camera-flash-btn")?.setAttribute("aria-pressed", "false");
    $("#camera-effect-strip")?.classList.add("hidden");
    $("#camera-live-tools")?.classList.add("hidden");
  }

  async function startCameraCapture() {
    // Live broadcasting only needs getUserMedia; MediaRecorder is needed for saving Story/Reel clips, not for a live camera preview.
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia || (!state.kgLiveCameraMode && !window.MediaRecorder)) {
      showToast("Kamera uchun HTTPS va zamonaviy brauzer kerak. Saytni https://kadiragram.onrender.com orqali oching.", "alert");
      return;
    }
    let videoStream = null;
    let audioStream = null;
    try {
      openCameraCapturePage();
      stopCameraStream();
      // Ask for the camera first. A denied/missing microphone must not block Story video.
      videoStream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: {
          facingMode: { ideal: state.cameraFacingMode },
          // 4:3 = the sensor's full field of view; 1080x1920 made iPhones crop/zoom.
          width: { ideal: 1920 },
          height: { ideal: 1440 },
        },
      });
      // Microphone is optional: request it separately and continue silently if unavailable.
      try {
        audioStream = await navigator.mediaDevices.getUserMedia({
          audio: {
            channelCount: 2,
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
          video: false,
        });
      } catch (audioError) {
        console.warn("Kadiragram microphone unavailable; continuing with camera only:", audioError);
        showToast("Kamera ochildi. Mikrofon ruxsati yo‘q — video ovozsiz yoziladi.", "info");
      }
      state.cameraStream = new MediaStream([
        ...videoStream.getVideoTracks(),
        ...(audioStream?.getAudioTracks() || []),
      ]);
      const preview = $("#camera-live-preview");
      if (!preview) throw new Error("Kamera oynasi topilmadi. Sahifani yangilang.");
      preview.srcObject = state.cameraStream;
      preview.classList.remove("hidden");
      $("#camera-capture-panel")?.classList.add("is-live");
      $("#dropzone-placeholder")?.classList.add("hidden");
      $("#create-preview-img")?.classList.add("hidden");
      $("#create-preview-video")?.classList.add("hidden");
      $("#camera-start-btn")?.classList.add("hidden");
      $("#camera-record-btn")?.classList.remove("hidden");
      $("#camera-switch-btn")?.classList.remove("hidden");
      $("#camera-live-tools")?.classList.remove("hidden");
      $("#camera-effect-strip")?.classList.remove("hidden");
      renderCameraEffects();
      updateCameraSticker();
      $("#camera-live-tools").textContent = "Bir marta bosing — rasm  •  Bosib turing — video";
      await preview.play();
      applyCameraEffect();
      startFaceOverlayLoop(preview);
      ensureCameraFaceLandmarker().then(() => {
        if (state.cameraStream && state.cameraFaceOverlay) state.cameraFaceLastDetectAt = 0;
      });
    } catch (error) {
      videoStream?.getTracks().forEach((track) => track.stop());
      audioStream?.getTracks().forEach((track) => track.stop());
      stopCameraStream();
      closeCameraCapturePage();
      let message = "Kamerani ochib bo‘lmadi: " + (error?.message || "Noma’lum xato");
      if (error?.name === "NotAllowedError" || error?.name === "SecurityError") {
        message = "Kamera ruxsati bloklangan. Brauzer manzil satridagi qulf belgisini bosing → Sayt sozlamalari → Kamera: Ruxsat berish. Keyin sahifani yangilang.";
      } else if (error?.name === "NotFoundError" || error?.name === "OverconstrainedError") {
        message = "Kamera topilmadi yoki tanlangan kamera mavjud emas. Boshqa kamera tanlang yoki qurilmani tekshiring.";
      } else if (error?.name === "NotReadableError") {
        message = "Kamera boshqa dasturda band. Zoom/Meet/Camera dasturini yoping va qayta urinib ko‘ring.";
      }
      showToast(message, "alert");
    }
  }


  // Public camera bridge for Kadiragram Live: reuse the same camera UI and face filters.
  window.kgStartLiveCamera = async () => {
    state.kgLiveCameraMode = true;
    await startCameraCapture();
    const liveVideoTracks = state.cameraStream?.getVideoTracks?.().filter((track) => track.readyState === "live") || [];
    const preview = $("#camera-live-preview");
    if (!liveVideoTracks.length || !preview || !preview.srcObject) {
      state.kgLiveCameraMode = false;
      throw new Error("Kamera ishga tushmadi. Brauzerda sayt uchun kamera ruxsatini yoqing va boshqa kamera ishlatayotgan ilovalarni yoping.");
    }
    if (preview.readyState < 2 || !preview.videoWidth) {
      await new Promise((resolve, reject) => {
        const timeout = setTimeout(() => reject(new Error("Kamera videosi tayyor bo‘lmadi. Qayta urinib ko‘ring.")), 8000);
        preview.addEventListener("loadedmetadata", () => { clearTimeout(timeout); resolve(); }, { once: true });
      });
      await preview.play();
    }
    return state.cameraStream;
  };
  window.kgGetLiveCameraStream = () => {
    const preview = $("#camera-live-preview");
    if (!state.cameraStream || !preview?.videoWidth) throw new Error("Kamera hali tayyor emas.");
    if (state.kgLiveCanvasStream) state.kgLiveCanvasStream.getTracks().forEach((track) => track.stop());
    const canvas = document.createElement("canvas");
    canvas.width = preview.videoWidth;
    canvas.height = preview.videoHeight;
    const context = canvas.getContext("2d");
    state.kgLiveDrawing = true;
    const draw = () => {
      if (!state.kgLiveDrawing) return;
      drawCameraFrame(context, canvas, preview);
      state.kgLiveFrame = requestAnimationFrame(draw);
    };
    draw();
    const output = canvas.captureStream(30);
    state.cameraStream.getAudioTracks().filter((track) => track.readyState === "live").forEach((track) => output.addTrack(track));
    state.kgLiveCanvasStream = output;
    return output;
  };
  window.kgStopLiveCamera = () => {
    state.kgLiveDrawing = false;
    if (state.kgLiveFrame) cancelAnimationFrame(state.kgLiveFrame);
    state.kgLiveFrame = 0;
    if (state.kgLiveCanvasStream) state.kgLiveCanvasStream.getTracks().forEach((track) => track.stop());
    state.kgLiveCanvasStream = null;
    state.kgLiveCameraMode = false;
    stopCameraStream();
    closeCameraCapturePage();
  };

  function applyCameraEffect() {
    const effect = selectedCameraEffect();
    const preview = $("#camera-live-preview");
    const video = $("#create-preview-video");
    if (preview) preview.style.filter = effect.filter;
    if (video && !video.classList.contains("hidden")) video.style.filter = effect.filter;
    document.querySelectorAll("#camera-effect-strip [data-camera-effect]").forEach((button) => {
      button.classList.toggle("active", button.dataset.cameraEffect === effect.key);
    });
  }

  async function ensureCameraFaceLandmarker() {
    if (state.cameraFaceLandmarker) return state.cameraFaceLandmarker;
    if (state.cameraFaceLandmarkerPromise) return state.cameraFaceLandmarkerPromise;
    state.cameraFaceLandmarkerPromise = (async () => {
      const vision = await import("https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/+esm");
      const wasm = "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14/wasm";
      const fileset = await vision.FilesetResolver.forVisionTasks(wasm);
      const options = {
        baseOptions: {
          modelAssetPath: "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
          delegate: "GPU",
        },
        runningMode: "VIDEO",
        numFaces: 1,
        outputFaceBlendshapes: false,
        outputFacialTransformationMatrixes: false,
      };
      try {
        state.cameraFaceLandmarker = await vision.FaceLandmarker.createFromOptions(fileset, options);
      } catch (_) {
        options.baseOptions.delegate = "CPU";
        state.cameraFaceLandmarker = await vision.FaceLandmarker.createFromOptions(fileset, options);
      }
      return state.cameraFaceLandmarker;
    })().catch((error) => {
      state.cameraFaceLandmarkerPromise = null;
      console.warn("Kadiragram face effects could not load:", error);
      showToast("Yuz effektlari yuklanmadi. Internetni tekshirib qayta urinib ko'ring.", "alert");
      return null;
    });
    return state.cameraFaceLandmarkerPromise;
  }

  function facePoint(landmarks, index, width, height, preview) {
    const point = landmarks?.[index];
    if (!point) return null;
    const videoWidth = preview.videoWidth || width;
    const videoHeight = preview.videoHeight || height;
    const scale = Math.max(width / videoWidth, height / videoHeight);
    const cropX = (videoWidth * scale - width) / 2;
    const cropY = (videoHeight * scale - height) / 2;
    let x = point.x * videoWidth * scale - cropX;
    const y = point.y * videoHeight * scale - cropY;
    if (state.cameraFacingMode === "user") x = width - x;
    return { x, y };
  }

  const FACE_OVAL = [10,338,297,332,284,251,389,356,454,323,361,288,397,365,379,378,400,377,152,148,176,149,150,136,172,58,132,93,234,127,162,21,54,103,67,109];
  const EYE_A = [33,246,161,160,159,158,157,173,133,155,154,153,145,144,163,7];
  const EYE_B = [263,466,388,387,386,385,384,398,362,382,381,380,374,373,390,249];
  const BROW_A = [70,63,105,66,107,55,65,52,53,46];
  const BROW_B = [300,293,334,296,336,285,295,282,283,276];
  const LIPS_OUT = [61,185,40,39,37,0,267,269,270,409,291,375,321,405,314,17,84,181,91,146];
  const LIPS_IN = [78,191,80,81,82,13,312,311,310,415,308,324,318,402,317,14,87,178,88,95];
  const smoothCanvas = document.createElement("canvas");

  function drawTrackedFaceEffect(context, canvas, preview) {
    const landmarks = state.cameraFaceResults?.[0];
    const look = selectedCameraEffect().look;
    if (!landmarks || !look) return;
    const width = canvas.width, height = canvas.height;
    const P = (id) => facePoint(landmarks, id, width, height, preview);
    const top = P(10), chin = P(152), left = P(234), right = P(454);
    if (!top || !chin || !left || !right) return;
    const faceW = Math.hypot(right.x - left.x, right.y - left.y) || 1;
    const faceH = Math.hypot(top.x - chin.x, top.y - chin.y) || 1;
    const up = { x: (top.x - chin.x) / faceH, y: (top.y - chin.y) / faceH };
    const trace = (ids) => {
      ids.forEach((id, i) => { const q = P(id); i ? context.lineTo(q.x, q.y) : context.moveTo(q.x, q.y); });
      context.closePath();
    };
    const spot = (q, rx, ry, rgb, alpha) => {
      context.save();
      context.translate(q.x, q.y);
      context.rotate(Math.atan2(up.x, -up.y));
      context.scale(1, ry / rx);
      const g = context.createRadialGradient(0, 0, 0, 0, 0, rx);
      g.addColorStop(0, `rgba(${rgb},${alpha})`);
      g.addColorStop(1, `rgba(${rgb},0)`);
      context.fillStyle = g;
      context.fillRect(-rx, -rx, rx * 2, rx * 2);
      context.restore();
    };

    // Skin smoothing: a downscaled copy of the video (iOS has no canvas blur filter).
    const vw = preview.videoWidth, vh = preview.videoHeight;
    if (vw && vh) {
      smoothCanvas.width = 150;
      smoothCanvas.height = Math.round(150 * vh / vw);
      smoothCanvas.getContext("2d").drawImage(preview, 0, 0, smoothCanvas.width, smoothCanvas.height);
      const scale = Math.max(width / vw, height / vh);
      context.save();
      context.beginPath();
      [FACE_OVAL, EYE_A, EYE_B, BROW_A, BROW_B, LIPS_OUT].forEach(trace);
      context.clip("evenodd");
      context.globalAlpha = look.smooth;
      if (state.cameraFacingMode === "user") { context.translate(width, 0); context.scale(-1, 1); }
      context.imageSmoothingQuality = "high";
      context.drawImage(smoothCanvas, (width - vw * scale) / 2, (height - vh * scale) / 2, vw * scale, vh * scale);
      context.restore();
    }

    if (look.blush) {
      context.save();
      context.globalCompositeOperation = "multiply";
      [P(50), P(280)].forEach((q) => spot(q, faceW * .18, faceW * .12, look.blush, .3));
      context.restore();
    }
    if (look.glow) {
      [[P(117), .1], [P(346), .1], [P(6), .045], [P(10), .12]].forEach(([q, r]) => spot(q, faceW * r, faceW * r * .6, "255,244,232", .2));
    }
    [EYE_A, EYE_B].forEach((ids) => {
      const lid = ids.slice(0, 9).map(P);
      const outer = lid[0], inner = lid[8];
      const eyeW = Math.hypot(inner.x - outer.x, inner.y - outer.y) || 1;
      const side = { x: (outer.x - inner.x) / eyeW, y: (outer.y - inner.y) / eyeW };
      if (look.shadow) {
        context.save();
        context.beginPath();
        lid.forEach((q, i) => (i ? context.lineTo(q.x, q.y) : context.moveTo(q.x, q.y)));
        for (let i = 8; i >= 0; i--) {
          const lift = eyeW * (.08 + Math.sin((i / 8) * Math.PI) * .22 + (i === 0 ? .06 : 0));
          context.lineTo(lid[i].x + up.x * lift, lid[i].y + up.y * lift);
        }
        context.shadowColor = `rgba(${look.shadow},.8)`;
        context.shadowBlur = eyeW * .14;
        context.globalCompositeOperation = "multiply";
        context.fillStyle = `rgba(${look.shadow},.32)`;
        context.fill();
        context.restore();
      }
      context.save();
      context.lineCap = "round";
      context.lineJoin = "round";
      context.strokeStyle = "rgba(25,14,14,.6)";
      context.lineWidth = eyeW * (look.wing ? .045 : .022);
      context.beginPath();
      lid.forEach((q, i) => (i ? context.lineTo(q.x, q.y) : context.moveTo(q.x, q.y)));
      context.stroke();
      if (look.wing) {
        context.beginPath();
        context.moveTo(outer.x, outer.y);
        context.lineTo(outer.x + (side.x * .22 + up.x * .12) * eyeW, outer.y + (side.y * .22 + up.y * .12) * eyeW);
        context.stroke();
      }
      if (look.lashes) {
        const lower = ids.slice(8).concat(ids[0]).map(P); // inner corner back to outer
        const rows = [
          { line: lid, dir: 1, count: 56, len: .24, alpha: .8 },
          { line: lower, dir: -1, count: 26, len: .09, alpha: .45 },
        ];
        rows.forEach(({ line, dir, count, len: base, alpha }) => {
          context.fillStyle = `rgba(16,9,8,${alpha})`;
          for (let i = 1; i < count; i++) {
            const pos = (i / count) * (line.length - 1), n = Math.floor(pos);
            const a = line[n], b = line[n + 1];
            const x = a.x + (b.x - a.x) * (pos - n), y = a.y + (b.y - a.y) * (pos - n);
            const t = dir > 0 ? i / count : 1 - i / count; // 0 = outer corner
            const jitter = (Math.sin(i * 91.7) + 1) / 2; // fixed per hair, so it never flickers
            const len = eyeW * base * (1 - t * .55) * (.65 + jitter * .5);
            const fan = .95 - t * 1.15 + (jitter - .5) * .25;
            const ex = x + (up.x * dir * .8 + side.x * fan) * len, ey = y + (up.y * dir * .8 + side.y * fan) * len;
            const cx = x + (up.x * dir * .15 + side.x * fan * .65) * len, cy = y + (up.y * dir * .15 + side.y * fan * .65) * len;
            const w = eyeW * .007;
            context.beginPath();
            context.moveTo(x - side.x * w, y - side.y * w);
            context.quadraticCurveTo(cx, cy, ex, ey);
            context.quadraticCurveTo(cx + side.x * w, cy + side.y * w, x + side.x * w, y + side.y * w);
            context.fill();
          }
        });
      }
      context.restore();
    });

    const lipPath = () => { context.beginPath(); trace(LIPS_OUT); trace(LIPS_IN); };
    [["multiply", .42], ["soft-light", .55]].forEach(([mode, alpha]) => {
      context.save();
      context.globalCompositeOperation = mode;
      lipPath();
      context.shadowColor = `rgba(${look.lips},${alpha})`;
      context.shadowBlur = faceW * .01;
      context.fillStyle = `rgba(${look.lips},${alpha})`;
      context.fill("evenodd");
      context.restore();
    });
    context.save();
    lipPath();
    context.clip("evenodd");
    context.globalCompositeOperation = "screen";
    const low = P(17), mid = P(14), mouthW = Math.hypot(P(291).x - P(61).x, P(291).y - P(61).y);
    spot({ x: (low.x + mid.x) / 2, y: (low.y + mid.y) / 2 }, mouthW * .24, mouthW * .065, "255,235,235", .4);
    context.restore();
  }

  function ensureFaceOverlayCanvas() {
    const panel = $("#camera-capture-panel");
    if (!panel) return null;
    let canvas = $("#camera-face-overlay");
    if (!canvas) {
      canvas = document.createElement("canvas");
      canvas.id = "camera-face-overlay";
      canvas.className = "camera-face-overlay";
      canvas.setAttribute("aria-hidden", "true");
      panel.appendChild(canvas);
    }
    state.cameraFaceOverlay = canvas;
    return canvas;
  }

  function startFaceOverlayLoop(preview) {
    const canvas = ensureFaceOverlayCanvas();
    if (!canvas) return;
    const context = canvas.getContext("2d");
    const tick = () => {
      if (!state.cameraStream || !canvas.isConnected) return;
      [["left", preview.offsetLeft], ["top", preview.offsetTop], ["width", preview.offsetWidth], ["height", preview.offsetHeight]]
        .forEach(([key, value]) => canvas.style.setProperty(key, value + "px", "important"));
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const targetW = Math.max(1, Math.round(rect.width * dpr));
      const targetH = Math.max(1, Math.round(rect.height * dpr));
      if (canvas.width !== targetW || canvas.height !== targetH) {
        canvas.width = targetW;
        canvas.height = targetH;
      }
      if (state.cameraFaceLandmarker && preview.readyState >= 2 && preview.currentTime !== state.cameraFaceLastVideoTime) {
        try {
          const result = state.cameraFaceLandmarker.detectForVideo(preview, performance.now());
          const next = result.faceLandmarks?.[0];
          const prev = state.cameraFaceResults?.[0];
          state.cameraFaceResults = next ? [next.map((q, i) => {
            const o = prev?.[i];
            if (!o) return q;
            // still face: heavy smoothing; fast movement: follow immediately
            const k = Math.min(1, .2 + Math.hypot(q.x - o.x, q.y - o.y) * 60);
            return { x: o.x + (q.x - o.x) * k, y: o.y + (q.y - o.y) * k, z: q.z };
          })] : null;
          state.cameraFaceLastVideoTime = preview.currentTime;
          state.cameraFaceLastDetectAt = performance.now();
        } catch (error) {
          console.debug("Face tracking frame skipped:", error);
        }
      }
      const vw = preview.videoWidth, vh = preview.videoHeight;
      if (vw && vh && preview.readyState >= 2) {
        const scale = Math.max(canvas.width / vw, canvas.height / vh);
        context.clearRect(0, 0, canvas.width, canvas.height);
        context.save();
        if (state.cameraFacingMode === "user") { context.translate(canvas.width, 0); context.scale(-1, 1); }
        context.drawImage(preview, (canvas.width - vw * scale) / 2, (canvas.height - vh * scale) / 2, vw * scale, vh * scale);
        context.restore();
        canvas.style.filter = preview.style.filter;
        drawTrackedFaceEffect(context, canvas, preview);
      }
      state.cameraFaceOverlayFrame = requestAnimationFrame(tick);
    };
    if (state.cameraFaceOverlayFrame) cancelAnimationFrame(state.cameraFaceOverlayFrame);
    state.cameraFaceOverlayFrame = requestAnimationFrame(tick);
  }

  function drawCameraFrame(context, canvas, preview) {
    const width = canvas.width;
    const height = canvas.height;
    context.save();
    context.filter = selectedCameraEffect().filter;
    if (state.cameraFacingMode === "user") {
      context.translate(width, 0);
      context.scale(-1, 1);
    }
    context.drawImage(preview, 0, 0, width, height);
    context.restore();
    context.filter = "none";
    drawTrackedFaceEffect(context, canvas, preview);
    if (selectedCameraEffect().glitter) {
      const now = performance.now() / 1000;
      const points = [[.16,.18],[.78,.16],[.88,.38],[.12,.55],[.72,.68],[.34,.82],[.52,.28],[.91,.78],[.25,.36]];
      points.forEach(([x,y], index) => {
        const pulse = .45 + .55 * Math.abs(Math.sin(now * 2.1 + index * 1.7));
        const size = Math.max(5, width * (.006 + (index % 3) * .0015));
        const px=x*width, py=y*height;
        context.save();
        context.globalAlpha = pulse;
        context.fillStyle = index % 2 ? "#fff3c4" : "#ffd76b";
        context.shadowColor = "#ffd76b";
        context.shadowBlur = size * 2.5;
        context.beginPath();
        context.moveTo(px, py-size*1.8); context.lineTo(px+size*.42, py-size*.42);
        context.lineTo(px+size*1.8, py); context.lineTo(px+size*.42, py+size*.42);
        context.lineTo(px, py+size*1.8); context.lineTo(px-size*.42, py+size*.42);
        context.lineTo(px-size*1.8, py); context.lineTo(px-size*.42, py-size*.42);
        context.closePath(); context.fill(); context.restore();
      });
    }
    if (state.cameraTextOverlay) {
      context.save();
      context.font = "700 " + Math.round(width * .055) + "px system-ui";
      context.textAlign = "center";
      context.lineWidth = Math.max(3, width * .006);
      context.strokeStyle = "rgba(0,0,0,.55)";
      context.fillStyle = "#fff";
      context.strokeText(state.cameraTextOverlay, width/2, height*.22, width*.82);
      context.fillText(state.cameraTextOverlay, width/2, height*.22, width*.82);
      context.restore();
    }
  }

  function captureCameraPhoto() {
    const preview = $("#camera-live-preview");
    if (!state.cameraStream || !preview?.videoWidth) return;
    const canvas = document.createElement("canvas");
    canvas.width = preview.videoWidth;
    canvas.height = preview.videoHeight;
    const context = canvas.getContext("2d");
    drawCameraFrame(context, canvas, preview);
    if (state.cameraMode === "collage") {
      state.cameraCollageFrames.push(canvas);
      const count = state.cameraCollageFrames.length;
      if (count < 4) {
        showToast(count + "/4 rasm olindi. Yana " + (4-count) + " ta oling.", "info");
        return;
      }
      const collage = document.createElement("canvas");
      collage.width = canvas.width;
      collage.height = canvas.height;
      const ctx = collage.getContext("2d");
      const halfW = collage.width/2, halfH = collage.height/2;
      state.cameraCollageFrames.forEach((frame, index) => {
        ctx.drawImage(frame, (index%2)*halfW, Math.floor(index/2)*halfH, halfW, halfH);
      });
      collage.toBlob((blob) => {
        if (!blob) return showToast("Kollajni tayyorlab bo'lmadi.", "alert");
        setSelectedFile(new File([blob], "kadiragram-collage-" + Date.now() + ".jpg", {type:"image/jpeg"}));
        stopCameraStream();
        closeCameraCapturePage();
        showToast("4 ta suratdan kollaj tayyor!", "check");
      }, "image/jpeg", .94);
      return;
    }
    canvas.toBlob((blob) => {
      if (!blob) return showToast("Rasmni saqlab bo'lmadi.", "alert");
      setSelectedFile(new File([blob], "kadiragram-photo-" + Date.now() + ".jpg", {type:"image/jpeg"}));
      stopCameraStream();
      closeCameraCapturePage();
      showToast("Rasm tayyor! Endi joylashing.", "check");
    }, "image/jpeg", .94);
  }

  function setCameraMode(mode) {
    state.cameraMode = mode;
    document.querySelectorAll("[data-camera-mode]").forEach((button) => {
      button.classList.toggle("active", button.dataset.cameraMode === mode);
    });
    const modeHint = $("#camera-live-tools");
    if (modeHint) {
      modeHint.textContent = mode === "collage" ? "4 marta bosing — kollaj tayyor bo'ladi"
        : mode === "handsfree" ? "Erkin qo'l — 3 soniyadan keyin avtomatik yozadi"
        : mode === "boomerang" ? "Bosing — surat  •  Bosib turing — 2 soniyalik video"
        : "Bir marta bosing — rasm  •  Bosib turing — video";
    }
    if (mode === "create") {
      const value = window.prompt("Rasm yoki videoga yoziladigan matnni kiriting:");
      if (value !== null) {
        state.cameraTextOverlay = value.trim().slice(0, 80);
        showToast(state.cameraTextOverlay ? "Matn kamera kadriga qo'shildi." : "Matn olib tashlandi.", "check");
      }
    } else if (mode === "collage") {
      state.cameraCollageFrames = [];
      showToast("Kollaj: 4 ta suratni ketma-ket oling.", "info");
    } else if (mode === "boomerang") {
      showToast("Bumerang rejimi: qisqa 2 soniyalik video yoziladi.", "info");
    } else if (mode === "handsfree") {
      showToast("Erkin qo'l: 3 soniyadan keyin 10 soniyalik video boshlanadi.", "info");
      window.setTimeout(() => {
        if (!state.cameraStream || state.cameraMode !== "handsfree" || state.cameraRecording) return;
        startCameraRecording();
        state.cameraAutoStopTimer = window.setTimeout(() => {
          if (state.cameraRecorder?.state === "recording") state.cameraRecorder.stop();
        }, 10000);
      }, 3000);
    } else {
      showToast("Oddiy kamera rejimi.", "info");
    }
  }

  function beginCameraHold() {
    if (state.cameraHoldTimer || state.cameraRecording) return;
    state.cameraHoldStarted = false;
    state.cameraHoldTimer = window.setTimeout(() => {
      state.cameraHoldTimer = null;
      state.cameraHoldStarted = true;
      startCameraRecording();
      if (state.cameraMode === "boomerang") {
        state.cameraAutoStopTimer = window.setTimeout(() => {
          if (state.cameraRecorder?.state === "recording") state.cameraRecorder.stop();
        }, 2000);
      }
    }, 260);
  }

  function endCameraHold() {
    if (state.cameraHoldTimer) {
      clearTimeout(state.cameraHoldTimer);
      state.cameraHoldTimer = null;
      if (!state.cameraHoldStarted && !state.cameraRecording) captureCameraPhoto();
    } else if (state.cameraRecording && state.cameraRecorder?.state === "recording") {
      if (state.cameraAutoStopTimer) clearTimeout(state.cameraAutoStopTimer);
      state.cameraAutoStopTimer = null;
      state.cameraRecorder.stop();
    }
  }

  function startCameraRecording() {
    const preview = $("#camera-live-preview");
    if (!state.cameraStream || !preview?.videoWidth) return;
    const canvas = document.createElement("canvas");
    canvas.width = preview.videoWidth;
    canvas.height = preview.videoHeight;
    const context = canvas.getContext("2d");
    const draw = () => {
      if (!state.cameraRecording) return;
      drawCameraFrame(context, canvas, preview);
      state.cameraCanvasFrame = requestAnimationFrame(draw);
    };
    const canvasStream = canvas.captureStream(30);
    const microphoneTracks = state.cameraStream.getAudioTracks().filter((track) => track.readyState === "live" && track.enabled);
    microphoneTracks.forEach((track) => canvasStream.addTrack(track));
    const mimeType = ["video/webm;codecs=vp9,opus", "video/webm;codecs=vp8,opus", "video/webm"].find((type) => MediaRecorder.isTypeSupported(type));
    if (!microphoneTracks.length) {
      canvasStream.getTracks().forEach((track) => track.stop());
      showToast("Mikrofon ishlamayapti. Brauzer sozlamalaridan mikrofonni yoqing.", "alert");
      return;
    }
    const recorder = new MediaRecorder(canvasStream, mimeType ? { mimeType } : undefined);
    state.cameraChunks = [];
    state.cameraRecorder = recorder;
    state.cameraRecording = true;
    recorder.ondataavailable = (event) => { if (event.data.size) state.cameraChunks.push(event.data); };
    recorder.onstop = () => {
      state.cameraRecording = false;
      if (state.cameraCanvasFrame) cancelAnimationFrame(state.cameraCanvasFrame);
      state.cameraCanvasFrame = 0;
      canvasStream.getTracks().forEach((track) => track.stop());
      const blob = new Blob(state.cameraChunks, { type: recorder.mimeType || "video/webm" });
      const file = new File([blob], `kadiragram-${Date.now()}.webm`, { type: "video/webm" });
      stopCameraStream();
      closeCameraCapturePage();
      if (blob.size > 45 * 1024 * 1024) {
        showToast("Video 45 MB dan katta. Qisqaroq video yozing.", "alert");
        return;
      }
      setSelectedFile(file);
      showToast("Video tayyor! Endi joylashing.", "check");
    };
    draw();
    recorder.start(250);
    $("#camera-record-btn").classList.add("recording");
    $("#camera-record-btn").setAttribute("aria-label", "Yozishni tugatish");
    $("#camera-start-btn").classList.add("hidden");
  }

  function toggleCameraRecording() {
    if (state.cameraRecording && state.cameraRecorder?.state === "recording") state.cameraRecorder.stop();
    else startCameraRecording();
  }

  async function toggleCameraTorch() {
    const track = state.cameraStream?.getVideoTracks?.()[0];
    if (!track || track.readyState !== "live") {
      showToast("Avval kamerani yoqing.", "info");
      return;
    }
    const capabilities = track.getCapabilities?.();
    const next = !state.cameraTorchEnabled;
    if (capabilities?.torch === false) {
      showToast(state.cameraFacingMode === "user"
        ? "Fonar old kamerada ishlamaydi. Orqa kameraga o'ting."
        : "Bu qurilma yoki brauzer kamera fonarini qo'llab-quvvatlamaydi.", "info");
      return;
    }
    try {
      // Some mobile browsers omit torch from getCapabilities() even when
      // applyConstraints supports it, so attempt the native torch constraint.
      await track.applyConstraints({ advanced: [{ torch: next }] });
      state.cameraTorchEnabled = next;
      $("#camera-flash-btn")?.classList.toggle("is-on", next);
      $("#camera-flash-btn")?.setAttribute("aria-pressed", String(next));
      showToast(next ? "Kamera fonari yoqildi." : "Kamera fonari o'chirildi.", "check");
    } catch (error) {
      showToast(state.cameraFacingMode === "user"
        ? "Fonar uchun orqa kameraga o'ting."
        : "Fonarni yoqib bo'lmadi. Brauzer yoki qurilma bu imkoniyatni qo'llamasligi mumkin.", "alert");
    }
  }

  async function switchCamera() {
    state.cameraFacingMode = state.cameraFacingMode === "user" ? "environment" : "user";
    await startCameraCapture();
  }

  function openCreateModal(mode = "post") {
    state.createMode = mode;
    setCreateMode(mode);
    $("#create-error").classList.add("hidden");
    $("#create-modal").classList.remove("hidden");
  }

  function setCreateMode(mode) {
    state.createMode = mode;
    const submitButton = $("#create-submit-btn");
    if (submitButton) {
      submitButton.disabled = false;
      submitButton.classList.toggle("hidden", !state.createFile);
    }
    document.body.classList.toggle("seasonal-story-camera", mode === "story");
    document.body.classList.toggle("kg-compose", mode !== "story"); // post/reel: full page
    $("#story-close-friends-row")?.classList.toggle("hidden", mode !== "story");
    $$(".create-mode-tab").forEach((t) => t.classList.toggle("active", t.getAttribute("data-create-mode") === mode));
    const fileInput = $("#create-file-input");
    if (mode === "reel") {
      $("#reel-hashtag-field")?.classList.remove("hidden");
      $("#create-modal-title").textContent = "Yangi Reel joylash";
      $("#dropzone-icon").innerHTML = ICONS.reels;
      $("#dropzone-title").textContent = "Video yoki rasm tanlang";
      $("#dropzone-hint").textContent = "Video: MP4, WebM, MOV, M4V · 10 daqiqagacha · 150 MB";
      fileInput.setAttribute("accept", "video/*,image/*");
      $("#location-field").classList.add("hidden");
      $("#audio-field").classList.remove("hidden");
      $("#caption-label").textContent = "Reel izohi";
      $("#create-submit-btn").textContent = "Reel joylash";
      $("#filter-strip").classList.add("hidden");
    } else if (mode === "story") {
      $("#reel-hashtag-field")?.classList.add("hidden");
      $("#create-modal-title").textContent = "Yangi hikoya qo'shish";
      $("#dropzone-icon").innerHTML = ICONS.image;
      $("#dropzone-title").textContent = "Hikoya uchun rasm yoki video tanlang";
      $("#dropzone-hint").textContent = "24 soat · Video 45 MB gacha";
      fileInput.setAttribute("accept", "video/*,image/*");
      $("#location-field").classList.add("hidden");
      $("#audio-field").classList.add("hidden");
      $("#caption-label").textContent = "Matn (ixtiyoriy)";
      $("#create-submit-btn").textContent = "Hikoya joylash";
    } else {
      $("#reel-hashtag-field")?.classList.add("hidden");
      $("#create-modal-title").textContent = "Yangi post yaratish";
      $("#dropzone-icon").innerHTML = ICONS.image;
      $("#dropzone-title").textContent = "Post uchun rasm yoki video tanlang";
      $("#dropzone-hint").textContent = "Video: MP4, WebM, MOV, M4V · 10 daqiqagacha · 150 MB";
      fileInput.setAttribute("accept", "video/*,image/*");
      $("#location-field").classList.remove("hidden");
      $("#audio-field").classList.add("hidden");
      $("#caption-label").textContent = "Izoh";
      $("#create-submit-btn").textContent = "Post joylash";
    }
    $("#story-text-editor")?.classList.toggle("hidden", mode !== "story");
    $("#story-text-preview")?.classList.toggle("hidden", mode !== "story" || !state.createFile || !$("#story-text-input")?.value.trim());
    const cameraEnabled = mode === "reel" || mode === "story";
    $("#camera-capture-panel")?.classList.toggle("hidden", !cameraEnabled);
    if (!cameraEnabled) stopCameraStream();
    updateReelScaleControl();
  }

  function updateReelScaleControl() {
    const file = state.createFile;
    const isVideo = Boolean(file && (file.type.startsWith("video/") || /\.(mp4|webm|mov|m4v)$/i.test(file.name)));
    const scaleField = $("#reel-scale-field");
    const scaleInput = $("#reel-scale-input");
    const scale = Number(scaleInput.value);
    state.reelMediaScale = scale;
    scaleField.classList.toggle("hidden", state.createMode !== "reel" || !isVideo);
    $("#reel-scale-value").textContent = `${Math.round(scale * 100)}%`;
    $("#create-preview-video").style.transform =
      state.createMode === "reel" && isVideo ? `scale(${scale})` : "";
  }

  function updateStoryTextPreview() {
    const text = $("#story-text-input")?.value.trim() || "";
    const preview = $("#story-text-preview");
    if (!preview) return;
    preview.textContent = text;
    preview.className = "story-text-preview";
    preview.classList.toggle("hidden", state.createMode !== "story" || !state.createFile || !text);
    preview.dataset.style = state.storyTextStyle;
    preview.style.color = state.storyTextColor;
    preview.style.fontSize = state.storyTextSize + "px";
  }
  function encodeStoryCaption(caption) {
    const text = $("#story-text-input")?.value.trim() || "";
    if (!text) return caption;
    return "__KADIRAGRAM_STORY_TEXT__" + JSON.stringify({text,style:state.storyTextStyle,color:state.storyTextColor,size:state.storyTextSize,caption:(caption||"").slice(0,100)});
  }
  function decodeStoryCaption(value) {
    const marker = "__KADIRAGRAM_STORY_TEXT__";
    if (typeof value !== "string" || !value.startsWith(marker)) return null;
    try { const parsed=JSON.parse(value.slice(marker.length)); return parsed && typeof parsed.text==="string" ? parsed : null; } catch (_) { return null; }
  }

  function setSelectedFile(file) {
    if (!file) return;
    const supportedVideoName = /\.(mp4|webm|mov|m4v)$/i;
    const inferredVideoExtension = ({ "video/mp4": ".mp4", "video/webm": ".webm", "video/quicktime": ".mov", "video/x-m4v": ".m4v" })[String(file.type || "").toLowerCase()];
    // Some mobile file pickers return a valid video MIME type but omit the filename extension.
    if (file.type.startsWith("video/") && !supportedVideoName.test(file.name) && inferredVideoExtension) {
      file = new File([file], `kadiragram-${Date.now()}${inferredVideoExtension}`, { type: file.type });
    }
    const isVideo = file.type.startsWith("video/") || supportedVideoName.test(file.name);
    const isImage = file.type.startsWith("image/");
    const supportedVideo = supportedVideoName.test(file.name);
    if (!(isVideo && supportedVideo) && !isImage) {
      showToast("Rasm yoki MP4, WebM, MOV, M4V formatidagi video tanlang.", "alert");
      return;
    }
    if (isVideo && file.size > 150 * 1024 * 1024) {
      showToast("Video hajmi 150 MB dan oshmasligi kerak.", "alert");
      return;
    }
    if (isImage && file.size > 12 * 1024 * 1024) {
      showToast("Rasm hajmi 12 MB dan oshmasligi kerak.", "alert");
      return;
    }
    state.createFile = file;
    state.createFilter = "normal";
    $("#create-submit-btn")?.classList.remove("hidden");
    if (state.createPreviewUrl) URL.revokeObjectURL(state.createPreviewUrl);
    state.createPreviewUrl = URL.createObjectURL(file);

    const img = $("#create-preview-img");
    const vid = $("#create-preview-video");
    stopCameraStream();
    $("#dropzone-placeholder").classList.add("hidden");
    $("#clear-preview-btn").classList.remove("hidden");

    if (isVideo) {
      const durationProbe = document.createElement("video");
      durationProbe.preload = "metadata";
      durationProbe.src = URL.createObjectURL(file);
      durationProbe.onloadedmetadata = () => {
        const duration = durationProbe.duration;
        URL.revokeObjectURL(durationProbe.src);
        if (Number.isFinite(duration) && duration > 600) {
          clearSelectedFile();
          showToast("Video 10 daqiqadan oshmasligi kerak.", "alert");
        }
      };
      durationProbe.onerror = () => URL.revokeObjectURL(durationProbe.src);
      img.classList.add("hidden");
      vid.pause();
      vid.preload = "metadata";
      vid.src = state.createPreviewUrl;
      vid.classList.remove("hidden");
      $("#filter-strip").classList.add("hidden");
      $("#camera-effect-strip")?.classList.add("hidden");
      vid.className = "create-preview-video";
      vid.style.filter = selectedCameraEffect().filter;
    } else {
      vid.pause();
      vid.removeAttribute("src");
      vid.classList.add("hidden");
      vid.style.transform = "";
      img.src = state.createPreviewUrl;
      img.className = "create-preview-img flt-normal";
      img.classList.remove("hidden");
      if (state.createMode !== "reel") {
        const strip = $("#filter-strip");
        strip.classList.remove("hidden");
        strip.innerHTML = FILTERS.map(
          (f) => `
          <button type="button" class="filter-option ${f.key === "normal" ? "active" : ""}" data-select-filter="${f.key}">
            <img class="flt-${f.key}" src="${state.createPreviewUrl}" alt="${f.label}" />
            <span>${f.label}</span>
          </button>`
        ).join("");
      }
    }
    updateStoryTextPreview();
    updateReelScaleControl();
  }

  function clearSelectedFile() {
    stopCameraStream();
    state.createFile = null;
    if (state.createPreviewUrl) URL.revokeObjectURL(state.createPreviewUrl);
    $("#create-submit-btn")?.classList.add("hidden");
    state.createPreviewUrl = null;
    state.createFilter = "normal";
    state.reelMediaScale = 1;
    $("#reel-scale-input").value = "1";
    $("#create-file-input").value = "";
    $("#create-preview-img").classList.add("hidden");
    const vid = $("#create-preview-video");
    vid.pause();
    vid.removeAttribute("src");
    vid.classList.add("hidden");
    $("#clear-preview-btn").classList.add("hidden");
    $("#filter-strip").classList.add("hidden");
    $("#camera-effect-strip")?.classList.add("hidden");
    $("#camera-capture-panel")?.classList.toggle("hidden", !(state.createMode === "reel" || state.createMode === "story"));
    $("#dropzone-placeholder").classList.remove("hidden");
    updateStoryTextPreview();
    updateReelScaleControl();
  }

  function openProfileReelPreview(tile) {
    const media = tile?.querySelector("video, img");
    const source = media?.currentSrc || media?.src || media?.getAttribute("src");
    if (!media || !source) return;
    const content = $("#profile-reel-preview-content");
    content.innerHTML = media.tagName === "VIDEO"
      ? `<video class="profile-reel-preview-media" src="${esc(source)}" controls autoplay playsinline></video>`
      : `<img class="profile-reel-preview-media" src="${esc(source)}" alt="Reel" />`;
    const modal = $("#profile-reel-preview");
    modal.classList.remove("hidden");
    requestAnimationFrame(() => modal.classList.add("is-open"));
    document.body.style.overflow = "hidden";
  }

  function closeProfileReelPreview() {
    const modal = $("#profile-reel-preview");
    if (!modal) return;
    modal.classList.remove("is-open");
    modal.querySelector("video")?.pause();
    window.setTimeout(() => {
      if (!modal.classList.contains("is-open")) {
        modal.classList.add("hidden");
        $("#profile-reel-preview-content").innerHTML = "";
        document.body.style.overflow = "";
      }
    }, 290);
  }

  function bindProfileReelLongPress() {
    const grid = $("#profile-grid");
    if (!grid || grid.dataset.longPressBound === "1") return;
    grid.dataset.longPressBound = "1";
    const cancel = () => {
      if (state.profileReelPressTimer) clearTimeout(state.profileReelPressTimer);
      state.profileReelPressTimer = null;
    };
    grid.addEventListener("pointerdown", (event) => {
      const tile = event.target.closest(".grid-tile");
      const isOwnProfile = String(state.activeProfileUsername || "").toLowerCase() === String(state.user?.username || "").toLowerCase();
      if (!tile || state.profileTab !== "reels" || !isOwnProfile || event.target.closest("button,a")) return;
      cancel();
      state.profileReelLongPressHandled = false;
      state.profileReelPressTimer = window.setTimeout(() => {
        state.profileReelPressTimer = null;
        state.profileReelLongPressHandled = true;
        openProfileReelPreview(tile);
      }, 480);
    });
    ["pointerup", "pointercancel", "pointerleave"].forEach((name) => grid.addEventListener(name, cancel));
    grid.addEventListener("click", (event) => {
      if (!state.profileReelLongPressHandled) return;
      state.profileReelLongPressHandled = false;
      event.preventDefault();
      event.stopImmediatePropagation();
    }, true);
    $("#profile-reel-preview")?.addEventListener("click", (event) => {
      if (event.target.id === "profile-reel-preview") closeProfileReelPreview();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !$("#profile-reel-preview")?.classList.contains("hidden")) {
        closeProfileReelPreview();
      }
    });
  }

  function closeModal(id) {
    $(`#${id}`)?.classList.add("hidden");
    if (id === "post-modal") state.activePostId = null;
    if (id === "reel-comments-modal") {
      state.activeReelCommentId = null;
      document.body.classList.remove("reel-comments-open");
    }
  }

  function openStoryViewer(groupIndex) {
    if (!state.storyGroups[groupIndex]) return;
    hideStoryViewers(false);
    state.storyViewer.groupIndex = groupIndex;
    state.storyViewer.storyIndex = 0;
    state.storyViewer.paused = false;
    $("#story-pause-btn").innerHTML = ICONS.pause;
    $("#story-modal").classList.remove("hidden");
    $("#story-modal").classList.add("story-opening");
    requestAnimationFrame(() => $("#story-modal")?.classList.remove("story-opening"));
    showCurrentStory();
  }

  function closeStoryViewer() {
    hideStoryViewers(false);
    stopStoryTimer();
    const video = $("#story-video");
    video?.pause();
    video?.removeAttribute("src");
    video?.load();
    $("#story-modal")?.classList.add("hidden");
  }

  function hideStoryViewers(resumePlayback = true) {
    const sv = state.storyViewer;
    if (!sv.viewersOpen) return;
    sv.viewersOpen = false;
    $("#story-viewers-panel").classList.remove("story-viewers-opening");
    $("#story-viewers-panel").classList.add("hidden");
    $("#story-pause-btn").disabled = false;
    sv.paused = sv.pausedBeforeViewers;
    $("#story-pause-btn").innerHTML = sv.paused ? ICONS.play : ICONS.pause;
    if (resumePlayback && !sv.paused) {
      const video = $("#story-video");
      if (!video.classList.contains("hidden")) playStoryVideo(video);
      else startStoryTick();
    }
  }

  async function openStoryViewers() {
    const sv = state.storyViewer;
    const group = state.storyGroups[sv.groupIndex];
    const story = group?.stories[sv.storyIndex];
    if (!story || Number(group.user.id) !== Number(state.user?.id) || sv.viewersOpen) return;

    sv.pausedBeforeViewers = sv.paused;
    sv.paused = true;
    sv.viewersOpen = true;
    stopStoryTimer();
    $("#story-video").pause();
    $("#story-pause-btn").disabled = true;
    const viewersPanel = $("#story-viewers-panel");
    viewersPanel.classList.add("story-viewers-opening");
    viewersPanel.classList.remove("hidden");
    requestAnimationFrame(() => viewersPanel.classList.remove("story-viewers-opening"));
    $("#story-viewers-list").textContent = "Yuklanmoqda...";

    try {
      const { viewers = [] } = await api(`/api/stories/${story.id}/viewers`);
      if (!sv.viewersOpen || state.storyGroups[sv.groupIndex]?.stories[sv.storyIndex]?.id !== story.id) return;
      $("#story-viewers-list").innerHTML = viewers.length ? viewers.map((person) => `
        <div class="story-viewer-row">
          <img class="avatar sm" src="${esc(avatarUrl(person))}" alt="" />
          <div class="story-viewer-details">
            <strong data-user-content>${esc(person.username)}${verifiedHtml(person.is_verified)}</strong>
            ${person.full_name ? `<span data-user-content>${esc(person.full_name)}</span>` : ""}
          </div>
          <span class="story-viewed-at">${esc(timeAgo(person.viewed_at))}</span>
          ${person.is_liked ? `<span class="story-viewer-like" title="Like bosgan">${ICONS.heartFilled}</span>` : ""}
        </div>
      `).join("") : `<div class="story-activity-empty">Hali hech kim ko'rmadi</div>`;
    } catch (err) {
      if (sv.viewersOpen && state.storyGroups[sv.groupIndex]?.stories[sv.storyIndex]?.id === story.id) {
        $("#story-viewers-list").textContent = err.message;
      }
    }
  }

  function stopStoryTimer() {
    if (state.storyViewer.timer) {
      clearInterval(state.storyViewer.timer);
      state.storyViewer.timer = null;
    }
  }

  function showCurrentStory() {
    hideStoryViewers(false);
    stopStoryTimer();
    const sv = state.storyViewer;
    const group = state.storyGroups[sv.groupIndex];
    if (!group || !group.stories.length) {
      closeStoryViewer();
      return;
    }
    const story = group.stories[sv.storyIndex];
    $("#story-img").style.transform = "";
    $("#story-video").style.transform = "";
    const progressEl = $("#story-progress");
    progressEl.innerHTML = group.stories
      .map(
        (_, i) => `<div class="story-bar-track"><div class="story-bar-fill" style="width:${i < sv.storyIndex ? 100 : 0}%;" data-bar-idx="${i}"></div></div>`
      )
      .join("");

    const authorInfo = $("#story-author-info");
    authorInfo.innerHTML = `
      <img class="avatar xs" src="${esc(avatarUrl(group.user))}" alt="" />
      <span class="story-author-username" data-open-profile="${esc(group.user.username)}" data-user-content>${esc(group.user.username)}</span>
      <span style="font-weight:400;opacity:0.8;font-size:0.78rem;">${timeAgo(story.created_at)}</span>
    `;
    const img = $("#story-img");
    const video = $("#story-video");
    const isVideo = isVideoMedia(story.media_type, story.image_url);
    video.pause();
    video.onended = null;
    video.onloadedmetadata = null;
    video.onerror = null;
    video.ontimeupdate = null;
    video.preload = "auto";
    video.removeAttribute("src");
    img.classList.toggle("hidden", isVideo);
    video.classList.toggle("hidden", !isVideo);
    if (isVideo) {
      img.removeAttribute("src");
      video.src = story.image_url;
      video.muted = false;
      video.playsInline = true;
      video.setAttribute("playsinline", "");
      $("#story-mute-btn").classList.remove("hidden");
      $("#story-mute-btn").innerHTML = video.muted ? ICONS.volumeOff : ICONS.volumeOn;
    } else {
      video.load();
      img.src = story.image_url;
      img.className = `story-img flt-${esc(story.filter_name || "normal")}`;
      $("#story-mute-btn").classList.add("hidden");
    }

    const cap = $("#story-caption");
    const storyText = decodeStoryCaption(story.caption);
    const textOverlay = $("#story-text-overlay");
    if (storyText) {
      cap.textContent = storyText.caption || "";
      cap.classList.toggle("hidden", !storyText.caption);
      textOverlay.textContent = storyText.text;
      textOverlay.className = "story-text-overlay story-text-" + (["classic","neon","gradient","bubble","type"].includes(storyText.style) ? storyText.style : "classic");
      textOverlay.style.color = /^#[0-9a-f]{6}$/i.test(storyText.color || "") ? storyText.color : "#ffffff";
      textOverlay.style.fontSize = Math.max(18,Math.min(64,Number(storyText.size)||34)) + "px";
    } else {
      textOverlay.textContent = "";
      textOverlay.classList.add("hidden");
      cap.textContent = story.caption || "";
      cap.classList.toggle("hidden", !story.caption);
    }
    const isOwnStory = Number(group.user.id) === Number(state.user?.id);
    const viewsButton = $("#story-views");
    viewsButton.disabled = !isOwnStory;
    viewsButton.classList.toggle("hidden", !isOwnStory);
    viewsButton.innerHTML = isOwnStory
      ? `<span class="inline-icon">${ICONS.eye}</span>${Number(story.views_count || 0)} marta ko'rildi · <span class="inline-icon">${ICONS.arrowUp}</span> Yuqoriga suring`
      : "";
    const storyLikeButton = $("#story-like-btn");
    storyLikeButton.classList.toggle("hidden", isOwnStory);
    storyLikeButton.classList.toggle("liked", Boolean(story.is_liked));
    storyLikeButton.innerHTML = `${story.is_liked ? ICONS.heartFilled : ICONS.heart}<span>${story.likes_count || 0}</span>`;
    $("#story-delete-btn").classList.toggle("hidden", !isOwnStory);

    api(`/api/stories/${story.id}/view`, { method: "POST" })
      .then((res) => {
        story.is_viewed = true;
        story.views_count = res.views_count;
        group.has_unseen = group.stories.some((s) => !s.is_viewed);
        if (state.storyGroups[sv.groupIndex]?.stories[sv.storyIndex]?.id === story.id) {
          if (isOwnStory && Number.isFinite(Number(res.views_count))) {
            story.views_count = Number(res.views_count);
            viewsButton.innerHTML = `<span class="inline-icon">${ICONS.eye}</span>${story.views_count} marta ko'rildi · <span class="inline-icon">${ICONS.arrowUp}</span> Yuqoriga suring`;
          }
          renderStoriesBar();
        }
      })
      .catch((err) => showToast(err.message, "alert"));

    sv.elapsed = 0;
    sv.startedAt = Date.now();
    if (isVideo) {
      const currentStoryId = story.id;
      sv.duration = 0;
      video.onloadedmetadata = () => {
        if (state.storyGroups[sv.groupIndex]?.stories[sv.storyIndex]?.id !== currentStoryId) return;
        if (!Number.isFinite(video.duration) || video.duration <= 0) {
          showToast("Hikoya videosining davomiyligini aniqlab bo'lmadi.", "alert");
          return;
        }
        sv.duration = video.duration * 1000;
        if (!sv.paused) playStoryVideo(video);
      };
      video.onended = () => {
        if (state.storyGroups[sv.groupIndex]?.stories[sv.storyIndex]?.id === currentStoryId) advanceStory(1);
      };
      video.ontimeupdate = () => {
        if (state.storyGroups[sv.groupIndex]?.stories[sv.storyIndex]?.id !== currentStoryId) return;
        const pct = video.duration > 0 ? Math.min(100, (video.currentTime / video.duration) * 100) : 0;
        const fill = document.querySelector('.story-bar-fill[data-bar-idx="' + sv.storyIndex + '"]');
        if (fill) fill.style.width = pct + "%";
      };
      video.onerror = () => {
        if (state.storyGroups[sv.groupIndex]?.stories[sv.storyIndex]?.id !== currentStoryId) return;
        // Ignore an abort from the previous story source; it can arrive after src changes.
        if (video.error?.code === 1) return;
        const currentUrl = new URL(story.image_url, window.location.href).href;
        if (video.currentSrc && video.currentSrc !== currentUrl) return;
        const code = video.error?.code;
        const reason = code === 4
          ? "Video formati brauzerda qo'llab-quvvatlanmaydi. MP4 (H.264) formatida yuklang."
          : code === 2
            ? "Internet yoki video serverida xatolik. Qayta urinib ko'ring."
            : "Hikoya videosi ochilmadi. Video faylni qayta yuklang.";
        showToast(reason, "alert");
      };
      video.load();
    } else {
      sv.duration = 5000;
      startStoryTick();
    }
  }

  function playStoryVideo(video) {
    video.play().catch(() => {
      video.muted = true;
      $("#story-mute-btn").innerHTML = ICONS.volumeOff;
      video.play().catch(() => showToast("Hikoya videosini ijro qilib bo'lmadi.", "alert"));
    });
  }

  function startStoryTick() {
    const sv = state.storyViewer;
    stopStoryTimer();
    sv.startedAt = Date.now() - sv.elapsed;
    sv.timer = setInterval(() => {
      if (sv.paused) return;
      sv.elapsed = Date.now() - sv.startedAt;
      const pct = Math.min(100, (sv.elapsed / sv.duration) * 100);
      const fill = document.querySelector(`.story-bar-fill[data-bar-idx="${sv.storyIndex}"]`);
      if (fill) fill.style.width = `${pct}%`;
      if (sv.elapsed >= sv.duration) {
        advanceStory(1);
      }
    }, 50);
  }

  function advanceStory(dir) {
    const sv = state.storyViewer;
    hideStoryViewers(false);
    const group = state.storyGroups[sv.groupIndex];
    if (!group) return closeStoryViewer();
    const nextIdx = sv.storyIndex + dir;
    if (nextIdx >= 0 && nextIdx < group.stories.length) {
      sv.storyIndex = nextIdx;
      showCurrentStory();
      return;
    }
    const nextGroup = sv.groupIndex + dir;
    if (nextGroup >= 0 && nextGroup < state.storyGroups.length) {
      sv.groupIndex = nextGroup;
      sv.storyIndex = dir > 0 ? 0 : state.storyGroups[nextGroup].stories.length - 1;
      showCurrentStory();
      return;
    }
    closeStoryViewer();
  }

  async function handleFollowToggle(username, btn) {
    try {
      const res = await api(`/api/follows?username=${encodeURIComponent(username)}`, { method: "POST" });
      const label = res.is_following ? "Obuna bo'lingan" : res.request_pending ? "So'rov yuborildi" : "Obuna bo'lish";
      if (btn) {
        if (btn.getAttribute("data-profile-follow")) {
          btn.textContent = label;
          btn.classList.toggle("btn-primary", !res.is_following && !res.request_pending);
          btn.classList.toggle("btn-secondary", res.is_following || res.request_pending);
        } else {
          btn.textContent = res.request_pending ? "So'rov yuborildi" : res.is_following ? "Obuna" : "Obuna bo'lish";
        }
      }
      const fc = $("#profile-followers-count");
      if (fc && state.activeProfileUsername?.toLowerCase() === username.toLowerCase()) {
        fc.textContent = res.followers_count;
      }
      if (btn?.getAttribute("data-profile-follow") && state.currentView === "profile") {
        loadProfile(username);
      }
      showToast(
        res.request_pending
          ? `@${username} ga obuna so'rovi yuborildi`
          : res.is_following
            ? `@${username} ga obuna bo'ldingiz`
            : `@${username} dan obuna bekor qilindi`,
        res.request_pending || res.is_following ? "check" : "info"
      );
    } catch (err) {
      showToast(err.message, "alert");
    }
  }

  async function handleLike(postId, forceLike = false) {
    const post = state.posts.find((p) => p.id === postId);
    if (forceLike && post?.is_liked) return;
    try {
      const res = await api(`/api/posts/${postId}/like`, { method: "POST" });
      if (post) {
        post.is_liked = res.is_liked;
        post.likes_count = res.likes_count;
      }
      const card = document.querySelector(`.post-card[data-post-id="${postId}"]`);
      if (card) {
        const btn = card.querySelector("[data-action='like']");
        btn.classList.toggle("liked", res.is_liked);
        btn.innerHTML = res.is_liked ? ICONS.heartFilled : ICONS.heart;
        if (res.is_liked) {
          btn.classList.remove("like-pop"); void btn.offsetWidth; btn.classList.add("like-pop");
          btn.addEventListener("animationend", () => btn.classList.remove("like-pop"), { once: true });
        }
        card.querySelector(".post-likes").textContent = `${res.likes_count} ta like`;
      }
      if (state.activePostId === postId) {
        const btn = $("#pm-like-btn");
        if (btn) {
          btn.classList.toggle("liked", res.is_liked);
          btn.innerHTML = res.is_liked ? ICONS.heartFilled : ICONS.heart;
        }
        const lc = $("#pm-likes-count");
        if (lc) lc.textContent = `${res.likes_count} ta like`;
      }
    } catch (err) {
      showToast(err.message, "alert");
    }
  }

  async function toggleContentRepost(type, contentId, clickedButton) {
    const isReel = type === "reel";
    const endpoint = isReel ? `/api/reels/${contentId}/repost` : `/api/posts/${contentId}/repost`;
    try {
      const result = await api(endpoint, { method: "POST" });
      const selector = isReel
        ? `[data-action="repost-reel"][data-reel-id="${contentId}"]`
        : `[data-action="repost-post"][data-post-id="${contentId}"]`;
      document.querySelectorAll(selector).forEach((button) => {
        button.classList.toggle("reposted", result.is_reposted);
        if (result.is_reposted) {
          button.classList.remove("repost-pop"); void button.offsetWidth; button.classList.add("repost-pop");
          button.addEventListener("animationend", () => button.classList.remove("repost-pop"), { once: true });
        }
        if (isReel) {
          const icon = button.querySelector(".reel-action-icon");
          if (icon) icon.innerHTML = result.is_reposted ? ICONS.repeatFilled : ICONS.repeat;
          const count = button.querySelector(".reel-repost-count");
          if (count) count.textContent = String(result.reposts_count || 0);
        } else {
          button.innerHTML = result.is_reposted ? ICONS.repeatFilled : ICONS.repeat;
        }
      });
      const collection = isReel ? state.reels : state.posts;
      const item = collection.find((entry) => Number(entry.id) === Number(contentId));
      if (item) {
        item.is_reposted = result.is_reposted;
        item.reposts_count = result.reposts_count || 0;
      }
      if (clickedButton && !document.querySelector(selector)) {
        clickedButton.classList.toggle("reposted", result.is_reposted);
      }
      showToast(result.is_reposted ? "Repost qilindi" : "Repost bekor qilindi", result.is_reposted ? "repeat" : "info");
    } catch (error) {
      showToast(error.message || "Repost bajarilmadi.", "alert");
    }
  }

  async function handleBookmark(postId) {
    try {
      const res = await api(`/api/posts/${postId}/bookmark`, { method: "POST" });
      const card = document.querySelector(`.post-card[data-post-id="${postId}"]`);
      if (card) {
        const btn = card.querySelector("[data-action='bookmark']");
        btn.classList.toggle("bookmarked", res.is_bookmarked);
        btn.innerHTML = res.is_bookmarked ? ICONS.reelBookmarkFilled : ICONS.reelBookmark;
      }
      if (state.activePostId === postId) {
        const btn = $("#pm-bookmark-btn");
        if (btn) {
          btn.classList.toggle("bookmarked", res.is_bookmarked);
          btn.innerHTML = res.is_bookmarked ? ICONS.bookmarkFilled : ICONS.bookmark;
        }
      }
      showToast(res.is_bookmarked ? "Post saqlanganlarga qo'shildi" : "Saqlanganlardan olib tashlandi", res.is_bookmarked ? "bookmark" : "info");
    } catch (err) {
      showToast(err.message, "alert");
    }
  }

  async function openUsersModal(kind, username) {
    state.usersListUsername = username || state.activeProfileUsername || state.user?.username;
    state.usersListKind = kind === "followers" ? "followers" : "following";
    const title = $("#users-modal-title");
    if (title) title.textContent = state.usersListKind === "followers" ? "Sizga obuna bo‘lganlar" : "Siz obuna bo‘lganlar";
    $$("[data-users-kind]").forEach((tab) => {
      const active = tab.dataset.usersKind === state.usersListKind;
      tab.classList.toggle("active", active);
      tab.setAttribute("aria-selected", String(active));
    });
    const list = $("#users-modal-list");
    list.innerHTML = `<div class="drawer-empty">Yuklanmoqda...</div>`;
    $("#users-modal").classList.remove("hidden");
    try {
      const endpoint = state.usersListKind === "followers" ? "/api/followers" : "/api/following";
      const data = await api(`${endpoint}?username=${encodeURIComponent(state.usersListUsername)}`);
      const users = data.users || [];
      if (!users.length) {
        list.innerHTML = `<div class="drawer-empty">Ro'yxat bo'sh</div>`;
        return;
      }
      list.innerHTML = users.map((u) => `
        <div class="user-row">
          <img class="avatar sm" src="${esc(avatarUrl(u))}" alt="" />
          <div class="user-row-info" data-open-profile="${esc(u.username)}" data-close-first="users-modal">
            <div class="user-row-username">${esc(u.username)}${verifiedHtml(u.is_verified)}</div>
            <div class="user-row-sub">${esc(u.full_name)}</div>
          </div>
          ${u.id !== state.user?.id
            ? `<button type="button" class="btn btn-sm ${u.is_following ? "btn-secondary" : "btn-primary"}" data-follow-btn="${esc(u.username)}" data-profile-follow="1">${u.is_following ? "Obuna" : "Obuna bo'lish"}</button>`
            : ""}
        </div>`).join("");
    } catch (err) {
      list.innerHTML = `<div class="drawer-empty">${esc(err.message)}</div>`;
    }
  }

  // Core profile and comment handlers are installed at script load, independently
  // from the optional UI event bindings. This keeps these actions alive even if
  // another feature throws while bindEvents() is initializing.
  function bindCoreActions() {
    // One shared submit path for both pointer/touch clicks and Enter-key form submits.
    async function submitPostComment(commentForm) {
      const id = Number(commentForm?.dataset.commentForm);
      const input = commentForm?.querySelector("input");
      const body = input?.value.trim() || "";
      const button = commentForm?.querySelector('[type="submit"]');
      const lastSubmitAt = Number(commentForm?.dataset.lastSubmitAt || 0);
      if (!body || !Number.isInteger(id) || id <= 0 || button?.dataset.busy === "1" || Date.now() - lastSubmitAt < 800) return;
      if (commentForm) commentForm.dataset.lastSubmitAt = String(Date.now());
      if (button) { button.disabled = true; button.dataset.busy = "1"; }
      try {
        const result = await api(`/api/posts/${id}/comments`, { method: "POST", body: { body } });
        if (input) input.value = "";
        const post = state.posts.find((item) => Number(item.id) === id);
        if (post) {
          post.comments_count = result.comments_count;
          post.recent_comments ||= [];
          if (!post.recent_comments.some((item) => item.id === result.comment.id)) {
            post.recent_comments.push(result.comment);
            if (post.recent_comments.length > 2) post.recent_comments = post.recent_comments.slice(-2);
          }
          rerenderPostMeta(post);
        }
        if (Number(state.activePostId) === id) appendModalComment(result.comment);
      } catch (error) {
        showToast(error?.message || "Izohni yuborib bo'lmadi.", "alert");
      } finally {
        if (button) { button.disabled = false; button.dataset.busy = "0"; }
      }
    }

    // Run critical profile/comment actions at window capture, before any page-level
    // document handler can swallow the event with stopPropagation/stopImmediatePropagation.
    window.addEventListener("click", async (event) => {
      const path = typeof event.composedPath === "function" ? event.composedPath() : [event.target];
      const findInPath = (selector) => path.find((node) =>
        node instanceof Element && node.matches(selector)
      );
      const editButton = findInPath("#open-edit-profile-btn, [data-action='open-edit-profile'], [data-action='settings-edit-profile']");
      const commentButton = findInPath("[data-action='open-post-comments']");
      const commentSubmitButton = findInPath("form[data-comment-form] button[type='submit']");
      const shareButton = findInPath("[data-action='share-post']");
      if (!editButton && !commentButton && !commentSubmitButton && !shareButton) return;

      // Own these three critical actions at the window capture phase so other
      // page handlers cannot swallow the click or route it to the wrong modal.
      event.preventDefault();
      event.stopImmediatePropagation();

      if (editButton) {
        try {
          await openEditProfileModal();
        } catch (error) {
          showToast(error?.message || "Profilni tahrirlash oynasini ochib bo'lmadi.", "alert");
        }
        return;
      }

      if (commentButton) {
        const postId = Number(commentButton.getAttribute("data-post-id"));
        if (!Number.isInteger(postId) || postId <= 0) {
          showToast("Izoh yoziladigan post topilmadi. Sahifani yangilang.", "alert");
          return;
        }
        await openPostCommentsSheet(postId);
        return;
      }

      if (commentSubmitButton) {
        const form = commentSubmitButton.closest("form[data-comment-form]");
        if (form) await submitPostComment(form);
        return;
      }

      if (shareButton) {
        const postId = Number(shareButton.getAttribute("data-post-id"));
        if (!Number.isInteger(postId) || postId <= 0) {
          showToast("Ulashiladigan post topilmadi. Sahifani yangilang.", "alert");
          return;
        }
        try {
          openShareModal("post", postId);
        } catch (error) {
          showToast(error?.message || "Yuborish oynasini ochib bo'lmadi.", "alert");
        }
      }
    }, true);

    // Stable profile and comment handlers are registered before optional feature bindings.
    window.addEventListener("click", async (event) => {
      const target = event.target instanceof Element ? event.target : event.target?.parentElement;
      if (!target) return;
      const commentSendButton = target.closest("form[data-comment-form] [type='submit']");
      if (commentSendButton) {
        event.preventDefault();
        event.stopImmediatePropagation();
        const commentForm = commentSendButton.closest("form[data-comment-form]");
        if (commentForm) await submitPostComment(commentForm);
        return;
      }
      const likeButton = target.closest("[data-comment-like]");
      if (likeButton) {
        event.preventDefault(); event.stopImmediatePropagation();
        const id = Number(likeButton.dataset.commentLike);
        if (!Number.isInteger(id) || id <= 0 || likeButton.dataset.busy === "1") return;
        likeButton.dataset.busy = "1"; likeButton.disabled = true;
        try {
          const result = await api(`/api/comments/${id}/like`, { method: "POST" });
          likeButton.classList.toggle("liked", result.is_liked);
          likeButton.innerHTML = `${result.is_liked ? ICONS.heartFilled : ICONS.heart} <span>${result.likes_count}</span>`;
        } catch (error) { showToast(error.message, "alert"); }
        finally { likeButton.disabled = false; likeButton.dataset.busy = "0"; }
        return;
      }
      const replyButton = target.closest("[data-comment-reply]");
      if (replyButton) {
        event.preventDefault(); event.stopImmediatePropagation();
        const replyForm = document.querySelector(`[data-reply-form="${replyButton.dataset.commentReply}"]`);
        replyForm?.classList.toggle("hidden"); replyForm?.querySelector("input")?.focus();
      }
    }, true);

    window.addEventListener("submit", async (event) => {
      const form = event.target instanceof Element ? event.target : null;
      if (!form) return;
      if (form.matches("#edit-profile-form")) {
        event.preventDefault(); event.stopImmediatePropagation();
        const errorBox = $("#edit-profile-error"); errorBox?.classList.add("hidden");
        const button = form.querySelector('[type="submit"]');
        if (button?.dataset.busy === "1") return;
        if (button) { button.dataset.busy = "1"; button.disabled = true; }
        try {
          const res = await api("/api/users/me", { method: "PUT", body: {
            username: $("#edit-username")?.value || "",
            full_name: $("#edit-full-name")?.value || "",
            bio: $("#edit-bio")?.value || "",
            website: $("#edit-website")?.value || "",
          }});
          const oldUsername = state.user?.username || "";
          const ownProfile = state.currentView === "profile" &&
            (state.activeProfileUserId === state.user?.id ||
             state.activeProfileUsername?.toLowerCase() === oldUsername.toLowerCase());
          state.user = res.user;
          if (ownProfile) {
            state.activeProfileUsername = res.user.username;
            const mobileName = $("#mobile-profile-username");
            if (mobileName) mobileName.textContent = res.user.username;
            const url = new URL(location.href);
            if (url.searchParams.get("profile")?.toLowerCase() === oldUsername.toLowerCase()) {
              url.searchParams.set("profile", res.user.username);
              history.replaceState(history.state, "", url.toString());
            }
          }
          syncMyAvatars(); closeModal("edit-profile-modal");
          showToast("Profil saqlandi!", "check");
          if (ownProfile) await loadProfile(res.user.username);
        } catch (error) {
          if (errorBox) { errorBox.textContent = error.message; errorBox.classList.remove("hidden"); }
          else showToast(error.message, "alert");
        } finally { if (button) { button.disabled = false; button.dataset.busy = "0"; } }
        return;
      }
      const replyForm = form.closest("[data-reply-form]");
      if (replyForm) {
        event.preventDefault(); event.stopImmediatePropagation();
        const id = Number(replyForm.dataset.replyForm), input = replyForm.querySelector("input");
        const body = input?.value.trim() || "", button = replyForm.querySelector('[type="submit"]');
        if (!body || !id || button?.dataset.busy === "1") return;
        if (button) { button.disabled = true; button.dataset.busy = "1"; }
        try {
          const result = await api(`/api/comments/${id}/replies`, { method: "POST", body: { body } });
          const row = replyForm.closest(".comment-row, .mini-comment");
          addReply(row, result.reply);
          if (input) input.value = ""; replyForm.classList.add("hidden");
        } catch (error) { showToast(error.message, "alert"); }
        finally { if (button) { button.disabled = false; button.dataset.busy = "0"; } }
        return;
      }
      const commentForm = form.closest("[data-comment-form]");
      if (!commentForm) return;
      event.preventDefault(); event.stopImmediatePropagation();
      await submitPostComment(commentForm);
    }, true);
  }

  bindCoreActions();

  function bindEvents() {
    window.addEventListener("click", async (event) => {
      const path = typeof event.composedPath === "function" ? event.composedPath() : [event.target];
      const button = path.find((node) => node instanceof Element && node.matches("[data-call-action]"));
      if (!button) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      const action = button.dataset.callAction;
      if (action === "audio") await startCall("audio");
      else if (action === "video") await startCall("video");
      else if (action === "accept") await acceptIncomingCall();
      else if (action === "reject") finishCall(true, "reject");
      else if (action === "end") finishCall(true, "end");
      else if (action === "mute") toggleCallMute();
      else if (action === "camera") toggleCallCamera();
    }, true);

    // Central delegated handler for navigation, stories, posts, reels and shared actions.
    // Capture delegated actions at the window before nested widgets or other
    // page handlers can swallow the click. Controls with these attributes are
    // owned by this dispatcher; ordinary buttons keep their direct handlers.
    window.addEventListener("click", async (e) => {
      // Capture delegated actions before document-level listeners can steal or redirect them.
      // Always dispatch from the nearest real control in the event path.
      const earlyPath = typeof e.composedPath === "function" ? e.composedPath() : [e.target];
      if (state.profileReelLongPressHandled && earlyPath.some((node) => node instanceof Element && node.closest?.("#profile-grid .grid-tile"))) {
        state.profileReelLongPressHandled = false;
        e.preventDefault();
        e.stopImmediatePropagation();
        return;
      }
      const eventPath = typeof e.composedPath === "function" ? e.composedPath() : [e.target];
      const dispatcherControl = eventPath.find((node) =>
        node instanceof Element && node.matches(
          "[data-action], [data-nav], [data-story-action], [data-open-profile], [data-open-list], [data-users-kind], " +
          "[data-follow-btn], [data-quick-create], [data-explore-tag], [data-jump-tag], " +
          ".hashtag-link, .notif-item, [data-close-modal], [data-select-filter], " +
          "[data-camera-effect], #empty-add-reel-btn, #open-edit-profile-btn"
        )
      );
      if (dispatcherControl) {
        e.preventDefault();
        e.stopPropagation();
      }
      const clickedControl = eventPath.find((node) =>
        node instanceof Element && node.matches(
          "button, a, [role='button'], [data-action], [data-nav], [data-story-action], " +
          "[data-open-profile], [data-open-list], [data-users-kind], [data-follow-btn], [data-quick-create], " +
          "[data-explore-tag], [data-jump-tag], .hashtag-link, .notif-item, [data-close-modal], " +
          "[data-select-filter], [data-camera-effect], #empty-add-reel-btn, #open-edit-profile-btn"
        )
      );
      const clickTarget = clickedControl || (e.target instanceof Element ? e.target : e.target?.parentElement);
      if (!clickTarget) return;

      // Resolve each action against the complete composed event path. A nested
      // icon/span or plain button must not hide an actionable parent element.
      const findControl = (selector) => {
        const match = eventPath.find((node) =>
          node instanceof Element && node.matches(selector)
        );
        return match || (clickTarget.matches(selector) ? clickTarget : clickTarget.closest(selector));
      };
      const closeModalBtn = findControl("[data-close-modal]");
      if (closeModalBtn) {
        const modalId = closeModalBtn.getAttribute("data-close-modal");
        if (modalId === "create-modal") stopCameraStream();
        closeModal(modalId);
        return;
      }

      const navBtn = findControl("[data-nav]");
      if (navBtn) {
        navigate(navBtn.getAttribute("data-nav"), navBtn.getAttribute("data-nav-param"));
        return;
      }

      const filterBtn = findControl("[data-select-filter]");
      if (filterBtn) {
        const flt = filterBtn.getAttribute("data-select-filter");
        state.createFilter = flt;
        $$("[data-select-filter]").forEach((b) => b.classList.toggle("active", b === filterBtn));
        $("#create-preview-img").className = `create-preview-img flt-${flt}`;
        return;
      }

      const cameraEffectBtn = findControl("[data-camera-effect]");
      if (cameraEffectBtn) {
        state.createFilter = cameraEffectBtn.dataset.cameraEffect;
        renderCameraEffects();
        updateCameraSticker();
        applyCameraEffect();
        return;
      }

      const storyBtn = findControl("[data-story-action]");
      if (storyBtn) {
        const act = storyBtn.getAttribute("data-story-action");
        if (act === "add") openCreateModal("story");
        else if (act.startsWith("open:")) openStoryViewer(Number(act.split(":")[1]));
        return;
      }

      const tagBtn = findControl("[data-explore-tag]");
      if (tagBtn) {
        state.exploreTag = tagBtn.getAttribute("data-explore-tag");
        loadExplore();
        return;
      }

      const jumpTag = findControl("[data-jump-tag]") || findControl(".hashtag-link[data-tag]");
      if (jumpTag) {
        const tag = jumpTag.getAttribute("data-jump-tag") || jumpTag.getAttribute("data-tag");
        closeModal("post-modal");
        navigate("explore", tag);
        return;
      }

      const mention = findControl(".hashtag-link[data-user]");
      if (mention) {
        closeModal("post-modal");
        navigate("profile", mention.getAttribute("data-user"));
        return;
      }

      const openProf = findControl("[data-open-profile]");
      if (openProf) {
        const closeId = openProf.getAttribute("data-close-first");
        if (closeId) closeModal(closeId);
        if (openProf.closest("#story-modal")) closeStoryViewer();
        navigate("profile", openProf.getAttribute("data-open-profile"));
        return;
      }

      const quickCreate = findControl("[data-quick-create]");
      if (quickCreate) {
        openCreateModal(quickCreate.getAttribute("data-quick-create"));
        return;
      }

      if (findControl("#empty-add-reel-btn")) {
        openCreateModal("reel");
        return;
      }

      const usersKindTab = findControl("[data-users-kind]");
      if (usersKindTab) {
        openUsersModal(usersKindTab.dataset.usersKind, state.usersListUsername);
        return;
      }

      const openList = findControl("[data-open-list]");
      if (openList) {
        openUsersModal(openList.getAttribute("data-open-list"), openList.getAttribute("data-username"));
        return;
      }

      if (findControl("#open-edit-profile-btn")) {
        openEditProfileModal();
        return;
      }

      const followBtn = findControl("[data-follow-btn]");
      if (followBtn) {
        handleFollowToggle(followBtn.getAttribute("data-follow-btn"), followBtn);
        return;
      }

      const notifItem = findControl(".notif-item");
      if (notifItem) {
        const pid = notifItem.getAttribute("data-notif-post");
        const reelId = notifItem.getAttribute("data-notif-reel");
        closeAllDrawers();
        if (reelId) navigate("reels", Number(reelId));
        else if (pid) openPostModal(Number(pid));
        else navigate("profile", notifItem.getAttribute("data-notif-user"));
        return;
      }

      const actionEl = findControl("[data-action]");
      if (!actionEl) {
        document.querySelectorAll(".profile-more-menu:not(.hidden)").forEach((menu) => menu.classList.add("hidden"));
        document.querySelectorAll(".profile-more-btn[aria-expanded=true]").forEach((btn) => btn.setAttribute("aria-expanded", "false"));
        return;
      }
      const action = actionEl.getAttribute("data-action");
      if (action !== "toggle-profile-menu" && !actionEl.closest(".profile-more-menu")) {
        document.querySelectorAll(".profile-more-menu:not(.hidden)").forEach((menu) => menu.classList.add("hidden"));
        document.querySelectorAll(".profile-more-btn[aria-expanded=true]").forEach((btn) => btn.setAttribute("aria-expanded", "false"));
      }
      const postId = Number(actionEl.getAttribute("data-post-id"));

      if (action === "close-profile-reel-preview") closeProfileReelPreview();
      else if (action === "toggle-profile-menu") {
        const menu = actionEl.parentElement.querySelector(".profile-more-menu");
        const opening = menu?.classList.contains("hidden");
        menu?.classList.toggle("hidden", !opening);
        actionEl.setAttribute("aria-expanded", opening ? "true" : "false");
      }
      else if (action === "toggle-search") toggleDrawer("search-drawer");
      else if (action === "toggle-notifications") toggleDrawer("notifications-drawer");
      else if (action === "close-drawers") closeAllDrawers();
      else if (action === "open-create") openCreateModal("post");
      else if (action === "open-create-reel") openCreateModal("reel");
      else if (action === "open-settings") openSettingsPage();
      else if (action === "settings-back") navigate("profile", state.settingsReturnUsername || state.user?.username);
      else if (action === "open-language-settings") {
        $("#settings-main-card")?.classList.add("hidden");
        $("#settings-activity-panel")?.classList.add("hidden");
        $("#view-settings > .page-container > .settings-card:not(#settings-language-panel):not(#settings-activity-panel)").forEach(card => card.classList.add("hidden"));
        $("#settings-language-panel")?.classList.remove("hidden");
      }
      else if (action === "language-settings-back") {
        $("#settings-language-panel")?.classList.add("hidden");
        $("#settings-main-card")?.classList.remove("hidden");
        $("#view-settings > .page-container > .settings-card:not(#settings-language-panel):not(#settings-activity-panel)").forEach(card => card.classList.remove("hidden"));
      }
      else if (action === "select-language") {
        const nextLanguage = actionEl.getAttribute("data-language");
        if (["uz", "ru", "en"].includes(nextLanguage)) {
          try { localStorage.setItem("kadiragram_language", nextLanguage); } catch (_) {}
          window.location.reload();
        }
      }
      else if (action === "open-my-activity") openMyActivity(actionEl.getAttribute("data-activity-kind"));
      else if (action === "settings-activity-back") closeMyActivity();
      else if (action === "open-activity-content") {
        const contentId = Number(actionEl.getAttribute("data-content-id"));
        closeMyActivity();
        if (actionEl.getAttribute("data-content-kind") === "reel") navigate("reels", contentId);
        else openPostModal(contentId);
      }
      else if (action === "switch-linked-account") await switchLinkedAccount(Number(actionEl.getAttribute("data-account-id")), actionEl);
      else if (action === "unlink-account") await unlinkAccount(Number(actionEl.getAttribute("data-account-id")));
      else if (action === "toggle-private") await toggleAccountPrivacy();
      else if (action === "accept-follow-request") await respondToFollowRequest(Number(actionEl.getAttribute("data-request-id")), true);
      else if (action === "reject-follow-request") await respondToFollowRequest(Number(actionEl.getAttribute("data-request-id")), false);
      else if (action === "settings-notifications") toggleDrawer("notifications-drawer");
      else if (action === "toggle-theme") applyTheme(state.theme === "dark" ? "light" : "dark", true);
      else if (action === "settings-edit-profile" || action === "open-edit-profile") openEditProfileModal();
      else if (action === "share-profile") await shareProfile();
      else if (action === "open-create-story") openCreateModal("story");
      else if (action === "logout") logout();
      else if (action === "like") handleLike(postId);
      else if (action === "bookmark") handleBookmark(postId);
      else if (action === "open-post") openPostModal(postId);
      else if (action === "open-post-comments") await openPostCommentsSheet(postId);
      else if (action === "share-post") {
        openShareModal("post", postId);
      } else if (action === "share-reel") {
        openShareModal("reel", Number(actionEl.getAttribute("data-reel-id")));
      } else if (action === "repost-post") {
        await toggleContentRepost("post", postId, actionEl);
      } else if (action === "repost-reel") {
        await toggleContentRepost("reel", Number(actionEl.getAttribute("data-reel-id")), actionEl);
      } else if (action === "copy-share-link") {
        if (state.shareContent?.url) {
          try {
            await navigator.clipboard.writeText(state.shareContent.url);
            triggerSeasonalSnow();
            showToast("Havola nusxalandi", "check");
          } catch (_) {
            showToast("Havolani nusxalash imkoni bo'lmadi", "alert");
          }
        }
      } else if (action === "copy-reel-media-link") {
        const mediaPath = String(state.shareContent?.mediaUrl || "").trim();
        const cleanMediaUrl = safeUrl(mediaPath);
        if (!cleanMediaUrl || !/\.(mp4|webm|mov|m4v)(?:[?#]|$)/i.test(cleanMediaUrl)) {
          showToast("Video uchun to'g'ridan-to'g'ri havola topilmadi", "alert");
        } else {
          try {
            // Keep signed media_token query parameters required for private reel access.
            const directVideoUrl = new URL(cleanMediaUrl, location.origin).href;
            await navigator.clipboard.writeText(directVideoUrl);
            triggerSeasonalSnow();
            showToast("Video yuklab olish havolasi nusxalandi", "check");
          } catch (_) {
            showToast("Video havolasini nusxalash imkoni bo'lmadi", "alert");
          }
        }
      } else if (action === "share-sheet-send") {
        const shared = state.shareContent;
        if (shared && navigator.share) {
          try { await navigator.share({ title: "Kadiragram", text: "Mana shu videoni ko‘ring!", url: shared.url }); }
          catch (err) { if (err?.name !== "AbortError") showToast("Ulashib bo‘lmadi", "alert"); }
        } else if (shared?.url) {
          try { await navigator.clipboard.writeText(shared.url); triggerSeasonalSnow(); showToast("Havola nusxalandi", "check"); }
          catch (_) { showToast("Havolani nusxalash imkoni bo‘lmadi", "alert"); }
        }
      } else if (action === "share-sheet-meta") {
        window.open("https://www.meta.ai/", "_blank", "noopener,noreferrer");
      } else if (action === "share-sheet-download") {
        const shared = state.shareContent;
        if (!shared?.mediaUrl) { showToast("Video topilmadi", "alert"); return; }
        try {
          const response = await fetch(safeUrl(shared.mediaUrl));
          if (!response.ok) throw new Error("Videoni yuklab bo‘lmadi");
          const blob = await response.blob(); const objectUrl = URL.createObjectURL(blob);
          const link = document.createElement("a"); link.href = objectUrl; link.download = "kadiragram-reel-" + shared.id + ".mp4";
          document.body.appendChild(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(objectUrl), 1500);
          showToast("Yuklash boshlandi", "check");
        } catch (err) { showToast(err.message || "Yuklab bo‘lmadi", "alert"); }
      } else if (action === "share-sheet-story") {
        const shared = state.shareContent;
        if (!shared?.mediaUrl || shared.type !== "reel") { showToast("Bu videoni hikoyaga qo‘shib bo‘lmadi", "alert"); return; }
        try {
          const response = await fetch(safeUrl(shared.mediaUrl)); if (!response.ok) throw new Error("Videoni olish imkoni bo‘lmadi");
          const blob = await response.blob(); if (blob.size > 45 * 1024 * 1024) throw new Error("Video 45 MB dan katta. Uni alohida yuklang.");
          const file = new File([blob], "kadiragram-reel-" + shared.id + ".mp4", { type: blob.type || "video/mp4" });
          closeModal("share-modal"); openCreateModal("story");
          const transfer = new DataTransfer(); transfer.items.add(file); $("#create-file-input").files = transfer.files;
          $("#create-file-input").dispatchEvent(new Event("change", { bubbles: true }));
          showToast("Video hikoya sifatida tayyor. Joylash tugmasini bosing.", "check");
        } catch (err) { showToast(err.message || "Hikoyaga qo‘shib bo‘lmadi", "alert"); }
      } else if (action === "share-toggle-user") {
        const id = Number(actionEl.getAttribute("data-user-id"));
        if (Number.isInteger(id) && id > 0) {
          if (state.shareSelectedUserIds.has(id)) state.shareSelectedUserIds.delete(id);
          else state.shareSelectedUserIds.add(id);
          actionEl.classList.toggle("btn-primary", state.shareSelectedUserIds.has(id));
          actionEl.classList.toggle("btn-secondary", !state.shareSelectedUserIds.has(id));
          actionEl.classList.toggle("is-selected", state.shareSelectedUserIds.has(id));
          actionEl.setAttribute("aria-pressed", String(state.shareSelectedUserIds.has(id)));
          actionEl.textContent = state.shareSelectedUserIds.has(id) ? "Tanlandi" : "Tanlash";
          const count = $("#share-selected-count");
          if (count) count.textContent = String(state.shareSelectedUserIds.size);
          const send = $("#share-send-selected");
          if (send) send.disabled = state.shareSelectedUserIds.size === 0;
        }
      } else if (action === "share-send-selected") {
        await sendSharedContentToSelected(actionEl);
      } else if (action === "share-to-user") {
        await sendSharedContent(actionEl.getAttribute("data-user-id"), actionEl);
      } else if (action === "delete-post") {
        if (!confirm("Bu postni rostdan ham o'chirmoqchimisiz?")) return;
        try {
          await api(`/api/posts/${postId}`, { method: "DELETE" });
          showToast("Post o'chirildi", "trash");
          closeModal("post-modal");
          state.posts = state.posts.filter((p) => p.id !== postId);
          document.querySelector(`.post-card[data-post-id="${postId}"]`)?.remove();
          if (state.currentView === "profile") loadProfile(state.activeProfileUsername);
          if (state.currentView === "explore") loadExplore();
        } catch (err) {
          showToast(err.message, "alert");
        }
      } else if (action === "delete-comment") {
        const cid = Number(actionEl.getAttribute("data-comment-id"));
        try {
          await api(`/api/comments/${cid}`, { method: "DELETE" });
          document.querySelector(`.comment-row[data-comment-id="${cid}"]`)?.remove();
        } catch (err) {
          showToast(err.message, "alert");
        }
      } else if (action === "toggle-reel-sound") {
        const card = actionEl.closest(".reel-card");
        const video = card?.querySelector("video.reel-media");
        if (video) {
          const shouldMute = !video.muted;
          setReelsMuted(shouldMute);
          if (!shouldMute) {
            video.volume = 1;
            video.play().catch(() => showToast("Ovozli videoni ijro etish uchun videoni yana bir marta bosing.", "info"));
          }
        }
      } else if (action === "reel-like") {
        const rid = Number(actionEl.getAttribute("data-reel-id"));
        await toggleReelLike(rid);
      } else if (action === "reel-bookmark") {
        const rid = Number(actionEl.getAttribute("data-reel-id"));
        try {
          const res = await api(`/api/reels/${rid}/bookmark`, { method: "POST" });
          actionEl.classList.toggle("bookmarked", res.is_bookmarked);
          const icon = actionEl.querySelector(".reel-action-icon");
          if (icon) icon.innerHTML = res.is_bookmarked ? ICONS.bookmarkFilled : ICONS.bookmark;
          const reel = state.reels.find((item) => Number(item.id) === rid);
          if (reel) reel.is_bookmarked = res.is_bookmarked;
          showToast(res.is_bookmarked ? "Reel saqlandi" : "Saqlanganlardan olib tashlandi", "bookmark");
        } catch (err) {
          showToast(err.message, "alert");
        }
      } else if (action === "reel-comments") {
        openReelComments(Number(actionEl.getAttribute("data-reel-id")));
      } else if (action === "copy-reel-link") {
        const rid = Number(actionEl.getAttribute("data-reel-id"));
        const url = new URL(location.href);
        url.search = "";
        url.hash = "";
        url.searchParams.set("reel", String(rid));
        try {
          if (navigator.clipboard?.writeText) {
            await navigator.clipboard.writeText(url.toString());
          } else {
            const field = document.createElement("textarea");
            field.value = url.toString();
            field.style.position = "fixed";
            field.style.opacity = "0";
            document.body.appendChild(field);
            field.select();
            document.execCommand("copy");
            field.remove();
          }
          showToast("Reel havolasi nusxalandi", "check");
        } catch (_) {
          showToast("Havolani nusxalab bo‘lmadi", "alert");
        }
      } else if (action === "open-chat-user") {
        if (Date.now() < suppressChatOpenUntil) return;
        const userId = Number(actionEl.getAttribute("data-user-id"));
        if (state.currentView === "chat") openChatThread(userId);
        else navigate("chat", userId);
      } else if (action === "block-user") {
        const userId = Number(actionEl.getAttribute("data-user-id"));
        const username = actionEl.getAttribute("data-username") || "foydalanuvchi";
        if (!Number.isInteger(userId) || userId <= 0 || !confirm(`@${username} foydalanuvchisini bloklaysizmi?`)) return;
        actionEl.disabled = true;
        try {
          await api(`/api/blocks/${userId}`, { method: "POST" });
          showToast("Foydalanuvchi bloklandi", "check");
          navigate("home");
        } catch (err) {
          showToast(err.message || "Foydalanuvchini bloklab bo'lmadi", "alert");
        } finally {
          actionEl.disabled = false;
        }
      } else if (action === "delete-reel") {
        const rid = Number(actionEl.getAttribute("data-reel-id"));
        if (!confirm("Bu reel'ni o'chirasizmi?")) return;
        try {
          await api(`/api/reels/${rid}`, { method: "DELETE" });
          document.querySelector(`.reel-card[data-reel-id="${rid}"]`)?.remove();
          state.reels = state.reels.filter((item) => Number(item.id) !== rid);
          if (state.currentView === "profile") loadProfile(state.activeProfileUsername);
          showToast("Reel o'chirildi", "trash");
        } catch (err) {
          showToast(err.message, "alert");
        }
      }
    });

    $("#login-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const errBox = $("#login-error");
      errBox?.classList.add("hidden");
      const btn = $("#login-btn");
      const email = ($("#login-email-input")?.value || "").trim().toLowerCase();
      const phone = ($("#login-phone-input")?.value || "").trim();
      if (!email || !phone) {
        if (errBox) {
          errBox.textContent = "Email va telefon raqamni kiriting.";
          errBox.classList.remove("hidden");
        }
        return;
      }
      if (btn) {
        btn.disabled = true;
        btn.textContent = "Yuborilmoqda...";
      }
      try {
        await requestTelegramOtp(email, phone);
      } catch (err) {
        if (errBox) {
          errBox.textContent = err.message;
          errBox.classList.remove("hidden");
        }
      } finally {
        if (btn) {
          btn.disabled = false;
          btn.textContent = "OTP yuborish";
        }
      }
    });

    $("#telegram-otp-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const errBox = $("#telegram-otp-error");
      errBox?.classList.add("hidden");
      const btn = $("#verify-otp-btn");
      const code = ($("#login-otp-input")?.value || "").trim();
      const phone = ($("#login-phone-input")?.value || state.authPhone || "").trim();
      if (!code) {
        if (errBox) {
          errBox.textContent = "6 xonali OTP kodni kiriting.";
          errBox.classList.remove("hidden");
        }
        return;
      }
      if (btn) {
        btn.disabled = true;
        btn.textContent = "Tekshirilmoqda...";
      }
      try {
        await verifyTelegramOtp(phone, code);
      } catch (err) {
        if (errBox) {
          errBox.textContent = err.message;
          errBox.classList.remove("hidden");
        }
      } finally {
        if (btn) {
          btn.disabled = false;
          btn.textContent = "Kodni tasdiqlash";
        }
      }
    });

    $("#resend-otp-btn")?.addEventListener("click", async () => {
      const errBox = $("#telegram-otp-error");
      const btn = $("#resend-otp-btn");
      errBox?.classList.add("hidden");
      const email = ($("#login-email-input")?.value || state.authEmail || "").trim().toLowerCase();
      const phone = ($("#login-phone-input")?.value || state.authPhone || "").trim();
      if (!email || !phone) {
        if (errBox) {
          errBox.textContent = "Email va telefon raqamni kiriting.";
          errBox.classList.remove("hidden");
        }
        return;
      }
      if (btn) btn.disabled = true;
      try {
        await requestTelegramOtp(email, phone);
      } catch (err) {
        if (errBox) {
          errBox.textContent = err.message;
          errBox.classList.remove("hidden");
        }
      } finally {
        if (btn) btn.disabled = false;
      }
    });

    $("#change-password-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const currentPassword = $("#current-password")?.value || "";
      const newPassword = $("#new-password")?.value || "";
      const confirmPassword = $("#confirm-password")?.value || "";
      const error = $("#change-password-error");
      const success = $("#change-password-success");
      const button = $("#change-password-submit");
      error?.classList.add("hidden");
      success?.classList.add("hidden");

      if (newPassword.length < 8) {
        if (error) {
          error.textContent = "Yangi parol kamida 8 ta belgidan iborat bo'lsin.";
          error.classList.remove("hidden");
        }
        return;
      }
      if (newPassword !== confirmPassword) {
        if (error) {
          error.textContent = "Yangi parollar bir-biriga mos kelmadi.";
          error.classList.remove("hidden");
        }
        return;
      }

      if (button) {
        button.disabled = true;
        button.textContent = "Saqlanmoqda...";
      }
      try {
        const data = await api("/api/auth/change-password", {
          method: "POST",
          body: { current_password: currentPassword, new_password: newPassword },
        });
        $("#change-password-form")?.reset();
        if (success) {
          success.textContent = data.message || "Parol muvaffaqiyatli almashtirildi.";
          success.classList.remove("hidden");
        }
        showToast("Parol almashtirildi", "check");
      } catch (err) {
        if (error) {
          error.textContent = err.message;
          error.classList.remove("hidden");
        }
      } finally {
        if (button) {
          button.disabled = false;
          button.textContent = "Parolni almashtirish";
        }
      }
    });

    $("#link-account-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const error = $("#link-account-error");
      const button = $("#link-account-submit");
      error?.classList.add("hidden");
      if (button) {
        button.disabled = true;
        button.textContent = "Ulanmoqda...";
      }
      try {
        const data = await api("/api/auth/accounts/link", {
          method: "POST",
          body: {
            email: ($("#link-account-email")?.value || "").trim().toLowerCase(),
            password: $("#link-account-password")?.value || "",
          },
        });
        if ($("#link-account-password")) $("#link-account-password").value = "";
        await loadLinkedAccounts();
        showToast(`@${data.account.username} akkaunti ulandi`, "check");
      } catch (err) {
        if (error) {
          error.textContent = err.message;
          error.classList.remove("hidden");
        }
      } finally {
        if (button) {
          button.disabled = false;
          button.textContent = "Akkauntni ulash";
        }
      }
    });

    ["#desktop-theme-btn", "#mobile-theme-btn"].forEach((id) => {
      $(id)?.addEventListener("click", () => applyTheme(state.theme === "dark" ? "light" : "dark", true));
    });

    $$("[data-feed-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.feedMode = btn.getAttribute("data-feed-mode");
        $$("[data-feed-mode]").forEach((b) => b.classList.toggle("active", b === btn));
        loadFeed();
      });
    });

    $("#home-live-broadcast-btn")?.addEventListener("click", async (event) => {
      event.preventDefault();
      const button = event.currentTarget;
      if (button.dataset.opening === "1") return;
      button.dataset.opening = "1";
      try {
        for (let attempt = 0; attempt < 12 && typeof window.kgOpenLiveCamera !== "function"; attempt += 1) {
          await new Promise((resolve) => setTimeout(resolve, 150));
        }
        if (typeof window.kgOpenLiveCamera !== "function") {
          throw new Error("Jonli efir moduli yuklanmadi. Internetni tekshirib, sahifani qayta oching.");
        }
        await window.kgOpenLiveCamera();
      } catch (error) {
        showToast(error?.message || "Jonli efir kamerasini ochib bo‘lmadi.", "alert");
      } finally {
        delete button.dataset.opening;
      }
    });

    $("#new-posts-banner")?.addEventListener("click", () => {
      $("#new-posts-banner").classList.add("hidden");
      loadFeed();
      window.scrollTo({ top: 0, behavior: "smooth" });
    });

    $$("[data-profile-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.profileTab = btn.getAttribute("data-profile-tab");
        loadProfile(state.activeProfileUsername);
      });
    });

    $("#drawer-search-input")?.addEventListener("input", (e) => handleDrawerSearch(e.target.value));

    let pageSearchTimer = null;
    $("#page-search-input")?.addEventListener("input", (e) => {
      clearTimeout(pageSearchTimer);
      const val = e.target.value;
      pageSearchTimer = setTimeout(() => loadSearchPage(val), 240);
    });
    $$("[data-search-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.searchTab = btn.getAttribute("data-search-tab");
        $$("[data-search-tab]").forEach((b) => b.classList.toggle("active", b === btn));
        loadSearchPage($("#page-search-input")?.value || "");
      });
    });

    $("#add-reel-btn")?.addEventListener("click", () => openCreateModal("reel"));

    $("#chat-people-search")?.addEventListener("input", (e) => {
      clearTimeout(state.chatSearchTimer);
      state.chatSearchTimer = setTimeout(() => searchChatPeople(e.target.value), 250);
    });
    $("#share-user-search")?.addEventListener("input", (e) => {
      clearTimeout(state.shareSearchTimer);
      const query = e.target.value;
      state.shareSearchTimer = setTimeout(() => loadSharePeople(query), 220);
    });
    $("#chat-page-back-btn")?.addEventListener("click", () => navigate("home"));
    $("#chat-back-btn")?.addEventListener("click", () => {
      state.activeChatUserId = null;
      state.activeChatUser = null;
      $("#chat-shell").classList.remove("has-active-chat");
      $("#chat-thread").classList.add("hidden");
      $("#chat-empty-state").classList.remove("hidden");
      $("#chat-people-search").value = "";
      $("#chat-people-results").classList.add("hidden");
      $("#chat-conversations-list").classList.remove("hidden");
      renderChatConversations();
    });

    let suppressChatOpenUntil = 0;
    let chatHoldTimer = null;
    let chatContextMenu = null;

    function closeChatContextMenu() {
      chatContextMenu?.remove();
      chatContextMenu = null;
    }

    function showChatContextMenu(items, x, y) {
      closeChatContextMenu();
      const menu = document.createElement("div");
      menu.className = "chat-context-menu";
      menu.setAttribute("role", "menu");
      menu.innerHTML = items.map((item, index) => `
        <button type="button" role="menuitem" data-chat-menu-index="${index}" class="${item.danger ? "danger" : ""}">
          <span class="chat-context-menu-icon">${item.icon || ""}</span><span>${esc(item.label)}</span>
        </button>`).join("");
      document.body.appendChild(menu);
      const rect = menu.getBoundingClientRect();
      menu.style.left = `${Math.max(8, Math.min(x, window.innerWidth - rect.width - 8))}px`;
      menu.style.top = `${Math.max(8, Math.min(y, window.innerHeight - rect.height - 8))}px`;
      menu.addEventListener("click", async (event) => {
        const button = event.target.closest("[data-chat-menu-index]");
        if (!button) return;
        const item = items[Number(button.dataset.chatMenuIndex)];
        closeChatContextMenu();
        if (item?.run) await item.run();
      });
      chatContextMenu = menu;
    }

    const trashMenuIcon = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3m3 0-.8 13H6.8L6 7m4 4v5m4-5v5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    const editMenuIcon = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m4 16.5-.8 4.3 4.3-.8L19 8.5 15.5 5 4 16.5ZM14.5 6l3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';

    async function removeChatConversation(userId) {
      if (!confirm("Bu suhbatni faqat chatlar ro'yxatingizdan o'chirasizmi?")) return;
      try {
        await api(`/api/messages/conversations/${userId}`, { method: "DELETE" });
        if (Number(state.activeChatUserId) === Number(userId)) {
          state.activeChatUserId = null;
          state.activeChatUser = null;
          $("#chat-shell").classList.remove("has-active-chat");
          $("#chat-thread").classList.add("hidden");
          $("#chat-empty-state").classList.remove("hidden");
        }
        await loadChatConversations();
        showToast("Suhbat chatlar ro'yxatidan o'chirildi", "trash");
      } catch (err) {
        showToast(err.message, "alert");
      }
    }

    async function editChatMessage(row) {
      if (!row || row.dataset.messageMedia === "1" || row.dataset.messageDeleted === "1") return;
      const current = row.dataset.messageBody || "";
      const next = prompt("Xabarni tahrirlash:", current);
      if (next === null) return;
      const body = next.trim();
      if (!body || body === current) return;
      try {
        await api(`/api/messages/${row.dataset.messageId}`, { method: "PUT", body: { body } });
        await loadChatThread(state.activeChatUserId);
        await loadChatConversations();
        showToast("Xabar tahrirlandi", "check");
      } catch (err) {
        showToast(err.message, "alert");
      }
    }

    async function deleteChatMessage(row, scope) {
      if (!row) return;
      const question = scope === "everyone"
        ? "Bu xabar ikkala ishtirokchidan ham o'chirilsinmi?"
        : "Bu xabar faqat sizdan o'chirilsinmi?";
      if (!confirm(question)) return;
      try {
        await api(`/api/messages/${row.dataset.messageId}/delete`, { method: "POST", body: { scope } });
        await loadChatThread(state.activeChatUserId);
        await loadChatConversations();
        showToast(scope === "everyone" ? "Xabar hammadan o'chirildi" : "Xabar faqat sizdan o'chirildi", "trash");
      } catch (err) {
        showToast(err.message, "alert");
      }
    }

    function openConversationMenu(item, x, y) {
      const userId = Number(item?.dataset.userId);
      if (!userId) return;
      suppressChatOpenUntil = Date.now() + 900;
      showChatContextMenu([
        { label: "Chatni o'chirish", icon: trashMenuIcon, danger: true, run: () => removeChatConversation(userId) },
      ], x, y);
    }

    const QUICK_REACTIONS = ["❤️", "😂", "😮", "😢", "🔥", "👍"];
    const ALL_REACTIONS = ["❤️", "😂", "😮", "😢", "🔥", "👍", "👎", "🥰", "🎉", "🙏", "😍", "👏"];
    let focusedMessageRow = null;
    function closeMessageFocus() {
      document.querySelector(".chat-message-focus-layer")?.remove();
      document.querySelectorAll(".chat-message-row.is-focused").forEach((node) => node.classList.remove("is-focused"));
      document.body.classList.remove("chat-message-focus-open");
      focusedMessageRow = null;
    }
    async function reactToChatMessage(row, emoji) {
      if (!row || row.dataset.messageDeleted === "1") return;
      try {
        await api(`/api/messages/${row.dataset.messageId}/reaction`, { method: "POST", body: { emoji } });
        const data = await api(`/api/messages/${state.activeChatUserId}`);
        const message = (data.messages || []).find((item) => Number(item.id) === Number(row.dataset.messageId));
        if (message) {
          const fresh = document.createElement("div");
          fresh.innerHTML = renderChatMessage(message);
          row.replaceWith(fresh.firstElementChild);
        }
      } catch (err) { showToast(err.message, "alert"); }
    }
    function openMessageMenu(row, x, y) {
      if (!row) return;
      closeMessageFocus();
      closeChatContextMenu();
      focusedMessageRow = row;
      suppressChatOpenUntil = Date.now() + 900;
      document.body.classList.add("chat-message-focus-open");
      row.classList.add("is-focused");
      const layer = document.createElement("div");
      layer.className = "chat-message-focus-layer";
      const reactionBar = document.createElement("div");
      reactionBar.className = "chat-focus-reactions";
      reactionBar.innerHTML = QUICK_REACTIONS.map((emoji) => `<button type="button" data-focus-emoji="${emoji}" aria-label="${emoji}">${emoji}</button>`).join("") +
        '<button type="button" class="chat-focus-more" data-focus-more aria-label="Boshqa reaksiyalar">+</button>';
      const actionBar = document.createElement("div");
      actionBar.className = "chat-focus-actions";
      const mine = row.classList.contains("mine");
      const actions = [];
      if (mine && row.dataset.messageMedia !== "1" && row.dataset.messageDeleted !== "1") {
        actions.push(`<button type="button" data-focus-action="edit">${editMenuIcon}<span>Tahrirlash</span></button>`);
      }
      actions.push(`<button type="button" class="danger" data-focus-action="delete-me">${trashMenuIcon}<span>Faqat mendan o'chirish</span></button>`);
      if (mine) actions.push(`<button type="button" class="danger" data-focus-action="delete-all">${trashMenuIcon}<span>Hammadan o'chirish</span></button>`);
      actionBar.innerHTML = actions.join("");
      layer.append(reactionBar, actionBar);
      document.body.appendChild(layer);
      const rect = row.getBoundingClientRect();
      reactionBar.style.left = `${Math.max(10, Math.min(rect.left, window.innerWidth - reactionBar.offsetWidth - 10))}px`;
      reactionBar.style.top = `${Math.max(10, rect.top - reactionBar.offsetHeight - 12)}px`;
      actionBar.style.left = `${Math.max(10, Math.min(rect.left, window.innerWidth - actionBar.offsetWidth - 10))}px`;
      actionBar.style.top = `${Math.min(window.innerHeight - actionBar.offsetHeight - 10, rect.bottom + 12)}px`;
      reactionBar.addEventListener("click", async (event) => {
        const button = event.target.closest("[data-focus-emoji],[data-focus-more]");
        if (!button) return;
        if (button.hasAttribute("data-focus-more")) {
          reactionBar.classList.add("expanded");
          reactionBar.innerHTML = ALL_REACTIONS.map((emoji) => `<button type="button" data-focus-emoji="${emoji}" aria-label="${emoji}">${emoji}</button>`).join("") +
            '<button type="button" class="chat-focus-more" data-focus-close aria-label="Yopish">×</button>';
          return;
        }
        const emoji = button.dataset.focusEmoji;
        closeMessageFocus();
        await reactToChatMessage(row, emoji);
      });
      actionBar.addEventListener("click", async (event) => {
        const button = event.target.closest("[data-focus-action]");
        if (!button) return;
        const action = button.dataset.focusAction;
        closeMessageFocus();
        if (action === "edit") await editChatMessage(row);
        if (action === "delete-me") await deleteChatMessage(row, "me");
        if (action === "delete-all") await deleteChatMessage(row, "everyone");
      });
      layer.addEventListener("click", (event) => {
        if (event.target === layer || event.target.closest("[data-focus-close]")) closeMessageFocus();
      });
      layer.addEventListener("pointerdown", (event) => {
        if (event.target === layer) closeMessageFocus();
      });
      const closeOnEscape = (event) => {
        if (event.key === "Escape") { closeMessageFocus(); document.removeEventListener("keydown", closeOnEscape); }
      };
      document.addEventListener("keydown", closeOnEscape);
    }

    const conversationList = $("#chat-conversations-list");
    conversationList?.addEventListener("pointerdown", (event) => {
      const item = event.target.closest(".chat-conversation-item");
      if (!item || (event.pointerType === "mouse" && event.button !== 0)) return;
      clearTimeout(chatHoldTimer);
      chatHoldTimer = setTimeout(() => openConversationMenu(item, event.clientX || 24, event.clientY || 24), 520);
    });
    ["pointerup", "pointercancel", "pointerleave"].forEach((type) => conversationList?.addEventListener(type, () => clearTimeout(chatHoldTimer)));
    conversationList?.addEventListener("contextmenu", (event) => {
      const item = event.target.closest(".chat-conversation-item");
      if (!item) return;
      event.preventDefault();
      openConversationMenu(item, event.clientX, event.clientY);
    });

    const chatMessageList = $("#chat-messages");
    let lastMessageTap = { id: null, at: 0 };
    chatMessageList?.addEventListener("pointerdown", (event) => {
      const row = event.target.closest(".chat-message-row");
      if (!row || event.target.closest("button,a,video,audio")) return;
      if (event.pointerType === "mouse" && event.button !== 0) return;
      clearTimeout(chatHoldTimer);
      chatHoldTimer = setTimeout(() => openMessageMenu(row, event.clientX || 24, event.clientY || 24), 520);
    });
    chatMessageList?.addEventListener("click", async (event) => {
      const reactionChip = event.target.closest("[data-reaction-emoji]");
      if (reactionChip) {
        event.preventDefault();
        const row = reactionChip.closest(".chat-message-row");
        await reactToChatMessage(row, reactionChip.dataset.reactionEmoji);
        return;
      }
      const row = event.target.closest(".chat-message-row");
      if (!row || event.target.closest("button,a,video,audio")) return;
      const now = Date.now(), id = row.dataset.messageId;
      if (lastMessageTap.id === id && now - lastMessageTap.at < 330) {
        lastMessageTap = { id: null, at: 0 };
        const heart = document.createElement("span");
        heart.className = "chat-double-heart";
        heart.textContent = "❤️";
        row.appendChild(heart);
        setTimeout(() => heart.remove(), 850);
        await reactToChatMessage(row, "❤️");
      } else lastMessageTap = { id, at: now };
    });
    ["pointerup", "pointercancel", "pointerleave"].forEach((type) => chatMessageList?.addEventListener(type, () => clearTimeout(chatHoldTimer)));
    chatMessageList?.addEventListener("contextmenu", (event) => {
      const row = event.target.closest(".chat-message-row.mine");
      if (!row) return;
      event.preventDefault();
      openMessageMenu(row, event.clientX, event.clientY);
    });
    document.addEventListener("pointerdown", (event) => {
      if (chatContextMenu && !event.target.closest(".chat-context-menu")) closeChatContextMenu();
      if (focusedMessageRow && !event.target.closest(".chat-message-focus-layer") &&
          !event.target.closest(".chat-message-row.is-focused")) closeMessageFocus();
    });

    $("#chat-messages")?.addEventListener("click", (event) => {
      const imageButton = event.target.closest("[data-chat-image]");
      if (!imageButton) return;
      const src = imageButton.getAttribute("data-chat-image");
      if (!src) return;
      let viewer = $("#chat-image-viewer");
      if (!viewer) {
        viewer = document.createElement("div");
        viewer.id = "chat-image-viewer";
        viewer.className = "chat-image-viewer hidden";
        viewer.innerHTML = '<button type="button" class="chat-image-viewer-back" aria-label="Orqaga"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m15 18-6-6 6-6M9 12h12"/></svg></button><img alt="Rasm" />';
        document.body.appendChild(viewer);
        viewer.querySelector(".chat-image-viewer-back").addEventListener("click", () => viewer.classList.add("hidden"));
        viewer.addEventListener("click", (e) => { if (e.target === viewer) viewer.classList.add("hidden"); });
      }
      viewer.querySelector("img").src = src;
      viewer.classList.remove("hidden");
    });
    $("#chat-message-input")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        $("#chat-form").requestSubmit();
      }
    });
    const formatVoiceTime = (value) => {
      const seconds = Number.isFinite(value) ? Math.floor(value) : 0;
      return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
    };
    $("#chat-messages")?.addEventListener("click", (event) => {
      const wave = event.target.closest(".chat-audio-wave");
      if (wave) {
        const audio = wave.closest(".chat-audio-wrap")?.querySelector(".chat-media-audio");
        if (audio && Number.isFinite(audio.duration)) {
          const rect = wave.getBoundingClientRect();
          audio.currentTime = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)) * audio.duration;
        }
        return;
      }
      const button = event.target.closest(".chat-audio-play");
      if (!button) return;
      const wrap = button.closest(".chat-audio-wrap");
      const audio = wrap?.querySelector(".chat-media-audio");
      if (!audio) return;
      if (audio.paused) {
        $("#chat-messages").querySelectorAll(".chat-media-audio").forEach((other) => {
          if (other !== audio) { other.pause(); other.closest(".chat-audio-wrap")?.classList.remove("is-playing"); }
        });
        audio.play().catch(() => showToast("Ovozni ijro etib bo'lmadi.", "alert"));
      } else audio.pause();
    });
    $("#chat-messages")?.addEventListener("loadedmetadata", (event) => {
      const audio = event.target;
      if (!(audio instanceof HTMLAudioElement) || !audio.classList.contains("chat-media-audio")) return;
      const label = audio.closest(".chat-audio-wrap")?.querySelector(".chat-audio-duration");
      if (label) label.textContent = formatVoiceTime(audio.duration);
    }, true);
    $("#chat-messages")?.addEventListener("timeupdate", (event) => {
      const audio = event.target;
      if (!(audio instanceof HTMLAudioElement) || !audio.classList.contains("chat-media-audio")) return;
      const wrap = audio.closest(".chat-audio-wrap");
      const wave = wrap?.querySelector(".chat-audio-wave");
      if (wave) wave.style.setProperty("--audio-progress", `${audio.duration ? audio.currentTime / audio.duration * 100 : 0}%`);
      const label = wrap?.querySelector(".chat-audio-duration");
      if (label) label.textContent = formatVoiceTime(audio.currentTime);
    }, true);
    $("#chat-messages")?.addEventListener("play", (event) => {
      const audio = event.target;
      if (audio instanceof HTMLAudioElement && audio.classList.contains("chat-media-audio")) {
        const wrap = audio.closest(".chat-audio-wrap");
        wrap?.classList.add("is-playing");
        const button = wrap?.querySelector(".chat-audio-play");
        if (button) { button.setAttribute("aria-label", "Pauza"); button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 5h4v14H6zM14 5h4v14h-4z"/></svg>'; }
      }
    }, true);
    $("#chat-messages")?.addEventListener("pause", (event) => {
      const audio = event.target;
      if (audio instanceof HTMLAudioElement && audio.classList.contains("chat-media-audio")) {
        const wrap = audio.closest(".chat-audio-wrap");
        wrap?.classList.remove("is-playing");
        const button = wrap?.querySelector(".chat-audio-play");
        if (button) { button.setAttribute("aria-label", "Ovozni tinglash"); button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.8c0-.8.9-1.3 1.6-.9l9.1 5.2a1 1 0 0 1 0 1.8l-9.1 5.2a1 1 0 0 1-1.6-.9V5.8Z"/></svg>'; }
      }
    }, true);
    $("#chat-messages")?.addEventListener("ended", (event) => {
      const audio = event.target;
      if (!(audio instanceof HTMLAudioElement) || !audio.classList.contains("chat-media-audio")) return;
      const wrap = audio.closest(".chat-audio-wrap");
      wrap?.classList.remove("is-playing");
      const label = wrap?.querySelector(".chat-audio-duration");
      if (label) label.textContent = formatVoiceTime(audio.duration);
      wrap?.querySelector(".chat-audio-wave")?.style.setProperty("--audio-progress", "0%");
    }, true);

    let selectedChatMediaFiles = [];
    const renderChatMediaSelection = () => {
      const tray = $("#chat-media-selection");
      if (!tray) return;
      if (!selectedChatMediaFiles.length) {
        tray.classList.add("hidden");
        tray.innerHTML = "";
        return;
      }
      tray.classList.remove("hidden");
      tray.innerHTML = `
        <div class="chat-media-selection-head"><strong>${selectedChatMediaFiles.length} ta fayl tanlandi</strong><button type="button" class="chat-media-clear" data-chat-media-clear>Tozalash</button></div>
        <div class="chat-media-selection-list">${selectedChatMediaFiles.map((file, index) => `<div class="chat-media-selection-item"><span>${file.type.startsWith("video/") ? "🎬" : "🖼️"} ${esc(file.name)}</span><button type="button" data-chat-media-remove="${index}" aria-label="O'chirish">×</button></div>`).join("")}</div>
        <button type="button" class="chat-media-send-selected" data-chat-media-send>Tanlanganlarni yuborish</button>`;
    };
    $("#chat-media-btn")?.addEventListener("click", () => $("#chat-media-input")?.click());

    // Record a live video message directly from the device camera.
    let chatCameraStream = null;
    let chatCameraRecorder = null;
    let chatCameraChunks = [];
    let chatCameraFile = null;
    let chatCameraPhotoUrl = null;
    let chatCameraFacing = "user";
    let chatCameraStartedAt = 0;
    let chatCameraTimer = null;
    const chatCameraModal = $("#chat-camera-modal");
    const chatCameraPreview = $("#chat-camera-preview");
    const chatCameraPlayback = $("#chat-camera-playback");
    const chatCameraPhotoPreview = $("#chat-camera-photo-preview");
    const chatCameraSnapshotBtn = $("#chat-camera-snapshot");
    const chatCameraRecordBtn = $("#chat-camera-record");
    const chatCameraFrontBtn = $("#chat-camera-front");
    const chatCameraBackBtn = $("#chat-camera-back");
    const chatCameraSendBtn = $("#chat-camera-send");
    const chatCameraRetakeBtn = $("#chat-camera-retake");
    const chatCameraTime = $("#chat-camera-countdown");

    function stopChatCameraStream() {
      chatCameraStream?.getTracks().forEach((track) => track.stop());
      chatCameraStream = null;
      if (chatCameraPreview) chatCameraPreview.srcObject = null;
    }

    function closeChatCamera() {
      if (chatCameraRecorder?.state === "recording") chatCameraRecorder.stop();
      stopChatCameraStream();
      clearInterval(chatCameraTimer);
      chatCameraTimer = null;
      chatCameraFile = null;
      chatCameraChunks = [];
      if (chatCameraPhotoUrl) URL.revokeObjectURL(chatCameraPhotoUrl);
      chatCameraPhotoUrl = null;
      if (chatCameraPhotoPreview) {
        chatCameraPhotoPreview.removeAttribute("src");
        chatCameraPhotoPreview.classList.add("hidden");
      }
      chatCameraModal?.classList.add("hidden");
      chatCameraPlayback?.pause();
      if (chatCameraPlayback) {
        chatCameraPlayback.removeAttribute("src");
        chatCameraPlayback.classList.add("hidden");
      }
      chatCameraPreview?.classList.remove("hidden");
      chatCameraRecordBtn?.classList.remove("is-recording", "hidden");
      chatCameraFrontBtn?.classList.remove("hidden");
      chatCameraBackBtn?.classList.remove("hidden");
      chatCameraSendBtn?.classList.add("hidden");
      chatCameraRetakeBtn?.classList.add("hidden");
      chatCameraTime?.classList.add("hidden");
      if (chatCameraTime) chatCameraTime.textContent = "00:00";
    }

    async function startChatCamera() {
      if (!state.activeChatUserId) return showToast("Avval suhbatni tanlang.", "alert");
      if (!navigator.mediaDevices?.getUserMedia) {
        return showToast("Bu brauzerda kamera ishlamaydi. Kamera ruxsatini tekshiring.", "alert");
      }
      stopChatCameraStream();
      try {
        chatCameraStream = await navigator.mediaDevices.getUserMedia({
          audio: true,
          video: { facingMode: { ideal: chatCameraFacing }, width: { ideal: 1280 }, height: { ideal: 720 } },
        });
        chatCameraPreview.srcObject = chatCameraStream;
        await chatCameraPreview.play();
        chatCameraModal?.classList.remove("hidden");
        chatCameraPreview.classList.remove("hidden");
        chatCameraPlayback.classList.add("hidden");
        chatCameraPhotoPreview?.classList.add("hidden");
        if (chatCameraPhotoUrl) URL.revokeObjectURL(chatCameraPhotoUrl);
        chatCameraPhotoUrl = null;
        chatCameraRecordBtn.classList.remove("hidden", "is-recording");
        chatCameraSnapshotBtn?.classList.remove("hidden");
        chatCameraFrontBtn.classList.remove("hidden");
        chatCameraBackBtn.classList.remove("hidden");
        chatCameraSendBtn.classList.add("hidden");
        chatCameraRetakeBtn.classList.add("hidden");
        chatCameraFrontBtn.classList.toggle("active", chatCameraFacing === "user");
        chatCameraBackBtn.classList.toggle("active", chatCameraFacing === "environment");
      } catch (err) {
        stopChatCameraStream();
        showToast(err.name === "NotAllowedError" ? "Kamera va mikrofonga ruxsat bering." : "Kamerani ishga tushirib bo'lmadi.", "alert");
      }
    }

    $("#chat-camera-open")?.addEventListener("click", startChatCamera);
    $("#chat-camera-close")?.addEventListener("click", closeChatCamera);
    chatCameraFrontBtn?.addEventListener("click", async () => {
      if (chatCameraRecorder?.state === "recording" || chatCameraFacing === "user") return;
      chatCameraFacing = "user";
      await startChatCamera();
    });
    chatCameraBackBtn?.addEventListener("click", async () => {
      if (chatCameraRecorder?.state === "recording" || chatCameraFacing === "environment") return;
      chatCameraFacing = "environment";
      await startChatCamera();
    });
    chatCameraSnapshotBtn?.addEventListener("click", () => {
      if (!chatCameraStream || !chatCameraPreview?.videoWidth) {
        return showToast("Kamera hali tayyor emas. Biroz kuting.", "alert");
      }
      const canvas = document.createElement("canvas");
      canvas.width = chatCameraPreview.videoWidth;
      canvas.height = chatCameraPreview.videoHeight;
      const context = canvas.getContext("2d");
      if (!context) return showToast("Suratni tayyorlab bo'lmadi.", "alert");
      context.drawImage(chatCameraPreview, 0, 0, canvas.width, canvas.height);
      canvas.toBlob((blob) => {
        if (!blob) return showToast("Suratni saqlab bo'lmadi. Qayta urinib ko'ring.", "alert");
        chatCameraFile = new File([blob], `chat-photo-${Date.now()}.jpg`, { type: "image/jpeg" });
        if (chatCameraPhotoUrl) URL.revokeObjectURL(chatCameraPhotoUrl);
        chatCameraPhotoUrl = URL.createObjectURL(chatCameraFile);
        chatCameraPhotoPreview.src = chatCameraPhotoUrl;
        chatCameraPhotoPreview.classList.remove("hidden");
        chatCameraPreview.classList.add("hidden");
        chatCameraPlayback.classList.add("hidden");
        chatCameraSnapshotBtn.classList.add("hidden");
        chatCameraRecordBtn.classList.add("hidden");
        chatCameraFrontBtn.classList.add("hidden");
        chatCameraBackBtn.classList.add("hidden");
        chatCameraSendBtn.classList.remove("hidden");
        chatCameraRetakeBtn.classList.remove("hidden");
        chatCameraTime.classList.add("hidden");
        stopChatCameraStream();
      }, "image/jpeg", 0.94);
    });
    $("#chat-camera-record")?.addEventListener("click", () => {
      if (!chatCameraStream || !chatCameraRecorder) {
        if (!chatCameraStream) return showToast("Kamera ulanmagan.", "alert");
      }
      if (chatCameraRecorder?.state === "recording") {
        chatCameraRecorder.stop();
        return;
      }
      const mimeType = ["video/webm;codecs=vp9,opus", "video/webm;codecs=vp8,opus", "video/webm", "video/mp4"]
        .find((type) => MediaRecorder.isTypeSupported?.(type));
      try {
        chatCameraChunks = [];
        chatCameraRecorder = new MediaRecorder(chatCameraStream, mimeType ? { mimeType } : undefined);
        chatCameraRecorder.addEventListener("dataavailable", (event) => {
          if (event.data?.size) chatCameraChunks.push(event.data);
        });
        chatCameraRecorder.addEventListener("stop", () => {
          clearInterval(chatCameraTimer);
          chatCameraTimer = null;
          chatCameraRecordBtn.classList.remove("is-recording");
          chatCameraSnapshotBtn?.classList.add("hidden");
          chatCameraFrontBtn.classList.add("hidden");
          chatCameraBackBtn.classList.add("hidden");
          stopChatCameraStream();
          if (!chatCameraChunks.length) return;
          const type = chatCameraRecorder.mimeType || "video/webm";
          const ext = type.includes("mp4") ? "mp4" : "webm";
          chatCameraFile = new File([new Blob(chatCameraChunks, { type })], `live-video-${Date.now()}.${ext}`, { type });
          const playbackUrl = URL.createObjectURL(chatCameraFile);
          chatCameraPlayback.src = playbackUrl;
          chatCameraPlayback.classList.remove("hidden");
          chatCameraPreview.classList.add("hidden");
          chatCameraSendBtn.classList.remove("hidden");
          chatCameraRetakeBtn.classList.remove("hidden");
          chatCameraRecordBtn.classList.add("hidden");
          chatCameraTime.classList.add("hidden");
        });
        chatCameraRecorder.start(250);
        chatCameraStartedAt = Date.now();
        chatCameraTime.classList.remove("hidden");
        chatCameraRecordBtn.classList.add("is-recording");
        chatCameraTimer = setInterval(() => {
          const seconds = Math.floor((Date.now() - chatCameraStartedAt) / 1000);
          chatCameraTime.textContent = `00:${String(seconds % 60).padStart(2, "0")}`;
        }, 250);
      } catch (err) {
        showToast("Video yozishni boshlab bo'lmadi.", "alert");
      }
    });
    $("#chat-camera-retake")?.addEventListener("click", () => {
      if (chatCameraPlayback?.src) {
        URL.revokeObjectURL(chatCameraPlayback.src);
        chatCameraPlayback.removeAttribute("src");
      }
      if (chatCameraPhotoUrl) URL.revokeObjectURL(chatCameraPhotoUrl);
      chatCameraPhotoUrl = null;
      chatCameraPhotoPreview?.removeAttribute("src");
      chatCameraPhotoPreview?.classList.add("hidden");
      chatCameraFile = null;
      startChatCamera();
    });
    $("#chat-camera-send")?.addEventListener("click", async () => {
      if (!chatCameraFile) return;
      const file = chatCameraFile;
      closeChatCamera();
      await sendChatMedia(file);
    });
    $("#chat-media-input")?.addEventListener("change", async (e) => {
      const files = Array.from(e.target.files || []).filter((file) =>
        file.type.startsWith("image/") || file.type.startsWith("video/")
      );
      e.target.value = "";
      if (!files.length || !state.activeChatUserId) return;
      // Gallery selection sends immediately; each item shows its own in-chat upload preview.
      for (const file of files) await sendChatMedia(file);
    });

    let chatRecorder = null;
    let chatRecorderStream = null;
    let chatAudioChunks = [];
    let chatCancelRecording = false;
    $("#chat-voice-btn")?.addEventListener("click", async () => {
      if (chatRecorder && chatRecorder.state === "recording") {
        chatRecorder.stop();
        return;
      }
      if (!state.activeChatUserId) return showToast("Avval suhbatni tanlang.", "alert");
      if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
        return showToast("Bu brauzerda ovoz yozish qo'llab-quvvatlanmaydi.", "alert");
      }
      try {
        chatRecorderStream = await navigator.mediaDevices.getUserMedia({ audio: true });
        chatAudioChunks = [];
        chatRecorder = new MediaRecorder(chatRecorderStream);
        chatRecorder.addEventListener("dataavailable", (event) => {
          if (event.data?.size) chatAudioChunks.push(event.data);
        });
        chatRecorder.addEventListener("stop", async () => {
          chatRecorderStream?.getTracks().forEach((track) => track.stop());
          chatRecorderStream = null;
          $("#chat-recording-status")?.classList.add("hidden");
          $("#chat-voice-btn")?.classList.remove("recording");
          if (chatCancelRecording) { chatCancelRecording = false; chatAudioChunks = []; return; }
          if (!chatAudioChunks.length) return;
          const mime = chatRecorder?.mimeType || "audio/webm";
          const ext = mime.includes("ogg") ? "ogg" : mime.includes("mp4") ? "m4a" : "webm";
          const audio = new File([new Blob(chatAudioChunks, { type: mime })], `voice-message.${ext}`, { type: mime });
          await sendChatMedia(audio);
          chatAudioChunks = [];
        });
        chatRecorder.start();
        $("#chat-recording-status")?.classList.remove("hidden");
        $("#chat-voice-btn")?.classList.add("recording");
      } catch (err) {
        showToast(err.name === "NotAllowedError" ? "Mikrofonga ruxsat bering." : "Mikrofonni ishga tushirib bo'lmadi.", "alert");
      }
    });
    $("#chat-record-stop")?.addEventListener("click", () => {
      if (chatRecorder?.state === "recording") chatRecorder.stop();
    });
    $("#chat-record-cancel")?.addEventListener("click", () => {
      if (chatRecorder?.state === "recording") {
        chatCancelRecording = true;
        chatRecorder.stop();
      }
    });

    $("#chat-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const input = $("#chat-message-input");
      const sticker = e.currentTarget.dataset.sticker;
      delete e.currentTarget.dataset.sticker;
      const body = sticker || input.value.trim();
      const recipientId = state.activeChatUserId;
      if (!body || !recipientId) return;
      const button = $("#chat-send-btn");
      button.disabled = true;
      try {
        const result = await api(`/api/messages/${recipientId}`, { method: "POST", body: { body } });
        if (!sticker) input.value = "";
        appendChatMessage(result.message);
        loadChatConversations();
      } catch (err) {
        showToast(err.message, "alert");
      } finally {
        button.disabled = false;
        input.focus();
      }
    });

    $("#reel-comment-input")?.addEventListener("input", (e) => {
      const submit = $("#reel-comment-submit");
      if (submit) submit.classList.toggle("hidden", !e.target.value.trim());
    });
    $("#reel-comment-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      e.stopPropagation();
      const input = $("#reel-comment-input");
      const submit = $("#reel-comment-submit");
      const body = input?.value.trim() || "";
      const rid = Number(state.activeReelCommentId);
      if (!body || !Number.isInteger(rid) || rid <= 0 || submit?.disabled) return;
      if (submit) submit.disabled = true;
      try {
        const res = await api(`/api/reels/${rid}/comments`, { method: "POST", body: { body } });
        if (Number(state.activeReelCommentId) !== rid) return;
        if (input) input.value = "";
        submit?.classList.add("hidden");
        const list = $("#reel-comments-list");
        list?.querySelector(".drawer-empty")?.remove();
        if (list && res.comment) {
          list.insertAdjacentHTML("beforeend", renderReelComment(res.comment));
          list.scrollTop = list.scrollHeight;
        }
        const cnt = document.querySelector(`.reel-card[data-reel-id="${rid}"] .reel-comment-count`);
        if (cnt && res.comments_count != null) cnt.textContent = String(res.comments_count);
      } catch (err) {
        showToast(err.message, "alert");
      } finally {
        if (submit) submit.disabled = false;
        input?.focus();
      }
    });

    let expTimer = null;
    $("#explore-search-input")?.addEventListener("input", (e) => {
      clearTimeout(expTimer);
      const q = e.target.value.trim();
      expTimer = setTimeout(async () => {
        if (!q) {
          loadExplore();
          return;
        }
        try {
          const data = await api(`/api/search?q=${encodeURIComponent(q)}`);
          renderMediaGrid($("#explore-grid"), data.posts || [], "Qidiruv bo'yicha post topilmadi");
        } catch (_) {}
      }, 250);
    });

    $("#mark-all-read-btn")?.addEventListener("click", async () => {
      try {
        await api("/api/notifications/read-all", { method: "POST" });
        state.unreadNotifs = 0;
        updateNotifBadge();
        $$(".notif-item.unread").forEach((el) => el.classList.remove("unread"));
      } catch (err) {
        showToast(err.message, "alert");
      }
    });

    $$(".create-mode-tab").forEach((btn) => {
      btn.addEventListener("click", () => setCreateMode(btn.getAttribute("data-create-mode")));
    });

    $("#pick-file-btn")?.addEventListener("click", () => $("#create-file-input").click());
    $("#camera-start-btn")?.addEventListener("click", startCameraCapture);
    $("#camera-close-btn")?.addEventListener("click", () => {
      stopCameraStream();
      closeCameraCapturePage();
    });
    $("#camera-gallery-btn")?.addEventListener("click", () => $("#create-file-input")?.click());
    $("#camera-flash-btn")?.addEventListener("click", toggleCameraTorch);
    const cameraShutter = $("#camera-record-btn");
    cameraShutter?.addEventListener("pointerdown", (event) => {
      if (event.button !== undefined && event.button !== 0) return;
      event.preventDefault();
      cameraShutter.setPointerCapture?.(event.pointerId);
      beginCameraHold();
    });
    cameraShutter?.addEventListener("pointerup", (event) => {
      event.preventDefault();
      endCameraHold();
    });
    cameraShutter?.addEventListener("pointercancel", endCameraHold);
    cameraShutter?.addEventListener("click", (event) => {
      if (event.detail === 0) captureCameraPhoto();
    });
    $$("[data-camera-mode]").forEach((button) => {
      button.addEventListener("click", () => setCameraMode(button.dataset.cameraMode));
    });
    $("#camera-switch-btn")?.addEventListener("click", switchCamera);

    $("#create-file-input")?.addEventListener("change", (e) => {
      if (e.target.files?.[0]) setSelectedFile(e.target.files[0]);
    });
    $("#reel-scale-input")?.addEventListener("input", updateReelScaleControl);
    $("#story-text-input")?.addEventListener("input", updateStoryTextPreview);
    $("#story-text-style")?.addEventListener("change", (event) => { state.storyTextStyle=event.target.value; updateStoryTextPreview(); });
    $("#story-text-color")?.addEventListener("input", (event) => { state.storyTextColor=event.target.value; updateStoryTextPreview(); });
    $("#story-text-size")?.addEventListener("input", (event) => { state.storyTextSize=Number(event.target.value)||34; $("#story-text-size-value").textContent=String(state.storyTextSize); updateStoryTextPreview(); });
    $("#clear-preview-btn")?.addEventListener("click", clearSelectedFile);

    const dz = $("#dropzone");
    dz?.addEventListener("dragover", (e) => {
      e.preventDefault();
      dz.classList.add("dragover");
    });
    dz?.addEventListener("dragleave", () => dz.classList.remove("dragover"));
    dz?.addEventListener("drop", (e) => {
      e.preventDefault();
      dz.classList.remove("dragover");
      if (e.dataTransfer.files?.[0]) setSelectedFile(e.dataTransfer.files[0]);
    });

    $("#create-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const errBox = $("#create-error");
      errBox.classList.add("hidden");
      if (!state.createFile) {
        errBox.textContent = "Iltimos, avval rasm yoki video tanlang!";
        errBox.classList.remove("hidden");
        return;
      }
      const btn = $("#create-submit-btn");
      const fileToUpload = state.createFile;
      const previewUrl = state.createPreviewUrl;
      const placedMode = state.createMode;
      btn.disabled = true;
      btn.dataset.noTranslate = "true";
      btn.textContent = uploadText("uploading");
      try {
        stopCameraStream();
        const fd = new FormData();
        fd.append("file", fileToUpload, fileToUpload.name || "kadiragram-upload.mp4");
        const reelTags = placedMode === "reel" ? ($("#create-reel-hashtags")?.value || "").trim().split(/[\\s,]+/).filter(Boolean).map((tag) => `#${tag.replace(/^#+/, "").replace(/[^a-zA-Z0-9_\\u0400-\\u04FF]/g, "")}`).filter((tag) => tag.length > 1).join(" ") : "";
        const reelCaption = [$("#create-caption").value.trim(), reelTags].filter(Boolean).join(" ");
        fd.append("caption", placedMode === "story" ? encodeStoryCaption($("#create-caption").value.trim()) : reelCaption);
        fd.append("filter_name", state.createFilter);
        if (placedMode === "story") fd.append("close_friends_only", String($("#story-close-friends-only")?.checked || false));
        let endpoint = "/api/stories";
        if (placedMode === "post") {
          fd.append("location", $("#create-location").value);
          endpoint = "/api/posts";
        } else if (placedMode === "reel") {
          fd.append("audio_name", $("#create-audio").value);
          fd.append("media_scale", String(state.reelMediaScale));
          endpoint = "/api/reels";
        }

        // Keep the selected media and the composer open until the server confirms
        // the save. A failed request can then be retried without selecting again.
        let status = $("#create-upload-status");
        if (!status) {
          status = document.createElement("div");
          status.id = "create-upload-status";
          status.className = "create-upload-status hidden";
          $("#dropzone").append(status);
        }
        const thumbnailPromise = (async () => {
          if (fileToUpload.type.startsWith("image/")) return previewUrl || "";
          const video = document.createElement("video");
          video.muted = true;
          video.playsInline = true;
          video.preload = "auto";
          video.src = previewUrl || URL.createObjectURL(fileToUpload);
          return await new Promise((resolve) => {
            let finished = false;
            const finish = (value) => {
              if (finished) return;
              finished = true;
              clearTimeout(fallbackTimer);
              video.removeAttribute("src");
              video.load();
              resolve(value || "");
            };
            const fallbackTimer = setTimeout(() => finish(""), 2500);
            video.addEventListener("loadeddata", () => {
              try {
                const canvas = document.createElement("canvas");
                canvas.width = 320;
                canvas.height = Math.max(1, Math.round(320 * (video.videoHeight / video.videoWidth || 9 / 16)));
                canvas.getContext("2d")?.drawImage(video, 0, 0, canvas.width, canvas.height);
                finish(canvas.toDataURL("image/jpeg", 0.78));
              } catch (_) { finish(""); }
            }, { once: true });
            video.addEventListener("error", () => finish(""), { once: true });
            video.load();
          });
        })();
        status.innerHTML = `
          <img class="create-upload-thumb" alt="Video preview" hidden />
          <div class="create-upload-copy">
            <strong>${placedMode === "reel" ? "Reels yuklanmoqda..." : placedMode === "post" ? "Post yuklanmoqda..." : "Hikoya yuklanmoqda..."}</strong>
            <small id="create-upload-label">Serverga yuborishga tayyorlanmoqda...</small>
            <div class="create-upload-progress-track"><span id="create-upload-progress-fill" class="create-upload-progress-fill"></span></div>
            <small class="create-upload-keep-open">Yuklanish tugaguncha oynani yopmang.</small>
          </div>`;
        status.classList.remove("hidden");
        // Start the network upload immediately; generate the local preview in parallel.
        thumbnailPromise.then((thumbnail) => {
          const image = status.querySelector(".create-upload-thumb");
          if (image && thumbnail) {
            image.src = thumbnail;
            image.hidden = false;
          }
        }).catch(() => {});
        $("#create-modal").classList.add("is-uploading");
        $("#create-caption").disabled = true;
        $("#create-location").disabled = true;
        $("#create-audio").disabled = true;
        $("#create-file-input").disabled = true;
        const show = (percent) => {
          const label = $("#create-upload-label");
          const fill = $("#create-upload-progress-fill");
          if (fill) fill.style.width = percent + "%";
          if (label) label.textContent = percent < 100 ? uploadText("sending", percent) : uploadText("processing");
        };
        show(0);
        await apiUpload(endpoint, fd, show);

        status.classList.add("hidden");
        $("#create-modal").classList.remove("is-uploading");
        $("#create-caption").disabled = false;
        $("#create-location").disabled = false;
        $("#create-audio").disabled = false;
        $("#create-file-input").disabled = false;
        $("#create-caption").value = "";
        $("#story-text-input").value = "";
        updateStoryTextPreview();
        $("#create-location").value = "";
        $("#create-audio").value = "";
        clearSelectedFile();
        closeModal("create-modal");
        showToast("Joylandi ✅", "info");
        if (placedMode === "story") {
          loadStories();
        } else if (state.user?.username) {
          navigate("profile", state.user.username);
          loadProfile(state.user.username);
        }
      } catch (err) {
        $("#create-upload-status")?.classList.add("hidden");
        $("#create-modal")?.classList.remove("is-uploading");
        $("#create-caption").disabled = false;
        $("#create-location").disabled = false;
        $("#create-audio").disabled = false;
        $("#create-file-input").disabled = false;
        errBox.textContent = err.message;
        errBox.classList.remove("hidden");
        showToast("Yuklanmadi: " + err.message + " — videoni qayta tanlamasdan yana urinib ko'rishingiz mumkin.", "alert");
      } finally {
        btn.disabled = false;
        setCreateMode(state.createMode);
      }
    });

    $("#change-avatar-btn")?.addEventListener("click", () => $("#edit-avatar-input").click());
    $("#edit-avatar-input")?.addEventListener("change", async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      try {
        const fd = new FormData();
        fd.append("file", file);
        const res = await api("/api/users/me/avatar", { method: "POST", body: fd });
        state.user = res.user;
        syncMyAvatars();
        showToast("Profil rasmi yangilandi!", "camera");
        if (state.currentView === "profile") loadProfile(state.user.username);
      } catch (err) {
        showToast(err.message, "alert");
      }
    });

    $("#story-close-btn")?.addEventListener("click", closeStoryViewer);
    $("#story-prev")?.addEventListener("click", () => advanceStory(-1));
    $("#story-next")?.addEventListener("click", () => advanceStory(1));
    $("#story-views")?.addEventListener("click", openStoryViewers);
    $("#story-like-btn")?.addEventListener("click", async () => {
      const sv = state.storyViewer;
      const group = state.storyGroups[sv.groupIndex];
      const story = group?.stories[sv.storyIndex];
      if (!story || Number(group.user.id) === Number(state.user?.id)) return;
      const button = $("#story-like-btn");
      if (button.dataset.busy === "1") return;
      const previousLiked = Boolean(story.is_liked);
      const previousCount = Number(story.likes_count || 0);
      const nextLiked = !previousLiked;
      story.is_liked = nextLiked;
      story.likes_count = Math.max(0, previousCount + (nextLiked ? 1 : -1));
      button.classList.toggle("liked", nextLiked);
      button.innerHTML = `${nextLiked ? ICONS.heartFilled : ICONS.heart}<span>${story.likes_count}</span>`;
      if (nextLiked) {
        const frame = $("#story-frame");
        let burst = frame.querySelector(".story-heart-burst");
        if (!burst) {
          burst = document.createElement("div");
          burst.className = "story-heart-burst";
          burst.setAttribute("aria-hidden", "true");
          burst.innerHTML = ICONS.heartFilled;
          frame.appendChild(burst);
        }
        burst.classList.remove("animate");
        void burst.offsetWidth;
        burst.classList.add("animate");
      }
      button.dataset.busy = "1";
      try {
        const result = await api(`/api/stories/${story.id}/like`, { method: "POST" });
        story.is_liked = result.is_liked;
        story.likes_count = result.likes_count;
        if (state.storyGroups[sv.groupIndex]?.stories[sv.storyIndex]?.id === story.id) {
          button.classList.toggle("liked", result.is_liked);
          button.innerHTML = `${result.is_liked ? ICONS.heartFilled : ICONS.heart}<span>${result.likes_count}</span>`;
        }
      } catch (err) {
        story.is_liked = previousLiked;
        story.likes_count = previousCount;
        button.classList.toggle("liked", previousLiked);
        button.innerHTML = `${previousLiked ? ICONS.heartFilled : ICONS.heart}<span>${previousCount}</span>`;
        showToast(err.message, "alert");
      } finally {
        delete button.dataset.busy;
      }
    });
    $("#story-viewers-close")?.addEventListener("click", () => hideStoryViewers());
    const storyFrame = $("#story-frame");
    let storyTouchStart = null;
    let storyPinchStartDistance = 0;
    let storyZoom = 1;
    let zoomStoryId = null;
    const storyMedia = () => $("#story-video").classList.contains("hidden") ? $("#story-img") : $("#story-video");
    const resetStoryZoom = () => {
      storyZoom = 1;
      const media = storyMedia();
      media.style.transform = "";
      media.style.transformOrigin = "center center";
    };
    const touchDistance = (touches) => {
      const dx = touches[0].clientX - touches[1].clientX;
      const dy = touches[0].clientY - touches[1].clientY;
      return Math.hypot(dx, dy);
    };
    storyFrame?.addEventListener("touchstart", (event) => {
      const activeStoryId = state.storyGroups[state.storyViewer.groupIndex]?.stories[state.storyViewer.storyIndex]?.id;
      if (activeStoryId !== zoomStoryId) {
        zoomStoryId = activeStoryId;
        resetStoryZoom();
      }
      if (event.touches.length === 2) {
        storyTouchStart = null;
        storyPinchStartDistance = touchDistance(event.touches);
        return;
      }
      if (event.touches.length !== 1) return;
      storyTouchStart = {
        x: event.touches[0].clientX,
        y: event.touches[0].clientY,
        inViewersPanel: Boolean(event.target.closest("#story-viewers-panel")),
      };
    }, { passive: true });
    storyFrame?.addEventListener("touchmove", (event) => {
      if (event.touches.length === 2 && storyPinchStartDistance > 0) {
        event.preventDefault();
        const ratio = touchDistance(event.touches) / storyPinchStartDistance;
        storyZoom = Math.min(3, Math.max(1, storyZoom * ratio));
        storyPinchStartDistance = touchDistance(event.touches);
        const media = storyMedia();
        media.style.transformOrigin = "center center";
        media.style.transform = `scale(${storyZoom})`;
        return;
      }
      if (!storyTouchStart || storyTouchStart.inViewersPanel || event.touches.length !== 1) return;
      const dx = event.touches[0].clientX - storyTouchStart.x;
      const dy = event.touches[0].clientY - storyTouchStart.y;
      if (Math.abs(dy) > 10 && Math.abs(dy) > Math.abs(dx)) event.preventDefault();
    }, { passive: false });
    storyFrame?.addEventListener("touchend", (event) => {
      if (event.touches.length < 2) storyPinchStartDistance = 0;
      if (!storyTouchStart || storyTouchStart.inViewersPanel) {
        storyTouchStart = null;
        return;
      }
      if (!event.changedTouches.length) return;
      const dx = event.changedTouches[0].clientX - storyTouchStart.x;
      const dy = event.changedTouches[0].clientY - storyTouchStart.y;
      storyTouchStart = null;
      if (Math.abs(dy) < 50 || Math.abs(dy) <= Math.abs(dx)) return;
      if (dy < 0) openStoryViewers();
      else if (state.storyViewer.viewersOpen) hideStoryViewers();
    }, { passive: true });
    storyFrame?.addEventListener("wheel", (event) => {
      if (!event.ctrlKey) return;
      event.preventDefault();
      storyZoom = Math.min(3, Math.max(1, storyZoom + (event.deltaY < 0 ? 0.1 : -0.1)));
      const media = storyMedia();
      media.style.transformOrigin = "center center";
      media.style.transform = storyZoom === 1 ? "" : `scale(${storyZoom})`;
    }, { passive: false });
    $("#story-pause-btn")?.addEventListener("click", () => {
      const sv = state.storyViewer;
      sv.paused = !sv.paused;
      $("#story-pause-btn").innerHTML = sv.paused ? ICONS.play : ICONS.pause;
      const video = $("#story-video");
      if (sv.paused) {
        video.pause();
      } else {
        if (!video.classList.contains("hidden")) playStoryVideo(video);
        else startStoryTick();
      }
    });
    $("#story-mute-btn")?.addEventListener("click", () => {
      const video = $("#story-video");
      video.muted = !video.muted;
      $("#story-mute-btn").innerHTML = video.muted ? ICONS.volumeOff : ICONS.volumeOn;
    });
    $("#story-delete-btn")?.addEventListener("click", async () => {
      const sv = state.storyViewer;
      const story = state.storyGroups[sv.groupIndex]?.stories[sv.storyIndex];
      if (!story || !confirm("Bu hikoyani o'chirasizmi?")) return;
      try {
        await api(`/api/stories/${story.id}`, { method: "DELETE" });
        const group = state.storyGroups[sv.groupIndex];
        if (group) {
          group.stories = group.stories.filter((item) => Number(item.id) !== Number(story.id));
          if (!group.stories.length) state.storyGroups.splice(sv.groupIndex, 1);
          else {
            group.has_unseen = group.stories.some((item) => !item.is_viewed);
            sv.storyIndex = Math.min(sv.storyIndex, group.stories.length - 1);
          }
        }
        showToast("Hikoya o'chirildi", "trash");
        if (!state.storyGroups[sv.groupIndex]?.stories?.length) closeStoryViewer();
        else showCurrentStory();
        renderStoriesBar();
        loadStories();
      } catch (err) {
        showToast(err.message, "alert");
      }
    });

    $$(".modal-backdrop").forEach((backdrop) => {
      backdrop.addEventListener("click", (e) => {
        if (e.target === backdrop) closeModal(backdrop.id);
      });
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeAllDrawers();
        stopCameraStream();
        closeCameraCapturePage();
        $(".modal-backdrop").forEach((m) => m.classList.add("hidden"));
        state.activePostId = null;
        closeStoryViewer();
      }
    });


    document.addEventListener("dblclick", (e) => {
      const media = e.target.closest("[data-dbl-like]");
      if (!media) return;
      const postId = Number(media.getAttribute("data-dbl-like"));
      const burst = media.querySelector(".heart-burst");
      if (burst) {
        burst.classList.remove("animate");
        void burst.offsetWidth;
        burst.classList.add("animate");
      }
      handleLike(postId, true);
    });

    let pendingReelTap = null;
    document.addEventListener("click", (e) => {
      const media = e.target.closest(".reel-card .reel-media");
      if (!media) return;
      const reelId = Number(media.closest(".reel-card")?.dataset.reelId);
      if (!reelId) return;

      if (pendingReelTap && pendingReelTap.media === media) {
        clearTimeout(pendingReelTap.timer);
        pendingReelTap = null;
        toggleReelLike(reelId, true);
        return;
      }

      if (pendingReelTap) clearTimeout(pendingReelTap.timer);
      const wasMuted = media instanceof HTMLVideoElement && media.muted;
      if (wasMuted) {
        // Unmute synchronously in the user's click gesture so browsers allow audio playback.
        setReelsMuted(false);
        media.volume = 1;
        media.play().catch(() => showToast("Ovozli videoni ijro etish uchun yana bir marta bosing.", "info"));
      }
      const timer = setTimeout(() => {
        if (media instanceof HTMLVideoElement && !wasMuted) {
          if (media.paused) {
            media.play().catch(() => showToast("Videoni ijro etib bo'lmadi.", "alert"));
          } else {
            media.pause();
          }
        }
        pendingReelTap = null;
      }, 280);
      pendingReelTap = { media, timer };
    }, true);


  }

  async function init() {
    // Install the main interaction dispatcher FIRST. Previously a failure in
    // theme/snow/icon setup could abort init() before any page buttons were wired.
    try {
      bindEvents();
      bindProfileReelLongPress();
    } catch (error) {
      console.error("[Kadiragram] Event binding failed:", error);
      window.__kadiragramBindError = String(error?.stack || error);
    }

    // Visual enhancements are isolated so they can never disable app controls.
    try { applyTheme(state.theme); }
    catch (error) { console.error("[Kadiragram] Theme initialization failed:", error); }
    try { initSeasonalSnow(); }
    catch (error) { console.error("[Kadiragram] Seasonal effects initialization failed:", error); }
    try { injectIcons(); }
    catch (error) { console.error("[Kadiragram] Icon initialization failed:", error); }

    window.addEventListener("resize", updateBottomNavIndicator);

    $$("[data-backend-src]").forEach((element) => {
      element.src = backendUrl(element.dataset.backendSrc);
    });

    if (!state.token) {
      showAuth();
      return;
    }

    // Restore the last known profile immediately so a refresh or short network
    // interruption does not look like an account logout.
    if (state.user?.id) showApp();

    try {
      const me = await api("/api/auth/me");
      if (me?.user?.id) {
        state.user = me.user;
        state.unreadNotifs = me.unread_notifications || 0;
        state.onlineIds = new Set((me.online_user_ids || []).map(Number));
        try { localStorage.setItem("pixgram_user", JSON.stringify(me.user)); } catch (_) {}
        showApp();
      }
    } catch (error) {
      console.warn("[Kadiragram] Session refresh failed; preserving saved session:", error);
      if (!state.user?.id) showAuth();
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    init();
    document.querySelectorAll(".password-toggle-btn").forEach((btn) => {
      const container =
        btn.closest(".password-field, .input-group, .auth-password-wrap, .form-group") ||
        btn.parentElement;
      const targetSelector = btn.getAttribute("data-target");
      const input =
        (targetSelector ? document.querySelector(targetSelector) : null) ||
        container?.querySelector('input[type="password"], input[type="text"], input') ||
        btn.previousElementSibling;
      if (input && "type" in input) {
        syncPasswordToggleState(btn, input.type === "text");
      }
    });
  });

  const EYE_OPEN_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>`;
  const EYE_CLOSED_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.94 17.94A10.94 10.94 0 0 1 12 19c-6.5 0-10-7-10-7a18.45 18.45 0 0 1 5.06-5.94"/><path d="M9.9 4.24A9.12 9.12 0 0 1 12 5c6.5 0 10 7 10 7a18.5 18.5 0 0 1-2.16 3.19"/><path d="M14.12 14.12a3 3 0 1 1-4.24-4.24"/><path d="m1 1 22 22"/></svg>`;

  function syncPasswordToggleState(toggleBtn, isVisible) {
    toggleBtn.setAttribute("aria-pressed", String(isVisible));
    toggleBtn.setAttribute(
      "aria-label",
      isVisible ? "Parolni yashirish" : "Parolni ko'rsatish"
    );
    toggleBtn.classList.toggle("is-visible", isVisible);

    const iconEl = toggleBtn.querySelector("[data-eye-icon]") || toggleBtn;
    if (iconEl.hasAttribute("data-eye-icon")) {
      iconEl.dataset.eyeIcon = isVisible ? "visible" : "hidden";
    }
    const svg = toggleBtn.querySelector("svg");
    if (svg) {
      const wrapper = document.createElement("span");
      wrapper.innerHTML = isVisible ? EYE_CLOSED_SVG : EYE_OPEN_SVG;
      const nextSvg = wrapper.firstElementChild;
      if (nextSvg) svg.replaceWith(nextSvg);
    } else if (!toggleBtn.querySelector("[data-eye-icon]")) {
      toggleBtn.innerHTML = isVisible ? EYE_CLOSED_SVG : EYE_OPEN_SVG;
    }
  }

  document.addEventListener("click", (event) => {
    const toggleBtn = event.target.closest(".password-toggle-btn");
    if (!toggleBtn) return;

    const container =
      toggleBtn.closest(".password-field, .input-group, .auth-password-wrap, .form-group") ||
      toggleBtn.parentElement;
    const targetSelector = toggleBtn.getAttribute("data-target");
    const input =
      (targetSelector ? document.querySelector(targetSelector) : null) ||
      container?.querySelector('input[type="password"], input[type="text"], input') ||
      toggleBtn.previousElementSibling;

    if (!input || !("type" in input)) return;

    const nextVisible = input.type === "password";
    input.type = nextVisible ? "text" : "password";
    syncPasswordToggleState(toggleBtn, nextVisible);
  });
})();

// Reels: hold the right side of a video to play it at 2x, release for normal speed.
(() => {
  let timer = 0, video = null, fast = false, x0 = 0, y0 = 0, blockClickUntil = 0, badge = null;
  const stop = () => {
    clearTimeout(timer);
    if (fast) {
      video.playbackRate = 1;
      blockClickUntil = Date.now() + 400; // releasing must not pause the reel
      badge?.remove();
    }
    fast = false;
    video = null;
  };
  document.addEventListener("pointerdown", (e) => {
    stop();
    if (!e.target.closest?.("#reels-feed") || e.target.closest("button, a, input, textarea")) return;
    const found = [...document.querySelectorAll("#reels-feed video.reel-media")].find((v) => {
      const r = v.getBoundingClientRect();
      return e.clientX >= r.left + r.width / 2 && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom;
    });
    if (!found) return;
    video = found; x0 = e.clientX; y0 = e.clientY;
    timer = setTimeout(() => {
      fast = true;
      video.playbackRate = 2;
      video.play().catch(() => {});
      badge = document.createElement("div");
      badge.textContent = "2x ▶▶";
      badge.style.cssText = "position:fixed;top:calc(env(safe-area-inset-top,0px) + 60px);left:50%;transform:translateX(-50%);z-index:2147483600;padding:6px 14px;border-radius:20px;background:rgba(0,0,0,.6);color:#fff;font:600 14px system-ui;pointer-events:none";
      document.body.appendChild(badge);
    }, 350);
  }, true);
  document.addEventListener("pointermove", (e) => {
    if (video && !fast && Math.hypot(e.clientX - x0, e.clientY - y0) > 10) stop(); // scrolling
  }, true);
  document.addEventListener("pointerup", stop, true);
  document.addEventListener("pointercancel", stop, true);
  document.addEventListener("click", (e) => {
    if (Date.now() < blockClickUntil && e.target.closest?.("#reels-feed")) { e.preventDefault(); e.stopImmediatePropagation(); }
  }, true);
  document.addEventListener("contextmenu", (e) => { if (e.target.closest?.("#reels-feed")) e.preventDefault(); });
  const style = document.createElement("style");
  style.textContent = "#reels-feed, #reels-feed video { -webkit-touch-callout:none; -webkit-user-select:none; user-select:none; }";
  document.head.appendChild(style);
})();

// Desktop chat and group chat: sticker button next to Send.
(() => {
  const STICKERS = "😀 😂 🤣 😊 😍 🥰 😘 😎 🤩 🥳 😜 🤔 😴 🥺 😢 😭 😡 🤯 😱 🤗 👍 👎 👏 🙏 🤝 💪 👌 ✌️ 👋 🔥 ❤️ 💔 💯 ✨ 🎉 🎂 🌹 🐱 🐶 🐻 🐼 🦋 🚀 ⚽ 🍕 ☕".split(" ");
  let panel = null;
  const close = () => { panel?.remove(); panel = null; };
  const keepFocus = (el) => el.addEventListener("mousedown", (e) => e.preventDefault());
  const open = (anchor, pick) => {
    if (panel) return close();
    panel = document.createElement("div");
    panel.className = "kg-sticker-panel";
    STICKERS.forEach((s) => {
      const b = document.createElement("button");
      b.type = "button"; b.textContent = s;
      b.onclick = () => { close(); pick(s); };
      panel.appendChild(b);
    });
    keepFocus(panel);
    document.body.appendChild(panel);
    const r = anchor.getBoundingClientRect();
    panel.style.right = Math.max(8, window.innerWidth - r.right) + "px";
    panel.style.bottom = window.innerHeight - r.top + 8 + "px";
  };
  // Put the sticker into the input at the cursor; the person sends it themselves.
  const insert = (input, sticker) => {
    if (!input) return;
    input.setRangeText(sticker, input.selectionStart ?? input.value.length, input.selectionEnd ?? input.value.length, "end");
    input.focus();
    input.dispatchEvent(new Event("input", { bubbles: true }));
  };
  const add = (bar, send, input) => {
    if (!bar || !send || !input || bar.querySelector(".kg-sticker-btn")) return;
    const b = document.createElement("button");
    b.type = "button"; b.className = "kg-sticker-btn " + (send.classList.contains("group-icon") ? "group-icon" : "chat-tool-btn");
    b.title = "Stikerlar"; b.ariaLabel = "Stikerlar";
    b.innerHTML = '<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H7a4 4 0 0 0-4 4v10a4 4 0 0 0 4 4h10a4 4 0 0 0 4-4v-7z"/><path d="M14 3v4a3 3 0 0 0 3 3h4M8 14s1.5 2 4 2 4-2 4-2"/></svg>';
    b.onclick = () => open(b, (s) => insert(input, s));
    keepFocus(b); keepFocus(send);
    send.parentNode.insertBefore(b, send);
  };
  const scan = () => {
    add(document.querySelector("#chat-form"), document.querySelector("#chat-send-btn"), document.querySelector("#chat-message-input"));
    document.querySelectorAll(".group-bar").forEach((bar) => {
      add(bar, bar.querySelector('button[aria-label="Yuborish"]'), bar.querySelector("input:not([type=file])"));
    });
    document.querySelectorAll("form[data-comment-form], .reel-comment-form").forEach((form) => {
      add(form, form.querySelector('[type="submit"], button:not([type])'), form.querySelector('input[type="text"], input:not([type]), textarea'));
    });
    // messages that are a single sticker are shown large
    document.querySelectorAll("#chat-messages *, .group-log *").forEach((n) => {
      if (!n.children.length && STICKERS.includes(n.textContent.trim())) n.classList.add("kg-big-sticker");
    });
  };
  let queued = false;
  new MutationObserver(() => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; scan(); });
  }).observe(document.body, { childList: true, subtree: true });
  scan();
  document.addEventListener("pointerdown", (e) => { if (!e.target.closest?.(".kg-sticker-panel, .kg-sticker-btn")) close(); });
})();

// Sound on by default. Phones only allow it after a touch, so switch it on at the first tap.
(() => {
  let userMuted = false;
  document.addEventListener("click", (e) => {
    if (e.target.closest?.("[data-action='toggle-reel-sound']")) {
      setTimeout(() => { userMuted = !!document.querySelector("#reels-feed video.reel-media")?.muted; });
      return;
    }
    const tapped = e.target.closest?.("video");
    if (tapped && !tapped.closest("#reels-feed") && tapped.closest("article, .post-card, .post-modal-content") && tapped.muted) {
      tapped.muted = false;
      tapped.play().catch(() => {});
    }
    if (userMuted) return;
    document.querySelectorAll("#reels-feed video.reel-media").forEach((v) => { v.muted = false; });
  }, true);
})();

// Composer buttons: hashtag, tag a person, places, AI label, draft.
(() => {
  const form = document.getElementById("create-form");
  const caption = document.getElementById("create-caption");
  if (!form || !caption) return;
  const row = () => {
    const div = document.createElement("div");
    div.className = "kg-compose-tools";
    return div;
  };
  const add = (parent, text, onClick) => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = text;
    b.onclick = () => onClick(b);
    parent.appendChild(b);
  };
  const type = (text) => {
    const space = caption.value && !/\s$/.test(caption.value) ? " " : "";
    caption.value += space + text;
    caption.focus();
  };
  const tools = row();
  add(tools, "# Xeshteg", () => type("#"));
  add(tools, "@ Odam belgilash", () => type("@"));
  add(tools, "✦ SI belgisi", () => { if (!caption.value.includes("#SI")) type("#SI "); });
  add(tools, "Qoralamani saqlash", (b) => {
    try {
      localStorage.setItem("kg-draft", JSON.stringify([caption.value, document.getElementById("create-location").value]));
      b.textContent = "Saqlandi ✓";
    } catch (_) { b.textContent = "Saqlanmadi"; }
    setTimeout(() => { b.textContent = "Qoralamani saqlash"; }, 2000);
  });
  add(tools, "Qoralamani ochish", () => {
    try {
      const [text, place] = JSON.parse(localStorage.getItem("kg-draft")) || [];
      if (text !== undefined) { caption.value = text; document.getElementById("create-location").value = place || ""; }
    } catch (_) {}
  });
  caption.closest("label").after(tools);
  const places = row();
  ["Toshkent", "Sergeli, Toshkent", "Samarqand"].forEach((name) => add(places, "📍 " + name, () => {
    document.getElementById("create-location").value = name;
  }));
  document.getElementById("location-field").appendChild(places);
})();

// Reel: heshteg maydoni video ostida
(() => {
  const zone = document.getElementById("dropzone");
  const field = document.getElementById("reel-hashtag-field");
  if (zone && field) zone.after(field);
})();

// Reel: heshteg maydoni video ostida
(() => {
  const zone = document.getElementById("dropzone");
  const field = document.getElementById("reel-hashtag-field");
  if (zone && field) zone.after(field);
})();

(() => {
  const LIVE_PORTS = new Set(["5500", "5501", "5502", "5503", "5504", "5505", "5506", "5507", "5508", "5509"]);
  const AUTH_BASE = LIVE_PORTS.has(location.port)
    ? "https://kadiragram.onrender.com"
    : location.origin;

  const loginForm = document.getElementById("login-form");
  const loginError = document.getElementById("login-error");
  const loginBtn = document.getElementById("login-btn");

  const showError = (text) => {
    if (!loginError) return;
    loginError.textContent = text;
    loginError.classList.remove("hidden");
  };

  const hideError = () => {
    if (!loginError) return;
    loginError.textContent = "";
    loginError.classList.add("hidden");
  };

  if (!loginForm) return;

  loginForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    e.stopImmediatePropagation();
    hideError();

    const email = document.getElementById("login-email-input")?.value.trim().toLowerCase() || "";
    const password = document.getElementById("login-password-input")?.value || "";

    if (!email || !password) {
      showError("Parol yoki email xato");
      return;
    }

    if (loginBtn) loginBtn.disabled = true;

    try {
      const res = await fetch(`${AUTH_BASE}/api/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ identifier: email, password }),
      });

      const data = await res.json().catch(() => ({}));

      if (!res.ok || !data.token) {
        showError("Parol yoki email xato");
        return;
      }

      localStorage.setItem("pixgram_token", data.token);
      location.replace(location.pathname);
    } catch {
      showError("Serverga ulanib bo'lmadi");
    } finally {
      if (loginBtn) loginBtn.disabled = false;
    }
  }, true);
})();
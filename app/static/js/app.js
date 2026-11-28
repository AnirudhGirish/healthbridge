/* HealthBridge – shared behaviour (vanilla JS, loaded with defer on every page). */
(function () {
  "use strict";
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";

  /** fetch() wrapper: CSRF token, same-origin cookies, JSON in and out, never throws on bad JSON. */
  window.hbFetch = async function (url, options = {}) {
    const headers = Object.assign({ "X-CSRFToken": csrfToken, "X-Requested-With": "XMLHttpRequest" }, options.headers || {});
    if (options.json !== undefined) { headers["Content-Type"] = "application/json"; options.body = JSON.stringify(options.json); }
    let res;
    try {
      res = await fetch(url, Object.assign({ credentials: "same-origin" }, options, { headers }));
    } catch (e) {
      return { ok: false, error: "No connection. Check your internet and try again." };
    }
    let data;
    try { data = await res.json(); } catch (e) { data = { ok: false, error: res.status === 429 ? "Too many attempts. Wait a minute and try again." : "Unexpected server response." }; }
    if (!res.ok && data && data.ok === undefined) data.ok = false;
    return data;
  };
  window.hbCsrf = csrfToken;

  window.hbToast = function (message, type = "info") {
    const box = document.getElementById("toastBox");
    if (!box || !window.bootstrap) return;
    const el = document.createElement("div");
    const tone = { error: "danger", info: "primary" }[type] || type;
    el.className = `toast align-items-center text-bg-${tone} border-0`;
    el.setAttribute("role", type === "error" || type === "danger" ? "alert" : "status");
    el.innerHTML = '<div class="d-flex"><div class="toast-body"></div><button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Dismiss"></button></div>';
    el.querySelector(".toast-body").textContent = message;
    box.appendChild(el);
    new bootstrap.Toast(el, { delay: 7000 }).show();
    el.addEventListener("hidden.bs.toast", () => el.remove());
  };

  // ---------------------------------------------------------------- cookie notice
  const CONSENT_KEY = "hb-consent";
  function initCookieBanner() {
    const banner = document.getElementById("cookieBanner");
    if (!banner) return;
    let stored = null;
    try { stored = localStorage.getItem(CONSENT_KEY); } catch (e) { /* storage blocked: show every time */ }
    if (!stored) banner.hidden = false;
    banner.querySelector("[data-consent]")?.addEventListener("click", () => {
      try { localStorage.setItem(CONSENT_KEY, JSON.stringify({ essential: true, at: new Date().toISOString(), v: 1 })); } catch (e) { /* ignore */ }
      banner.hidden = true;
      document.getElementById("main")?.focus({ preventScroll: true });
    });
    document.querySelectorAll("[data-cookie-settings]").forEach((a) => a.addEventListener("click", (e) => {
      e.preventDefault();
      banner.hidden = false;
      banner.querySelector("[data-consent]")?.focus();
    }));
  }

  // ---------------------------------------------------------------- forms
  function initPasswordFields() {
    document.querySelectorAll("[data-toggle-password]").forEach((btn) => btn.addEventListener("click", () => {
      const input = document.getElementById(btn.dataset.togglePassword);
      if (!input) return;
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.setAttribute("aria-pressed", String(show));
      btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
      btn.querySelector("i").className = show ? "bi bi-eye-slash" : "bi bi-eye";
      input.focus();
    }));
    document.querySelectorAll("[data-pw-rules]").forEach((list) => {
      const input = document.getElementById(list.dataset.pwRules), bar = document.getElementById("pwBar");
      if (!input) return;
      const rules = { len: (v) => v.length >= 8, lower: (v) => /[a-z]/.test(v), upper: (v) => /[A-Z]/.test(v),
                      digit: (v) => /\d/.test(v), symbol: (v) => /[^A-Za-z0-9]/.test(v) };
      const update = () => {
        let passed = 0;
        list.querySelectorAll("[data-rule]").forEach((li) => {
          const ok = rules[li.dataset.rule](input.value);
          li.classList.toggle("ok", ok);
          if (ok) passed++;
        });
        if (bar) {
          bar.style.width = (passed * 20) + "%";
          bar.style.background = passed < 3 ? "var(--signal)" : passed < 5 ? "var(--iodine)" : "var(--ok)";
        }
      };
      input.addEventListener("input", update);
      update();
    });
    document.getElementById("formErrors")?.focus();

    // spinner + disable on submit, so double clicks never submit twice
    document.querySelectorAll("form[data-loading]").forEach((f) => f.addEventListener("submit", () => {
      const b = f.querySelector('[type="submit"]');
      if (b && !b.disabled) {
        b.dataset.label = b.innerHTML;
        b.disabled = true;
        b.innerHTML = '<span class="spinner-border" aria-hidden="true"></span><span>' + (f.dataset.loading || "Please wait…") + "</span>";
      }
    }));
    // restore buttons when the page is shown from the back/forward cache
    window.addEventListener("pageshow", (e) => {
      if (!e.persisted) return;
      document.querySelectorAll("form[data-loading] [type=submit][data-label]").forEach((b) => { b.disabled = false; b.innerHTML = b.dataset.label; });
    });
    document.querySelectorAll("form[data-confirm]").forEach((f) =>
      f.addEventListener("submit", (e) => { if (!window.confirm(f.dataset.confirm)) { e.preventDefault(); e.stopImmediatePropagation(); } }, true));
    document.querySelectorAll("[data-confirm-click]").forEach((b) =>
      b.addEventListener("click", (e) => { if (!window.confirm(b.dataset.confirmClick)) e.preventDefault(); }));
    document.querySelectorAll("[data-print]").forEach((b) => b.addEventListener("click", () => window.print()));
    // fill edit modals from data-* attributes
    document.querySelectorAll("[data-fill]").forEach((btn) => btn.addEventListener("click", () => {
      const form = document.querySelector(btn.dataset.fill);
      if (!form) return;
      form.action = btn.dataset.action;
      Object.entries(JSON.parse(btn.dataset.values)).forEach(([k, v]) => {
        const input = form.elements[k];
        if (!input) return;
        if (input.type === "checkbox") input.checked = !!v; else input.value = v ?? "";
      });
    }));
  }

  // ---------------------------------------------------------------- navigation
  function initNavigation() {
    const sidebar = document.getElementById("sidebar"), backdrop = document.getElementById("sidebarBackdrop"), toggle = document.getElementById("sidebarToggle");
    const close = () => { sidebar?.classList.remove("show"); backdrop?.classList.remove("show"); toggle?.setAttribute("aria-expanded", "false"); };
    toggle?.addEventListener("click", () => {
      const open = !sidebar.classList.contains("show");
      sidebar.classList.toggle("show", open); backdrop.classList.toggle("show", open);
      toggle.setAttribute("aria-expanded", String(open));
      if (open) sidebar.querySelector("a")?.focus();
    });
    backdrop?.addEventListener("click", close);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && sidebar?.classList.contains("show")) { close(); toggle?.focus(); } });

    const nav = document.getElementById("publicNav");
    if (nav) {
      const onScroll = () => nav.classList.toggle("scrolled", window.scrollY > 8);
      window.addEventListener("scroll", onScroll, { passive: true }); onScroll();
      // close the mobile menu after choosing an in-page link
      nav.querySelectorAll('a[href*="#"]').forEach((a) => a.addEventListener("click", () => {
        const c = document.getElementById("pubNav");
        if (c?.classList.contains("show") && window.bootstrap) bootstrap.Collapse.getOrCreateInstance(c).hide();
      }));
    }
    // highlight the current section in long documents
    const toc = document.querySelector(".doc-toc");
    if (toc && "IntersectionObserver" in window) {
      const links = new Map([...toc.querySelectorAll('a[href^="#"]')].map((a) => [a.getAttribute("href").slice(1), a]));
      const io = new IntersectionObserver((entries) => entries.forEach((en) => {
        if (en.isIntersecting) { links.forEach((a) => a.classList.remove("active")); links.get(en.target.id)?.classList.add("active"); }
      }), { rootMargin: "-20% 0px -70% 0px" });
      links.forEach((_, id) => { const el = document.getElementById(id); if (el) io.observe(el); });
    }
  }

  // ---------------------------------------------------------------- medication reminders (patients)
  function initReminders() {
    const body = document.body;
    if (body.dataset.reminders !== "1") return;
    const shown = new Set();
    const check = async () => {
      if (document.hidden) return;
      const data = await hbFetch(body.dataset.remindersUrl);
      if (!data.ok || !data.enabled) return;
      data.due.forEach((m) => {
        if (shown.has(m.id)) return;
        shown.add(m.id);
        const text = `Time for ${m.name} (${m.dosage}), scheduled ${m.time}`;
        hbToast(text, "warning");
        if ("Notification" in window && Notification.permission === "granted") {
          try { new Notification("HealthBridge medicine reminder", { body: text }); } catch (e) { /* ignore */ }
        }
      });
    };
    check();
    setInterval(check, 60000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) check(); });
    document.getElementById("enableBrowserNotifications")?.addEventListener("click", async (e) => {
      if (!("Notification" in window)) { hbToast("This browser does not support notifications.", "warning"); return; }
      const result = await Notification.requestPermission();
      hbToast(result === "granted" ? "Browser notifications are on for this device." : "The browser did not allow notifications.",
              result === "granted" ? "success" : "warning");
      e.target.blur();
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    if (window.bootstrap) document.querySelectorAll(".toast.flash").forEach((t) => new bootstrap.Toast(t, { delay: 7000 }).show());
    initCookieBanner();
    initPasswordFields();
    initNavigation();
    initReminders();
  });
})();

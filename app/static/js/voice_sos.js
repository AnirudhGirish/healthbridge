/* HealthBridge SOS: hands-free voice trigger + cancellable countdown, on every patient page.
 *
 * Voice SOS is opt-in (once per device, stored as "hb-voice-sos" in localStorage). While it is on and
 * HealthBridge is open, the browser's speech recognition listens continuously. A wake phrase starts a
 * full-screen countdown that sends the request unless the person says "cancel" or presses Cancel.
 * No audio is recorded or stored by HealthBridge; the browser's speech service does the recognition.
 */
(function () {
  "use strict";
  const body = document.body;
  if (body.dataset.voiceSos !== "1") return;

  const PREF = "hb-voice-sos";
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const WAKE = /\b(help me|help needed|need help|i need help|please help|emergency|call (an )?ambulance|sos|bachao|madad)\b/;
  const LONE_HELP = /^\s*(help|help help)\s*$/;
  const CANCEL = /\b(cancel|stop|no|don'?t send|false alarm|i'?m (ok|okay|fine)|band karo|ruko)\b/;
  const VOICE_SECONDS = 10, BUTTON_SECONDS = 5;

  const overlay = document.getElementById("sosOverlay");
  const numEl = document.getElementById("sosCountdownNum");
  const ring = document.getElementById("sosCountdown");
  const overlayText = document.getElementById("sosOverlayText");
  const cancelBtn = document.getElementById("sosCancel");
  const sendNowBtn = document.getElementById("sosSendNow");

  let recognition = null, wantListening = false, restartDelay = 300, state = "off", lastTranscript = "";
  let countdown = null, coords = null, sending = false, lastFocus = null, quietUntil = 0;

  /** Start a fresh recognition session so words already heard can't fire again. */
  function resetRecognition() {
    if (recognition) { try { recognition.abort(); } catch (e) { /* onend restarts it */ } }
  }

  // ---------------------------------------------------------------- UI state (topbar chip + emergency page card)
  const LABELS = {
    off: ["bi-mic-mute", "Voice SOS off", "Voice SOS is off. Turn it on to send an emergency request by saying “help me”."],
    starting: ["bi-mic", "Starting…", "Starting the microphone…"],
    listening: ["bi-mic-fill", "Listening", "Listening. Say “help me” or “emergency” to send an SOS."],
    heard: ["bi-exclamation-octagon-fill", "Emergency heard", "Emergency phrase heard."],
    blocked: ["bi-mic-mute-fill", "Mic blocked", "The microphone is blocked. Click the lock icon in the address bar, allow the microphone, then turn voice SOS on again."],
    unsupported: ["bi-mic-mute", "Voice not supported", "This browser cannot recognise speech. Use Chrome or Edge, or press the SOS button."],
    error: ["bi-mic-mute", "Voice paused", "Voice recognition stopped. Turn it on again to keep listening."],
  };
  function render(next, detail) {
    state = next;
    const [icon, short, long] = LABELS[next] || LABELS.off;
    document.querySelectorAll("#voiceChip").forEach((chip) => {
      chip.dataset.state = next;
      chip.querySelector("i").className = "bi " + icon;
      chip.querySelector(".label").textContent = short;
      chip.setAttribute("aria-label", long);
      chip.setAttribute("aria-pressed", String(next === "listening"));
    });
    const orb = document.getElementById("micOrb");
    if (orb) { orb.dataset.state = next; orb.querySelector("i").className = "bi " + icon; }
    const status = document.getElementById("voiceStatus");
    if (status) status.textContent = detail || long;
    const toggle = document.getElementById("voiceToggle");
    if (toggle) {
      const on = wantListening && next !== "blocked" && next !== "unsupported";
      toggle.textContent = on ? "Turn voice SOS off" : "Turn voice SOS on";
      toggle.className = "btn " + (on ? "btn-outline-secondary" : "btn-primary");
      toggle.disabled = next === "unsupported";
      toggle.setAttribute("aria-pressed", String(on));
    }
  }
  function showHeard(text) {
    const heard = document.getElementById("voiceHeard");
    if (heard) heard.textContent = text ? `Heard: “${text}”` : "";
  }

  // ---------------------------------------------------------------- speech recognition
  function pref() { try { return localStorage.getItem(PREF) === "on"; } catch (e) { return false; } }
  function setPref(on) { try { localStorage.setItem(PREF, on ? "on" : "off"); } catch (e) { /* ignore */ } }

  function startListening() {
    if (!SR) { render("unsupported"); return; }
    if (!window.isSecureContext) { render("unsupported", "Voice SOS needs a secure (https) connection."); return; }
    wantListening = true;
    if (recognition) return;
    render("starting");
    const r = new SR();
    recognition = r;
    r.lang = "en-IN";
    r.continuous = true;
    r.interimResults = true;
    r.maxAlternatives = 3;
    r.onstart = () => { restartDelay = 300; if (!countdown) render("listening"); };
    r.onresult = (event) => {
      let text = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        for (let a = 0; a < event.results[i].length; a++) text += " " + event.results[i][a].transcript;
      }
      text = text.toLowerCase().replace(/[^a-z\s']/g, " ").replace(/\s+/g, " ").trim();
      if (!text) return;
      lastTranscript = text;
      showHeard(text.slice(-80));
      if (countdown) {
        if (CANCEL.test(text)) cancel("voice");
      } else if (Date.now() > quietUntil && (WAKE.test(text) || LONE_HELP.test(text))) {
        render("heard");
        trigger("voice", VOICE_SECONDS, text);
        resetRecognition();   // listen afresh for "cancel"
      }
    };
    r.onerror = (e) => {
      if (e.error === "not-allowed" || e.error === "service-not-allowed") {
        wantListening = false; setPref(false); render("blocked");
      } else if (e.error === "audio-capture") {
        render("error", "No microphone was found. Connect one, then turn voice SOS on again.");
      }
      // "no-speech", "network" and "aborted" are recovered by the restart in onend
    };
    r.onend = () => {
      recognition = null;
      if (!wantListening) { if (state !== "blocked" && state !== "unsupported") render("off"); return; }
      if (document.hidden) return;  // resumed on visibilitychange
      setTimeout(() => { if (wantListening && !recognition) startListening(); }, restartDelay);
      restartDelay = Math.min(restartDelay * 2, 5000);
    };
    try { r.start(); } catch (e) { recognition = null; render("error"); }
  }
  function stopListening() {
    wantListening = false;
    if (recognition) { try { recognition.abort(); } catch (e) { /* ignore */ } }
    recognition = null;
    render("off");
    showHeard("");
  }
  function toggleVoice() {
    if (wantListening) { setPref(false); stopListening(); }
    else { setPref(true); startListening(); }
  }

  // ---------------------------------------------------------------- location + nearest hospitals
  let nearestHospital = null;
  function esc(t) { const d = document.createElement("div"); d.textContent = t == null ? "" : String(t); return d.innerHTML; }
  async function loadNearest() {
    const card = document.getElementById("nearestCard");
    if (!coords) return;
    const url = (card ? card.dataset.nearbyUrl : "/emergency/api/nearby") + `?lat=${coords.latitude}&lon=${coords.longitude}`;
    const res = await hbFetch(url);
    if (!res || !res.ok) return;
    nearestHospital = res.hospitals[0] || null;
    if (overlay && !overlay.hidden && nearestHospital && countdown) {
      const t = document.getElementById("sosOverlayTarget");
      if (t) t.textContent = `Sending to ${nearestHospital.name}, ${nearestHospital.distance_km} km away.`;
    }
    const under = document.getElementById("sosNearest");
    if (under) under.textContent = nearestHospital
      ? `Goes first to ${nearestHospital.name}, ${nearestHospital.distance_km} km away`
      : "";
    if (!card) return;
    const list = document.getElementById("nearestList"), btn = document.getElementById("nearestBtn");
    if (btn) btn.hidden = true;
    if (!res.hospitals.length) {
      list.innerHTML = '<li class="text-muted small">No hospital locations are set up yet, so your SOS will go to every hospital on HealthBridge.</li>';
      return;
    }
    list.innerHTML = res.hospitals.map((h, i) => `
      <li class="d-flex gap-2 py-2 ${i ? "border-top" : ""}">
        <span class="badge ${i ? "badge-soft" : "risk-Urgent"} align-self-start">${i ? i + 1 : "Nearest"}</span>
        <div class="flex-grow-1"><div class="fw-bold">${esc(h.name)}</div>
          <div class="small text-muted">${esc(h.distance_km)} km away${h.address ? ", " + esc(h.address) : ""}</div>
          <div class="small d-flex gap-3 mt-1">${h.phone ? `<a href="tel:${esc(String(h.phone).replace(/\s/g, ""))}"><i class="bi bi-telephone" aria-hidden="true"></i> ${esc(h.phone)}</a>` : ""}
            ${h.directions_url ? `<a href="${esc(h.directions_url)}" target="_blank" rel="noopener"><i class="bi bi-sign-turn-right" aria-hidden="true"></i> Directions</a>` : ""}</div></div>
      </li>`).join("");
  }
  function locate() {
    if (!navigator.geolocation) return;
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        coords = { latitude: pos.coords.latitude, longitude: pos.coords.longitude, accuracy: pos.coords.accuracy };
        const el = document.getElementById("locStatus");
        const acc = Math.round(pos.coords.accuracy || 0);
        if (el) el.textContent = acc >= 1 ? `Location ready (accurate to about ${acc} m).` : "Location ready.";
        loadNearest();
      },
      () => {
        const el = document.getElementById("locStatus");
        if (el) el.textContent = "Location is not available. Type where you are below so responders can find you.";
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 });
  }

  // ---------------------------------------------------------------- countdown overlay
  function speak(text) {
    if (!("speechSynthesis" in window)) return;
    try { speechSynthesis.cancel(); const u = new SpeechSynthesisUtterance(text); u.lang = "en-IN"; u.rate = 1; speechSynthesis.speak(u); } catch (e) { /* ignore */ }
  }
  function trigger(source, seconds, heard) {
    if (countdown || sending || !overlay) return;
    lastFocus = document.activeElement;
    locate();
    let left = seconds;
    overlay.hidden = false;
    overlay.dataset.source = source;
    overlay.dataset.heard = heard || "";
    numEl.textContent = left;
    ring.style.setProperty("--p", 1);
    overlayText.textContent = source === "voice"
      ? `We heard “${(heard || "").slice(0, 60)}”. Your location and emergency details will be sent to hospitals in ${seconds} seconds. Say “cancel” or press Cancel to stop.`
      : `Your location and emergency details will be sent to hospitals in ${seconds} seconds. Press Cancel if you pressed SOS by mistake.`;
    const target = document.getElementById("sosOverlayTarget");
    if (target) target.textContent = nearestHospital
      ? `Sending to ${nearestHospital.name}, ${nearestHospital.distance_km} km away.`
      : "Finding the nearest hospital…";
    cancelBtn.focus();
    if (source === "voice") speak(`Sending an emergency alert in ${seconds} seconds. Say cancel to stop.`);
    if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
    const started = Date.now();
    countdown = setInterval(() => {
      const elapsed = (Date.now() - started) / 1000;
      left = Math.max(0, Math.ceil(seconds - elapsed));
      numEl.textContent = left;
      ring.style.setProperty("--p", Math.max(0, 1 - elapsed / seconds));
      if (elapsed >= seconds) { clearInterval(countdown); countdown = null; send(source); }
    }, 200);
  }
  function closeOverlay() {
    overlay.hidden = true;
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  }
  function cancel(how) {
    if (!countdown) return;
    clearInterval(countdown); countdown = null;
    closeOverlay();
    quietUntil = Date.now() + 4000;
    resetRecognition();
    if (how === "voice") speak("Cancelled. No alert was sent.");
    window.hbToast && hbToast("Cancelled. No emergency request was sent.", "info");
    render(wantListening ? "listening" : "off");
  }
  async function send(source) {
    if (sending) return;
    sending = true;
    if (countdown) { clearInterval(countdown); countdown = null; }
    numEl.textContent = "";
    ring.style.setProperty("--p", 1);
    overlayText.textContent = "Sending your emergency request…";
    cancelBtn.disabled = true; sendNowBtn.disabled = true;
    const manual = document.getElementById("manualLoc"), msg = document.getElementById("sosMsg");
    const payload = { confirm: true, manual_location: manual ? manual.value.trim() : "",
                      message: msg && msg.value.trim() ? msg.value.trim()
                        : (source === "voice" ? `Sent by voice SOS (heard: "${(overlay.dataset.heard || "").slice(0, 80)}")` : "") };
    if (coords) Object.assign(payload, coords);
    const res = await hbFetch(body.dataset.sosUrl, { method: "POST", json: payload });
    if (res && res.ok && res.redirect) {
      overlayText.textContent = "Sent. Opening your request…";
      speak("Emergency request sent.");
      window.location.href = res.redirect;
      return;
    }
    sending = false; cancelBtn.disabled = false; sendNowBtn.disabled = false;
    overlayText.textContent = ((res && res.error) || "The request could not be sent.") + " Call 112 now.";
    numEl.textContent = "!";
    speak("The alert could not be sent. Call one one two.");
    cancelBtn.textContent = "Close";
    cancelBtn.onclick = () => { closeOverlay(); cancelBtn.textContent = "Cancel"; cancelBtn.onclick = null; };
  }

  cancelBtn?.addEventListener("click", () => { if (countdown) cancel("button"); });
  sendNowBtn?.addEventListener("click", () => send(overlay.dataset.source || "button"));
  overlay?.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && countdown) { e.preventDefault(); cancel("button"); }
    if (e.key === "Tab") {  // keep focus inside the dialog
      const f = [cancelBtn, sendNowBtn, overlay.querySelector("a")].filter((x) => x && !x.disabled);
      const i = f.indexOf(document.activeElement);
      if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); }
      else if (!e.shiftKey && i === f.length - 1) { e.preventDefault(); f[0].focus(); }
    }
  });

  window.HBSOS = { trigger: (seconds) => trigger("button", seconds || BUTTON_SECONDS), toggleVoice, locate };

  document.addEventListener("DOMContentLoaded", () => {
    document.getElementById("voiceChip")?.addEventListener("click", () => {
      if (state === "blocked" || state === "unsupported") { window.location.href = "/emergency/#voice"; return; }
      toggleVoice();
    });
    document.getElementById("voiceToggle")?.addEventListener("click", toggleVoice);
    document.querySelectorAll("[data-sos-trigger]").forEach((b) => b.addEventListener("click", () => trigger("button", BUTTON_SECONDS)));
    document.getElementById("nearestBtn")?.addEventListener("click", locate);
    if (!SR) { render("unsupported"); return; }
    render("off");
    if (pref()) startListening();   // resumes automatically on every page once turned on
    if (document.getElementById("locStatus") && navigator.permissions) {
      navigator.permissions.query({ name: "geolocation" }).then((p) => { if (p.state === "granted") locate(); }).catch(() => {});
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && wantListening && !recognition) startListening();
  });
})();

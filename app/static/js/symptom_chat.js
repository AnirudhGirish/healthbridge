/* HealthBridge guided symptom chat. Nothing medical is stored in the browser. */
(function () {
  "use strict";
  const messagesBox = document.getElementById("chatMessages");
  if (!messagesBox) return;
  const input = document.getElementById("chatInput");
  const sendBtn = document.getElementById("sendMessage");
  const finishBtn = document.getElementById("finishAssessment");
  const errorBox = document.getElementById("chatError");
  const emergencyBox = document.getElementById("emergencyWarning");
  const assessmentError = document.getElementById("assessmentError");
  const form = document.getElementById("chatAssessmentForm");
  const REQUIRED = ["onset", "severity", "progression", "experienced_before"];
  const MAX_MESSAGES = 20;

  const messages = [];
  let collected = {};
  let ready = false;
  let emergency = false;
  let busy = false;

  function addMessage(role, text) {
    const wrap = document.createElement("div");
    wrap.className = role === "user" ? "d-flex justify-content-end" : "d-flex justify-content-start";
    const bubble = document.createElement("div");
    bubble.className = role === "user" ? "bg-primary text-white rounded-3 p-3" : "bg-light border rounded-3 p-3";
    bubble.style.maxWidth = "85%";
    bubble.style.whiteSpace = "pre-wrap";
    bubble.textContent = text;          // textContent: never interpret replies as HTML
    wrap.appendChild(bubble);
    messagesBox.appendChild(wrap);
    messagesBox.scrollTop = messagesBox.scrollHeight;
  }

  function patientWords() {
    return messages.filter((m) => m.role === "user").map((m) => m.content.trim()).join(". ").slice(0, 3000);
  }

  function setInputEnabled(on) {
    input.disabled = !on;
    sendBtn.disabled = !on;
  }

  async function sendMessage() {
    const text = input.value.trim();
    if (!text || busy || emergency || ready) return;
    if (messages.length >= MAX_MESSAGES - 1) {
      errorBox.textContent = "This conversation is long. Please use the Quick form tab to finish your assessment.";
      errorBox.classList.remove("d-none");
      return;
    }
    errorBox.classList.add("d-none");
    input.value = "";
    addMessage("user", text);
    messages.push({ role: "user", content: text });
    busy = true;
    setInputEnabled(false);
    const typing = document.createElement("div");
    typing.className = "text-muted small";
    typing.textContent = "HealthBridge is thinking…";
    messagesBox.appendChild(typing);

    try {
      const res = await hbFetch("/symptoms/chat", { method: "POST", json: { messages } });
      typing.remove();
      if (!res.ok) throw new Error(res.error || "Unable to contact the assistant.");
      addMessage("assistant", res.reply);
      messages.push({ role: "assistant", content: res.reply });
      collected = Object.assign({}, collected, res.collected_data || {});
      emergency = res.emergency_warning === true;
      const missing = REQUIRED.filter((k) => !String(collected[k] || "").trim());
      ready = !emergency && res.assessment_ready === true && missing.length === 0;
      if (emergency) {
        emergencyBox.classList.remove("d-none");
        finishBtn.disabled = true;
      } else if (ready) {
        finishBtn.disabled = false;
        addMessage("assistant", "Thank you – I have everything I need. Select “Finish assessment” to see your results.");
      }
    } catch (err) {
      typing.remove();
      messages.pop();                   // let the patient resend the same message
      errorBox.textContent = (err && err.message) || "Something went wrong. Please try again.";
      errorBox.classList.remove("d-none");
      input.value = text;
    } finally {
      busy = false;
      if (!emergency && !ready) { setInputEnabled(true); input.focus(); }
    }
  }

  async function finishAssessment() {
    if (!ready || emergency || busy) return;
    assessmentError.classList.add("d-none");
    const data = {
      description: patientWords(),     // the safety engine assesses exactly what the patient wrote
      onset: collected.onset, duration: collected.duration || "", severity: collected.severity,
      progression: collected.progression, experienced_before: collected.experienced_before,
    };
    // Medical background comes from the patient's own profile, never from the AI.
    ["conditions", "medications", "allergies", "history"].forEach((k) => {
      const el = form.querySelector(`[name="${k}"]`);
      data[k] = el ? el.value : "";
    });
    busy = true;
    finishBtn.disabled = true;
    finishBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>Analysing…';
    try {
      const res = await hbFetch(form.action, { method: "POST", json: data });
      if (res.ok && res.redirect) { window.location.href = res.redirect; return; }
      throw new Error(res.errors ? Object.values(res.errors).join(" ") : (res.error || "The assessment could not be completed."));
    } catch (err) {
      assessmentError.textContent = err.message;
      assessmentError.classList.remove("d-none");
      finishBtn.disabled = false;
      finishBtn.innerHTML = '<i class="bi bi-clipboard-check"></i> Finish assessment';
    } finally {
      busy = false;
    }
  }

  sendBtn.addEventListener("click", sendMessage);
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); sendMessage(); } });
  finishBtn.addEventListener("click", finishAssessment);
})();

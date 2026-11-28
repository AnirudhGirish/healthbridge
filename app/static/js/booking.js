/* Appointment booking: loads open slots from the server for the chosen date */
(function () {
  "use strict";
  const form = document.getElementById("bookForm");
  if (!form) return;
  const dateInput = document.getElementById("dateInput"), timeInput = document.getElementById("timeInput");
  const slotsEl = document.getElementById("slots"), btn = document.getElementById("bookBtn"), chosen = document.getElementById("chosen");
  let token = 0;

  document.querySelectorAll(".date-pill").forEach((pill) => pill.addEventListener("click", async () => {
    document.querySelectorAll(".date-pill").forEach((p) => { p.classList.remove("active"); p.setAttribute("aria-checked", "false"); });
    pill.classList.add("active"); pill.setAttribute("aria-checked", "true");
    dateInput.value = pill.dataset.date; timeInput.value = ""; btn.disabled = true; chosen.textContent = "";
    slotsEl.innerHTML = '<span class="spinner-border spinner-border-sm"></span> Loading…';
    const mine = ++token;
    const data = await hbFetch(`${form.dataset.slotsUrl}?date=${pill.dataset.date}`);
    if (mine !== token) return;
    slotsEl.innerHTML = "";
    if (!data.ok || !data.slots.length) { slotsEl.textContent = "No open slots on this date. Please pick another day."; return; }
    data.slots.forEach((s) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "btn btn-outline-primary btn-sm slot-btn me-2 mb-2"; b.textContent = s.label;
      b.addEventListener("click", () => {
        slotsEl.querySelectorAll(".slot-btn").forEach((x) => x.classList.remove("active"));
        b.classList.add("active"); timeInput.value = s.value; btn.disabled = false;
        chosen.textContent = `${pill.dataset.date} at ${s.label}`;
      });
      slotsEl.appendChild(b);
    });
  }));
  form.addEventListener("submit", (e) => { if (!dateInput.value || !timeInput.value) { e.preventDefault(); return; } btn.disabled = true; });
})();

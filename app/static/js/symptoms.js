/* Symptom assessment form: client-side checks + JSON submit to the Flask backend */
(function () {
  "use strict";
  const form = document.getElementById("assessForm"), desc = document.getElementById("description");
  const count = document.getElementById("descCount"), btn = document.getElementById("assessBtn"), err = document.getElementById("assessError");
  const update = () => { count.textContent = `${desc.value.length} / 3000`; };
  desc.addEventListener("input", update); update();
  form.querySelectorAll('input[name="onset"]').forEach((r) => r.addEventListener("change", () =>
    document.getElementById("onsetOtherWrap").classList.toggle("d-none", form.elements.onset.value !== "Other")));

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    err.classList.add("d-none");
    const data = Object.fromEntries(new FormData(form).entries());
    delete data.csrf_token;
    const missing = [];
    if ((data.description || "").trim().length < 3) missing.push("a description of your symptoms");
    ["onset", "severity", "progression", "experienced_before"].forEach((k) => { if (!data[k]) missing.push({ onset: "when they started", severity: "how severe they are", progression: "how they are changing", experienced_before: "whether you had them before" }[k]); });
    if (missing.length) { err.textContent = "Please provide " + missing.join(", ") + "."; err.classList.remove("d-none"); return; }
    const original = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>Analysing your symptoms…';
    try {
      const res = await hbFetch(form.action, { method: "POST", json: data });
      if (res.ok) { window.location.href = res.redirect; return; }
      err.textContent = res.errors ? Object.values(res.errors).join(" ") : (res.error || "The assessment could not be completed.");
    } catch (ex) { err.textContent = "Network error. Please check your connection and try again."; }
    err.classList.remove("d-none"); btn.disabled = false; btn.innerHTML = original;
  });
})();

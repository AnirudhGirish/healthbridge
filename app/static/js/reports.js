/* Medical report upload: drag & drop, client-side checks, progress via XHR */
(function () {
  "use strict";
  const form = document.getElementById("uploadForm"), input = document.getElementById("fileInput"), zone = document.getElementById("dropzone");
  const btn = document.getElementById("uploadBtn"), nameEl = document.getElementById("fileName"), errEl = document.getElementById("uploadError");
  const wrap = document.getElementById("progWrap"), bar = document.getElementById("progBar"), txt = document.getElementById("progText");
  const maxBytes = (Number(document.body.dataset.maxUploadMb) || 10) * 1024 * 1024;
  const OK = ["pdf", "jpg", "jpeg", "png"];

  function showError(m) { errEl.textContent = m; errEl.classList.toggle("d-none", !m); }
  function pick(file) {
    showError(""); btn.disabled = true; nameEl.textContent = "";
    if (!file) return;
    const ext = file.name.split(".").pop().toLowerCase();
    if (!OK.includes(ext)) { showError("Unsupported file type. Please choose a PDF, JPG, JPEG or PNG file."); return; }
    if (file.size > maxBytes) { showError(`File is too large (${(file.size / 1048576).toFixed(1)} MB). The limit is ${maxBytes / 1048576} MB.`); return; }
    if (file.size === 0) { showError("The selected file is empty."); return; }
    nameEl.textContent = `${file.name} (${(file.size / 1024).toFixed(0)} KB)`;
    btn.disabled = false;
  }
  document.getElementById("browseBtn").addEventListener("click", (e) => { e.stopPropagation(); input.click(); });
  zone.addEventListener("click", () => input.click());
  zone.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });
  input.addEventListener("change", () => pick(input.files[0]));
  ["dragenter", "dragover"].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.add("dragover"); }));
  ["dragleave", "drop"].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.remove("dragover"); }));
  zone.addEventListener("drop", (e) => {
    const f = e.dataTransfer.files[0]; if (!f) return;
    const dt = new DataTransfer(); dt.items.add(f); input.files = dt.files; pick(f);
  });

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!input.files[0]) return;
    const xhr = new XMLHttpRequest();
    xhr.open("POST", form.action);
    xhr.setRequestHeader("X-CSRFToken", window.hbCsrf);
    xhr.setRequestHeader("X-Requested-With", "XMLHttpRequest");
    btn.disabled = true; wrap.classList.remove("d-none"); txt.classList.remove("d-none"); bar.style.width = "0"; showError("");
    xhr.upload.onprogress = (ev) => {
      if (!ev.lengthComputable) return;
      const pct = Math.round(ev.loaded / ev.total * 100);
      bar.style.width = pct + "%";
      txt.textContent = pct < 100 ? `Uploading… ${pct}%` : "Upload complete – scanning the document (this can take a little while for scanned pages)…";
      if (pct >= 100) bar.classList.add("progress-bar-striped", "progress-bar-animated");
    };
    xhr.onload = () => {
      let res = {};
      try { res = JSON.parse(xhr.responseText); } catch (x) { res = { ok: false, error: xhr.status === 413 ? "File is too large." : "Unexpected server response." }; }
      if (res.ok) { window.location.href = res.redirect; return; }
      wrap.classList.add("d-none"); txt.classList.add("d-none"); bar.classList.remove("progress-bar-striped", "progress-bar-animated");
      showError(res.error || "Upload failed."); btn.disabled = false;
    };
    xhr.onerror = () => { wrap.classList.add("d-none"); showError("Network error. Please try again."); btn.disabled = false; };
    xhr.send(new FormData(form));
  });
})();

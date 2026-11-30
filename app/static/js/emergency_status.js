/* Live updates for an emergency request: polls the server, which also alerts the next nearest
   hospital when the current one has not accepted in time. Reloads only when something changed. */
(function () {
  "use strict";
  const box = document.getElementById("sosStatus");
  if (!box || box.dataset.active !== "1") return;
  const next = document.getElementById("nextIn");
  let seconds = next ? Number(next.dataset.seconds) : null;
  if (next) setInterval(() => {
    if (seconds > 0) seconds -= 1;
    next.textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  }, 1000);
  const poll = async () => {
    if (document.hidden) return;
    const s = await hbFetch(box.dataset.statusUrl);
    if (!s || !s.ok) return;
    const sig = `${s.status}|${s.accepted ? s.accepted.hospital_id : ""}|${s.alerted_count || ""}`;
    if (sig !== box.dataset.signature) window.location.reload();
  };
  setInterval(poll, 8000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
})();

/* Health Tracker charts (Chart.js) – data comes only from /health/api/data (the user's own database rows) */
(function () {
  "use strict";
  const area = document.getElementById("chartsArea");
  if (!area || typeof Chart === "undefined") return;
  const teal = "#0f766e", blue = "#0ea5e9", red = "#dc2626", amber = "#d97706";
  const specs = {
    bp: [["Systolic", "systolic", red], ["Diastolic", "diastolic", blue]],
    glucose: [["Glucose", "glucose", amber]],
    weight: [["Weight", "weight", teal]],
    hr: [["Heart rate", "heart_rate", red]],
  };
  hbFetch(area.dataset.url).then((res) => {
    if (!res.ok) { hbToast(res.error || "Could not load chart data.", "error"); return; }
    Object.entries(specs).forEach(([key, series]) => {
      const canvas = document.getElementById("chart-" + key), empty = document.getElementById("empty-" + key);
      const pts = res.points.filter((p) => series.some(([, f]) => p[f] !== null && p[f] !== undefined));
      if (!pts.length) { canvas.parentElement.classList.add("d-none"); empty.classList.remove("d-none"); return; }
      new Chart(canvas, {
        type: "line",
        data: { labels: pts.map((p) => p.label),
          datasets: series.map(([name, field, color]) => ({ label: name, data: pts.map((p) => p[field]), borderColor: color, backgroundColor: color + "22",
            tension: .3, pointRadius: 3, pointHoverRadius: 5, spanGaps: true, fill: series.length === 1 })) },
        options: { responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
          plugins: { legend: { display: series.length > 1, position: "bottom" } },
          scales: { x: { ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: 7 }, grid: { display: false } }, y: { beginAtZero: false } } },
      });
    });
  });
})();

(function () {
  const banner = document.getElementById("timetable-progress-banner");
  if (!banner) return;

  const stage = document.getElementById("timetable-progress-stage");
  const pct = document.getElementById("timetable-progress-pct");
  const bar = document.getElementById("timetable-progress-bar");
  const url = banner.dataset.statusUrl;
  let timer = null;

  async function poll() {
    try {
      const response = await fetch(url, {
        headers: {"Accept": "application/json"},
        credentials: "same-origin",
      });
      if (!response.ok) throw new Error("Status unavailable");
      const payload = await response.json();
      const percent = Math.max(0, Math.min(100, Number(payload.percent) || 0));

      if (payload.state === "idle") {
        banner.classList.add("hidden");
        return;
      }

      banner.classList.remove("hidden");
      stage.textContent = payload.stage || payload.state;
      pct.textContent = `${percent}%`;
      bar.value = percent;

      if (payload.state === "completed" || payload.state === "failed") {
        clearInterval(timer);
        timer = null;
      }
    } catch (_error) {
      // Keep the current display; the next poll may recover.
    }
  }

  poll();
  timer = setInterval(poll, 2000);
})();

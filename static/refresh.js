(() => {
  const button = document.querySelector('.refresh-button');
  const charts = [];
  window.drawDashboard = () => {
    const library = document.getElementById('chart-library');
    if (!library?.dataset.ready) return;
    if (!window.Chart) {
      document.querySelectorAll('.chartbox').forEach(box => box.hidden = true);
      return;
    }
    const data = JSON.parse(document.getElementById('chart-data').textContent);
    data.forEach((series, i) => {
      const pie = i === 1;
      charts.push(new Chart(document.getElementById('chart' + i), {
        type: pie ? 'doughnut' : 'bar',
        data: {labels: series.labels, datasets: [{
          data: series.values, borderRadius: 5,
          backgroundColor: pie ? ['#0d7957','#a5dfc3','#d4d9d6'] : '#218b64'
        }]},
        options: {
          animation: false, responsive: true, maintainAspectRatio: false,
          plugins: {legend: {display: pie}},
          scales: pie ? {} : {y: {beginAtZero: true, ...(i === 3 ? {max: 5} : {})}}
        }
      }));
    });
  };
  button?.addEventListener('click', async () => {
    const current = document.getElementById('live-content');
    if (!current) return location.reload();
    button.disabled = true;
    button.textContent = 'Refreshing…';
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 30000);
    try {
      const response = await fetch(location.href, {
        headers: {'X-SmartPG-Refresh': '1'}, cache: 'no-store', signal: controller.signal
      });
      if (response.redirected) return location.reload();
      if (!response.ok) throw new Error();
      const page = new DOMParser().parseFromString(await response.text(), 'text/html');
      const next = page.getElementById('live-content');
      if (!next) throw new Error();
      // A different account may have signed in using another tab.
      if (page.querySelector('meta[name="refresh-session"]')?.content !==
          document.querySelector('.account input[name="csrf"]')?.value) return location.reload();
      charts.splice(0).forEach(chart => chart.destroy());
      current.replaceWith(next);
      window.drawDashboard();
      button.textContent = 'Refresh';
    } catch {
      button.textContent = 'Refresh failed · Retry';
    } finally {
      clearTimeout(timeout);
      button.disabled = false;
    }
  });
  window.drawDashboard();
})();

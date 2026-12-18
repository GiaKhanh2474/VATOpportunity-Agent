(function () {
  const root = document.documentElement;
  const fs = localStorage.getItem("vatopp-fs") || "1";
  const contrast = localStorage.getItem("vatopp-contrast") || "normal";
  root.dataset.fs = fs;
  root.dataset.contrast = contrast;

  function syncToolButtons() {
    document.querySelectorAll("[data-fs-set]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.fsSet === root.dataset.fs)));
    const c = document.querySelector("[data-contrast-toggle]");
    const f = document.querySelector("[data-fs-cycle]");
    if (f) f.setAttribute("aria-pressed", String(root.dataset.fs !== "1"));
    if (c) c.setAttribute("aria-pressed", String(root.dataset.contrast === "high"));
  }

  document.addEventListener("click", (e) => {
    const fsBtn = e.target.closest("[data-fs-set]");
    if (fsBtn) {
      root.dataset.fs = fsBtn.dataset.fsSet;
      localStorage.setItem("vatopp-fs", root.dataset.fs);
      syncToolButtons();
      window.dispatchEvent(new Event("resize"));
      return;
    }
    if (e.target.closest("[data-fs-cycle]")) {
      root.dataset.fs = String((Number(root.dataset.fs) % 3) + 1);
      localStorage.setItem("vatopp-fs", root.dataset.fs);
      syncToolButtons();
      window.dispatchEvent(new Event("resize"));
      return;
    }
    if (e.target.closest("[data-top]")) {
      window.scrollTo({ top: 0, behavior: "smooth" });
      return;
    }
    if (e.target.closest("[data-contrast-toggle]")) {
      root.dataset.contrast = root.dataset.contrast === "high" ? "normal" : "high";
      localStorage.setItem("vatopp-contrast", root.dataset.contrast);
      syncToolButtons();
      return;
    }
    const ex = e.target.closest("[data-example]");
    if (ex) {
      const ta = document.querySelector("#question");
      if (ta) { ta.value = ex.dataset.example; ta.focus(); }
      return;
    }
    const opener = e.target.closest("[data-evidence]");
    if (opener) {
      e.preventDefault();
      openDrawer(opener.dataset.evidence);
      return;
    }
    if (e.target.closest("[data-drawer-close]") || e.target.classList.contains("drawer-back")) closeDrawer();
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeDrawer();
    if (e.key === "Enter" && e.target.closest("tr[data-evidence]")) openDrawer(e.target.closest("tr").dataset.evidence);
  });

  async function openDrawer(id) {
    const drawer = document.getElementById("drawer");
    const back = document.getElementById("drawer-back");
    drawer.innerHTML = '<p class="muted">Loading evidence…</p>';
    drawer.classList.add("open");
    back.classList.add("open");
    const resp = await fetch(`/evidence/${encodeURIComponent(id)}/drawer`);
    drawer.innerHTML = resp.ok ? await resp.text() : '<p class="muted">Evidence not available for the active dataset.</p>';
    drawer.querySelectorAll("[data-chart]").forEach(renderChart);
    drawer.focus();
  }

  function closeDrawer() {
    document.getElementById("drawer")?.classList.remove("open");
    document.getElementById("drawer-back")?.classList.remove("open");
  }

  document.querySelectorAll("table[data-sortable]").forEach((table) => {
    table.querySelectorAll("th.sortable").forEach((th, idx) => {
      th.addEventListener("click", () => {
        const col = Number(th.dataset.col ?? idx);
        const dir = th.dataset.dir === "asc" ? "desc" : "asc";
        th.dataset.dir = dir;
        const body = table.tBodies[0];
        const rows = Array.from(body.rows);
        rows.sort((a, b) => {
          const va = a.cells[col].dataset.sort, vb = b.cells[col].dataset.sort;
          const na = va === undefined || va === "" ? null : Number(va);
          const nb = vb === undefined || vb === "" ? null : Number(vb);
          if (na === null && nb === null) return a.cells[col].innerText.localeCompare(b.cells[col].innerText);
          if (na === null) return 1;
          if (nb === null) return -1;
          return dir === "asc" ? na - nb : nb - na;
        });
        rows.forEach((r) => body.appendChild(r));
      });
    });
  });

  const importDialog = document.getElementById("import-dialog");
  if (importDialog && typeof importDialog.showModal === "function") {
    document.querySelectorAll("[data-import-open]").forEach((a) => a.addEventListener("click", (e) => {
      e.preventDefault();
      importDialog.showModal();
    }));
    document.querySelectorAll("[data-import-close]").forEach((b) => b.addEventListener("click", () => importDialog.close()));
    importDialog.addEventListener("click", (e) => { if (e.target === importDialog) importDialog.close(); });
  }

  document.querySelectorAll("form[data-busy]").forEach((f) => f.addEventListener("submit", () => {
    f.classList.add("busy");
    f.querySelectorAll("button[type=submit]").forEach((b) => (b.disabled = true));
  }));

  const C = { primary: "#00a5eb", dark: "#005a8c", teal: "#00a5eb", orange: "#c8611a", grey: "#999999", light: "#d6d6d6" };
  const fmt = (v) => (v === null || v === undefined ? "—" : Number(v).toLocaleString("en-US", { maximumFractionDigits: 2 }));

  function renderChart(el) {
    if (!window.echarts) { el.innerHTML = '<p class="muted small">Chart library unavailable offline; values are listed in the tables.</p>'; return; }
    const d = JSON.parse(el.dataset.chart);
    const chart = echarts.init(el, null, { renderer: "svg" });
    const base = { textStyle: { fontFamily: "'PingFang SC', 'Microsoft YaHei', 'Segoe UI', sans-serif", color: "#333333" }, animation: false };
    let opt;
    if (d.kind === "heatmap") {
      opt = {
        tooltip: { formatter: (p) => {
          const c = d.cells[p.dataIndex];
          const st = c.status === "SUPPRESSED" ? "Suppressed (privacy)" : c.status === "INSUFFICIENT_EVIDENCE" ? "Insufficient evidence" : (c.signals.join(" + ") || "No signal");
          return `<b>${c.label}</b><br>${st}`;
        } },
        grid: { left: 10, right: 10, top: 10, bottom: 10, containLabel: true },
        xAxis: { type: "category", data: d.categories, axisLabel: { interval: 0, rotate: 30, fontSize: 11 }, splitArea: { show: true } },
        yAxis: { type: "category", data: d.regions, inverse: true, splitArea: { show: true } },
        visualMap: { type: "piecewise", show: false, dimension: 2, pieces: [
          { value: -1, color: "#c9ced6" }, { value: -0.5, color: "#f0f0f0" }, { value: 0, color: "#ffffff" },
          { value: 1, color: "#cdeefb" }, { value: 2, color: "#66c9f2" }, { value: 3, color: "#0090d0" }, { value: 4, color: "#005a8c" } ] },
        series: [{ type: "heatmap", data: d.cells.map((c) => ({ value: [c.x, c.y, c.value], label: c.value >= 3 ? { color: "#ffffff" } : undefined })),
          label: { show: true, formatter: (p) => (p.value[2] === -1 ? "S" : p.value[2] === -0.5 ? "–" : p.value[2] === 0 ? "" : p.value[2]),
            color: "#000000", fontWeight: 700 },
          itemStyle: { borderColor: "#e8e8e8", borderWidth: 1 } }],
      };
      chart.on("click", (p) => { const c = d.cells[p.dataIndex]; window.location = `/explorer?signal=emerging&region=${c.region}&category=${c.category}`; });
    } else if (d.kind === "trend") {
      opt = {
        tooltip: { trigger: "axis", valueFormatter: fmt }, legend: { bottom: 0 },
        grid: { left: 70, right: 16, top: 16, bottom: 50 },
        xAxis: { type: "category", data: d.labels, name: "Month" },
        yAxis: { type: "value", name: "CNY", axisLabel: { formatter: (v) => (v >= 1e6 ? v / 1e6 + "M" : v >= 1e3 ? v / 1e3 + "k" : v) } },
        series: [
          { name: `Reference ${d.reference_label}`, type: "line", data: d.reference, color: C.grey, lineStyle: { type: "dashed" } },
          { name: `Current ${d.current_label}`, type: "line", data: d.current, color: C.primary, lineStyle: { width: 3 } },
        ],
      };
    } else if (d.kind === "seasonal") {
      opt = {
        tooltip: { trigger: "axis", valueFormatter: (v) => (v === null ? "—" : Number(v).toFixed(2)) }, legend: { bottom: 0 },
        grid: { left: 50, right: 16, top: 16, bottom: 50 },
        xAxis: { type: "category", data: d.month_names },
        yAxis: { type: "value", name: "Index (1 = average month)" },
        series: [
          { name: "Training year 1", type: "line", data: d.train1, color: C.light },
          { name: "Training year 2", type: "line", data: d.train2, color: C.grey },
          { name: "Holdout year", type: "line", data: d.holdout, color: C.primary, lineStyle: { width: 3 } },
          { name: "Seasonal index (training mean)", type: "bar", data: d.seasonal_index, color: "rgba(0,165,235,.18)" },
        ],
      };
    } else if (d.kind === "peers") {
      const rows = d.rows.slice().reverse();
      opt = {
        tooltip: { valueFormatter: fmt }, grid: { left: 80, right: 40, top: 10, bottom: 30 },
        xAxis: { type: "value", name: d.metric },
        yAxis: { type: "category", data: rows.map((r) => r.region + (r.value === null ? " (S)" : "")) },
        series: [{ type: "bar", data: rows.map((r) => ({ value: r.value, itemStyle: { color: r.self ? C.primary : "#cfcfcf" } })),
          label: { show: true, position: "right", formatter: (p) => fmt(p.value) } }],
      };
    }
    chart.setOption({ ...base, ...opt });
    window.addEventListener("resize", () => chart.resize());
  }

  syncToolButtons();
  document.querySelectorAll("[data-chart]").forEach(renderChart);
})();

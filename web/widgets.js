/*
 * My_Assistant — Declarative Rich UI Component Renderer (`render_ui_widget` & ```mya-widget```).
 * Renders structured JSON data into crisp, interactive, XSS-safe HTML/SVG components:
 *   - table     (interactive sortable data table)
 *   - chart     (SVG bar, horizontal_bar, line, area, pie, donut with legend & tooltips)
 *   - metrics   (KPI metric cards with delta & trend pills)
 *   - cards     (comparison / diagnostic / option card grid)
 *   - steps     (progress bar + checklist/roadmap)
 *   - kv        (key-value spec sheet)
 *   - callout   (info / success / warning / danger alert banner)
 */

(function () {
  const PALETTE = [
    "#a78bfa",
    "#38bdf8",
    "#34d399",
    "#fbbf24",
    "#f472b6",
    "#fb7185",
    "#60a5fa",
    "#2dd4bf",
  ];

  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtNum(v, unit) {
    const n = Number(v);
    if (!Number.isFinite(n)) return String(v ?? "");
    const abs = Math.abs(n);
    let txt;
    if (abs >= 1e6) txt = `${(n / 1e6).toFixed(2).replace(/\.00$/, "")}M`;
    else if (abs >= 1e4) txt = `${(n / 1e3).toFixed(1).replace(/\.0$/, "")}k`;
    else if (Number.isInteger(n)) txt = String(n);
    else txt = n.toFixed(2).replace(/\.?0+$/, "");
    return unit ? `${txt}${unit}` : txt;
  }

  function renderTableWidget(title, data) {
    const cols = Array.isArray(data.columns) ? data.columns : [];
    const rows = Array.isArray(data.rows) ? data.rows : [];
    const sortable = data.sortable !== false;
    const headHtml = cols
      .map(
        (c, i) =>
          `<th${sortable ? ` class="mw-sortable" data-col-idx="${i}" data-sort-dir=""` : ""}>` +
          `<span>${esc(c)}</span>${sortable ? '<span class="mw-sort-ind">⇅</span>' : ""}</th>`
      )
      .join("");
    const bodyHtml = rows
      .map(
        (r) =>
          "<tr>" +
          (Array.isArray(r) ? r : cols.map((c) => r?.[c] ?? ""))
            .map((cell) => `<td>${esc(cell)}</td>`)
            .join("") +
          "</tr>"
      )
      .join("");
    const cap = data.caption ? `<div class="mw-caption">${esc(data.caption)}</div>` : "";
    return (
      `<div class="mw-card mw-table-card">` +
      (title ? `<div class="mw-head"><span class="mw-title">${esc(title)}</span><span class="mw-pill">${rows.length} rows</span></div>` : "") +
      `<div class="mw-table-scroll"><table class="mw-table"><thead><tr>${headHtml}</tr></thead><tbody>${bodyHtml}</tbody></table></div>` +
      cap +
      `</div>`
    );
  }

  function renderMetricsWidget(title, data) {
    const items = Array.isArray(data.items) ? data.items : [];
    const cards = items
      .map((it) => {
        const trend = String(it.trend || "neutral").toLowerCase();
        const arrow = trend === "up" ? "↑ " : trend === "down" ? "↓ " : "";
        const deltaHtml = it.delta
          ? `<span class="mw-delta ${esc(trend)}">${arrow}${esc(it.delta)}</span>`
          : "";
        const subHtml = it.sub || it.note ? `<div class="mw-metric-sub">${esc(it.sub || it.note)}</div>` : "";
        return (
          `<div class="mw-metric-item">` +
          `<div class="mw-metric-label">${esc(it.label || "")}</div>` +
          `<div class="mw-metric-val-row"><span class="mw-metric-val">${esc(it.value ?? "")}</span>${deltaHtml}</div>` +
          subHtml +
          `</div>`
        );
      })
      .join("");
    return (
      `<div class="mw-card">` +
      (title ? `<div class="mw-head"><span class="mw-title">${esc(title)}</span></div>` : "") +
      `<div class="mw-metrics-grid">${cards}</div>` +
      `</div>`
    );
  }

  function renderCardsWidget(title, data) {
    const list = Array.isArray(data.cards) ? data.cards : Array.isArray(data.items) ? data.items : [];
    const html = list
      .map((c) => {
        const tone = String(c.tone || "info").toLowerCase();
        const badge = c.badge ? `<span class="mw-badge ${esc(tone)}">${esc(c.badge)}</span>` : "";
        const summary = c.summary ? `<div class="mw-subcard-sum">${esc(c.summary)}</div>` : "";
        const bullets = Array.isArray(c.bullets) && c.bullets.length
          ? `<ul class="mw-subcard-list">${c.bullets.map((b) => `<li>${esc(b)}</li>`).join("")}</ul>`
          : "";
        const footer = c.footer ? `<div class="mw-subcard-foot">${esc(c.footer)}</div>` : "";
        return (
          `<div class="mw-subcard tone-${esc(tone)}">` +
          `<div class="mw-subcard-head"><span class="mw-subcard-title">${esc(c.title || "")}</span>${badge}</div>` +
          summary +
          bullets +
          footer +
          `</div>`
        );
      })
      .join("");
    return (
      `<div class="mw-card">` +
      (title ? `<div class="mw-head"><span class="mw-title">${esc(title)}</span></div>` : "") +
      `<div class="mw-cards-grid">${html}</div>` +
      `</div>`
    );
  }

  function renderStepsWidget(title, data) {
    const items = Array.isArray(data.items) ? data.items : [];
    const done = items.filter((i) => String(i.status).toLowerCase() === "done").length;
    const pct = items.length ? Math.round((done / items.length) * 100) : 0;
    const rows = items
      .map((it) => {
        const st = String(it.status || "pending").toLowerCase();
        const ico = st === "done" ? "✅" : st === "in_progress" ? "⏳" : st === "error" ? "❌" : "○";
        const det = it.detail || it.note ? `<div class="mw-step-detail">${esc(it.detail || it.note)}</div>` : "";
        return (
          `<div class="mw-step-row st-${esc(st)}">` +
          `<span class="mw-step-ico">${ico}</span>` +
          `<div class="mw-step-body"><div class="mw-step-title">${esc(it.title || "")}</div>${det}</div>` +
          `</div>`
        );
      })
      .join("");
    return (
      `<div class="mw-card">` +
      `<div class="mw-head"><span class="mw-title">${esc(title || "Progress")}</span><span class="mw-pill">${done}/${items.length} (${pct}%)</span></div>` +
      `<div class="mw-prog-track"><div class="mw-prog-fill" style="width:${pct}%"></div></div>` +
      `<div class="mw-steps-list">${rows}</div>` +
      `</div>`
    );
  }

  function renderKvWidget(title, data) {
    const pairs = Array.isArray(data.pairs)
      ? data.pairs
      : Array.isArray(data.items)
        ? data.items
        : Object.entries(data || {}).map(([k, v]) => ({ key: k, value: v }));
    const rows = pairs
      .map(
        (p) =>
          `<div class="mw-kv-row">` +
          `<span class="mw-kv-k">${esc(p.key ?? p.label ?? "")}</span>` +
          `<span class="mw-kv-v">${esc(p.value ?? "")}${p.badge ? ` <span class="mw-pill">${esc(p.badge)}</span>` : ""}</span>` +
          `</div>`
      )
      .join("");
    return (
      `<div class="mw-card">` +
      (title ? `<div class="mw-head"><span class="mw-title">${esc(title)}</span></div>` : "") +
      `<div class="mw-kv-list">${rows}</div>` +
      `</div>`
    );
  }

  function renderCalloutWidget(title, data) {
    const tone = String(data.tone || "info").toLowerCase();
    const icons = { info: "ℹ️", success: "✅", warning: "⚠️", danger: "🚨" };
    return (
      `<div class="mw-callout tone-${esc(tone)}">` +
      `<span class="mw-callout-ico">${icons[tone] || "ℹ️"}</span>` +
      `<div class="mw-callout-body">` +
      (title ? `<div class="mw-callout-title">${esc(title)}</div>` : "") +
      `<div class="mw-callout-text">${esc(data.body || data.text || "")}</div>` +
      `</div></div>`
    );
  }

  function renderChartWidget(title, data) {
    const ctype = String(data.chart_type || data.type || "bar").toLowerCase();
    const labels = Array.isArray(data.labels) ? data.labels.map(String) : [];
    const rawSeries = Array.isArray(data.series)
      ? data.series
      : Array.isArray(data.values)
        ? [{ name: title || "Value", values: data.values }]
        : [];
    const series = rawSeries.map((s, idx) => ({
      name: String(s?.name || `Series ${idx + 1}`),
      values: Array.isArray(s?.values) ? s.values.map((v) => Number(v) || 0) : [],
      color: s?.color || PALETTE[idx % PALETTE.length],
    }));
    const unit = String(data.unit || "");

    if (!labels.length || !series.length) {
      return renderCalloutWidget(title || "Chart", { tone: "warning", body: "No chart data provided." });
    }

    const legendHtml =
      series.length > 1 || ctype === "pie" || ctype === "donut"
        ? `<div class="mw-legend">` +
          (ctype === "pie" || ctype === "donut"
            ? labels
                .map((lb, i) => {
                  const val = series[0].values[i] ?? 0;
                  const col = PALETTE[i % PALETTE.length];
                  return `<span class="mw-leg-item"><span class="mw-leg-dot" style="background:${col}"></span>${esc(lb)}: <strong>${esc(fmtNum(val, unit))}</strong></span>`;
                })
                .join("")
            : series
                .map((s) => `<span class="mw-leg-item"><span class="mw-leg-dot" style="background:${esc(s.color)}"></span>${esc(s.name)}</span>`)
                .join("")) +
          `</div>`
        : "";

    let bodySvg = "";

    if (ctype === "horizontal_bar") {
      const vals = series[0].values;
      const maxVal = Math.max(1e-9, ...vals.map((v) => Math.abs(v)));
      const rows = labels
        .map((lb, i) => {
          const v = vals[i] ?? 0;
          const pct = Math.max(2, Math.min(100, (Math.abs(v) / maxVal) * 100));
          const col = series[0].color || PALETTE[i % PALETTE.length];
          return (
            `<div class="mw-hbar-row">` +
            `<div class="mw-hbar-head"><span>${esc(lb)}</span><span class="mono">${esc(fmtNum(v, unit))}</span></div>` +
            `<div class="mw-hbar-track"><div class="mw-hbar-fill" style="width:${pct.toFixed(1)}%;background:${esc(col)}"></div></div>` +
            `</div>`
          );
        })
        .join("");
      bodySvg = `<div class="mw-hbar-wrap">${rows}</div>`;
    } else if (ctype === "pie" || ctype === "donut") {
      const vals = series[0].values.map((v) => Math.max(0, v));
      const total = vals.reduce((a, b) => a + b, 0) || 1;
      const cx = 110, cy = 100, r = 78;
      let acc = -Math.PI / 2;
      const paths = vals
        .map((v, i) => {
          const frac = v / total;
          const ang = frac * Math.PI * 2;
          const x1 = cx + r * Math.cos(acc);
          const y1 = cy + r * Math.sin(acc);
          acc += ang;
          const x2 = cx + r * Math.cos(acc);
          const y2 = cy + r * Math.sin(acc);
          const large = ang > Math.PI ? 1 : 0;
          const col = PALETTE[i % PALETTE.length];
          const pct = Math.round(frac * 100);
          const d =
            frac >= 0.999
              ? `M ${cx} ${cy - r} A ${r} ${r} 0 1 1 ${cx - 0.01} ${cy - r} Z`
              : `M ${cx} ${cy} L ${x1.toFixed(1)} ${y1.toFixed(1)} A ${r} ${r} 0 ${large} 1 ${x2.toFixed(1)} ${y2.toFixed(1)} Z`;
          return `<path d="${d}" fill="${col}" stroke="#12151f" stroke-width="1.5"><title>${esc(labels[i])}: ${esc(fmtNum(v, unit))} (${pct}%)</title></path>`;
        })
        .join("");
      const hole =
        ctype === "donut"
          ? `<circle cx="${cx}" cy="${cy}" r="44" fill="#12151f"/><text x="${cx}" y="${cy + 5}" text-anchor="middle" fill="#e2e8f0" font-size="14" font-weight="600">${esc(fmtNum(total, unit))}</text>`
          : "";
      bodySvg = `<div class="mw-pie-wrap"><svg class="mw-svg-pie" viewBox="0 0 220 200">${paths}${hole}</svg>${legendHtml}</div>`;
      return (
        `<div class="mw-card">` +
        (title ? `<div class="mw-head"><span class="mw-title">${esc(title)}</span><span class="mw-pill">${esc(ctype)}</span></div>` : "") +
        bodySvg +
        `</div>`
      );
    } else {
      // Bar, Line, or Area SVG chart
      const W = 560, H = 220, padL = 48, padR = 16, padT = 18, padB = 34;
      const plotW = W - padL - padR;
      const plotH = H - padT - padB;
      const allVals = series.flatMap((s) => s.values);
      const minV = Math.min(0, ...allVals);
      const maxV = Math.max(1e-6, ...allVals);
      const span = maxV - minV || 1;
      const yPos = (v) => padT + plotH - ((v - minV) / span) * plotH;

      // Grid lines & Y labels
      const grids = [];
      for (let g = 0; g <= 4; g++) {
        const gv = minV + (span * g) / 4;
        const gy = yPos(gv);
        grids.push(
          `<line x1="${padL}" y1="${gy.toFixed(1)}" x2="${W - padR}" y2="${gy.toFixed(1)}" stroke="rgba(148,163,184,0.14)" stroke-dasharray="3,3"/>` +
            `<text x="${padL - 6}" y="${(gy + 3.5).toFixed(1)}" text-anchor="end" fill="#94a3b8" font-size="10">${esc(fmtNum(gv, unit))}</text>`
        );
      }

      // X labels
      const xLabels = [];
      const n = labels.length;
      const stepX = ctype === "bar" ? plotW / Math.max(1, n) : plotW / Math.max(1, n - 1);
      for (let i = 0; i < n; i++) {
        const lx = ctype === "bar" ? padL + stepX * i + stepX / 2 : padL + (n === 1 ? plotW / 2 : stepX * i);
        const shortLbl = labels[i].length > 14 ? labels[i].slice(0, 13) + "…" : labels[i];
        xLabels.push(
          `<text x="${lx.toFixed(1)}" y="${H - 10}" text-anchor="middle" fill="#94a3b8" font-size="10">${esc(shortLbl)}</text>`
        );
      }

      const shapes = [];
      if (ctype === "bar") {
        const groupW = stepX * 0.72;
        const barW = Math.max(6, groupW / Math.max(1, series.length) - 2);
        const zeroY = yPos(0);
        for (let si = 0; si < series.length; si++) {
          const s = series[si];
          for (let i = 0; i < n; i++) {
            const v = s.values[i] ?? 0;
            const gx = padL + stepX * i + (stepX - groupW) / 2;
            const bx = gx + si * (barW + 2);
            const vy = yPos(v);
            const bh = Math.max(2, Math.abs(zeroY - vy));
            const by = Math.min(vy, zeroY);
            shapes.push(
              `<rect x="${bx.toFixed(1)}" y="${by.toFixed(1)}" width="${barW.toFixed(1)}" height="${bh.toFixed(1)}" rx="3" fill="${esc(s.color)}" opacity="0.92">` +
                `<title>${esc(labels[i])} · ${esc(s.name)}: ${esc(fmtNum(v, unit))}</title></rect>`
            );
            if (n <= 8 && series.length <= 2) {
              shapes.push(
                `<text x="${(bx + barW / 2).toFixed(1)}" y="${(by - 4).toFixed(1)}" text-anchor="middle" fill="#cbd5e1" font-size="9.5">${esc(fmtNum(v, unit))}</text>`
              );
            }
          }
        }
      } else {
        // Line / Area
        const zeroY = yPos(Math.max(0, minV));
        for (const s of series) {
          const pts = [];
          for (let i = 0; i < n; i++) {
            const v = s.values[i] ?? 0;
            const px = padL + (n === 1 ? plotW / 2 : stepX * i);
            const py = yPos(v);
            pts.push([px, py, v, labels[i]]);
          }
          const poly = pts.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
          if (ctype === "area" && pts.length >= 2) {
            const areaD =
              `M ${pts[0][0].toFixed(1)} ${zeroY.toFixed(1)} ` +
              pts.map((p) => `L ${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(" ") +
              ` L ${pts[pts.length - 1][0].toFixed(1)} ${zeroY.toFixed(1)} Z`;
            shapes.push(`<path d="${areaD}" fill="${esc(s.color)}" opacity="0.18"/>`);
          }
          shapes.push(`<polyline fill="none" stroke="${esc(s.color)}" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round" points="${poly}"/>`);
          for (const [px, py, v, lb] of pts) {
            shapes.push(
              `<circle cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="3.6" fill="${esc(s.color)}" stroke="#12151f" stroke-width="1.5">` +
                `<title>${esc(lb)} · ${esc(s.name)}: ${esc(fmtNum(v, unit))}</title></circle>`
            );
          }
        }
      }

      bodySvg = `<svg class="mw-svg-chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet">${grids.join("")}${shapes.join("")}${xLabels.join("")}</svg>`;
    }

    return (
      `<div class="mw-card">` +
      (title ? `<div class="mw-head"><span class="mw-title">${esc(title)}</span><span class="mw-pill">${esc(ctype.replace("_", " "))}</span></div>` : "") +
      bodySvg +
      legendHtml +
      `</div>`
    );
  }

  function renderRichWidgetHtml(widget) {
    if (!widget || typeof widget !== "object") return "";
    const wtype = String(widget.type || "").toLowerCase();
    const title = String(widget.title || "");
    const data = widget.data && typeof widget.data === "object" ? widget.data : widget;
    switch (wtype) {
      case "table":
        return renderTableWidget(title, data);
      case "chart":
        return renderChartWidget(title, data);
      case "metrics":
      case "kpi":
        return renderMetricsWidget(title, data);
      case "cards":
      case "comparison":
        return renderCardsWidget(title, data);
      case "steps":
      case "checklist":
      case "timeline":
        return renderStepsWidget(title, data);
      case "kv":
      case "spec":
        return renderKvWidget(title, data);
      case "callout":
      case "alert":
        return renderCalloutWidget(title, data);
      default:
        return "";
    }
  }

  // Interactive column sorting for .mw-table via event delegation
  document.addEventListener("click", (e) => {
    const th = e.target.closest?.("th.mw-sortable");
    if (!th) return;
    const table = th.closest("table.mw-table");
    const tbody = table?.querySelector("tbody");
    if (!tbody) return;
    const colIdx = Number(th.dataset.colIdx || 0);
    const nextDir = th.dataset.sortDir === "asc" ? "desc" : "asc";
    table.querySelectorAll("th.mw-sortable").forEach((h) => {
      h.dataset.sortDir = "";
      const ind = h.querySelector(".mw-sort-ind");
      if (ind) ind.textContent = "⇅";
    });
    th.dataset.sortDir = nextDir;
    const ind = th.querySelector(".mw-sort-ind");
    if (ind) ind.textContent = nextDir === "asc" ? "▲" : "▼";

    const rows = Array.from(tbody.querySelectorAll("tr"));
    rows.sort((ra, rb) => {
      const va = (ra.children[colIdx]?.textContent || "").trim();
      const vb = (rb.children[colIdx]?.textContent || "").trim();
      const na = parseFloat(va.replace(/[^0-9.\-]/g, ""));
      const nb = parseFloat(vb.replace(/[^0-9.\-]/g, ""));
      let cmp;
      if (!Number.isNaN(na) && !Number.isNaN(nb) && /^[\d\s.,+\-%$€£]+$/.test(va) && /^[\d\s.,+\-%$€£]+$/.test(vb)) {
        cmp = na - nb;
      } else {
        cmp = va.localeCompare(vb, undefined, { numeric: true, sensitivity: "base" });
      }
      return nextDir === "asc" ? cmp : -cmp;
    });
    for (const r of rows) tbody.appendChild(r);
  });

  window.renderRichWidgetHtml = renderRichWidgetHtml;
})();

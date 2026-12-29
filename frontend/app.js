(() => {
  "use strict";

  const state = {
    timeframe: "M15",
    dashboard: null,
    latestSignal: null,
    analyzing: false,
    pollTimer: null,
    settingsDirty: false,
  };

  const el = (id) => document.getElementById(id);

  function fmtPrice(v) {
    return Number.isFinite(Number(v)) ? Number(v).toFixed(2) : "—";
  }

  function fmtUsd(v, signed = false) {
    const n = Number(v || 0);
    const abs = Math.abs(n).toLocaleString("en-US", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
    if (n < 0) return `-$${abs}`;
    if (signed && n > 0) return `+$${abs}`;
    return `$${abs}`;
  }

  function fmtTime(ts) {
    if (!ts) return "—";
    const d = new Date(ts * 1000);
    return d.toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" });
  }

  let toastTimer = null;
  function showToast(msg) {
    const node = el("toast");
    node.textContent = msg;
    node.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => node.classList.add("hidden"), 2800);
  }

  async function api(url, opts = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...opts,
    });
    const data = await resp.json();
    if (!resp.ok) {
      throw new Error(data.error || `HTTP ${resp.status}`);
    }
    return data;
  }

  function renderChart(candles, overlays, signal) {
    const canvas = el("price-chart");
    if (!canvas || !candles || candles.length === 0) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const width = canvas.clientWidth || 340;
    const height = canvas.clientHeight || 215;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);

    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    const padLeft = 6;
    const padRight = 56;
    const padTop = 10;
    const padBottom = 18;
    const plotW = width - padLeft - padRight;
    const plotH = height - padTop - padBottom;

    let minP = Infinity;
    let maxP = -Infinity;
    for (const c of candles) {
      if (c.low < minP) minP = c.low;
      if (c.high > maxP) maxP = c.high;
    }

    const activeSignal =
      signal && (signal.action === "BUY" || signal.action === "SELL") ? signal : null;
    if (activeSignal) {
      for (const lv of [activeSignal.entry, activeSignal.stop_loss, activeSignal.take_profit]) {
        if (lv > 0) {
          minP = Math.min(minP, lv);
          maxP = Math.max(maxP, lv);
        }
      }
      el("chart-levels-legend").classList.remove("hidden");
    } else {
      el("chart-levels-legend").classList.add("hidden");
    }

    const span = Math.max(maxP - minP, 1.0);
    minP -= span * 0.08;
    maxP += span * 0.08;
    const yOf = (price) => padTop + ((maxP - price) / (maxP - minP)) * plotH;

    // Subtle horizontal price guides
    ctx.font = '10px "JetBrains Mono", monospace';
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    for (let i = 0; i <= 4; i++) {
      const y = padTop + (plotH * i) / 4;
      const p = maxP - ((maxP - minP) * i) / 4;
      ctx.strokeStyle = "rgba(139, 151, 168, 0.12)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(padLeft, y);
      ctx.lineTo(width - padRight + 4, y);
      ctx.stroke();

      ctx.fillStyle = "#647082";
      ctx.fillText(p.toFixed(1), width - padRight + 8, y);
    }

    const count = candles.length;
    const step = plotW / count;
    const bodyW = Math.max(2, step * 0.62);

    // Candlesticks
    candles.forEach((c, idx) => {
      const cx = padLeft + idx * step + step * 0.5;
      const isUp = c.close >= c.open;
      const color = isUp ? "#22a06b" : "#df4a4a";
      ctx.strokeStyle = color;
      ctx.fillStyle = color;
      ctx.lineWidth = 1;

      ctx.beginPath();
      ctx.moveTo(cx, yOf(c.high));
      ctx.lineTo(cx, yOf(c.low));
      ctx.stroke();

      const yTop = yOf(Math.max(c.open, c.close));
      const yBot = yOf(Math.min(c.open, c.close));
      ctx.fillRect(cx - bodyW / 2, yTop, bodyW, Math.max(1.5, yBot - yTop));
    });

    // EMA overlays
    const drawLine = (series, color) => {
      if (!series) return;
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      let started = false;
      series.forEach((val, idx) => {
        if (val === null || val === undefined) return;
        const x = padLeft + idx * step + step * 0.5;
        const y = yOf(val);
        if (!started) {
          ctx.moveTo(x, y);
          started = true;
        } else {
          ctx.lineTo(x, y);
        }
      });
      ctx.stroke();
    };
    drawLine(overlays?.ema20, "#d4a843");
    drawLine(overlays?.ema50, "#60a5fa");

    // Signal levels
    if (activeSignal) {
      const levels = [
        { p: activeSignal.entry, color: "#d4a843", label: "E" },
        { p: activeSignal.stop_loss, color: "#df4a4a", label: "SL" },
        { p: activeSignal.take_profit, color: "#22a06b", label: "TP" },
      ];
      levels.forEach(({ p, color, label }) => {
        if (!p || p <= 0) return;
        const y = yOf(p);
        ctx.save();
        ctx.setLineDash([4, 4]);
        ctx.strokeStyle = color;
        ctx.lineWidth = 1.1;
        ctx.beginPath();
        ctx.moveTo(padLeft, y);
        ctx.lineTo(width - padRight, y);
        ctx.stroke();
        ctx.restore();

        ctx.fillStyle = color;
        ctx.fillRect(width - padRight + 2, y - 7, 50, 14);
        ctx.fillStyle = "#0c0f14";
        ctx.font = 'bold 9.5px "JetBrains Mono", monospace';
        ctx.fillText(`${label} ${p.toFixed(0)}`, width - padRight + 5, y);
      });
    }
  }

  function renderSignalCard(signal) {
    const card = el("signal-card");
    if (!signal) {
      card.classList.add("hidden");
      return;
    }
    card.classList.remove("hidden");

    const badge = el("sig-action");
    badge.textContent = signal.action;
    badge.className = "action-badge";
    if (signal.action === "BUY") badge.classList.add("buy");
    if (signal.action === "SELL") badge.classList.add("sell");

    el("sig-confidence").textContent = `Conf ${(Number(signal.confidence) * 100).toFixed(0)}%`;
    el("sig-source").textContent = signal.ai_source || "AI";

    const levelsGrid = el("sig-levels");
    const actionsRow = el("sig-actions");
    if (signal.action === "HOLD") {
      levelsGrid.classList.add("hidden");
      actionsRow.classList.add("hidden");
    } else {
      levelsGrid.classList.remove("hidden");
      actionsRow.classList.remove("hidden");
      el("sig-entry").textContent = fmtPrice(signal.entry);
      el("sig-sl").textContent = fmtPrice(signal.stop_loss);
      el("sig-tp").textContent = fmtPrice(signal.take_profit);
      el("sig-lot-rr").textContent = `${Number(signal.suggested_lot).toFixed(2)} · 1:${Number(signal.rr_ratio).toFixed(1)}`;
    }

    el("sig-reasoning").textContent = signal.reasoning || "";

    const note = el("sig-risk-note");
    note.textContent = signal.risk_reason || "";
    note.className = `risk-note ${signal.risk_approved ? "ok" : "blocked"}`;

    const execBtn = el("btn-execute");
    const alreadyExec = signal.status === "EXECUTED";
    execBtn.disabled = !signal.risk_approved || alreadyExec || Boolean(state.dashboard?.kill_switch);
    execBtn.textContent = alreadyExec ? "Sudah Dieksekusi" : "Eksekusi Demo";
  }

  function renderDashboard(data) {
    state.dashboard = data;

    // Header
    el("badge-mode").textContent = data.execution_mode === "metaapi_demo" ? "METAAPI DEMO" : "DRY-RUN";
    el("badge-source").textContent = data.data_source;
    el("live-price").textContent = fmtPrice(data.snapshot.price);

    const chg = Number(data.snapshot.change || 0);
    const chgEl = el("live-change");
    chgEl.textContent = `${chg >= 0 ? "+" : ""}${chg.toFixed(2)} (${chg >= 0 ? "+" : ""}${Number(data.snapshot.change_pct || 0).toFixed(2)}%)`;
    chgEl.className = `live-change ${chg > 0 ? "text-up" : chg < 0 ? "text-down" : ""}`;

    el("kill-banner").classList.toggle("hidden", !data.kill_switch);
    el("btn-quick-kill").textContent = data.kill_switch ? "Kill: AKTIF" : "Kill Switch";

    // Indicators
    el("session-label").textContent = data.snapshot.session;
    const biasEl = el("ind-bias");
    biasEl.textContent = data.snapshot.trend_bias;
    biasEl.className = `metric-value ${
      data.snapshot.trend_bias === "BULLISH"
        ? "text-up"
        : data.snapshot.trend_bias === "BEARISH"
        ? "text-down"
        : ""
    }`;
    el("ind-rsi").textContent = Number(data.snapshot.rsi14).toFixed(1);
    el("ind-atr").textContent = Number(data.snapshot.atr14).toFixed(2);
    const hist = data.snapshot.macd?.histogram;
    el("ind-macd").textContent = hist === null || hist === undefined ? "—" : Number(hist).toFixed(2);
    el("ind-support").textContent = (data.snapshot.support || []).join(" · ") || "—";
    el("ind-resistance").textContent = (data.snapshot.resistance || []).join(" · ") || "—";

    el("cta-ai-badge").textContent = data.gemini_configured ? data.gemini_model : "Fallback";

    if (!state.latestSignal && data.signals && data.signals.length > 0) {
      state.latestSignal = data.signals[0];
    } else if (state.latestSignal && data.signals) {
      const match = data.signals.find((s) => s.id === state.latestSignal.id);
      if (match) state.latestSignal = match;
    }

    renderChart(data.candles, data.overlays, state.latestSignal);
    renderSignalCard(state.latestSignal);

    // Positions tab
    el("acct-balance").textContent = fmtUsd(data.account.balance);
    el("acct-equity").textContent = fmtUsd(data.account.equity);
    const fl = el("acct-floating");
    fl.textContent = fmtUsd(data.account.floating_pnl, true);
    fl.className = `mono ${data.account.floating_pnl > 0 ? "text-up" : data.account.floating_pnl < 0 ? "text-down" : ""}`;
    const dp = el("acct-daily");
    dp.textContent = fmtUsd(data.account.daily_realized_pnl, true);
    dp.className = `mono ${data.account.daily_realized_pnl > 0 ? "text-up" : data.account.daily_realized_pnl < 0 ? "text-down" : ""}`;
    el("open-count").textContent = String(data.open_positions.length);

    const openWrap = el("open-positions-list");
    if (data.open_positions.length === 0) {
      openWrap.innerHTML = `<p class="empty-state">Belum ada posisi terbuka. Buat analisis di tab Chart untuk mulai.</p>`;
    } else {
      openWrap.innerHTML = data.open_positions
        .map((p) => {
          const pnl = Number(p.floating_pnl || 0);
          const dirClass = p.direction === "BUY" ? "buy" : "sell";
          return `
            <div class="item-card">
              <div class="item-top">
                <div><span class="action-badge ${dirClass}">${p.direction}</span> <strong class="mono">${Number(p.lot).toFixed(2)} ${p.symbol}</strong></div>
                <strong class="mono ${pnl >= 0 ? "text-up" : "text-down"}">${fmtUsd(pnl, true)}</strong>
              </div>
              <div class="item-meta mono">Entry ${fmtPrice(p.entry_price)} · SL ${fmtPrice(p.stop_loss)} · TP ${fmtPrice(p.take_profit)}</div>
              <div class="item-footer">
                <span class="item-meta">Harga kini ${fmtPrice(p.current_price)} · ${p.mode}</span>
                <button type="button" class="ghost-danger-btn" data-close-pos="${p.id}">Tutup Posisi</button>
              </div>
            </div>`;
        })
        .join("");
      openWrap.querySelectorAll("[data-close-pos]").forEach((btn) => {
        btn.addEventListener("click", () => closePosition(Number(btn.dataset.closePos)));
      });
    }

    el("events-list").innerHTML = (data.events || [])
      .slice(0, 10)
      .map((ev) => `<div class="event-row"><time>${fmtTime(ev.created_at)}</time>${escapeHtml(ev.message)}</div>`)
      .join("");

    // Journal tab
    el("stat-total").textContent = String(data.stats.total_trades);
    el("stat-winrate").textContent = `${data.stats.win_rate}%`;
    el("stat-wl").textContent = `${data.stats.wins} / ${data.stats.losses}`;
    const spnl = el("stat-pnl");
    spnl.textContent = fmtUsd(data.stats.total_pnl, true);
    spnl.className = `mono ${data.stats.total_pnl > 0 ? "text-up" : data.stats.total_pnl < 0 ? "text-down" : ""}`;

    const sigList = el("signals-history-list");
    if (!data.signals || data.signals.length === 0) {
      sigList.innerHTML = `<p class="empty-state">Belum ada riwayat sinyal AI.</p>`;
    } else {
      sigList.innerHTML = data.signals
        .slice(0, 15)
        .map((s) => {
          const cls = s.action === "BUY" ? "buy" : s.action === "SELL" ? "sell" : "";
          return `
            <div class="item-card">
              <div class="item-top">
                <div><span class="action-badge ${cls}">${s.action}</span> <span class="mono item-meta">${s.timeframe} · ${fmtTime(s.created_at)}</span></div>
                <span class="meta-text">${s.status}</span>
              </div>
              ${s.action !== "HOLD" ? `<div class="item-meta mono">E ${fmtPrice(s.entry)} · SL ${fmtPrice(s.stop_loss)} · TP ${fmtPrice(s.take_profit)} · Lot ${Number(s.suggested_lot).toFixed(2)}</div>` : ""}
              <div class="item-meta" style="margin-top:4px">${escapeHtml(s.reasoning)}</div>
            </div>`;
        })
        .join("");
    }

    const closedList = el("closed-trades-list");
    if (!data.closed_positions || data.closed_positions.length === 0) {
      closedList.innerHTML = `<p class="empty-state">Belum ada trade yang ditutup.</p>`;
    } else {
      closedList.innerHTML = data.closed_positions
        .map((c) => {
          const pnl = Number(c.pnl_usd || 0);
          return `
            <div class="item-card">
              <div class="item-top">
                <div><strong class="mono">${c.direction} ${Number(c.lot).toFixed(2)} ${c.symbol}</strong> <span class="item-meta">${c.close_reason || ""}</span></div>
                <strong class="mono ${pnl >= 0 ? "text-up" : "text-down"}">${fmtUsd(pnl, true)}</strong>
              </div>
              <div class="item-meta mono">In ${fmtPrice(c.entry_price)} → Out ${fmtPrice(c.close_price)}</div>
            </div>`;
        })
        .join("");
    }

    // Settings tab connection badges
    const cg = el("conn-gemini");
    cg.textContent = data.gemini_configured ? `Aktif (${data.gemini_model})` : "Fallback Lokal (belum ada key)";
    cg.className = `status-text ${data.gemini_configured ? "ok" : "warn"}`;

    const cm = el("conn-metaapi");
    cm.textContent = data.metaapi_configured ? "Terhubung" : "Belum diatur (Dry-Run lokal)";
    cm.className = `status-text ${data.metaapi_configured ? "ok" : ""}`;

    el("conn-data").textContent = data.data_source;

    if (!state.settingsDirty) {
      el("inp-risk").value = data.risk_params.risk_percent;
      el("inp-daily-loss").value = data.risk_params.max_daily_loss_percent;
      el("inp-min-rr").value = data.risk_params.min_rr_ratio;
      el("inp-min-conf").value = data.risk_params.min_confidence;
      el("inp-max-open").value = data.risk_params.max_open_positions;
      el("inp-cooldown").value = data.risk_params.cooldown_minutes;
      el("inp-max-lot").value = data.risk_params.max_lot;
      el("inp-exec-mode").value = data.execution_mode;
      el("inp-kill").checked = Boolean(data.kill_switch);
    }
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function refreshState() {
    try {
      const data = await api(`/api/state?tf=${encodeURIComponent(state.timeframe)}`);
      renderDashboard(data);
    } catch (err) {
      console.error(err);
    }
  }

  async function runAnalysis() {
    if (state.analyzing) return;
    state.analyzing = true;
    const btn = el("btn-analyze");
    btn.disabled = true;
    btn.querySelector(".cta-label").textContent = "Menganalisis Pasar…";
    try {
      const res = await api("/api/analyze", {
        method: "POST",
        body: JSON.stringify({ timeframe: state.timeframe }),
      });
      state.latestSignal = res.signal;
      showToast(`Sinyal ${res.signal.action} selesai dianalisis.`);
      await refreshState();
    } catch (err) {
      showToast(`Gagal analisis: ${err.message}`);
    } finally {
      state.analyzing = false;
      btn.disabled = false;
      btn.querySelector(".cta-label").textContent = "Analisis AI Sekarang";
    }
  }

  async function executeSignal() {
    if (!state.latestSignal) return;
    const btn = el("btn-execute");
    btn.disabled = true;
    try {
      await api("/api/execute", {
        method: "POST",
        body: JSON.stringify({ signal_id: state.latestSignal.id }),
      });
      showToast("Order demo berhasil dieksekusi.");
      await refreshState();
    } catch (err) {
      showToast(`Ditolak: ${err.message}`);
      btn.disabled = false;
    }
  }

  async function closePosition(posId) {
    try {
      const res = await api("/api/positions/close", {
        method: "POST",
        body: JSON.stringify({ position_id: posId }),
      });
      showToast(`Posisi ditutup · PnL ${fmtUsd(res.result.pnl_usd, true)}`);
      await refreshState();
    } catch (err) {
      showToast(`Gagal menutup: ${err.message}`);
    }
  }

  function copyLevelsForMt5() {
    const s = state.latestSignal;
    if (!s || s.action === "HOLD") return;
    const text =
      `${s.symbol} ${s.action} (${s.timeframe})\n` +
      `Lot: ${Number(s.suggested_lot).toFixed(2)}\n` +
      `Entry: ${fmtPrice(s.entry)}\n` +
      `SL: ${fmtPrice(s.stop_loss)}\n` +
      `TP: ${fmtPrice(s.take_profit)}`;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(
        () => showToast("Level disalin — tempel ke MT5 Android."),
        () => showToast(text)
      );
    } else {
      showToast("Salin manual dari kartu sinyal.");
    }
  }

  function bindEvents() {
    // Bottom nav
    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.tab;
        document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
        el(target).classList.add("active");
        if (target === "tab-chart" && state.dashboard) {
          requestAnimationFrame(() =>
            renderChart(state.dashboard.candles, state.dashboard.overlays, state.latestSignal)
          );
        }
      });
    });

    // Timeframe selector
    document.querySelectorAll(".tf-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        document.querySelectorAll(".tf-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.timeframe = btn.dataset.tf;
        await refreshState();
      });
    });

    el("btn-analyze").addEventListener("click", runAnalysis);
    el("btn-execute").addEventListener("click", executeSignal);
    el("btn-copy-levels").addEventListener("click", copyLevelsForMt5);

    el("btn-quick-kill").addEventListener("click", async () => {
      const next = !Boolean(state.dashboard?.kill_switch);
      await api("/api/settings", { method: "POST", body: JSON.stringify({ kill_switch: next }) });
      showToast(next ? "Kill Switch diaktifkan." : "Kill Switch dimatikan.");
      await refreshState();
    });

    const form = el("settings-form");
    form.addEventListener("input", () => {
      state.settingsDirty = true;
    });
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("/api/settings", {
          method: "POST",
          body: JSON.stringify({
            risk_percent: Number(el("inp-risk").value),
            max_daily_loss_percent: Number(el("inp-daily-loss").value),
            min_rr_ratio: Number(el("inp-min-rr").value),
            min_confidence: Number(el("inp-min-conf").value),
            max_open_positions: Number(el("inp-max-open").value),
            cooldown_minutes: Number(el("inp-cooldown").value),
            max_lot: Number(el("inp-max-lot").value),
            execution_mode: el("inp-exec-mode").value,
            kill_switch: el("inp-kill").checked,
          }),
        });
        state.settingsDirty = false;
        showToast("Pengaturan risiko disimpan.");
        await refreshState();
      } catch (err) {
        showToast(`Gagal menyimpan: ${err.message}`);
      }
    });

    el("btn-reset-demo").addEventListener("click", async () => {
      await api("/api/reset-demo", { method: "POST", body: "{}" });
      showToast("Saldo simulasi di-reset.");
      await refreshState();
    });

    window.addEventListener("resize", () => {
      if (state.dashboard) {
        renderChart(state.dashboard.candles, state.dashboard.overlays, state.latestSignal);
      }
    });
  }

  function registerServiceWorker() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    }
  }

  bindEvents();
  registerServiceWorker();
  refreshState();
  state.pollTimer = setInterval(refreshState, 10000);
})();

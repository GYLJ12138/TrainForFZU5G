/* ==========================================================================
   纺织节能 FJSP-AGV 双视图 MES 看板前端引擎
   全部指标、状态推演、甘特图、Pareto 前沿与订单明细 100% 由 /api/dashboard-data 驱动
   ========================================================================== */

(() => {
  const ORDER_COLORS = [
    "#0ea5e9", "#10b981", "#f59e0b", "#ec4899", "#8b5cf6",
    "#14b8a6", "#f97316", "#6366f1", "#22c55e", "#eab308",
    "#06b6d4", "#ef4444", "#a855f7", "#84cc16", "#3b82f6"
  ];

  const ALGO_STYLES = {
    "NSGA-II": { color: "#94a3b8", dash: "4 3", r: 3.5 },
    "MOEA/D": { color: "#0891b2", dash: "3 2", r: 3.5 },
    "MPEA": { color: "#f59e0b", dash: "2 2", r: 4 },
    "MPEA-S": { color: "#3b82f6", dash: "", r: 4 },
    "MPEA-VNS": { color: "#7c3aed", dash: "4 2", r: 4 },
    "ILMPEA": { color: "#0f766e", dash: "", r: 5 },
    "MILP(精确)": { color: "#dc2626", dash: "", r: 5.5 }
  };

  const state = {
    data: null,
    view: "shopfloor",
    instanceName: null,
    solutionIndex: 0,
    simTime: 0,
    playing: false,
    speed: 4,
    lastFrameTs: null,
    ganttScale: null
  };

  const $ = (id) => document.getElementById(id);

  function fmtNum(v, digits = 1) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "--";
    return Number(v).toFixed(digits);
  }

  function locLabel(locId) {
    return locId === 0 ? "LU(原料库)" : `M${locId}`;
  }

  function getOrderColor(jobId) {
    return ORDER_COLORS[(Math.max(1, jobId) - 1) % ORDER_COLORS.length];
  }

  function currentInstance() {
    if (!state.data || !state.instanceName) return null;
    return state.data.instances[state.instanceName] || null;
  }

  function currentSolution() {
    const inst = currentInstance();
    if (!inst || !inst.solutions || !inst.solutions.length) return null;
    const idx = Math.min(state.solutionIndex, inst.solutions.length - 1);
    return inst.solutions[idx];
  }

  /* ==================== 初始化与数据拉取 ==================== */
  async function init() {
    bindGlobalEvents();
    try {
      const resp = await fetch("/api/dashboard-data");
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({ detail: resp.statusText }));
        throw new Error(err.detail || "加载算法数据失败");
      }
      state.data = await resp.json();
      const names = state.data.instance_names || Object.keys(state.data.instances || {});
      if (!names.length) {
        throw new Error("dashboard_data.json 中未包含可用算例数据。");
      }

      // 优先展示纺织换型场景 TX01（若存在），其次选第一个算例
      const prefer = names.find((n) => n.startsWith("TX01")) || names[0];
      state.instanceName = prefer;

      // 默认选中居中均衡方案
      const initSols = state.data.instances[prefer].solutions || [];
      state.solutionIndex = Math.floor(initSols.length / 2);

      $("dataSourceBanner").textContent =
        `同源数据：${state.data.data_source_file} ｜ 模式：${state.data.preset}（${state.data.runs_per_instance}次独立运行）｜ 更新：${state.data.generated_at}`;

      populateInstanceSelector(names);
      onInstanceOrSolutionChanged(true);
    } catch (e) {
      const banner = $("errorBanner");
      banner.textContent = `无法加载看板数据：${e.message}`;
      banner.classList.remove("hidden");
      $("dataSourceBanner").textContent = "数据未就绪，请先运行 benchmark 脚本生成算法输出";
    }
  }

  function bindGlobalEvents() {
    // 视图切换
    document.querySelectorAll(".view-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.target;
        state.view = target;
        document.documentElement.setAttribute("data-view", target);
        document.querySelectorAll(".view-btn").forEach((b) => b.classList.toggle("active", b === btn));
        $("viewShopfloor").classList.toggle("active", target === "shopfloor");
        $("viewManagement").classList.toggle("active", target === "management");
        if (target === "management") {
          renderManagementView();
        } else {
          renderShopfloorStatic();
          updateShopfloorTimeFrame();
        }
      });
    });

    // 算例下拉切换
    $("instanceSelect").addEventListener("change", (e) => {
      state.instanceName = e.target.value;
      const inst = currentInstance();
      const sols = (inst && inst.solutions) || [];
      state.solutionIndex = Math.floor(sols.length / 2);
      stopPlayback();
      onInstanceOrSolutionChanged(true);
    });

    // 推演播放控制
    $("pbToggleBtn").addEventListener("click", () => {
      if (state.playing) {
        stopPlayback();
      } else {
        const sol = currentSolution();
        if (sol && state.simTime >= sol.cmax) {
          state.simTime = 0;
        }
        state.playing = true;
        state.lastFrameTs = null;
        $("pbToggleBtn").textContent = "⏸ 暂停推演";
        requestAnimationFrame(playbackTick);
      }
    });

    $("pbResetBtn").addEventListener("click", () => {
      stopPlayback();
      state.simTime = 0;
      syncSliderAndFrame();
    });

    $("pbSpeedSelect").addEventListener("change", (e) => {
      state.speed = Number(e.target.value) || 4;
    });

    $("pbSlider").addEventListener("input", (e) => {
      stopPlayback();
      state.simTime = Number(e.target.value);
      updateShopfloorTimeFrame();
    });

    document.querySelectorAll(".pb-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const sol = currentSolution();
        if (!sol) return;
        stopPlayback();
        state.simTime = Number((sol.cmax * Number(chip.dataset.ratio)).toFixed(1));
        syncSliderAndFrame();
      });
    });

    // 灯箱关闭
    $("lightboxClose").addEventListener("click", () => $("lightboxModal").classList.add("hidden"));
    $("lightboxModal").addEventListener("click", (e) => {
      if (e.target === $("lightboxModal")) $("lightboxModal").classList.add("hidden");
    });
  }

  function populateInstanceSelector(names) {
    const sel = $("instanceSelect");
    sel.innerHTML = "";
    names.forEach((n) => {
      const meta = state.data.instances[n].meta || {};
      const opt = document.createElement("option");
      opt.value = n;
      const coTag = meta.use_changeover ? " [含换型]" : "";
      opt.textContent = `${n} (${meta.num_jobs}单·${meta.num_machines}机·${meta.total_ops}工序)${coTag}`;
      if (n === state.instanceName) opt.selected = true;
      sel.appendChild(opt);
    });
  }

  function renderSolutionPills() {
    const inst = currentInstance();
    const wrap = $("solutionPills");
    wrap.innerHTML = "";
    if (!inst || !inst.solutions) return;

    inst.solutions.forEach((sol, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `sol-pill${idx === state.solutionIndex ? " active" : ""}`;
      btn.textContent = `${sol.plan_label} (Cmax=${fmtNum(sol.cmax, 0)} / TEC=${fmtNum(sol.tec, 0)})`;
      btn.addEventListener("click", () => {
        state.solutionIndex = idx;
        stopPlayback();
        onInstanceOrSolutionChanged(false);
      });
      wrap.appendChild(btn);
    });
  }

  function onInstanceOrSolutionChanged(resetSimToMid) {
    renderSolutionPills();
    const sol = currentSolution();
    if (!sol) return;

    const slider = $("pbSlider");
    slider.max = String(sol.cmax);
    slider.step = String(Math.max(0.1, Number((sol.cmax / 200).toFixed(2))));
    $("pbMaxTime").textContent = fmtNum(sol.cmax, 1);

    if (resetSimToMid || state.simTime > sol.cmax) {
      // 默认停在 35% 处，让车间现场大屏开屏即可看到运转/换型/搬运并存的真实作业状态
      state.simTime = Number((sol.cmax * 0.35).toFixed(1));
    }
    slider.value = String(state.simTime);

    renderShopfloorStatic();
    updateShopfloorTimeFrame();
    renderManagementView();
  }

  /* ==================== 推演播放引擎 ==================== */
  function stopPlayback() {
    state.playing = false;
    state.lastFrameTs = null;
    $("pbToggleBtn").textContent = "▶ 播放班次推演";
  }

  function syncSliderAndFrame() {
    $("pbSlider").value = String(state.simTime);
    updateShopfloorTimeFrame();
  }

  function playbackTick(ts) {
    if (!state.playing) return;
    const sol = currentSolution();
    if (!sol) return;

    if (state.lastFrameTs !== null) {
      const dtSec = (ts - state.lastFrameTs) / 1000;
      const stepPerSec = Math.max(2, sol.cmax / 28) * (state.speed / 4);
      state.simTime = Math.min(sol.cmax, state.simTime + dtSec * stepPerSec);
      syncSliderAndFrame();
      if (state.simTime >= sol.cmax) {
        stopPlayback();
        return;
      }
    }
    state.lastFrameTs = ts;
    requestAnimationFrame(playbackTick);
  }

  /* ==================== 视图 1：车间现场大屏 ==================== */
  function renderShopfloorStatic() {
    const sol = currentSolution();
    if (!sol) return;

    // 瓶颈警示卡与总损失卡
    const bn = sol.machine_stats.find((m) => m.is_bottleneck) || sol.machine_stats[0];
    $("sfBottleneckName").textContent = bn ? `${bn.name} (M${bn.machine_id})` : "--";
    $("sfBottleneckDetail").textContent = bn
      ? `负荷率 ${bn.utilization_pct}% · 关机 t=${fmtNum(bn.shutdown_time, 1)} · 决定交期 Cmax=${fmtNum(sol.cmax, 1)}`
      : "--";

    const totalLoss = (sol.total_changeover_time || 0) + (sol.total_idle_time || 0);
    $("sfLossTotal").textContent = fmtNum(totalLoss, 1);
    $("sfLossDetail").textContent =
      `换款换型 ${fmtNum(sol.total_changeover_time, 1)} · 待料空转 ${fmtNum(sol.total_idle_time, 1)}`;

    // 停台损失排行
    const rankList = $("sfDowntimeRank");
    rankList.innerHTML = "";
    const ranked = [...sol.machine_stats]
      .map((m) => ({ ...m, loss: (m.idle_time || 0) + (m.changeover_time || 0) }))
      .sort((a, b) => b.loss - a.loss)
      .slice(0, 8);
    const maxLoss = Math.max(1, ...ranked.map((r) => r.loss));

    ranked.forEach((m) => {
      const coW = (m.changeover_time / maxLoss) * 100;
      const idleW = (m.idle_time / maxLoss) * 100;
      const row = document.createElement("div");
      row.className = "rank-row";
      row.innerHTML = `
        <strong style="color:${m.is_bottleneck ? "#f87171" : "var(--text-primary)"}">M${m.machine_id}${m.is_bottleneck ? " ★" : ""}</strong>
        <div class="rank-track" title="换型 ${fmtNum(m.changeover_time, 1)} + 空转 ${fmtNum(m.idle_time, 1)}">
          <div class="bar-seg-co" style="width:${coW}%"></div>
          <div class="bar-seg-idle" style="width:${idleW}%"></div>
        </div>
        <span class="rank-val">${fmtNum(m.loss, 1)}</span>
      `;
      rankList.appendChild(row);
    });

    // 绘制交互式现场甘特图
    renderShopfloorGantt(sol);
  }

  function updateShopfloorTimeFrame() {
    const sol = currentSolution();
    if (!sol) return;
    const t = state.simTime;
    $("pbTimeReadout").textContent = `t = ${fmtNum(t, 1)}`;

    // 1) 实时推算每台机台状态
    let runCnt = 0, coCnt = 0, idleCnt = 0, doneCnt = 0;
    const mGrid = $("sfMachineGrid");
    mGrid.innerHTML = "";

    sol.machine_stats.forEach((m) => {
      const activeOp = sol.op_events.find(
        (e) => e.machine_id === m.machine_id && t >= e.start_time && t < e.end_time
      );
      const activeCo = sol.changeover_events.find(
        (c) => c.machine_id === m.machine_id && t >= c.start_time && t < c.end_time
      );

      let stateCode = "idle";
      let stateLabel = "待料空转";
      let pillClass = "pill-idle";
      let detailHtml = `等待 AGV 来料或前道释放`;

      if (activeOp) {
        stateCode = "run";
        stateLabel = "加工中";
        pillClass = "pill-run";
        runCnt++;
        const pct = Math.min(100, Math.round(((t - activeOp.start_time) / Math.max(0.01, activeOp.processing_time)) * 100));
        detailHtml = `在制：<strong>${activeOp.order_code}</strong> O<sub>${activeOp.job_id},${activeOp.op_index}</sub>（${activeOp.stage_name}）· 进度 ${pct}%`;
      } else if (activeCo) {
        stateCode = "co";
        stateLabel = "换款换型";
        pillClass = "pill-co";
        coCnt++;
        detailHtml = `品种切换：${activeCo.from_style} → <strong>${activeCo.to_style}</strong>（${fmtNum(activeCo.start_time, 1)}–${fmtNum(activeCo.end_time, 1)}）`;
      } else if (t >= m.shutdown_time - 1e-6 && m.shutdown_time > 0) {
        stateCode = "done";
        stateLabel = "已完工停台";
        pillClass = "pill-done";
        doneCnt++;
        detailHtml = `本机任务全部结束（t=${fmtNum(m.shutdown_time, 1)} 关机节电）`;
      } else {
        idleCnt++;
      }

      const denom = Math.max(0.1, m.shutdown_time || sol.cmax);
      const pRun = (m.processing_time / denom) * 100;
      const pCo = (m.changeover_time / denom) * 100;
      const pIdle = Math.max(0, 100 - pRun - pCo);

      const card = document.createElement("div");
      card.className = `m-card state-${stateCode}${m.is_bottleneck ? " is-bottleneck" : ""}`;
      card.innerHTML = `
        <div class="m-head">
          <div>
            <div class="m-title">${m.name}</div>
            <div class="m-zone">${m.zone}</div>
          </div>
          <div class="m-badges">
            <span class="status-pill ${pillClass}">${stateLabel}</span>
            ${m.is_bottleneck ? '<span class="status-pill pill-bn">瓶颈</span>' : ""}
          </div>
        </div>
        <div class="m-current">${detailHtml}</div>
        <div class="m-bar-track" title="加工 ${fmtNum(m.processing_time,1)} | 换型 ${fmtNum(m.changeover_time,1)} | 空转 ${fmtNum(m.idle_time,1)}">
          <div class="bar-seg-run" style="width:${pRun}%"></div>
          <div class="bar-seg-co" style="width:${pCo}%"></div>
          <div class="bar-seg-idle" style="width:${pIdle}%"></div>
        </div>
        <div class="m-foot">
          <span>稼动 ${m.utilization_pct}%</span>
          <span>工序 ${m.op_count}道</span>
          <span>空转 ${fmtNum(m.idle_time, 1)}</span>
        </div>
      `;
      mGrid.appendChild(card);
    });

    $("sfActiveMachines").textContent = `${runCnt} / ${sol.machine_stats.length} 台`;
    $("sfMachineBreakdown").textContent = `加工 ${runCnt} · 换型 ${coCnt} · 空转 ${idleCnt} · 已完工 ${doneCnt}`;

    // 2) 实时推算 AGV 状态
    let loadCnt = 0, emptyCnt = 0, standbyCnt = 0;
    const agvList = $("sfAgvList");
    agvList.innerHTML = "";

    sol.agv_stats.forEach((a) => {
      const leg = sol.agv_events.find(
        (g) => g.agv_id === a.agv_id && t >= g.start_time && t < g.end_time
      );
      let badge = `<span class="status-pill pill-idle">站点待命</span>`;
      let routeText = `当前空闲 / 完工收车（末次 t=${fmtNum(a.end_time, 1)}）`;

      if (leg && leg.leg_type === "loaded") {
        loadCnt++;
        badge = `<span class="status-pill pill-run">重载搬运</span>`;
        routeText = `路线 ${locLabel(leg.from_loc)} ➔ ${locLabel(leg.to_loc)} ｜ 运送 O${leg.job_id},${leg.op_index}`;
      } else if (leg && leg.leg_type === "empty") {
        emptyCnt++;
        badge = `<span class="status-pill pill-co">空驶取料</span>`;
        routeText = `空车调拨 ${locLabel(leg.from_loc)} ➔ ${locLabel(leg.to_loc)}（前往接 O${leg.job_id},${leg.op_index}）`;
      } else {
        standbyCnt++;
      }

      const card = document.createElement("div");
      card.className = "agv-card";
      card.innerHTML = `
        <div class="agv-head">
          <strong>${a.name}</strong>
          ${badge}
        </div>
        <div class="agv-route">${routeText}</div>
        <div class="agv-meta">
          <span>载货率 ${a.loaded_ratio_pct}%</span>
          <span>搬运 ${a.trips} 趟</span>
          <span>能耗 TE=${fmtNum(a.energy, 1)}</span>
        </div>
      `;
      agvList.appendChild(card);
    });

    $("sfActiveAgvs").textContent = `${loadCnt + emptyCnt} / ${sol.agv_stats.length} 台`;
    $("sfAgvBreakdown").textContent = `重载 ${loadCnt} · 空驶 ${emptyCnt} · 待命 ${standbyCnt}`;

    // 3) 移动甘特图当前时刻竖线（零重绘 60fps）
    const line = $("ganttNowLine");
    const label = $("ganttNowLabel");
    if (line && state.ganttScale) {
      const x = state.ganttScale.xOf(t);
      line.setAttribute("x1", x);
      line.setAttribute("x2", x);
      if (label) {
        label.setAttribute("x", Math.min(state.ganttScale.width - 78, x + 5));
        label.textContent = `t=${fmtNum(t, 1)}`;
      }
    }
  }

  function renderShopfloorGantt(sol) {
    const container = $("sfGanttContainer");
    const machines = sol.machine_stats;
    const agvs = sol.agv_stats;

    const leftPad = 152;
    const rightPad = 24;
    const topPad = 26;
    const bottomPad = 32;
    const rowH = 30;
    const gapBetween = 16;
    const totalW = 1120;
    const plotW = totalW - leftPad - rightPad;

    const mHeight = machines.length * rowH;
    const agvStartY = topPad + mHeight + gapBetween;
    const totalH = agvStartY + agvs.length * rowH + bottomPad;
    const maxT = Math.max(1, sol.cmax * 1.03);

    const xOf = (val) => leftPad + (val / maxT) * plotW;
    state.ganttScale = { xOf, width: totalW };

    const svgParts = [];
    svgParts.push(`<svg class="gantt-svg" viewBox="0 0 ${totalW} ${totalH}" xmlns="http://www.w3.org/2000/svg">`);
    svgParts.push(`
      <defs>
        <pattern id="coHatch" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
          <rect width="8" height="8" fill="#d97706" fill-opacity="0.35"/>
          <line x1="0" y1="0" x2="0" y2="8" stroke="#fbbf24" stroke-width="2.5"/>
        </pattern>
      </defs>
    `);

    // 时间网格刻度
    const tickCount = 10;
    for (let i = 0; i <= tickCount; i++) {
      const tv = (sol.cmax * i) / tickCount;
      const x = xOf(tv);
      svgParts.push(`<line x1="${x}" y1="${topPad - 6}" x2="${x}" y2="${totalH - bottomPad}" stroke="#233248" stroke-dasharray="3 3" stroke-width="1"/>`);
      svgParts.push(`<text x="${x}" y="${totalH - 10}" text-anchor="middle" fill="#8ca0bc" font-size="11" font-family="monospace">${fmtNum(tv, 0)}</text>`);
    }

    // 机台泳道背景与标签
    machines.forEach((m, idx) => {
      const y = topPad + idx * rowH;
      const bg = m.is_bottleneck ? "rgba(239,68,68,0.09)" : (idx % 2 === 0 ? "rgba(255,255,255,0.02)" : "transparent");
      svgParts.push(`<rect x="${leftPad}" y="${y}" width="${plotW}" height="${rowH - 3}" fill="${bg}" rx="3"/>`);
      const labelColor = m.is_bottleneck ? "#f87171" : "#d8e3f2";
      svgParts.push(`<text x="${leftPad - 10}" y="${y + 18}" text-anchor="end" fill="${labelColor}" font-size="11.5" font-weight="${m.is_bottleneck ? "700" : "600"}">${m.name}${m.is_bottleneck ? " ★" : ""}</text>`);

      // 待料空转虚线框（支持对象 {start, end} 与数组 [st, ed] 双格式）
      (m.idle_blocks || []).forEach((ib) => {
        const st = Array.isArray(ib) ? ib[0] : ib.start;
        const ed = Array.isArray(ib) ? ib[1] : ib.end;
        if (ed - st < 0.05) return;
        const bx = xOf(st);
        const bw = Math.max(1.5, xOf(ed) - bx);
        svgParts.push(`<rect x="${bx}" y="${y + 4}" width="${bw}" height="${rowH - 11}" fill="rgba(148,163,184,0.12)" stroke="#64748b" stroke-dasharray="3 2" stroke-width="1" rx="2"/>`);
      });
    });

    // 换款换型斜纹块
    sol.changeover_events.forEach((c) => {
      const mIdx = machines.findIndex((m) => m.machine_id === c.machine_id);
      if (mIdx < 0) return;
      const y = topPad + mIdx * rowH;
      const bx = xOf(c.start_time);
      const bw = Math.max(3, xOf(c.end_time) - bx);
      const tip = encodeURIComponent(`换款换型 M${c.machine_id}<br/>${c.from_style} → ${c.to_style}<br/>时段：${c.start_time} – ${c.end_time} (耗时 ${c.duration})`);
      svgParts.push(`<rect class="gantt-op-rect" data-tip="${tip}" x="${bx}" y="${y + 3}" width="${bw}" height="${rowH - 9}" fill="url(#coHatch)" stroke="#fbbf24" stroke-width="1.2" rx="2"/>`);
    });

    // 机台工序色块
    sol.op_events.forEach((e) => {
      const mIdx = machines.findIndex((m) => m.machine_id === e.machine_id);
      if (mIdx < 0) return;
      const y = topPad + mIdx * rowH;
      const bx = xOf(e.start_time);
      const bw = Math.max(3, xOf(e.end_time) - bx);
      const fill = getOrderColor(e.job_id);
      const stroke = e.is_critical ? "#ef4444" : "#0b111a";
      const sw = e.is_critical ? 2.1 : 0.8;
      const tip = encodeURIComponent(
        `<strong>${e.order_code} · O${e.job_id},${e.op_index}</strong>（${e.stage_name}）<br/>` +
        `机台：M${e.machine_id} ｜ 搬运：${e.agv_id === 0 ? "同机免运(AGV0)" : "AGV" + e.agv_id}<br/>` +
        `到达：${e.arrive_time} ｜ 开工：${e.start_time} ｜ 完工：${e.end_time}<br/>` +
        `加工能耗：${e.processing_energy}${e.is_critical ? '<br/><span style="color:#f87171">★ 关键路径工序</span>' : ""}`
      );
      svgParts.push(`<rect class="gantt-op-rect" data-tip="${tip}" x="${bx}" y="${y + 2}" width="${bw}" height="${rowH - 7}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}" rx="3"/>`);
      if (bw >= 30) {
        svgParts.push(`<text x="${bx + bw / 2}" y="${y + 17}" text-anchor="middle" fill="#ffffff" font-size="10" font-weight="700" pointer-events="none">J${e.job_id}-${e.op_index}</text>`);
      }
    });

    // 机台与 AGV 分隔线
    const sepY = topPad + mHeight + gapBetween / 2;
    svgParts.push(`<line x1="${leftPad}" y1="${sepY}" x2="${totalW - rightPad}" y2="${sepY}" stroke="#324763" stroke-width="1.2"/>`);

    // AGV 泳道与搬运段
    agvs.forEach((a, idx) => {
      const y = agvStartY + idx * rowH;
      svgParts.push(`<rect x="${leftPad}" y="${y}" width="${plotW}" height="${rowH - 3}" fill="rgba(14,165,233,0.05)" rx="3"/>`);
      svgParts.push(`<text x="${leftPad - 10}" y="${y + 18}" text-anchor="end" fill="#38bdf8" font-size="11.5" font-weight="700">${a.name}</text>`);
    });

    sol.agv_events.forEach((g) => {
      const aIdx = agvs.findIndex((a) => a.agv_id === g.agv_id);
      if (aIdx < 0) return;
      const y = agvStartY + aIdx * rowH;
      const bx = xOf(g.start_time);
      const bw = Math.max(2.5, xOf(g.end_time) - bx);
      const isLoad = g.leg_type === "loaded";
      const fill = isLoad ? "#0ea5e9" : "rgba(148,163,184,0.22)";
      const stroke = isLoad ? "#e0f2fe" : "#94a3b8";
      const dash = isLoad ? "" : 'stroke-dasharray="3 2"';
      const tip = encodeURIComponent(
        `<strong>AGV${g.agv_id}（${isLoad ? "重载搬运" : "空驶取料"}）</strong><br/>` +
        `路径：${locLabel(g.from_loc)} → ${locLabel(g.to_loc)}<br/>` +
        `服务工序：O${g.job_id},${g.op_index}<br/>` +
        `时段：${g.start_time} – ${g.end_time} (耗时 ${g.duration})`
      );
      svgParts.push(`<rect class="gantt-op-rect" data-tip="${tip}" x="${bx}" y="${y + 4}" width="${bw}" height="${rowH - 11}" fill="${fill}" stroke="${stroke}" ${dash} stroke-width="1" rx="2"/>`);
    });

    // 当前时刻垂直扫描线
    const curX = xOf(state.simTime);
    svgParts.push(`<line id="ganttNowLine" x1="${curX}" y1="${topPad - 10}" x2="${curX}" y2="${totalH - bottomPad}" stroke="#ef4444" stroke-width="2"/>`);
    svgParts.push(`<text id="ganttNowLabel" x="${curX + 5}" y="${topPad - 10}" fill="#f87171" font-size="11" font-weight="700" font-family="monospace">t=${fmtNum(state.simTime, 1)}</text>`);
    svgParts.push(`</svg>`);

    container.innerHTML = svgParts.join("");
    bindTooltips(container);
  }

  /* ==================== 视图 2：管理端分析视图 ==================== */
  function renderManagementView() {
    const inst = currentInstance();
    const sol = currentSolution();
    if (!inst || !sol) return;

    const sols = inst.solutions || [];
    const fastest = sols[0] || sol;
    const greenest = sols[sols.length - 1] || sol;

    // 1) KPI 卡
    $("mgCmax").textContent = fmtNum(sol.cmax, 1);
    const cDiff = sol.cmax - fastest.cmax;
    $("mgCmaxDelta").textContent =
      cDiff <= 0.05 ? "当前已是前沿最快交期解" : `较最快解多耗时 +${fmtNum(cDiff, 1)}（换取能耗下降）`;

    $("mgTecCost").textContent = `${fmtNum(sol.tec, 1)} / ¥${fmtNum(sol.estimated_cost_rmb, 2)}`;
    $("mgKwhSub").textContent = `折合工业用电 ${fmtNum(sol.estimated_kwh, 2)} kWh`;

    $("mgOee").textContent = `${fmtNum(sol.avg_machine_utilization_pct, 1)}%`;
    $("mgOeeSub").textContent = `总空转 ${fmtNum(sol.total_idle_time, 1)} · 总换型 ${fmtNum(sol.total_changeover_time, 1)}`;

    const okOrders = sol.order_stats.filter((o) => o.on_time).length;
    $("mgOnTime").textContent = `${fmtNum(sol.on_time_rate_pct, 1)}%`;
    $("mgOnTimeSub").textContent = `${okOrders} / ${sol.order_stats.length} 笔纺织订单按期交付`;

    const bn = sol.machine_stats.find((m) => m.is_bottleneck);
    $("mgBottleneck").textContent = bn ? `M${bn.machine_id} (${bn.utilization_pct}%)` : "--";
    $("mgBottleneckSub").textContent = `关键路径共 ${(sol.critical_ops || []).length} 道工序`;
    $("mgActivePlanBadge").textContent = `当前方案：${sol.plan_label}`;

    // 2) Pareto 交互决策图
    renderParetoChart(inst, sol);
    if (sols.length > 1) {
      const dtPct = ((greenest.cmax - fastest.cmax) / Math.max(1e-6, fastest.cmax)) * 100;
      const dePct = ((fastest.tec - greenest.tec) / Math.max(1e-6, fastest.tec)) * 100;
      const saveRmb = fastest.estimated_cost_rmb - greenest.estimated_cost_rmb;
      $("mgTradeoffNote").textContent =
        `决策权衡摘要：在 ${state.instanceName} 前沿上，从“极速交期”切换至“极限节能”方案，仅放宽工期 +${fmtNum(dtPct, 1)}%（${fmtNum(fastest.cmax, 1)}→${fmtNum(greenest.cmax, 1)}），即可削减总能耗 ${fmtNum(dePct, 1)}%（单批省电费 ¥${fmtNum(saveRmb, 2)}）。`;
    } else {
      $("mgTradeoffNote").textContent = `当前算例收敛为单一主导非支配最优解（Cmax=${fmtNum(sol.cmax, 1)}, TEC=${fmtNum(sol.tec, 1)}）。`;
    }

    // 3) 能耗结构与电费拆解
    renderEnergyBreakdown(sol);

    // 4) 订单级明细表
    $("mgOrderCountBadge").textContent = `${sol.order_stats.length} 笔订单`;
    const oTbody = $("mgOrderTbody");
    oTbody.innerHTML = "";
    sol.order_stats.forEach((o) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td><strong>${o.order_code}</strong></td>
        <td>${o.fabric_name} <span style="color:var(--text-muted)">(${o.style_code})</span></td>
        <td>${o.batch_meters}</td>
        <td>${fmtNum(o.due_date, 1)}</td>
        <td>${fmtNum(o.start_time, 1)} → <strong>${fmtNum(o.completion_time, 1)}</strong></td>
        <td>${fmtNum(o.processing_time, 1)}</td>
        <td>${fmtNum(o.wait_and_transit_time, 1)}</td>
        <td>${fmtNum(o.processing_energy, 1)}</td>
        <td>${o.on_time ? '<span class="tag-ok">准时交付</span>' : '<span class="tag-late">延期预警</span>'}</td>
      `;
      oTbody.appendChild(tr);
    });

    // 5) 多算法对比与统计检验表
    renderAlgoTable(inst);

    // 6) 汇报级 300 DPI 图库
    renderFigureGallery();
  }

  function renderParetoChart(inst, activeSol) {
    const container = $("mgParetoContainer");
    const fronts = inst.pareto_fronts_by_algo || {};
    const allPts = [];
    Object.values(fronts).forEach((pts) => pts.forEach((p) => allPts.push(p)));
    if (!allPts.length) {
      container.innerHTML = `<div style="padding:24px;color:var(--text-muted)">暂无前沿散点数据</div>`;
      return;
    }

    const minX = Math.min(...allPts.map((p) => p[0]));
    const maxX = Math.max(...allPts.map((p) => p[0]));
    const minY = Math.min(...allPts.map((p) => p[1]));
    const maxY = Math.max(...allPts.map((p) => p[1]));
    const padX = Math.max(1, (maxX - minX) * 0.12);
    const padY = Math.max(1, (maxY - minY) * 0.14);
    const x0 = minX - padX, x1 = maxX + padX;
    const y0 = minY - padY, y1 = maxY + padY;

    const W = 540, H = 270;
    const ml = 62, mr = 20, mt = 24, mb = 40;
    const pw = W - ml - mr, ph = H - mt - mb;
    const sx = (v) => ml + ((v - x0) / Math.max(1e-6, x1 - x0)) * pw;
    const sy = (v) => mt + ph - ((v - y0) / Math.max(1e-6, y1 - y0)) * ph;

    const parts = [`<svg viewBox="0 0 ${W} ${H}" width="100%" height="270" xmlns="http://www.w3.org/2000/svg">`];

    // 网格与坐标轴
    for (let i = 0; i <= 4; i++) {
      const gx = x0 + ((x1 - x0) * i) / 4;
      const gy = y0 + ((y1 - y0) * i) / 4;
      const px = sx(gx), py = sy(gy);
      parts.push(`<line x1="${ml}" y1="${py}" x2="${W - mr}" y2="${py}" stroke="#e2e8f0" stroke-width="1"/>`);
      parts.push(`<line x1="${px}" y1="${mt}" x2="${px}" y2="${H - mb}" stroke="#f1f5f9" stroke-width="1"/>`);
      parts.push(`<text x="${ml - 8}" y="${py + 4}" text-anchor="end" fill="#64748b" font-size="10" font-family="monospace">${fmtNum(gy, 0)}</text>`);
      parts.push(`<text x="${px}" y="${H - mb + 15}" text-anchor="middle" fill="#64748b" font-size="10" font-family="monospace">${fmtNum(gx, 0)}</text>`);
    }
    parts.push(`<line x1="${ml}" y1="${H - mb}" x2="${W - mr}" y2="${H - mb}" stroke="#94a3b8" stroke-width="1.2"/>`);
    parts.push(`<line x1="${ml}" y1="${mt}" x2="${ml}" y2="${H - mb}" stroke="#94a3b8" stroke-width="1.2"/>`);
    parts.push(`<text x="${ml + pw / 2}" y="${H - 6}" text-anchor="middle" fill="#475569" font-size="11" font-weight="600">最大完工时间 Makespan (Cmax) ↓</text>`);
    parts.push(`<text x="16" y="${mt + ph / 2}" text-anchor="middle" fill="#475569" font-size="11" font-weight="600" transform="rotate(-90 16 ${mt + ph / 2})">总能耗 TEC ↓</text>`);

    // 绘制各算法前沿折线与散点
    let legX = ml + 6;
    Object.entries(fronts).forEach(([algo, pts]) => {
      if (!pts.length) return;
      const st = ALGO_STYLES[algo] || { color: "#64748b", dash: "", r: 3.5 };
      const sorted = [...pts].sort((a, b) => a[0] - b[0]);
      const poly = sorted.map((p) => `${sx(p[0]).toFixed(1)},${sy(p[1]).toFixed(1)}`).join(" ");
      parts.push(`<polyline points="${poly}" fill="none" stroke="${st.color}" stroke-width="${algo === "ILMPEA" ? 2.2 : 1.5}" ${st.dash ? `stroke-dasharray="${st.dash}"` : ""} opacity="0.85"/>`);
      sorted.forEach((p) => {
        parts.push(`<circle cx="${sx(p[0])}" cy="${sy(p[1])}" r="${st.r}" fill="${st.color}" opacity="0.82"/>`);
      });

      // 顶部紧凑图例
      parts.push(`<circle cx="${legX}" cy="11" r="4" fill="${st.color}"/>`);
      parts.push(`<text x="${legX + 7}" y="15" fill="#334155" font-size="10.5" font-weight="600">${algo}</text>`);
      legX += algo.length * 7.2 + 24;
    });

    // 绘制可点击的 ILMPEA 代表 Pareto 解（决策按钮圆环）
    (inst.solutions || []).forEach((sol, idx) => {
      const cx = sx(sol.cmax), cy = sy(sol.tec);
      const isAct = idx === state.solutionIndex;
      const tip = encodeURIComponent(`点击切换：<strong>${sol.plan_label}</strong><br/>Cmax = ${sol.cmax} ｜ TEC = ${sol.tec}<br/>预估电费：¥${sol.estimated_cost_rmb}`);
      if (isAct) {
        parts.push(`<circle cx="${cx}" cy="${cy}" r="12" fill="rgba(15,118,110,0.18)" stroke="#0f766e" stroke-width="2"/>`);
      }
      parts.push(`<circle class="pareto-pick gantt-op-rect" data-sol-idx="${idx}" data-tip="${tip}" cx="${cx}" cy="${cy}" r="${isAct ? 7 : 5.5}" fill="${isAct ? "#0f766e" : "#ffffff"}" stroke="#0f766e" stroke-width="2.5"/>`);
    });

    parts.push(`</svg>`);
    container.innerHTML = parts.join("");
    bindTooltips(container);

    container.querySelectorAll(".pareto-pick").forEach((el) => {
      el.addEventListener("click", () => {
        state.solutionIndex = Number(el.dataset.solIdx);
        stopPlayback();
        onInstanceOrSolutionChanged(false);
      });
    });
  }

  function renderEnergyBreakdown(sol) {
    const items = [
      { key: "PE", label: "机台有效加工能耗 (PE)", val: sol.pe, pct: sol.pe_pct, color: "#0f766e" },
      { key: "IE", label: "机台待机/空转能耗 (IE)", val: sol.ie, pct: sol.ie_pct, color: "#f59e0b" },
      { key: "TE", label: "AGV 搬运与空驶能耗 (TE)", val: sol.te, pct: sol.te_pct, color: "#0284c7" }
    ];

    // SVG 环形图
    const R = 64, C = 2 * Math.PI * R;
    let offset = 0;
    const rings = items.map((it) => {
      const len = (Math.max(0, it.pct) / 100) * C;
      const seg = `<circle cx="88" cy="88" r="${R}" fill="none" stroke="${it.color}" stroke-width="22" stroke-dasharray="${len.toFixed(2)} ${(C - len).toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 88 88)"/>`;
      offset += len;
      return seg;
    }).join("");

    $("mgEnergyDonut").innerHTML = `
      <svg viewBox="0 0 176 176" width="176" height="176">
        <circle cx="88" cy="88" r="${R}" fill="none" stroke="#e2e8f0" stroke-width="22"/>
        ${rings}
        <text x="88" y="83" text-anchor="middle" fill="#0f172a" font-size="16" font-weight="800" font-family="monospace">¥${fmtNum(sol.estimated_cost_rmb, 1)}</text>
        <text x="88" y="101" text-anchor="middle" fill="#64748b" font-size="11">总能耗 ${fmtNum(sol.tec, 0)}</text>
      </svg>
    `;

    const tbl = $("mgEnergyTable");
    tbl.innerHTML = "";
    items.forEach((it) => {
      const rmb = (sol.estimated_cost_rmb * it.pct) / 100;
      const div = document.createElement("div");
      div.className = "e-row";
      div.innerHTML = `
        <div class="e-row-top">
          <span><i class="sw" style="background:${it.color};margin-right:6px;"></i>${it.label}</span>
          <span>${fmtNum(it.pct, 1)}%</span>
        </div>
        <div class="e-bar-bg"><div class="e-bar-fill" style="width:${it.pct}%;background:${it.color}"></div></div>
        <div class="e-row-sub">
          <span>能耗值：${fmtNum(it.val, 2)}</span>
          <span>折合电费：¥${fmtNum(rmb, 2)}</span>
        </div>
      `;
      tbl.appendChild(div);
    });

    const ieRmb = (sol.estimated_cost_rmb * sol.ie_pct) / 100;
    $("mgEnergyInsight").textContent =
      `节能诊断：当前方案中机台待机空转（IE）占总能耗 ${fmtNum(sol.ie_pct, 1)}%（折合无效待机电费 ¥${fmtNum(ieRmb, 2)}），AGV 物流搬运（TE）占 ${fmtNum(sol.te_pct, 1)}%。ILMPEA 通过“完工即停机 + 低空载功耗机器优先 + 同机免 AGV 搬运”机制显著压缩非生产性耗电。`;
  }

  function renderAlgoTable(inst) {
    const globalMeans = state.data.mean_metrics || {};
    const algos = Object.keys(globalMeans).length
      ? Object.keys(globalMeans)
      : ["NSGA-II", "MPEA", "MPEA-S", "ILMPEA"];
    const statsHv = (state.data.statistical_tests && state.data.statistical_tests.HV) || {};
    const pAnova = statsHv.anova_p;
    const pairedP = statsHv.paired_ttest_p || {};

    $("mgBenchMeta").textContent =
      `对比 ${state.data.instance_names.length} 个算例 × ${state.data.runs_per_instance} 次独立运行均值（preset=${state.data.preset}）`;
    $("mgAnovaBadge").textContent =
      pAnova !== undefined ? `HV ANOVA p=${Number(pAnova).toExponential(2)}` : "ANOVA --";

    const tbody = $("mgAlgoTbody");
    tbody.innerHTML = "";
    algos.forEach((a) => {
      const m = (inst.metrics && inst.metrics[a]) || {};
      const gm = globalMeans[a] || {};
      const pairKey = `ILMPEA vs ${a}`;
      const rawP = pairedP[pairKey] !== undefined ? pairedP[pairKey] : pairedP[a];
      const pVal = a === "ILMPEA" ? "基准(主算法)" : (rawP !== undefined ? `p=${Number(rawP).toExponential(2)}` : "--");
      const tr = document.createElement("tr");
      if (a === "ILMPEA") tr.className = "row-highlight";
      tr.innerHTML = `
        <td>${a === "ILMPEA" ? "★ ILMPEA (本文)" : a}</td>
        <td>${m.GD !== undefined ? Number(m.GD).toExponential(2) : "--"}</td>
        <td>${m.IGD !== undefined ? Number(m.IGD).toExponential(2) : "--"}</td>
        <td><strong>${fmtNum(m.HV, 4)}</strong></td>
        <td><strong>${fmtNum(gm.HV, 4)}</strong></td>
        <td>${pVal}</td>
      `;
      tbody.appendChild(tr);
    });
  }

  function renderFigureGallery() {
    const allFigs = state.data.figures || [];
    // 优先展示当前算例相关图 + 全局 ANOVA 箱线图
    const matched = allFigs.filter(
      (f) => f.name.includes(state.instanceName) || f.name.includes("anova")
    );
    const list = matched.length ? matched : allFigs.slice(0, 8);
    $("mgFigCountBadge").textContent = `${list.length} / ${allFigs.length} 张图`;

    const grid = $("mgFigureGrid");
    grid.innerHTML = "";
    list.forEach((f) => {
      const card = document.createElement("div");
      card.className = "fig-card";
      card.innerHTML = `
        <img src="${f.png_url}" alt="${f.name}" loading="lazy" />
        <div class="fig-caption" title="${f.name}">${f.name}</div>
      `;
      card.addEventListener("click", () => {
        $("lightboxTitle").textContent = `${f.name}（300 DPI 高清原图）`;
        $("lightboxImg").src = f.png_url;
        const svgLink = $("lightboxSvgLink");
        if (f.svg_url) {
          svgLink.href = f.svg_url;
          svgLink.classList.remove("hidden");
        } else {
          svgLink.classList.add("hidden");
        }
        $("lightboxModal").classList.remove("hidden");
      });
      grid.appendChild(card);
    });
  }

  /* ==================== 悬浮 Tooltip ==================== */
  function bindTooltips(root) {
    const tipEl = $("ganttTooltip");
    root.querySelectorAll("[data-tip]").forEach((el) => {
      el.addEventListener("mouseenter", (e) => {
        tipEl.innerHTML = decodeURIComponent(el.dataset.tip);
        tipEl.classList.remove("hidden");
        moveTooltip(e);
      });
      el.addEventListener("mousemove", moveTooltip);
      el.addEventListener("mouseleave", () => tipEl.classList.add("hidden"));
    });
  }

  function moveTooltip(e) {
    const tipEl = $("ganttTooltip");
    const x = Math.min(window.innerWidth - 310, e.clientX + 14);
    const y = Math.min(window.innerHeight - 130, e.clientY + 14);
    tipEl.style.left = `${Math.max(8, x)}px`;
    tipEl.style.top = `${Math.max(8, y)}px`;
  }

  document.addEventListener("DOMContentLoaded", init);
})();

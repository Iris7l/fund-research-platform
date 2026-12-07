/* 数据研究平台 · 统一前端交互与 ECharts Studio 可视化引擎 */

const APP = {
  activeView: "boards",
  activeBoardKey: "global-funds", // 'ltc' | 'global-funds' | 'cn-funds' | 'am' | 'holdings-13f' | 'custom:<board_id>'
  ltcCache: null,
  ltcSelectedInst: null,
  gfundsCache: null,
  gfundSelection: null,
  cnPeriodSelection: null,
  cnAggSelection: null,
  chartLibraryTerm: "",
  resourceSearchTerm: "",
  cnFundsCache: null,
  amAllPanelCache: null,
  h13fCache: null,
  h13fSelectedTicker: null,

  // BI Studio & Custom Boards state
  biDatasets: [],
  biSavedCharts: [],
  customBoards: [],
  editingChartId: null,
  biSeriesRows: [],
  biFilterRows: [],
  biPreviewRowsFlat: [],
  echartInstances: new Map(),
  pendingStudioDataset: null,

  // Collection state
  colOverview: null,
  lastCollectedDatasetId: "v_p4_published",
  lastCollectedDatasetName: "",

  // Resources & Governance state
  resourcesCache: null,
  governanceCache: null,
  dwDomainsLoaded: false,
  activeDWTable: "",

  // Query & Settings state
  lastExportRows: [],
  lastMarkdown: "",
  queryBusy: false,
  configBusy: false,
  settingsInitialized: false,
};

const VIEW_TITLES = {
  boards: "研究看板",
  collect: "智能数据采集",
  studio: "自建图表",
  query: "智能问数",
  resources: "数据资源中心",
  governance: "数据治理中心",
};

const THEMATIC_BOARD_NAMES = {
  ltc: "境内外中长期资金",
  "global-funds": "全球基金市场",
  "cn-funds": "中国基金市场",
  am: "全球资管机构经营",
  "holdings-13f": "美股机构重仓",
};

const GROUP_LABELS_CN = {
  TRADITIONAL_AM: "传统纯资管",
  ALTERNATIVE_AM: "另类资管",
  ALTERNATIVE_INSURANCE_AM: "另类+退休保险",
  CUSTODY_BANK: "托管银行兼资管",
};

const PALETTE = ["#183661", "#285b91", "#1b6e56", "#b07d2b", "#5c7696", "#8c4a32", "#3b8ea5", "#6d597a"];

function esc(v) {
  if (v === null || v === undefined || v === "") return "—";
  return String(v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function fmtNum(v, digits = 1, showSign = false) {
  if (v === null || v === undefined || v === "" || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  const absStr = Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  if (n < 0) return `<span class="val-neg">-${absStr}</span>`;
  if (showSign && n > 0) return `<span class="val-pos">+${absStr}</span>`;
  return absStr;
}

function exportRowsToCSV(rows, filename) {
  if (!rows || !rows.length) return;
  const cols = Object.keys(rows[0]);
  const csv = [
    cols.join(","),
    ...rows.map((r) => cols.map((c) => `"${String(r[c] ?? "").replace(/"/g, '""')}"`).join(",")),
  ].join("\n");
  const blob = new Blob(["\uFEFF" + csv], { type: "text/csv;charset=utf-8;" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
}

async function fetchJSON(url, options = {}, timeout = 45000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  try {
    const r = await fetch(url, { ...options, signal: controller.signal });
    let data;
    try {
      data = await r.json();
    } catch (_) {
      throw new Error(`服务响应解析异常 (HTTP ${r.status})`);
    }
    if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : `请求异常 HTTP ${r.status}`);
    return data;
  } catch (err) {
    if (err.name === "AbortError") throw new Error("请求等待超时，请稍后重试");
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

/* =========================================================================
   全局悬浮图表提示卡 & SVG 放大查看
   ========================================================================= */
function showTooltip(evt, title, lines, hint = "") {
  const box = document.getElementById("chart-tooltip");
  if (!box) return;
  const rowsHtml = lines
    .map(([k, v]) => `<div class="tt-line"><span>${esc(k)}</span><span class="tt-val">${esc(v)}</span></div>`)
    .join("");
  box.innerHTML = `<div class="tt-title">${esc(title)}</div>${rowsHtml}${hint ? `<div class="tt-hint">${esc(hint)}</div>` : ""}`;
  box.style.display = "block";
  positionTooltip(evt);
}

function positionTooltip(evt) {
  const box = document.getElementById("chart-tooltip");
  if (!box || box.style.display === "none") return;
  const pad = 14;
  let x = evt.clientX + pad;
  let y = evt.clientY + pad;
  const rect = box.getBoundingClientRect();
  if (x + rect.width > window.innerWidth - 12) x = evt.clientX - rect.width - pad;
  if (y + rect.height > window.innerHeight - 12) y = evt.clientY - rect.height - pad;
  box.style.left = `${Math.max(8, x)}px`;
  box.style.top = `${Math.max(8, y)}px`;
}

function hideTooltip() {
  const box = document.getElementById("chart-tooltip");
  if (box) box.style.display = "none";
}

let activeChartZoom = null;

function bindInteractiveSVG(container) {
  if (!container) return;
  if (activeChartZoom?.node === container) {
    const card = activeChartZoom.trigger.closest(".chart-box");
    document.getElementById("chart-zoom-title").textContent = card?.querySelector(".chart-title")?.textContent || "图表";
    fitZoomLabels();
  }
  container.querySelectorAll("[data-tt]").forEach((el) => {
    el.addEventListener("mouseenter", (e) => {
      try {
        const payload = JSON.parse(el.getAttribute("data-tt"));
        showTooltip(e, payload.t, payload.r || [], payload.h || "");
      } catch (_) {}
    });
    el.addEventListener("mousemove", positionTooltip);
    el.addEventListener("mouseleave", hideTooltip);
  });
}

function renderAutoTable(rows) {
  if (!rows || !rows.length) {
    return `<div style="padding:14px 16px; color:var(--ink-muted);">暂无匹配记录。</div>`;
  }
  const cols = Object.keys(rows[0]);
  const isNumCol = (c) => rows.some((r) => typeof r[c] === "number");
  const thead = `<thead><tr>${cols.map((c) => `<th class="${isNumCol(c) ? "num" : ""}">${esc(c)}</th>`).join("")}</tr></thead>`;
  const tbody = `<tbody>${rows
    .map(
      (r) =>
        `<tr>${cols
          .map((c) => {
            const val = r[c];
            if (typeof val === "number") {
              const isYear = (c.includes("年") || c === "year") && val >= 1990 && val <= 2100;
              const isIntCol = c.includes("数") || c.includes("排名") || c.includes("序号") || c.includes("版本");
              if (isYear || (isIntCol && Number.isInteger(val))) return `<td class="num">${val}</td>`;
              const dec = Number.isInteger(val) && Math.abs(val) > 100 ? 0 : 2;
              const showSign = c.includes("增") || c.includes("流") || c.includes("变动");
              return `<td class="num">${fmtNum(val, dec, showSign)}</td>`;
            }
            const s = String(val ?? "");
            if (c==="shares_source" && /^DOC_SZSE_[0-9a-f]{24}$/.test(String(r.shares_doc||""))) {
              return `<td><a href="/api/collection/szse-original/${encodeURIComponent(r.shares_doc)}" target="_blank" rel="noopener" style="color:var(--steel-accent);">查看原文</a></td>`;
            }
            if (s.startsWith("http")) {
              return `<td><a href="${esc(s)}" target="_blank" rel="noopener" style="color:var(--steel-accent);">查看原文</a></td>`;
            }
            return `<td class="${s.length > 34 ? "wrap-cell" : ""}">${esc(val)}</td>`;
          })
          .join("")}</tr>`
    )
    .join("")}</tbody>`;
  return `<table class="fin-table">${thead}${tbody}</table>`;
}

/* =========================================================================
   ECharts 统一渲染器（直接移植自 investment-platform/web/bi.js，SVG 矢量渲染）
   ========================================================================= */
const chartSizeObserver = new ResizeObserver(entries => {
  for (const {target,contentRect} of entries) {
    const inst=APP.echartInstances.get(target);
    if (inst && !inst.isDisposed() && contentRect.width>0 && contentRect.height>0 && (Math.abs(inst.getWidth()-contentRect.width)>1 || Math.abs(inst.getHeight()-contentRect.height)>1)) inst.resize();
  }
});
function cleanupDetachedCharts(){
  for(const [node,inst] of APP.echartInstances){
    if(!node.isConnected || inst.isDisposed()){
      chartSizeObserver.unobserve(node);if(!inst.isDisposed())inst.dispose();APP.echartInstances.delete(node);
    }
  }
}
function getOrInitEChart(domNode) {
  cleanupDetachedCharts();
  if (!window.echarts || !domNode) return null;
  let inst = echarts.getInstanceByDom(domNode);
  if (!inst) {
    inst = echarts.init(domNode, null, { renderer: "svg" });
    APP.echartInstances.set(domNode, inst);
    chartSizeObserver.observe(domNode);
  }
  return inst;
}

function renderEChartFromPayload(host, spec, payload) {
  const b = spec.binding || spec;
  const rows = payload.rows || [];
  const fieldsMap = Object.fromEntries((payload.fields || []).map((f) => [f.key, f]));

  if (!rows.length) {
    const prev = echarts.getInstanceByDom?.(host);
    if (prev) prev.dispose();
    host.innerHTML = `<div style="display:flex; align-items:center; justify-content:center; height:100%; color:var(--ink-muted); font-size:14.5px;">当前筛选条件下无匹配数据点</div>`;
    return;
  }

  if (b.kind === "table") {
    const prev = echarts.getInstanceByDom?.(host);
    if (prev) prev.dispose();
    const flat = rows.map((r) => ({
      维度: r.x,
      ...(r.group ? { 分组: r.group } : {}),
      指标: fieldsMap[r.metric]?.label || r.metric,
      数值: r.value,
      单位: fieldsMap[r.metric]?.unit || "",
    }));
    host.style.height = "auto";
    host.innerHTML = `<div class="table-container" style="max-height:330px; overflow:auto;">${renderAutoTable(flat)}</div>`;
    return;
  }

  host.style.height = host.classList.contains("echart-board-host") ? "270px" : "360px";
  const chart = getOrInitEChart(host);
  if (!chart) return;

  const xs = [...new Set(rows.map((r) => String(r.x)))];

  if (b.kind === "pie") {
    const pieData = xs.map((x, idx) => ({
      name: x,
      value: rows.filter((r) => String(r.x) === x).reduce((acc, item) => acc + Number(item.value || 0), 0),
      itemStyle: { color: PALETTE[idx % PALETTE.length] },
    }));
    chart.setOption(
      {
        animationDuration: 260,
        tooltip: { trigger: "item", formatter: "{b}: {c} ({d}%)" },
        legend: { type: "scroll", bottom: 0, textStyle: { color: "#425064", fontSize: 12 } },
        series: [
          {
            type: "pie",
            radius: ["40%", "68%"],
            center: ["50%", "45%"],
            label: { formatter: "{b}\n{d}%", fontSize: 11.5, color: "#141d29" },
            data: pieData,
          },
        ],
      },
      true
    );
    return;
  }

  const seriesCfg = b.series_config || [];
  const customKeys = payload.use_custom_series && seriesCfg.length && !b.group
    ? seriesCfg.map((_, i) => `series_${i}`)
    : [];
  const rawKeys = customKeys.length
    ? customKeys.map((k) => `::${k}`)
    : [...new Set(rows.map((r) => `${r.group || ""}::${r.metric}`))];

  let hasRightAxis = false;
  let leftUnit = "";
  let rightUnit = "";

  const echartSeries = rawKeys.map((rk, idx) => {
    const [grp, mKey] = rk.split("::");
    const sc = customKeys.length ? seriesCfg[idx] : (seriesCfg.find((s) => s.field === mKey) || null);
    const fMeta = fieldsMap[mKey] || {};
    const sName = sc?.label || [grp, fMeta.label || mKey].filter(Boolean).join(" · ");
    const valMap = new Map(
      rows.filter((r) => (r.group || "") === grp && r.metric === mKey).map((r) => [String(r.x), r.value])
    );

    const axisSide = sc?.axis === "right" ? 1 : 0;
    if (axisSide === 1) {
      hasRightAxis = true;
      if (!rightUnit && fMeta.unit) rightUnit = fMeta.unit;
    } else if (!leftUnit && fMeta.unit) {
      leftUnit = fMeta.unit;
    }

    let sType = "bar";
    if (b.kind === "line" || b.kind === "area") sType = "line";
    else if (b.kind === "combo") sType = sc?.mark ? (sc.mark === "line" ? "line" : "bar") : (idx === 0 ? "bar" : "line");
    else if (sc?.mark === "line" && b.kind !== "horizontal" && b.kind !== "stack") sType = "line";

    const color = sc?.color || PALETTE[idx % PALETTE.length];
    return {
      name: sName,
      type: sType,
      yAxisIndex: b.kind === "horizontal" ? 0 : axisSide,
      smooth: b.kind === "line" || b.kind === "area" || sType === "line",
      stack: b.kind === "stack" ? "total" : undefined,
      barMaxWidth: 34,
      areaStyle: b.kind === "area" ? { opacity: 0.14 } : undefined,
      itemStyle: { color },
      lineStyle: { width: 2.3, color },
      data: xs.map((x) => (valMap.has(x) ? valMap.get(x) : null)),
    };
  });

  const isHoriz = b.kind === "horizontal";
  const showLegend = echartSeries.length > 1;
  const hasTopUnit = !isHoriz && Boolean(leftUnit || (hasRightAxis && rightUnit));
  const catAxis = {
    type: "category",
    data: xs,
    axisLabel: {
      color: "#425064",
      fontSize: 11.5,
      interval: xs.length > 14 ? "auto" : 0,
      rotate: !isHoriz && xs.some((s) => s.length > 7) ? 24 : 0,
    },
    axisLine: { lineStyle: { color: "#c5cedb" } },
  };
  const leftValAxis = {
    type: "value",
    name: leftUnit,
    ...(!isHoriz && showLegend ? { nameGap: 9 } : {}),
    nameTextStyle: { color: "#6e7b8f", fontSize: 11.5 },
    axisLabel: { color: "#425064", fontSize: 11.5 },
    splitLine: { lineStyle: { color: "#eef2f7" } },
  };
  const rightValAxis = {
    type: "value",
    name: rightUnit,
    ...(showLegend ? { nameGap: 9 } : {}),
    nameTextStyle: { color: "#6e7b8f", fontSize: 11.5 },
    axisLabel: { color: "#425064", fontSize: 11.5 },
    splitLine: { show: false },
  };

  chart.setOption(
    {
      animationDuration: 260,
      grid: { left: isHoriz ? 135 : 56, right: hasRightAxis && !isHoriz ? 58 : 24, top: showLegend && hasTopUnit ? 55 : 38, bottom: !isHoriz && xs.some((s) => s.length > 7) ? 58 : 38 },
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
      legend: { show: showLegend, top: 2, type: "scroll", textStyle: { color: "#425064", fontSize: 12 } },
      xAxis: isHoriz ? leftValAxis : catAxis,
      yAxis: isHoriz ? { ...catAxis, inverse: true } : (hasRightAxis ? [leftValAxis, rightValAxis] : leftValAxis),
      series: echartSeries,
    },
    true
  );
}

window.addEventListener("resize", () => {
  APP.echartInstances.forEach((inst, node) => {
    if (node.isConnected && node.clientWidth && !inst.isDisposed()) inst.resize();
  });
});

/* =========================================================================
   01 研究看板：统一管理五大专题看板 + 自选看板 + 扩展图表挂载
   ========================================================================= */
async function ensureBoardsLoaded() {
  const res = await fetchJSON("/api/bi/datasets");
  APP.biDatasets = res.datasets || [];
  APP.biSavedCharts = res.charts || [];
  APP.customBoards = res.boards || [];
  renderCustomBoardSelectors();
}

function renderCustomBoardSelectors() {
  const nonAddonBoards = APP.customBoards.filter((b) => !b.board_id.startsWith("addon-"));
  const topSel = document.getElementById("custom-board-select");
  if (topSel) {
    const isCustomActive = APP.activeBoardKey.startsWith("custom:");
    const activeCid = isCustomActive ? APP.activeBoardKey.slice(7) : "";
    topSel.innerHTML =
      `<option value="">选择自建看板</option>` +
      nonAddonBoards
        .map(
          (b) =>
            `<option value="${esc(b.board_id)}" ${b.board_id === activeCid ? "selected" : ""}>${esc(b.title)}</option>`
        )
        .join("");
  }


}

window.switchBoard = async function (boardKey) {
  closeChartZoom();
  APP.activeBoardKey = boardKey;
  document.getElementById("btn-go-build-chart").classList.toggle("btn-navy",boardKey==="library");
  const isCustom = boardKey.startsWith("custom:");

  document.querySelectorAll(".board-tab-btn").forEach((btn) => {
    btn.classList.toggle("active", !isCustom && btn.dataset.board === boardKey);
  });
  document.getElementById("btn-rename-board").style.display = isCustom ? "inline-block" : "none";
  document.getElementById("btn-delete-board").style.display = isCustom ? "inline-block" : "none";
  document.getElementById("btn-add-existing-chart").hidden = !isCustom;
  document.getElementById("btn-new-indicator").hidden = !isCustom;
  renderCustomBoardSelectors();

  document.querySelectorAll(".board-pane").forEach((p) => (p.style.display = "none"));

  if (boardKey === "library") {
    document.getElementById("board-pane-library").style.display = "block";
    renderChartLibrary();
    return;
  }
  if (isCustom) {
    const bid = boardKey.slice(7);
    document.getElementById("board-pane-custom").style.display = "block";
    await renderCustomBoardCanvas(bid);
  } else {
    const pane = document.getElementById(`board-pane-${boardKey}`);
    if (pane) pane.style.display = "block";
    if (boardKey === "ltc") await loadLTCView();
    else if (boardKey === "global-funds") await loadGlobalFundsView();
    else if (boardKey === "cn-funds") await loadCNFundsView(false);
    else if (boardKey === "am") await loadAMView();
    else if (boardKey === "holdings-13f") await loadHoldings13FView();
    await renderThematicAddonCharts(boardKey);
  }
};

async function renderThematicAddonCharts(themeKey) {
  const host = document.getElementById(`addon-charts-${themeKey}`);
  if (!host) return;
  const addonBoard = APP.customBoards.find((b) => b.board_id === `addon-${themeKey}`);
  if (!addonBoard || !addonBoard.charts || !addonBoard.charts.length) {
    host.innerHTML = "";
    return;
  }
  host.innerHTML = `
    <div class="section-bar"><div class="section-heading">本看板新增自建图表</div></div>
    <div class="chart-row" id="addon-grid-${themeKey}"></div>`;
  await renderBoardChartCards(document.getElementById(`addon-grid-${themeKey}`), addonBoard);
}

async function renderCustomBoardCanvas(boardId) {
  await ensureBoardsLoaded();
  const board = APP.customBoards.find((b) => b.board_id === boardId);
  const metaEl = document.getElementById("custom-board-meta");
  const grid = document.getElementById("custom-board-charts-grid");
  if (!board) {
    grid.innerHTML = `<div class="schema-card" style="grid-column:1/-1;">未找到该看板。</div>`;
    return;
  }
  metaEl.textContent = board.title;
  if (!board.charts || !board.charts.length) {
    grid.innerHTML = `
      <div class="schema-card" style="grid-column: 1 / -1; text-align:center; padding:38px;">
        <button class="btn-flat btn-navy" onclick="openChartPicker()">从图表库添加</button>
      </div>`;
    return;
  }
  await renderBoardChartCards(grid, board);
}

async function renderBoardChartCards(gridEl, board) {
  const items = board.charts || [];
  gridEl.innerHTML = items
    .map((it, idx) => {
      const sp = it.spec || {};
      const dsId = sp.binding?.dataset || "";
      const wideCls = Number(it.width) === 2 ? "board-card-wide" : "";
      return `
        <div class="chart-box ${wideCls}">
          <div class="board-card-tools">
            <button class="btn-flat chart-zoom-btn" type="button">放大查看</button>
            <button class="btn-flat" type="button" onclick="toggleBoardCardWidth('${esc(board.board_id)}', ${idx})">${Number(it.width) === 2 ? "半宽" : "全宽"}</button>
            ${sp.native_chart ? "" : `<button class="btn-flat" type="button" onclick="editBoardChartInStudio('${esc(it.chart_id)}')">编辑</button>`}
            <button class="btn-flat remove-chart" type="button" onclick="removeChartFromBoard('${esc(board.board_id)}', ${idx})">移除</button>
          </div>
          <div class="chart-head">
            <span class="chart-title">${esc(sp.title || "未命名图表")}</span>
            <span class="chart-unit" id="bcard-meta-${esc(board.board_id)}-${idx}"></span>
          </div>
          <div class="echart-board-host" id="bcard-canvas-${esc(board.board_id)}-${idx}"></div>
        </div>`;
    })
    .join("");

  const nativeCache = {};
  for (const it of items) {
    const theme=it.spec?.native_chart?.theme;
    if(theme && !nativeCache[theme]) {
      try { await loadNativeTheme(theme); nativeCache[theme]=true; } catch(err) { nativeCache[theme]=err.message; }
    }
  }
  await Promise.all(
    items.map(async (it, idx) => {
      const sp = it.spec;
      const canvas = document.getElementById(`bcard-canvas-${board.board_id}-${idx}`);
      const metaSpan = document.getElementById(`bcard-meta-${board.board_id}-${idx}`);
      try {
        if(sp.native_chart) {
          if(nativeCache[sp.native_chart.theme] !== true) throw Error(nativeCache[sp.native_chart.theme]);
          renderNativeChart(canvas, sp); return;
        }
        const res = await fetchJSON("/api/bi/preview", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ spec: sp }),
        });
        if (metaSpan) metaSpan.textContent = "";
        renderEChartFromPayload(canvas, sp, res);
      } catch (err) {
        if (canvas) canvas.innerHTML = `<div style="color:var(--crimson-neg); padding:16px;">图表加载异常：${esc(err.message)}</div>`;
      }
    })
  );
}

window.toggleBoardCardWidth = async function (boardId, idx) {
  const board = APP.customBoards.find((b) => b.board_id === boardId);
  if (!board) return;
  const next = board.charts.map((c, i) => ({
    chart_id: c.chart_id,
    width: i === idx ? (Number(c.width) === 2 ? 1 : 2) : (c.width || 1),
  }));
  await fetchJSON(`/api/custom-boards/${encodeURIComponent(boardId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ charts: next }),
  });
  await ensureBoardsLoaded();
  await switchBoard(APP.activeBoardKey);
};

window.removeChartFromBoard = async function (boardId, idx) {
  const board = APP.customBoards.find((b) => b.board_id === boardId);
  if (!board) return;
  const next = board.charts
    .filter((_, i) => i !== idx)
    .map((c) => ({ chart_id: c.chart_id, width: c.width || 1 }));
  await fetchJSON(`/api/custom-boards/${encodeURIComponent(boardId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ charts: next }),
  });
  await ensureBoardsLoaded();
  await switchBoard(APP.activeBoardKey);
};

window.editBoardChartInStudio = async function (chartId) {
  await switchView("studio");
  const found = APP.biSavedCharts.find((c) => c.id === chartId);
  if (found) loadChartSpecIntoStudio(found.spec, found.id);
};

/* ==================== 五大业务专题看板渲染逻辑 ==================== */
async function loadLTCView() {
  if (!APP.ltcCache) APP.ltcCache = await fetchJSON("/api/themes/ltc");
  renderLTCAll();
}

function renderLTCAll() {
  if (!APP.ltcCache) return;
  renderLTCCharts(APP.ltcCache.allocations || []);
  renderLTCTable();
}

window.toggleLTCInst = function (instCode) {
  APP.ltcSelectedInst = APP.ltcSelectedInst === instCode ? null : instCode;
  if (APP.ltcSelectedInst) document.getElementById("ltc-year-filter").value = "ALL";
  renderLTCAll();
};

function renderLTCCharts(allocs) {
  const grp = document.getElementById("ltc-group-filter").value;
  const leftMode = document.getElementById("ltc-left-mode").value;
  const latest = {};
  allocs.forEach((r) => {
    if (!latest[r.inst_code] || r.year > latest[r.inst_code].year) latest[r.inst_code] = r;
  });

  let items = [];
  if (grp) {
    items = Object.values(latest).filter((r) => r.category_group === grp);
  } else {
    const defaultOrder = ["CN_INS", "JP_GPIF", "NO_GPFG", "CA_CPPIB", "US_CALPERS", "CN_EAP", "CN_NCSSF", "OECD_US"];
    items = defaultOrder.map((c) => latest[c]).filter(Boolean);
  }

  const c1 = document.getElementById("svg-ltc-alloc");
  const w = 540, rowH = 27, topPad = 28, leftPad = 148, barW = 315;
  const h = Math.max(240, topPad + items.length * rowH + 18);

  if (leftMode === "SCALE") {
    items.sort((a, b) => (b.total_assets_usd_bn || 0) - (a.total_assets_usd_bn || 0));
    document.getElementById("ltc-chart1-title").textContent = "境内外代表性长钱受托资产规模与占本国 GDP 比重";
    document.getElementById("ltc-chart1-unit").textContent = "十亿美元";
    const maxAum = Math.max(...items.map((x) => x.total_assets_usd_bn || 1), 100) * 1.12;
    let svg = "";
    items.forEach((r, idx) => {
      const y = 16 + idx * rowH;
      const bw = Math.max(4, ((r.total_assets_usd_bn || 0) / maxAum) * 265);
      const gdpTxt = r.pct_of_gdp ? ` (${r.pct_of_gdp.toFixed(1)}% GDP)` : "";
      const tt = JSON.stringify({
        t: `${r.inst_name_cn} (${r.year})`,
        r: [
          ["受托资产总规模", `$${(r.total_assets_usd_bn || 0).toLocaleString()} 十亿美元`],
          ["占本国 GDP 比重", r.pct_of_gdp ? `${r.pct_of_gdp.toFixed(1)}%` : "—"],
          ["规模同比增速", r.aum_yoy_pct !== null && r.aum_yoy_pct !== undefined ? `${r.aum_yoy_pct >= 0 ? "+" : ""}${r.aum_yoy_pct}%` : "—"],
          ["当年投资收益率", r.annual_return_pct !== null ? `${r.annual_return_pct}%` : "—"],
        ],
        
      });
      svg += `
        <g class="svg-hit-row" onclick="toggleLTCInst('${esc(r.inst_code)}')" data-tt='${esc(tt)}'>
          <rect class="row-bg-hover" x="2" y="${y - 2}" width="${w - 4}" height="23" rx="3" fill="transparent"/>
          <text x="${leftPad - 8}" y="${y + 14}" text-anchor="end" font-size="12" fill="#141d29">${esc(r.inst_name_cn.slice(0, 11))}</text>
          <rect class="bar-seg" x="${leftPad}" y="${y + 3}" width="${bw.toFixed(1)}" height="14" rx="2" fill="#183661"/>
          <text x="${leftPad + bw + 6}" y="${y + 14}" font-size="11" font-family="monospace" fill="#425064">$${(r.total_assets_usd_bn || 0).toFixed(0)}B${gdpTxt}</text>
        </g>`;
    });
    c1.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${svg}</svg>`;
    bindInteractiveSVG(c1);
  } else {
    items.sort((a, b) => (b.equity_pct || 0) - (a.equity_pct || 0));
    document.getElementById("ltc-chart1-title").textContent = grp ? `${grp}大类资产配置结构` : "代表性养老金与险资大类资产配置权重";
    document.getElementById("ltc-chart1-unit").textContent = "单位：%";
    let bars = `
      <g font-size="11.5" fill="#425064">
        <rect x="${leftPad}" y="4" width="10" height="9" fill="#183661"/><text x="${leftPad + 14}" y="12">权益</text>
        <rect x="${leftPad + 56}" y="4" width="10" height="9" fill="#527a9e"/><text x="${leftPad + 70}" y="12">固收</text>
        <rect x="${leftPad + 112}" y="4" width="10" height="9" fill="#b07d2b"/><text x="${leftPad + 126}" y="12">另类实物</text>
        <rect x="${leftPad + 190}" y="4" width="10" height="9" fill="#cbd5e1"/><text x="${leftPad + 204}" y="12">现金其他</text>
      </g>`;
    items.forEach((r, idx) => {
      const y = topPad + idx * rowH;
      const eq = Math.max(0, r.equity_pct || 0);
      const fi = Math.max(0, r.fixed_income_pct || 0);
      const alt = Math.max(0, r.alternatives_pct || 0);
      const ca = Math.max(0, 100 - eq - fi - alt);
      const x1 = leftPad;
      const w1 = (eq / 100) * barW, w2 = (fi / 100) * barW, w3 = (alt / 100) * barW, w4 = (ca / 100) * barW;
      const tt = JSON.stringify({
        t: `${r.inst_name_cn} (${r.year})`,
        r: [
          ["资产总规模", `$${(r.total_assets_usd_bn || 0).toLocaleString()}B${r.pct_of_gdp ? ` (${r.pct_of_gdp}% GDP)` : ""}`],
          ["权益配置", `${eq.toFixed(1)}%`],
          ["固收配置", `${fi.toFixed(1)}%`],
          ["另类与实物", `${alt.toFixed(1)}%`],
          ["当年收益率", r.annual_return_pct !== null ? `${r.annual_return_pct}%` : "—"],
        ],
        
      });
      bars += `
        <g class="svg-hit-row" onclick="toggleLTCInst('${esc(r.inst_code)}')" data-tt='${esc(tt)}'>
          <rect class="row-bg-hover" x="2" y="${y - 3}" width="${w - 4}" height="23" rx="3" fill="${APP.ltcSelectedInst === r.inst_code ? "#e8eff9" : "transparent"}"/>
          <text x="${leftPad - 8}" y="${y + 12}" text-anchor="end" font-size="12" fill="#141d29">${esc(r.inst_name_cn.slice(0, 11))}</text>
          <rect x="${x1}" y="${y}" width="${w1.toFixed(1)}" height="15" fill="#183661"/>
          <rect x="${(x1 + w1).toFixed(1)}" y="${y}" width="${w2.toFixed(1)}" height="15" fill="#527a9e"/>
          <rect x="${(x1 + w1 + w2).toFixed(1)}" y="${y}" width="${w3.toFixed(1)}" height="15" fill="#b07d2b"/>
          <rect x="${(x1 + w1 + w2 + w3).toFixed(1)}" y="${y}" width="${w4.toFixed(1)}" height="15" fill="#cbd5e1"/>
          <text x="${x1 + barW + 6}" y="${y + 12}" font-size="11" font-family="monospace" fill="#425064">${eq.toFixed(0)}%股/${fi.toFixed(0)}%债</text>
        </g>`;
    });
    c1.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${bars}</svg>`;
    bindInteractiveSVG(c1);
  }

  const c2 = document.getElementById("svg-ltc-return");
  const seriesCodes = [
    ["JP_GPIF", "日本GPIF", "#183661"],
    ["NO_GPFG", "挪威GPFG", "#2b5f8c"],
    ["CN_NCSSF", "中国全国社保", "#1b6e56"],
    ["CN_EAP", "中国企业年金", "#b07d2b"],
  ];
  const years = [2020, 2021, 2022, 2023, 2024, 2025];
  const rw = 540, rh = 240, padL = 46, padR = 24, padT = 30, padB = 30;
  const minY = -16, maxY = 26;
  const xPos = (yr) => padL + ((yr - 2020) / 5) * (rw - padL - padR);
  const yPos = (val) => padT + ((maxY - val) / (maxY - minY)) * (rh - padT - padB);

  let grid = `<line x1="${padL}" y1="${yPos(0)}" x2="${rw - padR}" y2="${yPos(0)}" stroke="#94a3b8" stroke-dasharray="3,3"/>`;
  [-10, 0, 10, 20].forEach((tk) => {
    grid += `<text x="${padL - 6}" y="${yPos(tk) + 4}" text-anchor="end" font-size="11" font-family="monospace" fill="#6e7b8f">${tk}%</text>`;
  });
  years.forEach((yr) => {
    grid += `<text x="${xPos(yr)}" y="${rh - 8}" text-anchor="middle" font-size="11.5" font-family="monospace" fill="#425064">${yr}</text>`;
  });

  let legend = "";
  let paths = "";
  seriesCodes.forEach(([ic, lbl, col], sIdx) => {
    const pts = allocs.filter((r) => r.inst_code === ic && r.annual_return_pct !== null).sort((a, b) => a.year - b.year);
    if (!pts.length) return;
    const isHi = !APP.ltcSelectedInst || APP.ltcSelectedInst === ic;
    legend += `<rect x="${padL + sIdx * 116}" y="6" width="12" height="3" fill="${col}"/><text x="${padL + sIdx * 116 + 16}" y="11" font-size="11.5" fill="#425064">${lbl}</text>`;
    const d = pts.map((p, i) => `${i === 0 ? "M" : "L"}${xPos(p.year).toFixed(1)},${yPos(p.annual_return_pct).toFixed(1)}`).join(" ");
    paths += `<path d="${d}" fill="none" stroke="${col}" stroke-width="${isHi ? "2.3" : "1.2"}" opacity="${isHi ? "1" : "0.28"}"/>`;
    pts.forEach((p) => {
      const tt = JSON.stringify({
        t: `${lbl} · ${p.year}年`,
        r: [
          ["年度投资收益率", `${p.annual_return_pct >= 0 ? "+" : ""}${p.annual_return_pct.toFixed(2)}%`],
          ["期末资产规模", `$${(p.total_assets_usd_bn || 0).toLocaleString()}B`],
          ["权益配置占比", `${p.equity_pct}%`],
        ],
      });
      paths += `<circle cx="${xPos(p.year).toFixed(1)}" cy="${yPos(p.annual_return_pct).toFixed(1)}" r="4" fill="${col}" opacity="${isHi ? "1" : "0.3"}" style="cursor:pointer;" data-tt='${esc(tt)}'/>`;
    });
  });
  c2.innerHTML = `<svg viewBox="0 0 ${rw} ${rh}" width="100%" height="${rh}">${legend}${grid}${paths}</svg>`;
  bindInteractiveSVG(c2);
}

function renderLTCTable() {
  const grp = document.getElementById("ltc-group-filter").value;
  const yrMode = document.getElementById("ltc-year-filter").value;

  let rows = APP.ltcCache.allocations || [];
  if (APP.ltcSelectedInst) {
    rows = rows.filter((r) => r.inst_code === APP.ltcSelectedInst);
  } else {
    if (grp) rows = rows.filter((r) => r.category_group === grp);
    if (yrMode === "LATEST") {
      const latestByInst = {};
      rows.forEach((r) => {
        if (!latestByInst[r.inst_code] || r.year > latestByInst[r.inst_code].year) latestByInst[r.inst_code] = r;
      });
      rows = Object.values(latestByInst);
    }
  }
  APP.lastExportRows = rows;

  const groups = ["境外标杆养老/主权基金", "中国境内中长期资金支柱", "OECD国家养老金总体"];
  let bodyHtml = "";
  groups.forEach((gName) => {
    const sub = rows.filter((r) => r.category_group === gName);
    if (!sub.length) return;
    bodyHtml += `<tr class="group-divider"><td colspan="12">${esc(gName)}</td></tr>`;
    sub.forEach((r) => {
      bodyHtml += `
        <tr style="cursor:pointer;" onclick="toggleLTCInst('${esc(r.inst_code)}')" class="${APP.ltcSelectedInst === r.inst_code ? "row-selected" : ""}">
          <td><strong>${esc(r.inst_name_cn)}</strong></td>
          <td>${esc(r.country_or_region)}</td>
          <td class="num">${r.year}</td>
          <td class="num">${fmtNum(r.total_assets_usd_bn, 1)}</td>
          <td class="num">${r.aum_yoy_pct !== null && r.aum_yoy_pct !== undefined ? fmtNum(r.aum_yoy_pct, 1, true) + "%" : "—"}</td>
          <td class="num">${fmtNum(r.pct_of_gdp, 1)}</td>
          <td class="num">${fmtNum(r.equity_pct, 1)}%</td>
          <td class="num">${fmtNum(r.fixed_income_pct, 1)}%</td>
          <td class="num">${fmtNum(r.alternatives_pct, 1)}%</td>
          <td class="num">${r.foreign_alloc_pct !== null ? fmtNum(r.foreign_alloc_pct, 1) + "%" : "—"}</td>
          <td class="num">${r.annual_return_pct !== null ? fmtNum(r.annual_return_pct, 2, true) + "%" : "—"}</td>
          <td class="wrap-cell" style="font-size:13.5px; color:var(--ink-secondary);">${esc(r.caliber_note)}</td>
        </tr>`;
    });
  });

  document.getElementById("table-ltc-main").innerHTML = `
    <table class="fin-table">
      <thead>
        <tr>
          <th>长钱机构 / 养老金体系</th><th>国家/地区</th><th class="num">年度</th><th class="num">规模(十亿美元)</th>
          <th class="num">同比增速</th><th class="num">占GDP(%)</th><th class="num">权益(%)</th><th class="num">固收(%)</th>
          <th class="num">另类(%)</th><th class="num">境外配置(%)</th><th class="num">当年收益率</th><th>配置基准与口径说明</th>
        </tr>
      </thead>
      <tbody>${bodyHtml}</tbody>
    </table>`;
}

async function loadGlobalFundsView() {
  APP.gfundsCache = await fetchJSON("/api/themes/global-funds");
  renderGlobalFundsAll();
}

function renderGlobalFundsAll() {
  if (!APP.gfundsCache) return;
  const yrSel = document.getElementById("gfund-year-filter").value;
  const mgrSel = document.getElementById("nport-mgr-filter").value;
  const flows = APP.gfundsCache.market_flows || [];
  const selection = APP.gfundSelection;

  const c1 = document.getElementById("svg-gfund-markets");
  const w = 540, h = 232;
  if (yrSel === "TREND") {
    document.getElementById("gfund-chart1-title").textContent = "2021–2025 美欧日中开放式公募与 ETF 总规模演进";
    const yrs = [2021, 2022, 2023, 2024, 2025];
    const mkts = [["US", "美国(ICI)", "#183661"], ["EU", "欧洲(EFAMA)", "#2b5f8c"], ["CN", "中国(AMAC)", "#1b6e56"], ["JP", "日本(JITA)", "#b07d2b"]];
    const maxV = 45000;
    const xP = (y) => 56 + ((y - 2021) / 4) * (w - 86);
    const yP = (v) => 195 - (v / maxV) * 155;
    let svg = "";
    [0, 15000, 30000, 45000].forEach((tk) => {
      svg += `<line x1="52" y1="${yP(tk)}" x2="${w - 24}" y2="${yP(tk)}" stroke="#eef2f7"/><text x="48" y="${yP(tk) + 4}" text-anchor="end" font-size="10.5" font-family="monospace" fill="#6e7b8f">${tk / 1000}T</text>`;
    });
    yrs.forEach((y) => {
      svg += `<text x="${xP(y)}" y="216" text-anchor="middle" font-size="11.5" font-family="monospace" fill="#425064">${y}</text>`;
    });
    mkts.forEach(([mc, ml, col], idx) => {
      svg += `<rect x="${56 + idx * 114}" y="6" width="12" height="3" fill="${col}"/><text x="${72 + idx * 114}" y="11" font-size="11.5" fill="#425064">${ml}</text>`;
      const pts = flows.filter((r) => r.market_code === mc && r.fund_type === "全部开放式与ETF合计").sort((a, b) => a.year - b.year);
      const d = pts.map((p, i) => `${i === 0 ? "M" : "L"}${xP(p.year).toFixed(1)},${yP(p.net_assets_usd_bn).toFixed(1)}`).join(" ");
      svg += `<path d="${d}" fill="none" stroke="${col}" stroke-width="2.2"/>`;
      pts.forEach((p) => {
        const tt = JSON.stringify({
          t: `${ml} · ${p.year}年`,
          r: [["期末基金净资产", `$${p.net_assets_usd_bn.toLocaleString()} 十亿美元`], ["年度净资金流", `${p.net_flows_usd_bn >= 0 ? "+" : ""}$${p.net_flows_usd_bn.toLocaleString()} 十亿美元`]],
        });
        svg += `<circle cx="${xP(p.year).toFixed(1)}" cy="${yP(p.net_assets_usd_bn).toFixed(1)}" r="4" fill="${col}" data-gfund-market="${mc}" data-gfund-year="${p.year}" data-tt='${esc(tt)}'/>`;
      });
    });
    c1.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${svg}</svg>`;
    bindInteractiveSVG(c1);
  } else {
    const yr = Number(yrSel) || 2025;
    document.getElementById("gfund-chart1-title").textContent = `${yr}年美欧日中四大基金市场总规模与净资金流`;
    const rowsT = flows.filter((r) => r.year === yr && r.fund_type === "全部开放式与ETF合计").sort((a, b) => b.net_assets_usd_bn - a.net_assets_usd_bn);
    const maxA = Math.max(...rowsT.map((x) => x.net_assets_usd_bn), 1000) * 1.15;
    let svg = "";
    rowsT.forEach((r, i) => {
      const y = 26 + i * 46;
      const bw = Math.max(6, (r.net_assets_usd_bn / maxA) * 265);
      const tt = JSON.stringify({
        t: `${r.market_name_cn} (${yr})`,
        r: [["期末总净资产", `$${r.net_assets_usd_bn.toLocaleString()}B ($${(r.net_assets_usd_bn / 1000).toFixed(2)}万亿美元)`], ["年度净现金流", `${r.net_flows_usd_bn >= 0 ? "+" : ""}$${r.net_flows_usd_bn.toLocaleString()}B`], ["数据来源", r.source_authority]],
      });
      svg += `
        <g class="svg-hit-row" data-gfund-market="${r.market_code}" data-gfund-year="${yr}" data-tt='${esc(tt)}'><rect class="row-bg-hover" x="2" y="${y-2}" width="${w-4}" height="24" fill="transparent"/>
          <text x="150" y="${y + 15}" text-anchor="end" font-size="12.5" font-weight="600" fill="#141d29">${esc(r.market_name_cn.replace(/\(.*\)/, ""))}</text>
          <rect x="158" y="${y + 2}" width="${bw.toFixed(1)}" height="18" rx="2" fill="#183661"/>
          <text x="${164 + bw}" y="${y + 15}" font-size="11.5" font-family="monospace" fill="#141d29">$${(r.net_assets_usd_bn / 1000).toFixed(2)}T (净流 +$${r.net_flows_usd_bn.toFixed(0)}B)</text>
        </g>`;
    });
    c1.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${svg}</svg>`;
    bindInteractiveSVG(c1);
  }

  const mixYr = yrSel === "TREND" ? 2025 : Number(yrSel) || 2025;
  document.getElementById("gfund-chart2-title").textContent = `${mixYr}年四大基金市场分资产类型净资产占比`;
  const c2 = document.getElementById("svg-gfund-mix");
  const mCodes = ["US", "EU", "JP", "CN"];
  const mLabels = { US: "美国 (ICI)", EU: "欧洲 (EFAMA)", JP: "日本 (JITA)", CN: "中国 (AMAC)" };
  let mixSvg = `
    <g font-size="11.5" fill="#425064">
      <rect x="115" y="4" width="10" height="9" fill="#183661"/><text x="129" y="12">股票型</text>
      <rect x="182" y="4" width="10" height="9" fill="#527a9e"/><text x="196" y="12">债券型</text>
      <rect x="248" y="4" width="10" height="9" fill="#b07d2b"/><text x="262" y="12">货币市场</text>
      <rect x="328" y="4" width="10" height="9" fill="#94a3b8"/><text x="342" y="12">混合及另类</text>
    </g>`;
  mCodes.forEach((mc, idx) => {
    const subs = flows.filter((r) => r.market_code === mc && r.year === mixYr && r.fund_type !== "全部开放式与ETF合计");
    const getShare = (kw) => subs.filter((s) => s.fund_type.includes(kw)).reduce((a, b) => a + (b.market_share_pct || 0), 0);
    const eq = getShare("股票"), bd = getShare("债券"), mm = getShare("货币");
    const oth = Math.max(0, 100 - eq - bd - mm);
    const y = 32 + idx * 45, barW = 330, x0 = 115;
    const w1 = (eq / 100) * barW, w2 = (bd / 100) * barW, w3 = (mm / 100) * barW, w4 = (oth / 100) * barW;
    mixSvg += `
      <g class="svg-hit-row" data-gfund-market="${mc}" data-gfund-year="${mixYr}"><rect class="row-bg-hover" x="2" y="${y-2}" width="${w-4}" height="24" fill="transparent"/>
        <text x="106" y="${y + 14}" text-anchor="end" font-size="12.5" font-weight="600" fill="#141d29">${mLabels[mc]}</text>
        <rect x="${x0}" y="${y}" width="${w1.toFixed(1)}" height="18" fill="#183661"/>
        <rect x="${(x0 + w1).toFixed(1)}" y="${y}" width="${w2.toFixed(1)}" height="18" fill="#527a9e"/>
        <rect x="${(x0 + w1 + w2).toFixed(1)}" y="${y}" width="${w3.toFixed(1)}" height="18" fill="#b07d2b"/>
        <rect x="${(x0 + w1 + w2 + w3).toFixed(1)}" y="${y}" width="${w4.toFixed(1)}" height="18" fill="#94a3b8"/>
        <text x="${x0 + barW + 8}" y="${y + 14}" font-size="11" font-family="monospace" fill="#425064">${eq.toFixed(0)}%股/${mm.toFixed(0)}%货</text>
      </g>`;
  });
  c2.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${mixSvg}</svg>`;

  [c1,c2].forEach(host=>host.querySelectorAll('[data-gfund-market]').forEach(node=>{
    const market=node.dataset.gfundMarket, year=Number(node.dataset.gfundYear);
    node.style.cursor="pointer";
    if(selection) node.style.opacity=selection.market===market && selection.year===year ? "1" : ".4";
    node.addEventListener("click",()=>{APP.gfundSelection=selection?.market===market && selection?.year===year ? null : {market,year};renderGlobalFundsAll()});
  }));
  const annual = flows.filter(r=>selection ? r.market_code===selection.market && r.year===selection.year : yrSel==="TREND" || r.year===Number(yrSel));
  APP.lastExportRows=annual;
  document.getElementById("table-gfund-annual").innerHTML=renderAutoTable(annual.map(r=>({"市场":r.market_name_cn,"年度":r.year,"基金类型":r.fund_type,"净资产(十亿美元)":r.net_assets_usd_bn,"净流入(十亿美元)":r.net_flows_usd_bn,"市场占比(%)":r.market_share_pct,"来源":r.source_authority})));
  const qtr = (APP.gfundsCache.overseas_quarterly || []).slice(0, 14);
  document.getElementById("table-gfund-quarterly").innerHTML = qtr.length
    ? `<table class="fin-table">
        <thead><tr><th>区域</th><th>官方市场口径</th><th>基金类别</th><th class="num">期间</th><th>指标</th><th class="num">原币数值</th><th>原币单位</th><th class="num">折算美元(十亿)</th><th>官方出处定位</th></tr></thead>
        <tbody>${qtr
          .map(
            (r) => `<tr>
              <td>${esc(r.region)}</td>
              <td><strong>${esc(r.entity_or_market)}</strong></td>
              <td>${esc(r.fund_category)}</td>
              <td class="num">${esc(r.period_key)}</td>
              <td>${esc(r.metric_name_cn)}${r.version_no > 1 ? ` <span class="status-badge badge-warn">v${r.version_no}修订</span>` : ""}</td>
              <td class="num">${fmtNum(r.value_raw, 2)}</td>
              <td><span class="code-tag">${esc(r.unit_raw)}</span></td>
              <td class="num">${fmtNum(r.value_std_usd_bn, 2)}</td>
              <td style="font-size:13px; color:var(--ink-secondary);">${esc(r.page_or_table_loc)}</td>
            </tr>`
          )
          .join("")}</tbody></table>`
    : `<div style="padding:14px; color:var(--ink-muted);">暂无已同步的境外季报记录，可前往「智能数据采集」获取最新季报。</div>`;

  let nport = APP.gfundsCache.sec_nport || [];
  if (mgrSel) nport = nport.filter((r) => r.manager_group.includes(mgrSel));
  document.getElementById("table-nport").innerHTML = `
    <table class="fin-table">
      <thead>
        <tr><th>管理人集团</th><th>SEC Series ID</th><th>旗舰基金 / ETF 名称</th><th class="num">报告期末</th><th class="num">期末净资产(十亿美元)</th><th class="num">第1月净流(百万)</th><th class="num">第2月净流(百万)</th><th class="num">第3月净流(百万)</th><th class="num">季度净申赎(百万美元)</th></tr>
      </thead>
      <tbody>
        ${nport
          .map(
            (f) => `<tr>
              <td><strong>${esc(f.manager_group)}</strong></td>
              <td><span class="code-tag">${esc(f.series_id)}</span></td>
              <td>${esc(f.fund_name)}</td>
              <td class="num">${esc(f.report_date)}</td>
              <td class="num">${fmtNum(f.net_assets_usd_bn, 2)}</td>
              <td class="num">${fmtNum(f.m1_net_flow_mn, 1, true)}</td>
              <td class="num">${f.series_id === "S000004353" ? '<span class="status-badge badge-warn">标签缺失(待审)</span>' : fmtNum(f.m2_net_flow_mn, 1, true)}</td>
              <td class="num">${fmtNum(f.m3_net_flow_mn, 1, true)}</td>
              <td class="num"><strong>${fmtNum(f.qtr_net_flow_mn, 1, true)}</strong></td>
            </tr>`
          )
          .join("")}
      </tbody>
    </table>`;
}

async function loadCNFundsView(onlyProducts = false) {
  const cat = document.getElementById("prod-cat-filter").value;
  const search = document.getElementById("prod-search").value.trim();
  const qs = new URLSearchParams();
  if (cat) qs.set("category", cat);
  if (search) qs.set("search", search);
  const data = await fetchJSON(`/api/themes/cn-funds?${qs.toString()}`);
  APP.cnFundsCache = data;
  if (onlyProducts) renderCNProductsDrawer(data.products || []);
  else renderCNFundsAll();
}

function renderCNFundsAll() {
  const d = APP.cnFundsCache;
  if (!d) return;
  APP.lastExportRows = (d.amac_annual || []).filter(r=>!APP.cnPeriodSelection || r.period===APP.cnPeriodSelection);
  const c1 = document.getElementById("svg-cn-amac-trend");
  const amac = d.amac_annual || [];
  const w = 540, h = 235, padL = 50, maxV = 44;
  let svg1 = `
    <g font-size="11.5" fill="#425064">
      <rect x="${padL}" y="4" width="11" height="9" fill="#94a3b8"/><text x="${padL + 15}" y="12">公募总净值</text>
      <rect x="${padL + 95}" y="4" width="11" height="9" fill="#183661"/><text x="${padL + 110}" y="12">非货核心规模</text>
      <rect x="${padL + 205}" y="4" width="11" height="9" fill="#1b6e56"/><text x="${padL + 220}" y="12">境内上市 ETF 规模</text>
    </g>`;
  amac.forEach((r, idx) => {
    const gx = padL + 12 + idx * 78;
    const hTot = (r.total_nav_trn_rmb / maxV) * 165, hNon = (r.non_monetary_nav_trn / maxV) * 165, hEtf = (r.etf_total_trn / maxV) * 165;
    const baseY = 198;
    const tt = JSON.stringify({
      t: `中国境内公募基金 · ${r.period}`,
      r: [
        ["公募基金总净值", `${r.total_nav_trn_rmb.toFixed(2)} 万亿元 (${r.fund_count.toLocaleString()}只)`],
        ["非货核心净值", `${r.non_monetary_nav_trn.toFixed(2)} 万亿元 (占${r.non_monetary_pct}%)`],
        ["境内上市 ETF 规模", `${r.etf_total_trn.toFixed(2)} 万亿元 (占公募${r.etf_share_pct}%)`],
      ],
    });
    svg1 += `
      <g class="svg-hit-row" data-cn-period="${idx}" data-tt='${esc(tt)}'>
        <rect x="${gx}" y="${(baseY - hTot).toFixed(1)}" width="16" height="${hTot.toFixed(1)}" fill="#94a3b8" rx="1.5"/>
        <rect x="${gx + 18}" y="${(baseY - hNon).toFixed(1)}" width="16" height="${hNon.toFixed(1)}" fill="#183661" rx="1.5"/>
        <rect x="${gx + 36}" y="${(baseY - hEtf).toFixed(1)}" width="16" height="${hEtf.toFixed(1)}" fill="#1b6e56" rx="1.5"/>
        <text x="${gx + 26}" y="${(baseY - hTot - 5).toFixed(1)}" text-anchor="middle" font-size="10.5" font-family="monospace" fill="#141d29">${r.total_nav_trn_rmb.toFixed(1)}T</text>
        <text x="${gx + 26}" y="216" text-anchor="middle" font-size="11.5" font-family="monospace" fill="#425064">${esc(r.period)}</text>
      </g>`;
  });
  c1.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}"><line x1="42" y1="198" x2="${w - 16}" y2="198" stroke="#c5cedb"/>${svg1}</svg>`;
  bindInteractiveSVG(c1);
  c1.querySelectorAll('[data-cn-period]').forEach(node=>{const key=amac[Number(node.dataset.cnPeriod)].period;node.style.cursor="pointer";if(APP.cnPeriodSelection)node.style.opacity=APP.cnPeriodSelection===key?"1":".4";node.onclick=()=>{APP.cnPeriodSelection=APP.cnPeriodSelection===key?null:key;renderCNFundsAll()}});

  const rMode = document.getElementById("cn-right-chart-mode").value;
  const c2 = document.getElementById("svg-cn-etf-or-holder");
  if (rMode === "ETF") {
    document.getElementById("cn-chart2-title").textContent = "2025年末中国境内上市 ETF 分类规模与年度净流入";
    document.getElementById("cn-chart2-unit").textContent = "万亿元 / 十亿元";
    const cats = d.etf_categories || [];
    let s2 = "";
    cats.forEach((c, idx) => {
      const y = 24 + idx * 38;
      const bw = Math.max(5, (c.scale_trn_rmb / 4.3) * 235);
      s2 += `
        <g>
          <text x="158" y="${y + 15}" text-anchor="end" font-size="12" fill="#141d29">${esc(c.etf_category.replace(/\(.*\)/, ""))}</text>
          <rect x="166" y="${y + 2}" width="${bw.toFixed(1)}" height="17" rx="2" fill="${idx === 0 ? "#183661" : "#2b5f8c"}"/>
          <text x="${172 + bw}" y="${y + 15}" font-size="11" font-family="monospace" fill="#425064">${c.scale_trn_rmb.toFixed(2)}万亿 (净流+${c.net_inflow_bn_rmb.toFixed(0)}十亿)</text>
        </g>`;
    });
    c2.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${s2}</svg>`;
  } else {
    document.getElementById("cn-chart2-title").textContent = "中国公募基金机构 vs 个人投资者持有占比演进";
    document.getElementById("cn-chart2-unit").textContent = "单位：%";
    const hs = (d.holder_structure || []).filter((_, i) => i % 2 === 0 || i === (d.holder_structure || []).length - 1).slice(-8);
    let s2 = "";
    hs.forEach((r, idx) => {
      const y = 20 + idx * 26, barW = 310, x0 = 96;
      const wInst = ((r.avg_inst_holding_pct || 0) / 100) * barW;
      s2 += `<g><text x="88" y="${y + 13}" text-anchor="end" font-size="11.5" font-family="monospace" fill="#425064">${esc(r.report_period)}</text><rect x="${x0}" y="${y}" width="${wInst.toFixed(1)}" height="15" fill="#183661"/><rect x="${(x0 + wInst).toFixed(1)}" y="${y}" width="${(barW - wInst).toFixed(1)}" height="15" fill="#cbd5e1"/><text x="${x0 + barW + 8}" y="${y + 12}" font-size="11" font-family="monospace" fill="#425064">机构 ${r.avg_inst_holding_pct.toFixed(1)}%</text></g>`;
    });
    c2.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${s2}</svg>`;
  }

  document.getElementById("table-cn-amac").innerHTML = `
    <table class="fin-table">
      <thead><tr><th>期间</th><th class="num">产品(只)</th><th class="num">总净值</th><th class="num">非货规模</th><th class="num">股票+混合</th><th class="num">债券型</th><th class="num">境内ETF</th><th class="num">ETF占比</th></tr></thead>
      <tbody>${amac.filter(r=>!APP.cnPeriodSelection || r.period===APP.cnPeriodSelection).map((r) => `<tr><td><strong>${esc(r.period)}</strong></td><td class="num">${r.fund_count.toLocaleString()}</td><td class="num"><strong>${fmtNum(r.total_nav_trn_rmb, 2)}</strong></td><td class="num">${fmtNum(r.non_monetary_nav_trn, 2)}</td><td class="num">${fmtNum(r.equity_fund_trn + r.hybrid_fund_trn, 2)}</td><td class="num">${fmtNum(r.bond_fund_trn, 2)}</td><td class="num"><span class="val-pos">${fmtNum(r.etf_total_trn, 2)}</span></td><td class="num">${fmtNum(r.etf_share_pct, 1)}%</td></tr>`).join("")}</tbody>
    </table>`;

  const selTheme = document.getElementById("cn-agg-theme-select").value;
  const subAgg = (d.warehouse_aggs || []).filter((x) => x.theme_group === selTheme);
  document.getElementById("cn-agg-chart-title").textContent = selTheme;
  document.getElementById("cn-agg-table-heading").textContent = `${selTheme} · 统计与费率明细`;

  const c3 = document.getElementById("svg-cn-warehouse-agg");
  const maxCnt = Math.max(...subAgg.map((x) => x.product_count), 10) * 1.15;
  const h3 = Math.max(220, 24 + subAgg.length * 25);
  let s3 = "";
  subAgg.forEach((r, idx) => {
    const y = 14 + idx * 25;
    const bw = Math.max(4, (r.product_count / maxCnt) * 235);
    const feeTxt = r.avg_mgmt_fee_pct ? ` | 均管费 ${r.avg_mgmt_fee_pct.toFixed(2)}%` : "";
    s3 += `<g class="svg-hit-row" data-cn-agg="${idx}"><rect class="row-bg-hover" x="2" y="${y-2}" width="${w-4}" height="22" fill="transparent"/><text x="176" y="${y + 13}" text-anchor="end" font-size="11.8" fill="#141d29">${esc(r.dimension_name.slice(0, 14))}</text><rect x="184" y="${y + 2}" width="${bw.toFixed(1)}" height="14" rx="2" fill="#2b5f8c"/><text x="${190 + bw}" y="${y + 13}" font-size="10.8" font-family="monospace" fill="#425064">${r.product_count}只 (${r.share_pct}%)${feeTxt}</text></g>`;
  });
  c3.innerHTML = `<svg viewBox="0 0 ${w} ${h3}" width="100%" height="${h3}">${s3}</svg>`;

  c3.querySelectorAll('[data-cn-agg]').forEach(node=>{const key=subAgg[Number(node.dataset.cnAgg)].agg_id;node.style.cursor="pointer";if(APP.cnAggSelection!==null)node.style.opacity=APP.cnAggSelection===key?"1":".4";node.onclick=()=>{APP.cnAggSelection=APP.cnAggSelection===key?null:key;renderCNFundsAll()}});
  document.getElementById("table-cn-agg").innerHTML = `
    <table class="fin-table">
      <thead><tr><th>细分维度 / 类别 / 管理人</th><th class="num">产品数量(只)</th><th class="num">占全表比重(%)</th><th class="num">平均管理费率(%)</th><th class="num">平均托管费率(%)</th><th>底层数仓表</th><th>样本说明</th></tr></thead>
      <tbody>${subAgg.filter(r=>APP.cnAggSelection===null || r.agg_id===APP.cnAggSelection).map((r) => `<tr><td><strong>${esc(r.dimension_name)}</strong></td><td class="num">${r.product_count.toLocaleString()}</td><td class="num">${fmtNum(r.share_pct, 2)}%</td><td class="num">${r.avg_mgmt_fee_pct !== null ? fmtNum(r.avg_mgmt_fee_pct, 3) + "%" : "—"}</td><td class="num">${r.avg_cust_fee_pct !== null ? fmtNum(r.avg_cust_fee_pct, 3) + "%" : "—"}</td><td><span class="code-tag">${esc(r.source_table)}</span></td><td style="font-size:13.5px; color:var(--ink-secondary);">${esc(r.note)}</td></tr>`).join("")}</tbody>
    </table>`;

  renderCNProductsDrawer(d.products || []);
}

function renderCNProductsDrawer(products) {
  document.getElementById("table-products").innerHTML = `
    <table class="fin-table">
      <thead><tr><th>产品代码</th><th>产品名称</th><th>数仓分类</th><th>资产类别</th><th>管理人</th><th class="num">管理费(%)</th><th>风险/评级</th><th>来源表</th></tr></thead>
      <tbody>${products.map((p) => `<tr><td><span class="code-tag">${esc(p.product_code)}</span></td><td><strong>${esc(p.product_name)}</strong></td><td>${esc(p.product_category)}</td><td>${esc(p.asset_class)}</td><td>${esc(p.manager_name)}</td><td class="num">${p.mgmt_fee_pct !== null ? fmtNum(p.mgmt_fee_pct, 2) + "%" : "—"}</td><td>${esc(p.risk_or_rating)}</td><td><span class="code-tag">${esc(p.source_table)}</span></td></tr>`).join("")}</tbody>
    </table>`;
}

async function loadAMView() {
  if (!APP.amAllPanelCache) {
    const full = await fetchJSON("/api/themes/am");
    APP.amAllPanelCache = full.panel || [];
  }
  const yr = document.getElementById("am-year-select").value;
  const grp = document.getElementById("am-group-select").value;
  const eid = document.getElementById("am-entity-select").value;

  let rows = APP.amAllPanelCache;
  if (yr) rows = rows.filter((r) => String(r.year) === String(yr));
  if (grp) rows = rows.filter((r) => r.comparability_group === grp);
  if (eid) rows = rows.filter((r) => r.entity_id === eid);
  APP.lastExportRows = rows;

  renderAMCharts(yr, grp, eid);
  renderAMTable(rows);
}

window.toggleAMEntity = function (entityId) {
  const sel = document.getElementById("am-entity-select");
  sel.value = sel.value === entityId ? "" : entityId;
  loadAMView();
};

function renderAMCharts(selectedYr, selectedGrp, selectedEid) {
  const allRows = APP.amAllPanelCache || [];
  const targetYr = Number(selectedYr) || 2025;
  const w = 540, h = 248, padL = 104;
  const c1 = document.getElementById("svg-am-aum");
  const c2 = document.getElementById("svg-am-growth");
  const rightMode = document.getElementById("am-right-metric").value;

  if (selectedEid) {
    const firmSeries = allRows.filter((r) => r.entity_id === selectedEid && r.aum_total_bn).sort((a, b) => a.year - b.year);
    const firmName = firmSeries.length ? firmSeries[0].name_cn : selectedEid;
    document.getElementById("am-chart1-title").textContent = `${firmName} 2020–2025 期末总 AUM 与内生增速`;
    const maxA = Math.max(...firmSeries.map((x) => x.aum_total_bn), 100) * 1.16;
    let bars = "";
    firmSeries.forEach((r, idx) => {
      const bw = 48, x = 58 + idx * 76, bh = (r.aum_total_bn / maxA) * 162, y = 198 - bh;
      bars += `<g class="svg-hit-row" onclick="toggleAMEntity('${esc(selectedEid)}')">
        <rect x="${x}" y="${y.toFixed(1)}" width="${bw}" height="${bh.toFixed(1)}" rx="2" fill="#183661"/>
        <text x="${x + bw / 2}" y="${(y - 6).toFixed(1)}" text-anchor="middle" font-size="11" font-family="monospace" fill="#141d29">${r.aum_total_bn.toFixed(0)}B</text>
        <text x="${x + bw / 2}" y="216" text-anchor="middle" font-size="11.5" font-family="monospace" fill="#425064">${r.year}</text>
      </g>`;
    });
    c1.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}"><line x1="42" y1="198" x2="${w - 20}" y2="198" stroke="#c5cedb"/>${bars}</svg>`;
  } else {
    document.getElementById("am-chart1-title").textContent = `${targetYr}年全球上市资管期末总 AUM 与计费/平均 AUM`;
    let rowsYr = allRows.filter((r) => r.year === targetYr && r.aum_total_bn);
    if (selectedGrp) rowsYr = rowsYr.filter((r) => r.comparability_group === selectedGrp);
    rowsYr = rowsYr.sort((a, b) => b.aum_total_bn - a.aum_total_bn).slice(0, 9);
    const scale = 300 / (Math.max(...rowsYr.map((r) => r.aum_total_bn), 500) * 1.08);
    let s1 = `<g font-size="11.5" fill="#425064"><rect x="${padL}" y="4" width="11" height="9" fill="#183661"/><text x="${padL + 15}" y="12">期末总 AUM</text><rect x="${padL + 108}" y="4" width="11" height="9" fill="#2b5f8c"/><text x="${padL + 123}" y="12">计费/平均 AUM</text></g>`;
    rowsYr.forEach((r, i) => {
      const y = 24 + i * 24, w1 = Math.max(4, r.aum_total_bn * scale), w2 = Math.max(0, (r.fee_aum_bn || 0) * scale);
      s1 += `<g class="svg-hit-row" onclick="toggleAMEntity('${esc(r.entity_id)}')">
        <rect class="row-bg-hover" x="2" y="${y - 2}" width="${w - 4}" height="21" rx="3" fill="transparent"/>
        <text x="${padL - 8}" y="${y + 13}" text-anchor="end" font-size="12" fill="#141d29">${esc(r.name_cn)}</text>
        <rect x="${padL}" y="${y + 1}" width="${w1.toFixed(1)}" height="8.5" fill="#183661"/>
        ${w2 > 0 ? `<rect x="${padL}" y="${y + 10.5}" width="${w2.toFixed(1)}" height="7" fill="#2b5f8c"/>` : ""}
        <text x="${padL + w1 + 6}" y="${y + 12}" font-size="10.8" font-family="monospace" fill="#425064">$${r.aum_total_bn.toFixed(0)}B${r.fee_aum_bn ? ` (计费$${r.fee_aum_bn.toFixed(0)}B)` : ""}</text>
      </g>`;
    });
    c1.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${s1}</svg>`;
  }

  if (rightMode === "ORGANIC") {
    document.getElementById("am-chart2-title").textContent = `${targetYr}年客户净流入与 AUM 内生有机增长率对比`;
    let orgRows = allRows.filter((r) => r.year === targetYr && r.organic_growth_pct !== null && r.organic_growth_pct !== undefined);
    if (selectedGrp) orgRows = orgRows.filter((r) => r.comparability_group === selectedGrp);
    orgRows.sort((a, b) => b.organic_growth_pct - a.organic_growth_pct);
    const zeroX = 215, pxPerPct = 155 / Math.max(...orgRows.map((x) => Math.abs(x.organic_growth_pct)), 15);
    let s2 = `<line x1="${zeroX}" y1="14" x2="${zeroX}" y2="${h - 12}" stroke="#94a3b8" stroke-dasharray="3,3"/>`;
    orgRows.forEach((r, i) => {
      const y = 18 + i * 24.5, val = r.organic_growth_pct, bw = Math.max(3, Math.abs(val) * pxPerPct), bx = val >= 0 ? zeroX : zeroX - bw;
      const col = val < 0 ? "#a62c2b" : r.comparability_group.includes("ALTERNATIVE") ? "#1b6e56" : "#183661";
      s2 += `<g class="svg-hit-row" onclick="toggleAMEntity('${esc(r.entity_id)}')">
        <text x="104" y="${y + 13}" text-anchor="end" font-size="12" fill="#141d29">${esc(r.name_cn)}</text>
        <rect x="${bx.toFixed(1)}" y="${y + 3}" width="${bw.toFixed(1)}" height="13" rx="1.5" fill="${col}"/>
        <text x="${bx + bw + 6}" y="${y + 13}" font-size="10.8" font-family="monospace" fill="#425064">${val >= 0 ? "+" : ""}${val.toFixed(1)}% (${r.net_flows_bn >= 0 ? "+" : ""}$${r.net_flows_bn.toFixed(0)}B)</text>
      </g>`;
    });
    c2.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${s2}</svg>`;
  } else {
    document.getElementById("am-chart2-title").textContent = `${targetYr}年传统纯资管同业可比组 GAAP 营业利润率与 ROE`;
    const mRows = allRows.filter((r) => r.year === targetYr && r.comparability_group === "TRADITIONAL_AM" && r.op_margin_pct !== null).sort((a, b) => b.op_margin_pct - a.op_margin_pct);
    const zeroX = 175;
    let s2 = `<line x1="${zeroX}" y1="14" x2="${zeroX}" y2="${h - 12}" stroke="#94a3b8" stroke-dasharray="3,3"/>`;
    mRows.forEach((r, i) => {
      const y = 24 + i * 32, v = r.op_margin_pct, bw = Math.max(4, Math.abs(v) * 4.8), bx = v >= 0 ? zeroX : zeroX - bw;
      s2 += `<g onclick="toggleAMEntity('${esc(r.entity_id)}')" style="cursor:pointer;"><text x="104" y="${y + 14}" text-anchor="end" font-size="12" fill="#141d29">${esc(r.name_cn)}</text><rect x="${bx.toFixed(1)}" y="${y + 2}" width="${bw.toFixed(1)}" height="15" rx="2" fill="${v >= 0 ? "#183661" : "#a62c2b"}"/><text x="${(v >= 0 ? bx + bw + 8 : zeroX + 8).toFixed(1)}" y="${y + 14}" font-size="11" font-family="monospace" fill="#425064">营业利润率 ${v.toFixed(1)}% | ROE ${(r.roe_pct ?? 0).toFixed(1)}%</text></g>`;
    });
    c2.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${s2}</svg>`;
  }
}

function renderAMTable(rows) {
  const grpOrder = ["TRADITIONAL_AM", "ALTERNATIVE_AM", "ALTERNATIVE_INSURANCE_AM", "CUSTODY_BANK"];
  let tbody = "";
  grpOrder.forEach((gk) => {
    const sub = rows.filter((r) => r.comparability_group === gk);
    if (!sub.length) return;
    tbody += `<tr class="group-divider"><td colspan="12">${esc(GROUP_LABELS_CN[gk] || gk)}</td></tr>`;
    sub.forEach((r) => {
      tbody += `<tr style="cursor:pointer;" onclick="toggleAMEntity('${esc(r.entity_id)}')">
        <td><strong>${esc(r.name_cn)}</strong></td><td><span class="code-tag">${esc(r.entity_id)}</span></td><td class="num">${r.year}</td>
        <td class="num"><strong>${fmtNum(r.aum_total_bn, 1)}</strong></td><td class="num">${fmtNum(r.fee_aum_bn, 1)}</td>
        <td class="num">${fmtNum(r.net_flows_bn, 1, true)}</td>
        <td class="num">${r.organic_growth_pct !== null && r.organic_growth_pct !== undefined ? fmtNum(r.organic_growth_pct, 2, true) + "%" : "—"}</td>
        <td class="num">${r.aum_yoy_pct !== null && r.aum_yoy_pct !== undefined ? fmtNum(r.aum_yoy_pct, 1, true) + "%" : "—"}</td>
        <td class="num">${fmtNum(r.rev_mgmt_fee_mn || r.rev_total_mn, 0)}</td><td class="num">${fmtNum(r.net_income_mn, 0)}</td>
        <td class="num">${r.op_margin_pct !== null ? fmtNum(r.op_margin_pct, 1) + "%" : "—"}</td>
        <td class="num">${r.roe_pct !== null ? fmtNum(r.roe_pct, 1) + "%" : "—"}</td>
      </tr>`;
    });
  });
  document.getElementById("table-am-panel").innerHTML = `
    <table class="fin-table">
      <thead><tr><th>资管机构</th><th>代码</th><th class="num">年度</th><th class="num">期末总AUM($B)</th><th class="num">计费/平均AUM($B)</th><th class="num">客户净流入($B)</th><th class="num">AUM内生增速</th><th class="num">总AUM同比</th><th class="num">管理费/总营收($M)</th><th class="num">归母净利润($M)</th><th class="num">营业利润率</th><th class="num">ROE</th></tr></thead>
      <tbody>${tbody}</tbody>
    </table>`;
}

async function loadHoldings13FView() {
  const sector = document.getElementById("h13f-sector-select").value;
  const mgr = document.getElementById("h13f-manager-select").value;
  const qs = new URLSearchParams();
  if (sector) qs.set("sector", sector);
  if (APP.h13fSelectedTicker) qs.set("ticker", APP.h13fSelectedTicker);
  if (mgr) qs.set("entity_id", mgr);
  const data = await fetchJSON(`/api/themes/holdings-13f?${qs.toString()}`);
  APP.h13fCache = data;
  const mSel = document.getElementById("h13f-manager-select");
  if (mSel.options.length <= 1 && data.managers) {
    data.managers.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m.entity_id;
      opt.textContent = m.manager_name_cn;
      mSel.appendChild(opt);
    });
  }
  renderHoldings13FAll();
}

window.select13FStock = function (ticker) {
  APP.h13fSelectedTicker = APP.h13fSelectedTicker === ticker ? null : ticker;
  if (APP.h13fSelectedTicker) document.getElementById("h13f-manager-select").value = "";
  loadHoldings13FView();
};

function renderHoldings13FAll() {
  const d = APP.h13fCache;
  if (!d) return;
  const consensus = d.consensus || [];
  APP.lastExportRows = consensus;
  const c1 = document.getElementById("svg-13f-top-stocks");
  const top15 = consensus.slice(0, 15);
  const w = 540, h = Math.max(260, 22 + top15.length * 22.5), padL = 132;
  const maxVal = Math.max(...top15.map((x) => x.total_value_bn), 50) * 1.12;
  let s1 = "";
  top15.forEach((r, idx) => {
    const y = 12 + idx * 22.5, bw = Math.max(4, (r.total_value_bn / maxVal) * 265), isSel = APP.h13fSelectedTicker === r.ticker;
    s1 += `<g class="svg-hit-row" onclick="select13FStock('${esc(r.ticker)}')">
      <rect class="row-bg-hover" x="2" y="${y - 2}" width="${w - 4}" height="20" rx="3" fill="${isSel ? "#e8eff9" : "transparent"}"/>
      <text x="${padL - 8}" y="${y + 12}" text-anchor="end" font-size="11.8" font-weight="${isSel ? "700" : "500"}" fill="#141d29">${esc(r.stock_name_cn)} (${esc(r.ticker)})</text>
      <rect x="${padL}" y="${y + 2}" width="${bw.toFixed(1)}" height="13" rx="2" fill="${isSel ? "#1b6e56" : "#183661"}"/>
      <text x="${padL + bw + 6}" y="${y + 12}" font-size="10.8" font-family="monospace" fill="#425064">$${r.total_value_bn.toFixed(0)}B · ${r.holder_count}家</text>
    </g>`;
  });
  c1.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${s1}</svg>`;

  const rMode = document.getElementById("h13f-right-mode").value;
  const c2 = document.getElementById("svg-13f-sector-or-chg");
  if (rMode === "SECTOR") {
    document.getElementById("h13f-chart2-title").textContent = "Top 50 机构共识重仓美股 GICS 行业市值分布";
    const secs = d.sector_summary || [];
    const maxS = Math.max(...secs.map((x) => x.sector_value_bn), 100) * 1.15;
    let s2 = "";
    secs.forEach((s, idx) => {
      const y = 18 + idx * 32, bw = Math.max(4, (s.sector_value_bn / maxS) * 255);
      s2 += `<g><text x="112" y="${y + 14}" text-anchor="end" font-size="12" fill="#141d29">${esc(s.gics_sector)}</text><rect x="120" y="${y + 2}" width="${bw.toFixed(1)}" height="16" rx="2" fill="${PALETTE[idx % PALETTE.length]}"/><text x="${126 + bw}" y="${y + 14}" font-size="11" font-family="monospace" fill="#425064">$${s.sector_value_bn.toFixed(0)}B (${s.stock_cnt}只)</text></g>`;
    });
    c2.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${s2}</svg>`;
  } else {
    document.getElementById("h13f-chart2-title").textContent = "核心重仓美股机构合计持股数同比增减率";
    const chgRows = consensus.filter((x) => x.yoy_shares_chg_pct !== null && x.holder_count >= 5).sort((a, b) => Math.abs(b.yoy_shares_chg_pct) - Math.abs(a.yoy_shares_chg_pct)).slice(0, 12).sort((a, b) => b.yoy_shares_chg_pct - a.yoy_shares_chg_pct);
    const zeroX = 240, scaleC = 170 / Math.max(...chgRows.map((x) => Math.abs(x.yoy_shares_chg_pct)), 15);
    let s2 = `<line x1="${zeroX}" y1="12" x2="${zeroX}" y2="${h - 12}" stroke="#94a3b8" stroke-dasharray="3,3"/>`;
    chgRows.forEach((r, idx) => {
      const y = 16 + idx * 27, v = r.yoy_shares_chg_pct, bw = Math.max(3, Math.abs(v) * scaleC), bx = v >= 0 ? zeroX : zeroX - bw;
      s2 += `<g onclick="select13FStock('${esc(r.ticker)}')" style="cursor:pointer;"><text x="126" y="${y + 13}" text-anchor="end" font-size="11.8" fill="#141d29">${esc(r.stock_name_cn)} (${esc(r.ticker)})</text><rect x="${bx.toFixed(1)}" y="${y + 2}" width="${bw.toFixed(1)}" height="14" rx="1.5" fill="${v >= 0 ? "#1b6e56" : "#a62c2b"}"/><text x="${(v >= 0 ? bx + bw + 6 : zeroX + 6).toFixed(1)}" y="${y + 13}" font-size="10.8" font-family="monospace" fill="#425064">${v >= 0 ? "+" : ""}${v.toFixed(2)}%</text></g>`;
    });
    c2.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${s2}</svg>`;
  }

  document.getElementById("table-13f-consensus").innerHTML = `
    <table class="fin-table">
      <thead><tr><th class="num">排名</th><th>代码</th><th>美股名称</th><th>GICS行业</th><th class="num">重仓机构数</th><th class="num">合计持仓(亿美元)</th><th class="num">合计持仓($B)</th><th class="num">平均组合权重</th><th class="num">持股数同比变动</th><th>头号持仓机构及规模</th></tr></thead>
      <tbody>${consensus.map((r) => `<tr style="cursor:pointer;" onclick="select13FStock('${esc(r.ticker)}')" class="${APP.h13fSelectedTicker === r.ticker ? "row-selected" : ""}"><td class="num">${r.rank_no}</td><td><span class="code-tag">${esc(r.ticker)}</span></td><td><strong>${esc(r.stock_name_cn)}</strong></td><td>${esc(r.gics_sector)}</td><td class="num"><strong>${r.holder_count}</strong> / 16</td><td class="num"><strong>${fmtNum(r.total_value_bn * 10, 1)}</strong></td><td class="num">${fmtNum(r.total_value_bn, 2)}</td><td class="num">${fmtNum(r.avg_weight_pct, 2)}%</td><td class="num">${r.yoy_shares_chg_pct !== null ? fmtNum(r.yoy_shares_chg_pct, 2, true) + "%" : "—"}</td><td>${esc(r.top_holder_name)} ($${fmtNum(r.top_holder_value_bn, 1)}B)</td></tr>`).join("")}</tbody>
    </table>`;

  const details = (d.details || []).slice(0, 60);
  document.getElementById("table-13f-drilldown").innerHTML = `
    <table class="fin-table">
      <thead><tr><th>机构名称</th><th>机构属性</th><th>代码</th><th>重仓股票</th><th>行业</th><th class="num">持仓市值(亿美元)</th><th class="num">持仓市值($M)</th><th class="num">持股数量(万股)</th><th class="num">股数同比增减</th><th class="num">占该机构13F比重</th><th>SEC Accession</th></tr></thead>
      <tbody>${details.map((h) => `<tr><td><strong>${esc(h.manager_name_cn)}</strong></td><td style="font-size:13px; color:var(--ink-secondary);">${esc(h.manager_type)}</td><td><span class="code-tag">${esc(h.ticker)}</span></td><td><strong>${esc(h.stock_name_cn)}</strong></td><td>${esc(h.gics_sector)}</td><td class="num"><strong>${fmtNum(h.value_usd_mn / 100, 2)}</strong></td><td class="num">${fmtNum(h.value_usd_mn, 1)}</td><td class="num">${h.shares ? fmtNum(h.shares / 10000, 1) : "—"}</td><td class="num">${h.shares_chg_pct !== null ? fmtNum(h.shares_chg_pct, 2, true) + "%" : "—"}</td><td class="num">${fmtNum(h.weight_in_13f_pct, 2)}%</td><td><span class="code-tag">${esc(h.accession_no)}</span></td></tr>`).join("")}</tbody>
    </table>`;
}

/* =========================================================================
   02 智能数据采集：3区简洁布局 + 7步实时进度 + 新数据直接建图/问数
   ========================================================================= */
async function loadCollectView(force = false) {
  if (!APP.colOverview || force) {
    APP.colOverview = await fetchJSON("/api/collection/overview");
  }
  const d = APP.colOverview;

  document.getElementById("col-sources-table").innerHTML = `
    <table class="fin-table">
      <thead><tr><th>源标识</th><th>数据源名称</th><th>区域/类型</th><th>数据格式</th><th>统计粒度 / 目标表</th><th>状态</th><th>实测说明</th><th>操作</th></tr></thead>
      <tbody>
        ${(d.sources || [])
          .map(
            (s) => `<tr>
              <td><span class="code-tag">${esc(s.source_code)}</span></td>
              <td><strong>${esc(s.source_name_cn)}</strong><br/><a href="${esc(s.official_site)}" target="_blank" rel="noopener" style="font-size:12px; color:var(--steel-accent);">查看源地址</a></td>
              <td>${esc(s.region)}</td>
              <td><span class="code-tag">${esc(s.data_format)}</span></td>
              <td><span class="status-badge badge-info">${esc(s.granularity_level)}</span></td>
              <td><span class="status-badge ${s.connection_status === "CONNECTED" ? "badge-ok" : "badge-warn"}">${esc(s.connection_status)}</span></td>
              <td class="wrap-cell" style="font-size:13px; color:var(--ink-secondary);">${esc(s.status_note)}</td>
              <td>
                <button class="btn-flat" style="height:28px; padding:0 10px; font-size:13px;" type="button" onclick="runSourceCollect('${esc(s.source_code)}')">立即更新</button>
              </td>
            </tr>`
          )
          .join("")}
      </tbody>
    </table>`;

  const pending=(d.pending||[]);
  document.getElementById("col-runs-table").innerHTML = (pending.length ? `<div style="margin-bottom:12px;">${pending.map((r,i)=>`<div style="display:flex;gap:12px;align-items:center;margin:8px 0;"><strong>${esc(r.dataset_name)}</strong><span>待审核</span><button class="btn-flat" data-pending-index="${i}">继续审核</button></div>`).join("")}</div>` : "") + `<table class="fin-table"><thead><tr><th>任务</th><th>时间</th><th>状态</th><th>新增</th><th>详情</th></tr></thead><tbody>${(d.runs||[]).map(r=>`<tr><td>${esc(d.sources?.find(x=>x.source_code===r.source_code)?.source_name_cn||r.nl_instruction||r.source_code)}</td><td>${esc(r.finished_at)}</td><td>${esc(statusCN(r.status))}</td><td>${r.records_inserted||0}</td><td><details><summary>查看</summary>${esc(r.detail_message)}</details></td></tr>`).join("")}</tbody></table>`;
  document.querySelectorAll("[data-pending-index]").forEach(b=>b.addEventListener("click",()=>{if(!APP.collectionBusy) renderCollectionResult(pending[Number(b.dataset.pendingIndex)]);}));

  document.getElementById("col-schedules-table").innerHTML = `
    <table class="fin-table">
      <thead><tr><th>计划编号</th><th>任务名称</th><th>更新频率</th><th>关联数据源</th><th>状态</th><th class="num">最近执行时间</th></tr></thead>
      <tbody>
        ${(d.schedules || [])
          .map(
            (sc) => `<tr>
              <td><span class="code-tag">${esc(sc.schedule_id)}</span></td>
              <td><strong>${esc(sc.job_name)}</strong></td>
              <td>${esc(sc.frequency)}</td>
              <td><span class="code-tag">${esc(sc.target_sources)}</span></td>
              <td><span class="status-badge badge-ok">${sc.enabled ? "已启用" : "暂停"}</span></td>
              <td class="num">${esc(sc.last_run_at)}</td>
            </tr>`
          )
          .join("")}
      </tbody>
    </table>`;
}

function showCollectionRunningBanner(titleText) {
  const card = document.getElementById("collect-progress-card");
  card.style.display = "block";
  document.getElementById("col-res-status-tag").style.color = "var(--navy-primary)";
  document.getElementById("col-res-status-tag").textContent = "采集流水线执行中";
  document.getElementById("col-res-headline").textContent = titleText;
  document.getElementById("col-res-actions").style.display = "none";
  document.getElementById("col-review-actions").style.display = "none";
  document.getElementById("col-step-logs").innerHTML = `
    <div class="step-log-item"><span>正在获取资料并处理数据…</span><span class="status-badge badge-info">RUNNING</span></div>`;
  document.getElementById("col-sample-preview").innerHTML = "";
  document.getElementById("col-detail-drawer").style.display="none";
}

function renderCollectionResult(res) {
  const card = document.getElementById("collect-progress-card");
  card.style.display = "block";
  const ok = res.ok !== false;
  const published = Boolean(res.target_dataset_id) && (ok || res.status === "PARTIAL_SUCCESS");
  const tagEl = document.getElementById("col-res-status-tag");
  tagEl.style.color = ok ? "var(--teal-pos)" : "var(--ochre-accent)";
  tagEl.textContent = statusCN(res.status) || (ok ? "采集完成" : "采集失败");
  document.getElementById("col-res-headline").textContent = published ? `${res.dataset_name||"数据集"} · 新增 ${res.summary?.inserted||0} 条，更新 ${res.summary?.revised||0} 条${res.summary?.quarantined?"，待审核 "+res.summary.quarantined+" 条":""}` : (res.message || "任务未完成");

  APP.pendingCollectionId = res.pending_id || "";
  document.getElementById("col-review-actions").style.display = APP.pendingCollectionId ? "block" : "none";
  const sourceLink=document.getElementById("col-review-source");
  sourceLink.href=/^https?:\/\//i.test(res.source_url||"")?res.source_url:"#";
  APP.lastCollectedDatasetId = res.target_dataset_id || "";
  APP.lastCollectedDatasetName = res.dataset_name || APP.lastCollectedDatasetId;
  document.getElementById("col-res-actions").style.display = published ? "flex" : "none";

  const logs = res.step_logs || [];
  document.getElementById("col-step-logs").innerHTML = logs
    .map(
      (st) => `
      <div class="step-log-item">
        <div class="step-log-left">
          <strong>${esc(st.step)}</strong>
          <span style="color:var(--ink-secondary);">— ${esc(st.detail)}</span>
        </div>
        <span class="status-badge ${st.status === "SUCCESS" ? "badge-ok" : "badge-warn"}">${esc(st.status)}</span>
      </div>`
    )
    .join("");

  if (res.preview_rows && res.preview_rows.length) {
    document.getElementById("col-sample-preview").innerHTML = renderAutoTable(res.preview_rows);
    document.getElementById("col-detail-drawer").style.display = "block";
    document.getElementById("col-detail-drawer").open = Boolean(res.pending_id);
  } else {
    document.getElementById("col-detail-drawer").style.display = "none";
  }

  // Invalidate downstream caches so BI Studio, Smart Query, Boards & Resource Center immediately see new data!
  APP.gfundsCache = null;
  APP.ltcCache = null; APP.amAllPanelCache = null; APP.cnFundsCache = null; APP.h13fCache = null;
  APP.resourcesCache = null;
  APP.governanceCache = null;
}

window.runSourceCollect = async function (target) {
  if (APP.collectionBusy) return;
  APP.collectionBusy=true;
  showCollectionRunningBanner(`正在同步数据源 ${target}...`);
  try {
    const res = await fetchJSON(
      "/api/collection/source",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target, use_live_llm: true }),
      },
      100000
    );
    renderCollectionResult(res);
    await loadCollectView(true);
  } catch (err) {
    renderCollectionResult({ ok: false, status: "ERROR", message: err.message, step_logs: [] });
  } finally { APP.collectionBusy=false; }
};

async function runNLCollect() {
  const inst = document.getElementById("col-nl-input").value.trim();
  if (!inst || APP.collectionBusy) return;
  APP.collectionBusy=true;
  document.getElementById("btn-col-nl-run").disabled=true;
  showCollectionRunningBanner(`正在执行自然语言采集任务：${inst}`);
  try {
    const res = await fetchJSON(
      "/api/collection/nl",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ instruction: inst }),
      },
      360000
    );
    renderCollectionResult(res);
    await loadCollectView(true);
  } catch (err) {
    renderCollectionResult({ ok: false, status: "ERROR", message: err.message, step_logs: [] });
  } finally { APP.collectionBusy=false; document.getElementById("btn-col-nl-run").disabled=false; }
}

async function reviewCollection(approve) {
  const id=APP.pendingCollectionId;
  if (!id || APP.collectionBusy) return;
  APP.collectionBusy=true;
  try {
    const res=await fetchJSON("/api/collection/review",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({dataset_id:id,approve})});
    renderCollectionResult(res); await loadCollectView(true);
  } catch(err) { document.getElementById("col-res-headline").textContent=err.message; }
  finally { APP.collectionBusy=false; }
}

/* =========================================================================
   03 自建图表：ECharts BI Studio 构建器（动态数据集、多系列双轴、保存与加入看板）
   ========================================================================= */
async function loadStudioView() {
  await ensureBoardsLoaded();
  const dsSel = document.getElementById("bi-dataset");
  const prevDs = APP.pendingStudioDataset || dsSel.value || (APP.biDatasets[0]?.id ?? "");
  APP.pendingStudioDataset = null;

  dsSel.innerHTML = APP.biDatasets
    .map((d) => `<option value="${esc(d.id)}">${esc(d.name)}</option>`)
    .join("");
  if (prevDs && APP.biDatasets.some((d) => d.id === prevDs)) {
    dsSel.value = prevDs;
  }

  if (!APP.editingChartId && (!APP.biSeriesRows.length || dsSel.dataset.loadedDs !== dsSel.value)) {
    resetStudioForDataset(dsSel.value);
  }
  await refreshStudioPreview();
}

function getCurrentStudioDataset() {
  const dsId = document.getElementById("bi-dataset").value;
  return APP.biDatasets.find((d) => d.id === dsId) || APP.biDatasets[0] || null;
}

function resetStudioForDataset(dsId) {
  const ds = APP.biDatasets.find((d) => d.id === dsId) || APP.biDatasets[0];
  if (!ds) return;
  document.getElementById("bi-dataset").value = ds.id;
  document.getElementById("bi-dataset").dataset.loadedDs = ds.id;
  APP.editingChartId = null;

  const dims = ds.fields.filter((f) => f.role === "dimension" || f.kind !== "number");
  const nums = ds.fields.filter((f) => f.kind === "number");
  const xFields = dims.length ? dims : ds.fields;

  document.getElementById("bi-x").innerHTML = xFields
    .map((f) => `<option value="${esc(f.key)}">${esc(f.label)} (${esc(f.key)})</option>`)
    .join("");
  // Prefer period/year/date or stock_name/inst_name as default X
  const prefX = xFields.find((f) => ["period", "period_key", "time_period", "record_date", "year", "stock_name_cn", "inst_name_cn", "name_cn"].includes(f.key));
  if (prefX) document.getElementById("bi-x").value = prefX.key;
  document.getElementById("bi-sort").value = prefX && prefX.kind === "date" ? "asc" : "desc";

  document.getElementById("bi-group").innerHTML =
    `<option value="">不拆分分组</option>` +
    xFields.map((f) => `<option value="${esc(f.key)}">${esc(f.label)}</option>`).join("");

  const firstMeasure = nums[0]?.key || "";
  APP.biSeriesRows = firstMeasure
    ? [{ field: firstMeasure, label: "", axis: "left", mark: "bar", color: PALETTE[0], whereCol: "", whereVal: "" }]
    : [];
  APP.biFilterRows = [];
  renderStudioSeriesRows();
  renderStudioFilterRows();
}

function renderStudioSeriesRows() {
  const ds = getCurrentStudioDataset();
  if (!ds) return;
  const nums = ds.fields.filter((f) => f.kind === "number");
  const dims = ds.fields.filter((f) => f.kind !== "number");
  const box = document.getElementById("bi-series-list");

  box.innerHTML = APP.biSeriesRows
    .map(
      (sr, idx) => `
      <div class="series-row">
        <div class="series-row-top">
          <select onchange="updateSeriesRow(${idx}, 'field', this.value)">
            ${nums.map((nf) => `<option value="${esc(nf.key)}" ${nf.key === sr.field ? "selected" : ""}>${esc(nf.label)}${nf.unit ? ` (${esc(nf.unit)})` : ""}</option>`).join("")}
          </select>
          <select onchange="updateSeriesRow(${idx}, 'axis', this.value)">
            <option value="left" ${sr.axis === "left" ? "selected" : ""}>左轴</option>
            <option value="right" ${sr.axis === "right" ? "selected" : ""}>右轴</option>
          </select>
          <select onchange="updateSeriesRow(${idx}, 'mark', this.value)">
            <option value="bar" ${sr.mark === "bar" ? "selected" : ""}>柱体</option>
            <option value="line" ${sr.mark === "line" ? "selected" : ""}>折线</option>
          </select>
          <input type="color" class="series-color-input" value="${esc(sr.color || PALETTE[idx % PALETTE.length])}" onchange="updateSeriesRow(${idx}, 'color', this.value)" />
          <button class="icon-del-btn" type="button" title="移除该系列" onclick="removeSeriesRow(${idx})" ${APP.biSeriesRows.length <= 1 ? "disabled" : ""}>×</button>
        </div>
        <div class="series-row-sub">
          <input type="text" placeholder="系列显示名(可选)" value="${esc(sr.label === "—" ? "" : sr.label || "")}" onchange="updateSeriesRow(${idx}, 'label', this.value)" />
          <select onchange="updateSeriesSubFilterCol(${idx}, this.value)">
            <option value="">全量样本(无子筛选)</option>
            ${dims.map((dm) => `<option value="${esc(dm.key)}" ${dm.key === sr.whereCol ? "selected" : ""}>按 ${esc(dm.label)}</option>`).join("")}
          </select>
          <input type="text" list="bi-value-datalist" placeholder="子筛选值(可选)" value="${esc(sr.whereVal === "—" ? "" : sr.whereVal || "")}" onchange="updateSeriesRow(${idx}, 'whereVal', this.value)" />
        </div>
      </div>`
    )
    .join("");
}

window.updateSeriesRow = function (idx, key, val) {
  if (!APP.biSeriesRows[idx]) return;
  APP.biSeriesRows[idx][key] = val;
  refreshStudioPreview();
};

window.updateSeriesSubFilterCol = async function (idx, colKey) {
  if (!APP.biSeriesRows[idx]) return;
  APP.biSeriesRows[idx].whereCol = colKey;
  if (colKey) await populateDatalistForField(colKey);
};

window.removeSeriesRow = function (idx) {
  if (APP.biSeriesRows.length <= 1) return;
  APP.biSeriesRows.splice(idx, 1);
  renderStudioSeriesRows();
  refreshStudioPreview();
};

function renderStudioFilterRows() {
  const ds = getCurrentStudioDataset();
  if (!ds) return;
  const box = document.getElementById("bi-filter-list");
  if (!APP.biFilterRows.length) {
    box.innerHTML = `<div style="font-size:12.5px; color:var(--ink-muted);">未设置筛选条件</div>`;
    return;
  }
  box.innerHTML = APP.biFilterRows
    .map(
      (fr, idx) => `
      <div class="condition-row">
        <select onchange="updateFilterCol(${idx}, this.value)">
          ${ds.fields.map((f) => `<option value="${esc(f.key)}" ${f.key === fr.field ? "selected" : ""}>${esc(f.label)}</option>`).join("")}
        </select>
        <input type="text" list="bi-value-datalist" placeholder="输入或选择匹配值..." value="${esc(fr.value === "—" ? "" : fr.value || "")}" onchange="updateFilterVal(${idx}, this.value)" />
        <button class="icon-del-btn" type="button" onclick="removeFilterRow(${idx})">×</button>
      </div>`
    )
    .join("");
}

async function populateDatalistForField(fieldKey) {
  const ds = getCurrentStudioDataset();
  if (!ds || !fieldKey) return;
  try {
    const res = await fetchJSON(`/api/bi/datasets/${encodeURIComponent(ds.id)}/values/${encodeURIComponent(fieldKey)}`);
    document.getElementById("bi-value-datalist").innerHTML = (res.values || [])
      .map((v) => `<option value="${esc(v)}"></option>`)
      .join("");
  } catch (_) {}
}

window.updateFilterCol = async function (idx, colKey) {
  if (!APP.biFilterRows[idx]) return;
  APP.biFilterRows[idx].field = colKey;
  await populateDatalistForField(colKey);
};

window.updateFilterVal = function (idx, val) {
  if (!APP.biFilterRows[idx]) return;
  APP.biFilterRows[idx].value = val;
  refreshStudioPreview();
};

window.removeFilterRow = function (idx) {
  APP.biFilterRows.splice(idx, 1);
  renderStudioFilterRows();
  refreshStudioPreview();
};

function collectStudioSpec() {
  const ds = getCurrentStudioDataset();
  const measures = [...new Set(APP.biSeriesRows.map((s) => s.field).filter(Boolean))];
  const match = {};
  APP.biFilterRows.forEach((fr) => {
    if (fr.field && String(fr.value || "").trim() !== "") {
      match[fr.field] = String(fr.value).trim();
    }
  });

  const seriesCfg = APP.biSeriesRows.map((sr) => ({
    field: sr.field,
    label: (sr.label || "").trim(),
    axis: sr.axis || "left",
    mark: sr.mark || "bar",
    color: sr.color || PALETTE[0],
    where: sr.whereCol && String(sr.whereVal || "").trim() ? { [sr.whereCol]: String(sr.whereVal).trim() } : {},
  }));

  const mLabels = measures
    .map((m) => ds?.fields.find((f) => f.key === m)?.label || m)
    .join("与");
  const autoTitle = `${ds?.name || "数据集"} · ${mLabels}分析`;
  const title = document.getElementById("bi-title").value.trim() || autoTitle;

  return {
    title,
    binding: {
      dataset: ds?.id || "",
      kind: document.getElementById("bi-kind").value,
      x: document.getElementById("bi-x").value,
      group: document.getElementById("bi-group").value || null,
      measures,
      aggregation: document.getElementById("bi-agg").value,
      sort_dir: document.getElementById("bi-sort").value,
      top_n: Number(document.getElementById("bi-topn").value) || 15,
      match,
      series_config: seriesCfg,
      appearance: { color: seriesCfg[0]?.color || PALETTE[0], smooth: true, legend: true },
    },
  };
}

async function refreshStudioPreview(precomputed = null) {
  const spec = collectStudioSpec();
  if (!spec.binding.dataset || !spec.binding.x || !spec.binding.measures.length) return;
  document.getElementById("bi-preview-title").textContent = spec.title;
  const host = document.getElementById("bi-echart-canvas");
  try {
    const res = (precomputed && Array.isArray(precomputed.rows)) ? precomputed : await fetchJSON("/api/bi/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ spec }),
    });
    renderEChartFromPayload(host, spec, res);

    const fMap = Object.fromEntries((res.fields || []).map((f) => [f.key, f]));
    APP.biPreviewRowsFlat = (res.rows || []).map((r) => ({
      维度: r.x,
      ...(r.group ? { 分组: r.group } : {}),
      指标: fMap[r.metric]?.label || r.metric,
      数值: r.value,
      单位: fMap[r.metric]?.unit || "",
    }));
    document.getElementById("bi-preview-table").innerHTML = renderAutoTable(APP.biPreviewRowsFlat);
    return Boolean(res.rows?.length);
  } catch (err) {
    host.innerHTML = `<div style="color:var(--crimson-neg); padding:18px;">预览异常：${esc(err.message)}</div>`;
    return false;
  }
}

function loadChartSpecIntoStudio(spec, chartId = null, precomputed = null) {
  const b = spec.binding || {};
  if (!APP.biDatasets.some((d) => d.id === b.dataset)) throw Error("未找到推荐的数据集");
  const dsSel = document.getElementById("bi-dataset");
  dsSel.innerHTML = APP.biDatasets.map(d=>`<option value="${esc(d.id)}">${esc(d.name)}</option>`).join("");
  resetStudioForDataset(b.dataset);
  APP.editingChartId = chartId;
  document.getElementById("bi-title").value = spec.title || "";
  document.getElementById("bi-kind").value = b.kind || "bar";
  document.getElementById("bi-x").value = b.x || document.getElementById("bi-x").value;
  document.getElementById("bi-group").value = b.group || "";
  document.getElementById("bi-agg").value = b.aggregation || "sum";
  document.getElementById("bi-sort").value = b.sort_dir || "desc";
  document.getElementById("bi-topn").value = b.top_n || 15;

  if (b.series_config && b.series_config.length) {
    APP.biSeriesRows = b.series_config.map((sc, i) => {
      const wEntries = Object.entries(sc.where || {});
      return {
        field: sc.field,
        label: sc.label || "",
        axis: sc.axis || "left",
        mark: sc.mark || "bar",
        color: sc.color || PALETTE[i % PALETTE.length],
        whereCol: wEntries[0]?.[0] || "",
        whereVal: wEntries[0]?.[1] || "",
      };
    });
  } else if (b.measures && b.measures.length) {
    APP.biSeriesRows = b.measures.map((m, i) => ({
      field: m,
      label: "",
      axis: "left",
      mark: i === 0 ? "bar" : "line",
      color: PALETTE[i % PALETTE.length],
      whereCol: "",
      whereVal: "",
    }));
  }
  APP.biFilterRows = Object.entries(b.match || {}).map(([k, v]) => ({ field: k, value: String(v) }));
  renderStudioSeriesRows();
  renderStudioFilterRows();
  return refreshStudioPreview(precomputed);
}

async function saveCurrentStudioChart() {
  const spec = collectStudioSpec();
  const msgEl = document.getElementById("bi-status-msg");
  const url = APP.editingChartId ? `/api/bi/charts/${encodeURIComponent(APP.editingChartId)}` : "/api/bi/charts";
  const method = APP.editingChartId ? "PUT" : "POST";
  const res = await fetchJSON(url, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ spec }),
  });
  APP.editingChartId = res.chart.id;
  await ensureBoardsLoaded();
  msgEl.innerHTML = `<span class="val-pos">已保存图表「${esc(res.chart.title)}」</span>`;
  return res.chart;
}

window.loadSavedChartById = function (cid) {
  const ch = APP.biSavedCharts.find((x) => x.id === cid);
  if (ch) {
    loadChartSpecIntoStudio(ch.spec, ch.id);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
};

window.deleteSavedChartById = async function (cid) {
  if(!confirm("删除图表将同时移除各看板中的引用，确定删除？")) return;
  await fetchJSON(`/api/bi/charts/${encodeURIComponent(cid)}`, { method: "DELETE" });
  if (APP.editingChartId === cid) APP.editingChartId = null;
  await ensureBoardsLoaded();
};

/* =========================================================================
   04 智能问数：统一查询全部已发布研究数据 + 缺数衔接智能采集
   ========================================================================= */
function buildAutoQueryChart(rows) {
  if (!rows || rows.length < 2 || rows.length > 25) return "";
  const cols = Object.keys(rows[0]);
  const labelCol = cols.find((c) => typeof rows[0][c] === "string");
  const numCol = cols.find((c) => typeof rows[0][c] === "number" && !c.includes("年") && !c.includes("排名") && !c.includes("版本"));
  if (!labelCol || !numCol) return "";

  const top = rows.slice(0, 10);
  const maxV = Math.max(...top.map((r) => Math.abs(Number(r[numCol]) || 0)), 1) * 1.15;
  const w = 640, h = 24 + top.length * 24;
  let bars = "";
  top.forEach((r, i) => {
    const y = 10 + i * 24;
    const v = Number(r[numCol]) || 0;
    const bw = Math.max(4, (Math.abs(v) / maxV) * 320);
    bars += `<g><text x="175" y="${y + 13}" text-anchor="end" font-size="11.8" fill="#141d29">${esc(String(r[labelCol]).slice(0, 14))}</text><rect x="184" y="${y + 2}" width="${bw.toFixed(1)}" height="14" rx="2" fill="${v >= 0 ? "#183661" : "#a62c2b"}"/><text x="${190 + bw}" y="${y + 13}" font-size="11" font-family="monospace" fill="#425064">${v.toLocaleString()}</text></g>`;
  });
  return `
    <div class="chart-box" style="margin:14px 0; padding:14px 18px;">
      <div class="chart-head" style="margin-bottom:6px;">
        <span class="chart-title" style="font-size:15px;">查询结果可视化对照：${esc(numCol)}</span>
        <span class="chart-unit">按 ${esc(labelCol)} 对比</span>
      </div>
      <svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${bars}</svg>
    </div>`;
}

window.handoffToCollection = async function (suggestedPrompt) {
  await switchView("collect");
  // Activate NL collection tab and pre-fill prompt for researcher confirmation (never auto-crawl behind user's back!)
  const inp = document.getElementById("col-nl-input");
  inp.value = suggestedPrompt || "";
  inp.focus();
};

async function executeNLQuery() {
  const q = document.getElementById("nl-question-input").value.trim();
  if (!q || APP.queryBusy || APP.configBusy) return;
  const box = document.getElementById("query-output-container");
  APP.queryBusy = true;
  document.getElementById("btn-exec-nl").disabled = true;
  document.querySelectorAll("#view-query .quick-chip").forEach((b) => (b.disabled = true));
  APP.lastExportRows = [];
  APP.lastMarkdown = "";
  box.innerHTML = `<div style="color:var(--ink-muted); padding:16px 0;">正在检索指标字典、执行数据库核验查询并生成研究结论...</div>`;

  try {
    const data = await fetchJSON(
      "/api/ask",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: q, mode: "enhanced_v2" }),
      },
      105000
    );

    APP.lastExportRows = data.ok ? data.facts || [] : [];
    APP.lastMarkdown = data.markdown_export || "";

    if (!data.ok) {
      box.innerHTML = `<div style="color:var(--crimson-neg); padding:12px 0;">查询未完成：${esc(data.error || "请稍后重试")}</div>`;
      return;
    }

    const answerSentence = data.natural_answer || data.fact_summary || "";
    let collectLinkHtml = "";
    if (data.can_collect) {
      const promptToFill = data.gap_fill_action?.nl_command || data.suggested_collection_prompt || q;
      collectLinkHtml = `
        <div class="gap-action-box">
          <div style="font-size:14.5px; color:var(--ink-secondary);">
            当前研究数据库暂未收录该项或该期明细数据。如需从外部公开渠道补充采集入库，可前往智能数据采集确认执行。
          </div>
          <button class="btn-flat btn-navy" type="button" onclick="handoffToCollection('${esc(promptToFill)}')">采集相关数据</button>
        </div>`;
    }

    let tableHtml = "";
    if (data.is_refusal) {
      tableHtml = "";
    } else if (data.incomparable_groups && data.incomparable_groups.length > 0) {
      tableHtml = data.incomparable_groups
        .map(
          (g) => `
          <div class="section-bar"><div class="section-heading">${esc(g.group_title)}</div></div>
          <div class="table-container">${renderAutoTable(g.rows)}</div>`
        )
        .join("");
    } else if (data.facts && data.facts.length > 0) {
      tableHtml = `${buildAutoQueryChart(data.facts)}<div class="table-container">${renderAutoTable(data.facts)}</div>`;
    } else {
      tableHtml = `<div style="padding:14px 16px; background:#f8fafc; border:1px solid var(--border-hairline); color:var(--ink-secondary);">未找到匹配数据，不代表数值为零。</div>`;
    }

    const notes = (data.caliber_warnings || []).map((w, i) => `${i + 1}) ${esc(w)}`).join("<br/>");
    box.innerHTML = `
      <div class="nl-conclusion-card" style="${data.is_refusal ? "border-left-color:var(--ochre-accent); background:#fffcf5;" : ""}">
        <div class="nl-conclusion-tag">${data.is_refusal ? "数据覆盖范围说明" : "研究结论"}</div>
        <div class="nl-conclusion-text">${esc(answerSentence)}</div>
      </div>
      ${collectLinkHtml}
      ${tableHtml}
      <div class="query-meta-footer">
        <div><strong>数据来源：</strong>${esc(data.source_caption || "研究数据库已核验监管与行业统计源")}</div>
        <div><strong>统计口径：</strong>${esc(data.scope_caption || "按统一标准指标字典与可比分组口径")}</div>
      </div>
      <details class="clean-note" style="margin-top:8px;">
        <summary>展开口径说明与只读 SQL 语句</summary>
        <div class="note-body">
          ${notes ? `<div style="margin-bottom:8px;">${notes}</div>` : ""}
          <pre class="sql-editor" style="margin:0; overflow-x:auto;">${esc(data.sql)}</pre>
        </div>
      </details>`;
  } catch (err) {
    box.innerHTML = `<div style="color:var(--crimson-neg); padding:12px 0;">查询异常：${esc(err.message)}</div>`;
  } finally {
    APP.queryBusy = false;
    document.getElementById("btn-exec-nl").disabled = false;
    document.querySelectorAll("#view-query .quick-chip").forEach((b) => (b.disabled = false));
  }
}

async function executeRawSQL() {
  const sql = document.getElementById("raw-sql-textarea").value.trim();
  const box = document.getElementById("query-output-container");
  const res = await fetchJSON("/api/sql", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ sql }),
  });
  if (!res.ok) {
    box.innerHTML = `<div style="color:var(--crimson-neg); padding:10px 0;">安全只读拦截：${esc(res.error)}</div>`;
    return;
  }
  APP.lastExportRows = res.rows;
  box.innerHTML = `
    <div style="font-size:14px; color:var(--ink-muted); margin-bottom:8px;">SQL 执行完成，共返回 ${res.row_count} 行记录</div>
    <div class="table-container">${renderAutoTable(res.rows)}</div>`;
}

/* =========================================================================
   05 数据资源中心：数据资源总览 / 指标字典 / 数据库与接口
   ========================================================================= */
async function loadResourcesView(force = false) {
  if (!APP.resourcesCache || force) {
    APP.resourcesCache = await fetchJSON("/api/resources/overview");
  }
  renderResourcesCatalogTab();
  renderResourcesDictTab();
  renderResourcesDBTab();
}

function renderResourcesCatalogTab() {
  const d = APP.resourcesCache;
  if (!d) return;
  const s = d.summary;
  document.getElementById("res-summary-kpis").innerHTML = `
    <div class="kpi-card">
      <div class="kpi-label">已接入数据源</div>
      <div class="kpi-val">${s.connected_sources} 个</div>
      <div class="kpi-sub">全部登记来源共 ${s.total_sources} 个</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">待授权 / 访问受限源</div>
      <div class="kpi-val">${s.pending_or_restricted_sources} 个</div>
      <div class="kpi-sub">区分已接入、待授权与仅盘点</div>
    </div>
    <div class="kpi-card accent-teal">
      <div class="kpi-label">已发布研究数据集</div>
      <div class="kpi-val">${s.published_datasets} 个</div>
      <div class="kpi-sub">可直接用于自建图表与智能问数</div>
    </div>
    <div class="kpi-card accent-teal">
      <div class="kpi-label">统一标准指标字典</div>
      <div class="kpi-val">${s.metrics_count} 项</div>
      <div class="kpi-sub">含新采集自动同步指标</div>
    </div>
    <div class="kpi-card accent-ochre">
      <div class="kpi-label">内部数仓盘点表</div>
      <div class="kpi-val">${s.dw_catalog_tables} 张表</div>
      <div class="kpi-sub">覆盖 ${s.dw_catalog_columns.toLocaleString()} 个原始字段</div>
    </div>`;

  const kw = APP.resourceSearchTerm;
  const dsList = (d.datasets || []).filter(
    (x) =>
      !kw ||
      x.name.toLowerCase().includes(kw) ||
      x.id.toLowerCase().includes(kw) ||
      (x.fields || []).some((f) => f.label.toLowerCase().includes(kw) || f.key.toLowerCase().includes(kw))
  );

  document.getElementById("res-datasets-table").innerHTML = `
    <table class="fin-table">
      <thead><tr><th>数据集</th><th class="num">记录数</th><th>操作</th></tr></thead>
      <tbody>
        ${dsList
          .map(
            (ds) => `<tr>
              <td><strong>${esc(ds.name)}</strong><details><summary>详情</summary>${esc(ds.description)}<br/>${esc(ds.id)}</details></td>
              <td class="num"><strong>${(ds.row_count || 0).toLocaleString()}</strong></td>

              <td>
                <div style="display:flex; gap:6px;">
                  <button class="btn-flat" style="height:28px; padding:0 9px; font-size:12.5px;" type="button" onclick="previewDatasetSample('${esc(ds.table_name)}', '${esc(ds.name)}')">样本预览</button>
                  <button class="btn-flat" style="height:28px; padding:0 9px; font-size:12.5px;" type="button" onclick="jumpDatasetToStudio('${esc(ds.id)}')">创建图表</button>
                  <button class="btn-flat" style="height:28px; padding:0 9px; font-size:12.5px;" type="button" onclick="jumpDatasetToAsk('${esc(ds.name)}')">智能问数</button>
                </div>
              </td>
            </tr>`
          )
          .join("")}
      </tbody>
    </table>`;

  const stFilter = document.getElementById("res-src-status-filter").value;
  const srcs = (d.sources || []).filter((x) => !stFilter || x.access_status === stFilter);
  document.getElementById("res-sources-table").innerHTML = `
    <table class="fin-table">
      <thead><tr><th>源编码</th><th>数据源名称</th><th>状态</th><th>覆盖范围</th><th>接入方式</th><th>频率</th><th>使用边界与备注</th></tr></thead>
      <tbody>
        ${srcs
          .map(
            (sr) => `<tr>
              <td><span class="code-tag">${esc(sr.source_id)}</span></td>
              <td><strong>${esc(sr.source_name)}</strong></td>
              <td><span class="status-badge ${sr.access_status === "CONNECTED" ? "badge-ok" : sr.access_status === "PENDING_AUTH" ? "badge-warn" : "badge-info"}">${esc(statusCN(sr.access_status))}</span></td>
              <td class="wrap-cell" style="font-size:13px;">${esc(sr.coverage_scope)}</td>
              <td class="wrap-cell" style="font-size:13px;">${esc(sr.access_method)}</td>
              <td class="num">${esc(sr.update_frequency)}</td>
              <td class="wrap-cell" style="font-size:12.5px; color:var(--ink-secondary);">${esc(sr.notes || sr.license_and_ai_constraints)}</td>
            </tr>`
          )
          .join("")}
      </tbody>
    </table>`;
}

window.previewDatasetSample = async function (tableName, dsTitle) {
  const res = await fetchJSON(`/api/resources/dataset-sample/${encodeURIComponent(tableName)}`);
  const box = document.getElementById("res-sample-box");
  box.style.display = "block";
  document.getElementById("res-sample-title").textContent = `${dsTitle} · 数据预览`;
  document.getElementById("res-sample-table").innerHTML = renderAutoTable(res.rows || []);
  box.scrollIntoView({ behavior: "smooth", block: "nearest" });
};

window.jumpDatasetToStudio = async function (dsId) {
  APP.pendingStudioDataset = dsId;
  APP.editingChartId = null;
  await switchView("studio");
};

window.jumpDatasetToAsk = async function (dsName) {
  await switchView("query");
  document.getElementById("query-type-select").value = "nl";
  document.getElementById("nl-input-bar").style.display = "block";
  document.getElementById("raw-sql-bar").style.display = "none";
  const inp = document.getElementById("nl-question-input");
  inp.value = `请总结「${dsName}」中最新一期的核心指标数据排名或趋势`;
  inp.focus();
};

function renderResourcesDictTab() {
  const d = APP.resourcesCache;
  if (!d) return;
  const kw = (document.getElementById("dict-search-input").value || "").trim().toLowerCase();
  const list = (d.metrics || []).filter(
    (m) =>
      !kw ||
      m.metric_code.toLowerCase().includes(kw) ||
      m.metric_name_cn.toLowerCase().includes(kw) ||
      (m.domain_category || "").toLowerCase().includes(kw) ||
      (m.definition_cn || "").toLowerCase().includes(kw)
  );
  document.getElementById("table-metric-dict").innerHTML = `
    <table class="fin-table">
      <thead><tr><th>指标编码</th><th>指标名称</th><th>业务域</th><th>标准单位</th><th>频率</th><th>计算逻辑 / 来源</th><th>定义与统计范围</th><th>可比性说明</th></tr></thead>
      <tbody>
        ${list
          .map(
            (m) => `<tr>
              <td><span class="code-tag">${esc(m.metric_code)}</span></td>
              <td><strong>${esc(m.metric_name_cn)}</strong><br/><span style="font-size:12px; color:var(--ink-muted);">${esc(m.metric_name_en)}</span></td>
              <td>${esc(m.domain_category)}</td>
              <td><span class="code-tag">${esc(m.standard_unit_cn)}</span></td>
              <td class="num">${esc(m.frequency)}</td>
              <td style="font-family:var(--font-num); font-size:12.5px;">${esc(m.formula_expr || "原值直采")}</td>
              <td class="wrap-cell" style="font-size:13px;">${esc(m.definition_cn)}<br/><span style="color:var(--ink-muted);">范围：${esc(m.statistical_scope)}</span></td>
              <td class="wrap-cell" style="font-size:13px; color:var(--ink-secondary);"><span class="status-badge ${m.comparability_level === "HIGH" ? "badge-ok" : "badge-warn"}">${esc(m.comparability_level)}</span> ${esc(m.incomparability_warning)}</td>
            </tr>`
          )
          .join("")}
      </tbody>
    </table>`;
}

function renderResourcesDBTab() {
  const d = APP.resourcesCache;
  if (!d) return;
  document.getElementById("res-db-tables-grid").innerHTML = (d.db_tables || [])
    .map(
      (t) => `
      <div class="schema-card">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
          <div>
            <strong style="font-size:15px; color:var(--navy-primary);">${esc(t.table_name)}</strong>
            <div style="font-size:13px; color:var(--ink-secondary); margin-top:2px;">${esc(t.description)}</div>
          </div>
          <div style="display:flex; align-items:center; gap:8px; flex-shrink:0;">
            <span style="font-family:var(--font-num); font-size:13px; color:var(--ink-muted);">${t.row_count.toLocaleString()} 行</span>
            <button class="btn-flat" style="height:28px; padding:0 9px; font-size:12.5px;" type="button" onclick="jumpToTableSQL('${esc(t.table_name)}')">SQL预览</button>
          </div>
        </div>
        <div style="margin-top:8px; display:flex; flex-wrap:wrap; gap:5px;">
          ${t.columns.slice(0, 10).map((c) => `<span class="code-tag" style="font-size:12px;">${esc(c.name)}</span>`).join("")}
        </div>
      </div>`
    )
    .join("");
  loadWarehouseList();
}

window.jumpToTableSQL = async function (tableName) {
  await switchView("query");
  document.getElementById("query-type-select").value = "sql";
  document.getElementById("nl-input-bar").style.display = "none";
  document.getElementById("raw-sql-bar").style.display = "block";
  document.getElementById("raw-sql-textarea").value = `SELECT * FROM "${tableName}" LIMIT 20;`;
  executeRawSQL();
};

async function loadWarehouseList() {
  const vendor = document.getElementById("dw-vendor-filter").value;
  const domain = document.getElementById("dw-domain-filter").value;
  const search = document.getElementById("dw-search-input").value.trim();
  const qs = new URLSearchParams();
  if (vendor) qs.set("vendor", vendor);
  if (domain) qs.set("domain", domain);
  if (search) qs.set("search", search);

  const data = await fetchJSON(`/api/warehouse/tables?${qs.toString()}`);
  if (!APP.dwDomainsLoaded && data.domains) {
    const sel = document.getElementById("dw-domain-filter");
    data.domains.forEach((dm) => {
      const opt = document.createElement("option");
      opt.value = dm;
      opt.textContent = dm;
      sel.appendChild(opt);
    });
    APP.dwDomainsLoaded = true;
  }
  document.getElementById("dw-count-label").textContent = `共匹配 ${data.tables.length} 张物理表`;
  document.getElementById("dw-table-list").innerHTML = `
    <table class="fin-table">
      <thead><tr><th>供应商</th><th>物理表名与中文注释</th><th class="num">列数</th></tr></thead>
      <tbody>
        ${data.tables
          .map(
            (t) => `<tr class="${APP.activeDWTable === t.table_name ? "row-selected" : ""}" style="cursor:pointer;" onclick="inspectDWTable('${esc(t.table_name)}')">
              <td><span class="code-tag">${esc(t.vendor)}</span></td>
              <td><strong>${esc(t.table_name)}</strong><br/><span style="font-size:12.5px; color:var(--ink-muted);">${esc(t.table_comment_cn)}</span></td>
              <td class="num">${t.column_count}</td>
            </tr>`
          )
          .join("")}
      </tbody>
    </table>`;
  if (data.tables.length > 0 && !APP.activeDWTable) {
    inspectDWTable(data.tables[0].table_name);
  }
}

window.inspectDWTable = async function (tableName) {
  APP.activeDWTable = tableName;
  const detail = document.getElementById("dw-table-detail");
  const data = await fetchJSON(`/api/warehouse/table/${encodeURIComponent(tableName)}`);
  const t = data.table;
  const prevCols = (t.preview && t.preview.columns) || [];
  const prevRows = (t.preview && t.preview.rows) || [];
  const previewHtml = prevCols.length
    ? `<table class="fin-table"><thead><tr>${prevCols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${prevRows.map((r) => `<tr>${prevCols.map((_, i) => `<td>${esc(r[i])}</td>`).join("")}</tr>`).join("")}</tbody></table>`
    : `<div style="color:var(--ink-muted);">无预览样本</div>`;

  detail.innerHTML = `
    <div style="border-bottom:1px solid var(--border-hairline); padding-bottom:10px; margin-bottom:14px;">
      <div style="font-size:17px; font-weight:700; color:var(--navy-primary);">${esc(t.schema_name)}.${esc(t.table_name)}</div>
      <div style="font-size:14px; color:var(--ink-secondary); margin-top:4px;">${esc(t.table_comment_cn)} ｜ 供应商：${esc(t.vendor)} ｜ 业务域：${esc(t.domain_group)} ｜ 字段数：${t.column_count}</div>
    </div>
    <div class="section-heading" style="margin-bottom:8px;">字段结构 (${data.columns.length})</div>
    <div class="table-container" style="max-height:260px; overflow-y:auto; margin-bottom:16px;">
      <table class="fin-table">
        <thead><tr><th class="num">#</th><th>英文字段名</th><th>推断类型</th><th>样本值</th></tr></thead>
        <tbody>${data.columns.map((c) => `<tr><td class="num">${c.ordinal_pos}</td><td><strong>${esc(c.column_name)}</strong></td><td><span class="code-tag">${esc(c.sample_type)}</span></td><td>${esc(c.sample_value)}</td></tr>`).join("")}</tbody>
      </table>
    </div>
    <div class="section-heading" style="margin-bottom:8px;">样本数据预览</div>
    <div class="table-container">${previewHtml}</div>`;
};

/* =========================================================================
   06 数据治理中心：字段映射 / 质量检查与异常隔离 / 入库与历史修订溯源
   ========================================================================= */
async function loadGovernanceView(force = false) {
  if (!APP.governanceCache || force) {
    APP.governanceCache = await fetchJSON("/api/governance/overview");
  }
  const d = APP.governanceCache;

  // Tab 1: Field Mappings
  document.getElementById("gov-mappings-table").innerHTML = `
    <table class="fin-table">
      <thead><tr><th>数据源</th><th>原始字段名 / 多语种标签</th><th>映射标准指标</th><th class="num">单位换算乘数</th><th>口径差异与合并说明</th><th>状态</th><th>人工复核</th></tr></thead>
      <tbody>
        ${(d.mappings || [])
          .map(
            (m) => `<tr>
              <td><span class="code-tag">${esc(m.source_id)}</span></td>
              <td><strong>${esc(m.source_field_name)}</strong><br/><span style="font-size:12px; color:var(--ink-muted);">${esc(m.source_field_label)}</span></td>
              <td><strong>${esc(m.metric_name_cn || m.proposed_cn_name)}</strong> (${esc(m.standard_unit_cn || m.source_unit)})</td>
              <td class="num">${fmtNum(m.unit_multiplier_to_std, 4)}</td>
              <td class="wrap-cell" style="font-size:13px;">${esc(m.caliber_diff_note)}</td>
              <td><span class="status-badge ${m.review_status === "APPROVED" || m.review_status === "VERIFIED" ? "badge-ok" : "badge-warn"}">${esc(statusCN(m.review_status))}</span></td>
              <td>
                <div style="display:flex; gap:5px;">
                  ${["APPROVED","VERIFIED"].includes(m.review_status) ? `<button class="btn-flat" onclick="reviewFieldMapping(${m.mapping_id}, 'PENDING_REVIEW')">重新审核</button>` : `<button class="btn-flat" onclick="reviewFieldMapping(${m.mapping_id}, 'APPROVED')">确认映射</button><button class="btn-flat" onclick="reviewFieldMapping(${m.mapping_id}, 'REJECTED')">拒绝</button>`}
                </div>
              </td>
            </tr>`
          )
          .join("")}
      </tbody>
    </table>`;

  // Tab 2: Quarantine + DQ Issues
  const allQuar = d.quarantined_observations || [];
  const handledObs = new Set(d.handled_observation_ids || []);
  const quar = allQuar.filter(q=>!handledObs.has(q.obs_id));
  document.getElementById("gov-quarantine-table").innerHTML = quar.length
    ? `<table class="fin-table">
        <thead><tr><th>数据源</th><th>研究对象</th><th>指标名称</th><th class="num">统计期</th><th>入库值</th><th>当前状态</th><th>异常与缺失标签说明</th><th>复核操作</th></tr></thead>
        <tbody>
          ${quar
            .map(
              (q) => `<tr>
                <td><span class="code-tag">${esc(q.source_code)}</span></td>
                <td><strong>${esc(q.entity_or_market)}</strong></td>
                <td>${esc(q.metric_name_cn)}</td>
                <td class="num">${esc(q.period_key)}</td>
                <td class="num"><span class="status-badge badge-warn">${q.value_raw !== null ? q.value_raw : "NULL (缺失)"}</span></td>
                <td><span class="status-badge badge-warn">${esc(statusCN(q.review_status))}</span></td>
                <td class="wrap-cell" style="font-size:13px;">${esc(q.comparability_note)}</td>
                <td>
                  <div style="display:flex;gap:5px;white-space:nowrap;">
                    <button class="btn-flat" type="button" onclick="reviewGovObs(${q.obs_id}, 'PUBLISHED')">确认</button>
                    <button class="btn-flat" type="button" onclick="reviewGovObs(${q.obs_id}, 'REJECTED')">拒绝</button>
                  </div>
                </td>
              </tr>`
            )
            .join("")}
        </tbody>
      </table>`
    : `<div style="padding:14px; color:var(--ink-muted);">当前无待审隔离观测记录。</div>`;

  const pendingTable=document.getElementById('gov-pending-collections');
  const handledBatches=new Set(d.handled_collection_ids || []);
  const pending=(d.pending_collections || []).filter(x=>!handledBatches.has(x.pending_id));
  pendingTable.innerHTML=pending.length?`<table class="fin-table"><thead><tr><th>待审核采集批次</th><th>记录数</th><th>原始资料</th><th>复核操作</th></tr></thead><tbody>${pending.map(x=>`<tr><td><details><summary>${esc(x.dataset_name)}</summary>${renderAutoTable(x.preview_rows || [])}</details></td><td>${esc(x.summary?.extracted || x.summary?.quarantined || 0)}</td><td><a href="${esc(x.source_url)}" target="_blank" rel="noopener noreferrer">核对原文</a></td><td><div style="display:flex;gap:5px;white-space:nowrap;"><button type="button" class="btn-flat" data-review-batch="${esc(x.pending_id)}" data-approve="true">确认</button><button type="button" class="btn-flat" data-review-batch="${esc(x.pending_id)}" data-approve="false">拒绝</button></div></td></tr>`).join('')}</tbody></table>`:'';
  pendingTable.querySelectorAll('[data-review-batch]').forEach(b=>b.onclick=async()=>{
    try {
      await fetchJSON('/api/collection/review',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({dataset_id:b.dataset.reviewBatch,approve:b.dataset.approve==='true'})});
      APP.colOverview=null; APP.resourcesCache=null; await loadGovernanceView(true);
    } catch(e){alert(e.message)}
  });
  document.getElementById("gov-dq-table").innerHTML = `
    <table class="fin-table">
      <thead><tr><th>规则编码</th><th>检查项</th><th>涉及对象</th><th>原始异常描述</th><th>处理方式与口径解释</th><th>状态</th><th>操作</th></tr></thead>
      <tbody>
        ${(d.dq_issues || []).filter(x=>x.review_status!=="CONFIRMED_HANDLED" && !allQuar.some(q=>handledObs.has(q.obs_id) && x.source_reference===`OBS_UID::${q.obs_uid}`))
          .map(
            (x) => `<tr>
              <td><span class="code-tag">${esc(x.rule_code)}</span></td>
              <td><strong>${esc(x.rule_name_cn)}</strong></td>
              <td>${esc(x.entity_id)}</td>
              <td class="wrap-cell" style="font-size:13px;">${esc(x.raw_value_desc)}</td>
              <td class="wrap-cell" style="font-size:13px; color:var(--ink-secondary);">${esc(x.ai_explanation)}</td>
              <td><span class="status-badge ${x.review_status === "CONFIRMED_HANDLED" ? "badge-ok" : "badge-info"}">${esc(statusCN(x.review_status))}</span></td>
              <td>${quar.some(q=>x.source_reference===`OBS_UID::${q.obs_uid}`)?`<button class="btn-flat gov-review-btn" type="button" onclick="ackGovItem('OBSERVATION', ${quar.find(q=>x.source_reference===`OBS_UID::${q.obs_uid}`).obs_id})">确认已处理</button>`:`<button class="btn-flat gov-review-btn" type="button" onclick="reviewGovDQ(${x.issue_id}, 'CONFIRMED_HANDLED')">确认已处理</button>`}</td>
            </tr>`
          )
          .join("")}
      </tbody>
    </table>`;

  // Tab 3: Revisions + Raw Doc Side-by-Side + Spot Checks + Run Logs
  const revs = d.revisions || [];
  document.getElementById("gov-revisions-table").innerHTML = revs.length
    ? `<table class="fin-table">
        <thead><tr><th>市场/对象</th><th>类别</th><th>指标</th><th class="num">期间</th><th class="num">初版数值 (v1)</th><th>初版文件定位</th><th class="num">最新生效值 (v2)</th><th class="num">修订差额</th><th>官方回溯修订说明</th></tr></thead>
        <tbody>
          ${revs
            .map(
              (r) => `<tr>
                <td><strong>${esc(r.entity_or_market)}</strong></td>
                <td><strong>${esc(r.fund_category)}</strong></td>
                <td>${esc(r.metric_name_cn)}</td>
                <td class="num"><span class="code-tag">${esc(r.period_key)}</span></td>
                <td class="num">${fmtNum(r.v1_value_raw, 1)} ${esc(r.unit_raw)}</td>
                <td style="font-size:12.5px;">${esc(r.v1_doc_id)} · ${esc(r.v1_loc)}</td>
                <td class="num"><strong>${fmtNum(r.value_raw, 1)} ${esc(r.unit_raw)}</strong></td>
                <td class="num"><span class="val-pos">${fmtNum(r.revision_delta, 1, true)} ${esc(r.unit_raw)}</span></td>
                <td class="wrap-cell" style="font-size:13px;">${esc(r.revision_note)}</td>
              </tr>`
            )
            .join("")}
        </tbody>
      </table>`
    : `<div style="padding:14px; color:var(--ink-muted);">暂无跨期修订记录。</div>`;

  const docs = d.documents || [];
  const docSel = document.getElementById("gov-doc-select");
  if (docs.length) {
    const prevDoc = docSel.value;
    docSel.innerHTML = docs.map((dc) => `<option value="${esc(dc.doc_id)}">${esc(dc.doc_title)} (${esc(dc.file_format)})</option>`).join("");
    if (prevDoc && docs.some((x) => x.doc_id === prevDoc)) docSel.value = prevDoc;
    syncGovDocPages();
  }

  const combinedSpots = [
    ...(d.spot_checks_overseas || []).map((s) => ({
      数据源: s.source,
      核验对象与期间: s.item,
      数据库入库值: s.db_value,
      存档原件与定位: `${s.raw_file} · ${s.locator}`,
      原件核对证据: s.raw_evidence,
      状态: s.status,
    })),
    ...(d.spot_checks_10k || []).map((s) => ({
      数据源: s.source_id,
      核验对象与期间: `${s.entity} · ${s.metric} (${s.year})`,
      数据库入库值: String(s.db_std_value),
      存档原件与定位: "SEC Form 10-K / XBRL",
      原件核对证据: `原件披露值 ${s.raw_sample_value}（偏差 ${s.diff}）`,
      状态: s.status,
    })),
  ];
  document.getElementById("gov-spot-table").innerHTML = renderAutoTable(combinedSpots);

  document.getElementById("gov-runs-table").innerHTML = renderAutoTable(
    (d.collection_runs || []).map((r) => ({
      批次: r.run_id,
      触发方式: r.trigger_mode,
      数据源: r.source_code,
      完成时间: r.finished_at,
      状态: r.status,
      抽取条数: r.records_extracted,
      新增入库: r.records_inserted,
      历史修订: r.records_revised,
      幂等跳过: r.records_deduped,
      缺失隔离: r.records_quarantined,
      摘要: r.detail_message,
    }))
  );
}

function syncGovDocPages() {
  const docs = APP.governanceCache?.documents || [];
  const doc = docs.find((x) => x.doc_id === document.getElementById("gov-doc-select").value) || docs[0];
  if (!doc) return;
  const pSel = document.getElementById("gov-doc-page-select");
  pSel.innerHTML = (doc.preview_pages || []).map((p, idx) => `<option value="${idx}">${esc(p.label)}</option>`).join("");
  renderGovDocSideBySide();
}

async function renderGovDocSideBySide() {
  const docs = APP.governanceCache?.documents || [];
  const doc = docs.find((x) => x.doc_id === document.getElementById("gov-doc-select").value) || docs[0];
  if (!doc) return;
  const pIdx = Number(document.getElementById("gov-doc-page-select").value) || 0;
  const pageObj = (doc.preview_pages || [])[pIdx] || { text: "无预览片段" };
  document.getElementById("gov-doc-meta-bar").innerHTML = `
    本地路径：<code>${esc(doc.local_rel_path)}</code> ｜ 大小：${(doc.byte_size / 1024).toFixed(1)} KB ｜ SHA256：<code>${esc(doc.sha256_hash.slice(0, 16))}...</code> ｜ <a href="${esc(doc.official_url)}" target="_blank" rel="noopener" style="color:var(--steel-accent);">查看原始链接</a>`;
  document.getElementById("gov-raw-doc-pane").textContent = pageObj.text;

  if (!APP.colOverview) APP.colOverview = await fetchJSON("/api/collection/overview");
  const obs = (APP.colOverview.observations || []).filter(
    (o) => o.doc_id === doc.doc_id || (doc.source_code === "SEC_NPORT_XML" && o.source_code === "SEC_NPORT_XML")
  );
  if (obs.length) {
    document.getElementById("gov-doc-obs-table").innerHTML = `
      <table class="fin-table">
        <thead><tr><th>对象/类别</th><th>指标与期间</th><th class="num">原值与单位</th><th>定位</th><th>状态</th></tr></thead>
        <tbody>${obs.map((o) => `<tr><td><strong>${esc(o.fund_category)}</strong></td><td>${esc(o.metric_name_cn)} (${esc(o.period_key)} v${o.version_no})</td><td class="num"><strong>${o.value_raw !== null ? fmtNum(o.value_raw, 2) : "NULL"}</strong> ${esc(o.unit_raw)}</td><td style="font-size:12px;">${esc(o.page_or_table_loc)}</td><td><span class="status-badge ${o.review_status === "PUBLISHED" ? "badge-ok" : "badge-warn"}">${esc(o.review_status)}</span></td></tr>`).join("")}</tbody>
      </table>`;
  } else {
    const pane = document.getElementById("gov-doc-obs-table");
    const current = () => document.getElementById("gov-doc-select").value === doc.doc_id;
    if (!current()) return;
    if (doc.sample_table) {
      try {
        const sample = await fetchJSON(`/api/resources/dataset-sample/${encodeURIComponent(doc.sample_table)}`);
        if (current()) pane.innerHTML = renderAutoTable(sample.rows || []);
      } catch (err) {
        if (current()) pane.textContent = "读取已发布明细失败：" + err.message;
      }
    } else {
      pane.textContent = "此原件已归档，可核对原文。目前没有可展示的已发布明细。";
    }
  }
}

window.reviewFieldMapping = async function (mappingId, newStatus) {
  try { await fetchJSON("/api/mappings/review", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mapping_id: mappingId, review_status: newStatus }),
  });
  APP.resourcesCache=null;await loadGovernanceView(true); } catch(e) {alert(e.message)}
};

window.openObservationReview=async function(obsId){
  const d=APP.governanceCache;const q=d?.quarantined_observations?.find(x=>x.obs_id===obsId);if(!q)return;
  const doc=d.documents?.find(x=>x.doc_id===q.doc_id);let url=doc?.official_url||"";
  if(!url){const accession=String(q.page_or_table_loc||"").match(/\b\d{10}-\d{2}-\d{6}\b/)?.[0];if(accession && q.source_code==="SEC_NPORT_XML"){try{const data=APP.gfundsCache||await fetchJSON("/api/themes/global-funds");url=data.sec_nport?.find(r=>r.accession_no===accession)?.filing_url||"";}catch(_){} }}
  const m=popup("核对待审核数据",`<div class="gov-evidence"><p><strong>${esc(q.entity_or_market)} · ${esc(q.metric_name_cn)} · ${esc(q.period_key)}</strong></p><p>原值：${q.value_raw==null?"缺失":esc(q.value_raw)}　单位：${esc(q.unit_raw)}</p><p>统计口径：${esc(q.statistical_scope)}</p><p>原文定位：${esc(q.page_or_table_loc)}</p><p>异常说明：${esc(q.comparability_note)}</p><pre>${esc(q.verbatim_snippet)}</pre>${/^https?:\/\//i.test(url)?`<p><a href="${esc(url)}" target="_blank" rel="noopener noreferrer">打开原始资料</a></p>`:"<p>未找到对应原件链接，请依据原文定位补采。</p>"}<p>${q.value_raw==null?"原值缺失：请补采并重新校验，当前不能发布。":"核实原值、单位、统计口径与字段映射后，可确认发布。"}</p></div>`);
};
window.reviewGovObs = async function (obsId, newStatus) {
  try { await fetchJSON("/api/governance/review-obs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ obs_id: obsId, review_status: newStatus }),
  });
  APP.colOverview = null; APP.resourcesCache=null;
  await loadGovernanceView(true); } catch(e) {alert(e.message)}
};

window.ackGovItem = async function (targetType, targetId) {
  try {
    await fetchJSON('/api/governance/acknowledge', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({target_type:targetType,target_id:String(targetId)})});
    await loadGovernanceView(true);
  } catch(e) {alert(e.message)}
};

window.reviewGovDQ = async function (issueId, newStatus) {
  try { await fetchJSON("/api/governance/review-dq", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ issue_id: issueId, review_status: newStatus }),
  });
  await loadGovernanceView(true); } catch(e) {alert(e.message)}
};

async function runAIMappingSuggest() {
  const out = document.getElementById("ai-map-suggest-out");
  out.style.display = "block";
  out.innerHTML = `<div style="padding:8px; color:var(--ink-muted);">正在分析外部字段语义与统计口径差异...</div>`;
  try {
    const res = await fetchJSON("/api/mappings/ai-suggest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source_name: document.getElementById("ai-map-src").value,
        field_name: document.getElementById("ai-map-field").value,
        sample_value: document.getElementById("ai-map-sample").value,
      }),
    });
    const s = res.suggestion;
    out.innerHTML = `
      <div class="nl-conclusion-card" style="margin-bottom:0;">
        <div class="nl-conclusion-tag">AI 字段映射推断结果</div>
        <div style="font-size:14px; line-height:1.65;">
          推荐标准指标：<strong>${esc(s.matched_metric_code)}</strong>（建议中文名：<strong>${esc(s.suggested_name_cn)}</strong>） ｜ 置信度：<strong>${((s.confidence || 0.9) * 100).toFixed(0)}%</strong> ｜ 可否直接合并：<strong>${s.direct_mergeable ? "可直接合并" : "需注意口径差异并人工确认"}</strong><br/>
          单位换算：${esc(s.unit_conversion)} ｜ 口径提示：${esc(s.caliber_diff_note)}
        </div>
      </div>`;
  } catch (err) {
    out.innerHTML = `<div style="color:var(--crimson-neg); padding:8px;">推断未完成：${esc(err.message)}</div>`;
  }
}

async function runGovLiveReExtract() {
  const docId = document.getElementById("gov-doc-select").value;
  const box = document.getElementById("gov-reextract-box");
  box.style.display = "block";
  box.innerHTML = `<div class="nl-conclusion-tag">正在调用大模型对存档原件执行实时结构化抽取验证...</div>`;
  try {
    const res = await fetchJSON(
      "/api/collection/re-extract-doc",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ doc_id: docId }),
      },
      60000
    );
    box.innerHTML = `
      <div class="nl-conclusion-tag" style="color:var(--teal-pos);">实时重抽核验完成（耗时 ${(res.latency_ms / 1000).toFixed(1)}s）</div>
      <div style="font-size:14px; margin-bottom:8px;">${esc(res.result?.document_summary || "")}</div>
      <div class="table-container">${renderAutoTable(res.result?.extracted_items || [])}</div>`;
  } catch (err) {
    box.innerHTML = `<div style="color:var(--crimson-neg);">重抽失败：${esc(err.message)}</div>`;
  }
}

/* =========================================================================
   主导航切换、模型连接设置与图表放大初始化
   ========================================================================= */
window.switchView = async function (viewId) {
  closeChartZoom();
  hideTooltip();
  APP.activeView = viewId;
  document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === viewId));
  document.querySelectorAll(".view-section").forEach((s) => s.classList.toggle("active", s.id === `view-${viewId}`));
  document.getElementById("active-view-title").textContent = VIEW_TITLES[viewId] || "研究看板";

  if (viewId === "boards") {
    await ensureBoardsLoaded();
    await switchBoard(APP.activeBoardKey);
  } else if (viewId === "collect") {
    await loadCollectView();
  } else if (viewId === "studio") {
    await loadStudioView();
  } else if (viewId === "resources") {
    await loadResourcesView();
  } else if (viewId === "governance") {
    await loadGovernanceView();
  }
};

async function refreshLLMStatus() {
  const st = await fetchJSON("/api/llm/status");
  if (!APP.settingsInitialized) {
    document.getElementById("set-openai-model").value = st.openai_model || "qwen3.6-plus";
    APP.settingsInitialized = true;
  }
  document.getElementById("llm-engine-indicator").textContent = !st.openai_key_configured ? "模型未配置" : (st.connection_verified ? "模型连接正常" : "模型待验证");
}
async function saveLLMConfig(ping = false) {
  if (APP.queryBusy || APP.configBusy) return;
  APP.configBusy = true;
  const msg = document.getElementById("settings-msg");
  try {
    const model = document.getElementById("set-openai-model").value.trim();
    if (!model) throw Error("请输入模型名称");
    msg.textContent = "正在保存...";
    await fetchJSON("/api/llm/config", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({provider:"efund",openai_model:model,openai_auto_fallback:false})});
    APP.settingsInitialized = false;
    await refreshLLMStatus();
    if (ping) {
      msg.textContent = "正在测试连接...";
      const r = await fetchJSON("/api/llm/test", {method:"POST"}, 105000);
      msg.textContent = r.ok ? "连接测试通过" : `连接失败：${r.reason}`;
      await refreshLLMStatus();
      if (!r.ok) document.getElementById("llm-engine-indicator").textContent = "模型连接失败";
    } else msg.textContent = "配置已保存，本次服务运行期间生效。";
  } catch(err) { msg.textContent = `配置失败：${err.message}`; }
  finally { APP.configBusy = false; }
}

function fitZoomLabels() {
  const svg = activeChartZoom?.node.querySelector("svg");
  if(!svg || activeChartZoom.instance) return;
  if(!svg.dataset.originalZoomViewbox) svg.dataset.originalZoomViewbox=svg.getAttribute("viewBox")||"0 0 540 240";
  const [x,y,w,h]=svg.dataset.originalZoomViewbox.split(/[ ,]+/).map(Number);
  let l=x,t=y,r=x+w,b=y+h;
  try {const bb=svg.getBBox();l=Math.min(l,bb.x-8);t=Math.min(t,bb.y-8);r=Math.max(r,bb.x+bb.width+8);b=Math.max(b,bb.y+bb.height+8);}catch(_){}
  svg.setAttribute("viewBox",`${l} ${t} ${r-l} ${b-t}`);
  const host=document.getElementById("chart-zoom-body");
  const scale=Math.min(1.25,(host.clientWidth-12)/(r-l),Math.max(150,window.innerHeight*.68)/(b-t));
  svg.style.width=Math.floor((r-l)*scale)+"px";svg.style.height=Math.floor((b-t)*scale)+"px";
}
function closeChartZoom(){
  if(!activeChartZoom)return;
  const {node,marker,trigger,instance,oldStyle}=activeChartZoom;
  node.querySelectorAll("svg[data-original-zoom-viewbox]").forEach(svg=>{svg.setAttribute("viewBox",svg.dataset.originalZoomViewbox);delete svg.dataset.originalZoomViewbox;svg.style.width="";svg.style.height="";});
  if(oldStyle===null)node.removeAttribute("style");else node.setAttribute("style",oldStyle);
  if(marker.parentNode)marker.replaceWith(node);
  activeChartZoom=null;document.getElementById("chart-zoom-modal").classList.remove("open");document.body.style.overflow="";hideTooltip();instance?.resize();trigger?.focus();
}
function initChartZoom(){
  const modal=document.getElementById("chart-zoom-modal");
  document.getElementById("chart-zoom-close").onclick=closeChartZoom;
  modal.addEventListener("click",e=>{if(e.target===modal)closeChartZoom()});
  document.addEventListener("keydown",e=>{if(e.key==="Escape")closeChartZoom()});
  window.addEventListener("resize",()=>{fitZoomLabels();activeChartZoom?.instance?.resize()});
  document.addEventListener("click",e=>{
    const button=e.target.closest(".chart-zoom-btn");if(!button)return;
    const card=button.closest(".chart-box");const node=card?.querySelector('div[id^="svg-"],.echart-board-host,.echart-host');if(!node)return;
    closeChartZoom();hideTooltip();const marker=document.createComment("chart position");node.before(marker);
    const instance=window.echarts?.getInstanceByDom(node);activeChartZoom={node,marker,trigger:button,instance,oldStyle:node.getAttribute("style")};
    document.getElementById("chart-zoom-title").textContent=card.querySelector(".chart-title")?.textContent||"图表";
    document.getElementById("chart-zoom-unit").textContent=card.querySelector(".chart-unit")?.textContent||"";
    document.getElementById("chart-zoom-source").textContent=card.querySelector(".chart-source")?.textContent||"";
    document.getElementById("chart-zoom-body").append(node);modal.classList.add("open");document.body.style.overflow="hidden";
    if(instance){node.style.height="min(60vh,520px)";node.style.width="100%";instance.resize()}else fitZoomLabels();
  });
}

document.addEventListener("DOMContentLoaded", async () => {
  initChartZoom();

  // Left sidebar 6 modules
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  // 01 研究看板：Board switcher & management
  document.querySelectorAll(".board-tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchBoard(btn.dataset.board));
  });
  document.getElementById("custom-board-select").addEventListener("change", (e) => {
    if (e.target.value) switchBoard(`custom:${e.target.value}`);
  });
  document.getElementById("btn-go-build-chart").addEventListener("click", () => switchBoard("library"));
  document.getElementById("btn-add-existing-chart").onclick = openChartPicker;
  document.getElementById("btn-new-indicator").onclick = openIndicatorEditor;
  document.querySelectorAll("[data-indicator-editor]").forEach(el => el.onclick = openIndicatorEditor);
  bindExplicitSearch("chart-library-search","btn-chart-library-search",v=>{APP.chartLibraryTerm=v;renderChartLibrary()});
  document.getElementById("library-create-chart").onclick = () => {APP.editingChartId=null;APP.biSeriesRows=[];switchView("studio")};
  document.getElementById("btn-new-board").addEventListener("click", async () => {
    const name = prompt("请输入新研究看板名称：", `自选研究看板 ${(APP.customBoards.filter((b) => !b.board_id.startsWith("addon-")).length || 0) + 1}`);
    if (!name) return;
    const res = await fetchJSON("/api/custom-boards", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: name, description: "", charts: [] }),
    });
    await ensureBoardsLoaded();
    await switchBoard(`custom:${res.board.board_id}`);
    openChartPicker();
  });
  document.getElementById("btn-rename-board").addEventListener("click", async () => {
    if (!APP.activeBoardKey.startsWith("custom:")) return;
    const bid = APP.activeBoardKey.slice(7);
    const cur = APP.customBoards.find((b) => b.board_id === bid);
    const name = prompt("修改研究看板名称：", cur?.title || "");
    if (!name) return;
    await fetchJSON(`/api/custom-boards/${encodeURIComponent(bid)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: name }),
    });
    await ensureBoardsLoaded();
    await switchBoard(APP.activeBoardKey);
  });
  document.getElementById("btn-delete-board").addEventListener("click", async () => {
    if (!APP.activeBoardKey.startsWith("custom:")) return;
    const bid = APP.activeBoardKey.slice(7);
    const cur = APP.customBoards.find((b) => b.board_id === bid);
    if (!cur || !confirm(`确认删除看板「${cur.title}」吗？`)) return;
    await fetchJSON(`/api/custom-boards/${encodeURIComponent(bid)}`, { method: "DELETE" });
    await ensureBoardsLoaded();
    await switchBoard("global-funds");
  });

  // Thematic board controls
  document.getElementById("ltc-group-filter").addEventListener("change", () => {
    APP.ltcSelectedInst = null;
    renderLTCAll();
  });
  document.getElementById("ltc-left-mode").addEventListener("change", renderLTCAll);
  document.getElementById("ltc-year-filter").addEventListener("change", renderLTCTable);
  document.getElementById("btn-export-ltc").addEventListener("click", () => exportRowsToCSV(APP.lastExportRows, "ltc_allocation.csv"));

  document.getElementById("gfund-year-filter").addEventListener("change", ()=>{APP.gfundSelection=null;renderGlobalFundsAll()});
  document.getElementById("nport-mgr-filter").addEventListener("change", renderGlobalFundsAll);
  document.getElementById("btn-export-gfunds").addEventListener("click", () => exportRowsToCSV(APP.lastExportRows, "global_fund_markets.csv"));

  document.getElementById("cn-agg-theme-select").addEventListener("change", ()=>{APP.cnAggSelection=null;renderCNFundsAll()});
  document.getElementById("cn-right-chart-mode").addEventListener("change", renderCNFundsAll);
  document.getElementById("btn-export-cnfunds").addEventListener("click", () => exportRowsToCSV(APP.lastExportRows, "china_fund_market.csv"));
  document.getElementById("prod-cat-filter").addEventListener("change", () => loadCNFundsView(true));
  document.getElementById("btn-search-prod").addEventListener("click", () => loadCNFundsView(true));
  document.getElementById("prod-search").addEventListener("keydown", (e) => e.key === "Enter" && loadCNFundsView(true));

  document.getElementById("am-year-select").addEventListener("change", loadAMView);
  document.getElementById("am-group-select").addEventListener("change", loadAMView);
  document.getElementById("am-entity-select").addEventListener("change", loadAMView);
  document.getElementById("am-right-metric").addEventListener("change", loadAMView);
  document.getElementById("btn-export-am").addEventListener("click", () => exportRowsToCSV(APP.lastExportRows, "global_asset_managers.csv"));

  document.getElementById("h13f-sector-select").addEventListener("change", () => {
    APP.h13fSelectedTicker = null;
    loadHoldings13FView();
  });
  document.getElementById("h13f-right-mode").addEventListener("change", renderHoldings13FAll);
  document.getElementById("h13f-manager-select").addEventListener("change", () => {
    APP.h13fSelectedTicker = null;
    loadHoldings13FView();
  });
  document.getElementById("btn-export-13f").addEventListener("click", () => exportRowsToCSV(APP.lastExportRows, "us_13f_consensus.csv"));

  // 02 智能数据采集 controls
  document.querySelectorAll("[data-chist]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-chist]").forEach((b) => b.classList.toggle("active", b === btn));
      ["sources", "runs", "schedules"].forEach((k) => {
        document.getElementById(`chist-pane-${k}`).style.display = btn.dataset.chist === k ? "block" : "none";
      });
    });
  });
  document.getElementById("btn-col-nl-run").addEventListener("click", runNLCollect);
  document.getElementById("col-nl-input").addEventListener("keydown", (e) => e.key === "Enter" && runNLCollect());
  document.querySelectorAll(".col-nl-chip").forEach((ch) => {
    ch.addEventListener("click", () => {
      document.getElementById("col-nl-input").value = ch.dataset.cmd;
      runNLCollect();
    });
  });
  document.getElementById("btn-col-approve").addEventListener("click", () => reviewCollection(true));
  document.getElementById("btn-col-reject").addEventListener("click", () => reviewCollection(false));
  document.getElementById("btn-col-all").addEventListener("click", () => runSourceCollect("ALL_CONNECTED"));
  document.querySelectorAll(".col-quick-src").forEach((b) => {
    b.addEventListener("click", () => runSourceCollect(b.dataset.target));
  });
  document.getElementById("btn-col-to-chart").addEventListener("click", async () => {
    APP.pendingStudioDataset = APP.lastCollectedDatasetId || "v_p4_published";
    APP.editingChartId = null;
    await switchView("studio");
  });
  document.getElementById("btn-col-to-ask").addEventListener("click", async () => {
    await switchView("query");
    const dsLabel = APP.lastCollectedDatasetName || APP.lastCollectedDatasetId;
    document.getElementById("query-type-select").value = "nl";
    document.getElementById("nl-input-bar").style.display = "block";
    document.getElementById("raw-sql-bar").style.display = "none";
    document.getElementById("nl-question-input").value = `查询「${dsLabel}」中的主要指标`;
  });
  document.getElementById("btn-col-to-res").addEventListener("click", () => switchView("resources"));

  // 03 自建图表 Studio controls
  document.getElementById("bi-dataset").addEventListener("change", (e) => {
    resetStudioForDataset(e.target.value);
    refreshStudioPreview();
  });
  ["bi-kind", "bi-x", "bi-group", "bi-agg", "bi-sort", "bi-topn"].forEach((id) => {
    document.getElementById(id).addEventListener("change", refreshStudioPreview);
  });
  document.getElementById("bi-title").addEventListener("input", () => {
    document.getElementById("bi-preview-title").textContent = document.getElementById("bi-title").value.trim() || "图表实时预览";
  });
  document.getElementById("btn-bi-add-series").addEventListener("click", () => {
    const ds = getCurrentStudioDataset();
    const nums = (ds?.fields || []).filter((f) => f.kind === "number");
    if (!nums.length) return;
    const nextField = nums[APP.biSeriesRows.length % nums.length].key;
    APP.biSeriesRows.push({
      field: nextField,
      label: "",
      axis: APP.biSeriesRows.length > 0 ? "right" : "left",
      mark: APP.biSeriesRows.length > 0 ? "line" : "bar",
      color: PALETTE[APP.biSeriesRows.length % PALETTE.length],
      whereCol: "",
      whereVal: "",
    });
    renderStudioSeriesRows();
    refreshStudioPreview();
  });
  document.getElementById("btn-bi-add-filter").addEventListener("click", async () => {
    const ds = getCurrentStudioDataset();
    if (!ds || !ds.fields.length) return;
    const fKey = ds.fields[0].key;
    APP.biFilterRows.push({ field: fKey, value: "" });
    renderStudioFilterRows();
    await populateDatalistForField(fKey);
  });
  document.getElementById("btn-bi-preview").addEventListener("click", refreshStudioPreview);
  document.getElementById("btn-bi-save").addEventListener("click", async()=>{try{await saveCurrentStudioChart()}catch(e){document.getElementById("bi-status-msg").textContent=e.message}});
  document.getElementById("btn-bi-export-csv").addEventListener("click", () => exportRowsToCSV(APP.biPreviewRowsFlat, "custom_chart_data.csv"));
  document.getElementById("btn-bi-reset").addEventListener("click", () => {
    APP.editingChartId=null;
    document.getElementById("bi-title").value = "";
    resetStudioForDataset(document.getElementById("bi-dataset").value);
    refreshStudioPreview();
  });
  const aiBtn=document.getElementById("btn-bi-ai-rec");
  const aiPrompt=document.getElementById("bi-ai-prompt");
  const aiProgress=document.getElementById("bi-ai-progress");
  const generateSmartChart=async()=>{
    if(aiBtn.disabled) return;
    const p=aiPrompt.value.trim();
    aiProgress.style.display="block";
    if(!p){aiProgress.textContent="请输入想制作的图表。";aiPrompt.focus();return;}
    aiBtn.disabled=true;aiPrompt.disabled=true;
    const reset=document.getElementById("btn-bi-reset");reset.disabled=true;
    aiBtn.textContent="正在生成…";
    aiProgress.textContent="正在调用大模型，匹配数据并生成图表…";
    const started=Date.now();
    const ticker=setInterval(()=>{aiProgress.textContent=`正在调用大模型并生成图表… 已等待 ${Math.floor((Date.now()-started)/1000)} 秒`;},1000);
    try{
      const res=await fetchJSON("/api/bi/ai-recommend",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({prompt:p})},150000);
      clearInterval(ticker);
      aiProgress.textContent="正在填入配置并展示图表…";
      await ensureBoardsLoaded();
      if(!await loadChartSpecIntoStudio(res.spec,null,res.preview)) throw Error("图表没有有效数据");
      aiProgress.textContent="图表已生成，可以直接保存或添加到看板。";
      document.getElementById("bi-status-msg").textContent="图表已生成";
    }catch(err){aiProgress.textContent="生成失败："+err.message;}
    finally{clearInterval(ticker);aiBtn.disabled=false;aiPrompt.disabled=false;reset.disabled=false;aiBtn.textContent="生成图表";}
  };
  aiBtn.addEventListener("click",generateSmartChart);
  aiPrompt.addEventListener("keydown",e=>{if(e.key==="Enter"){e.preventDefault();generateSmartChart();}});

  // 04 智能问数 controls
  document.getElementById("query-type-select").addEventListener("change", (e) => {
    const isSQL = e.target.value === "sql";
    document.getElementById("nl-input-bar").style.display = isSQL ? "none" : "block";
    document.getElementById("raw-sql-bar").style.display = isSQL ? "block" : "none";
  });
  document.querySelectorAll("#view-query .quick-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      document.getElementById("query-type-select").value = "nl";
      document.getElementById("nl-input-bar").style.display = "block";
      document.getElementById("raw-sql-bar").style.display = "none";
      document.getElementById("nl-question-input").value = chip.dataset.q;
      executeNLQuery();
    });
  });
  document.getElementById("btn-exec-nl").addEventListener("click", executeNLQuery);
  document.getElementById("nl-question-input").addEventListener("keydown", (e) => e.key === "Enter" && executeNLQuery());
  document.getElementById("btn-exec-sql").addEventListener("click", executeRawSQL);
  document.getElementById("btn-copy-md-report").addEventListener("click", copyQueryReport);
  document.getElementById("btn-dl-query-csv").addEventListener("click", () => exportRowsToCSV(APP.lastExportRows, "drc_query_result.csv"));

  // 05 数据资源中心 sub-tabs & filters
  document.querySelectorAll("[data-rtab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-rtab]").forEach((b) => b.classList.toggle("active", b === btn));
      ["catalog", "dict", "db"].forEach((k) => {
        document.getElementById(`rtab-pane-${k}`).style.display = btn.dataset.rtab === k ? "block" : "none";
      });
    });
  });
  bindExplicitSearch("res-ds-search","btn-res-ds-search",v=>{APP.resourceSearchTerm=v;renderResourcesCatalogTab()});
  document.getElementById("res-src-status-filter").addEventListener("change", renderResourcesCatalogTab);
  document.getElementById("dict-search-input").addEventListener("input", renderResourcesDictTab);
  document.getElementById("dw-vendor-filter").addEventListener("change", loadWarehouseList);
  document.getElementById("dw-domain-filter").addEventListener("change", loadWarehouseList);
  document.getElementById("dw-search-input").addEventListener("input", loadWarehouseList);

  // 06 数据治理中心 sub-tabs & actions
  document.querySelectorAll("[data-gtab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-gtab]").forEach((b) => b.classList.toggle("active", b === btn));
      ["map", "dq", "trace"].forEach((k) => {
        document.getElementById(`gtab-pane-${k}`).style.display = btn.dataset.gtab === k ? "block" : "none";
      });
    });
  });
  document.getElementById("btn-ai-map-suggest").addEventListener("click", runAIMappingSuggest);
  document.getElementById("gov-doc-select").addEventListener("change", syncGovDocPages);
  document.getElementById("gov-doc-page-select").addEventListener("change", renderGovDocSideBySide);
  document.getElementById("btn-gov-reextract").addEventListener("click", runGovLiveReExtract);

  // Settings Modal
  const modal = document.getElementById("settings-modal");
  document.getElementById("btn-open-settings").addEventListener("click", () => modal.classList.add("open"));
  document.getElementById("btn-close-settings").addEventListener("click", () => modal.classList.remove("open"));
  modal.addEventListener("click", (e) => e.target === modal && modal.classList.remove("open"));
  document.getElementById("btn-save-llm-cfg").addEventListener("click", () => saveLLMConfig(false));
  document.getElementById("btn-ping-llm").addEventListener("click", () => saveLLMConfig(true));

  try{await refreshLLMStatus()}catch(err){document.getElementById("llm-engine-indicator").textContent="模型状态读取失败"}
  await ensureBoardsLoaded();
  await switchBoard("global-funds");
});

async function copyQueryReport(){
  if(!APP.lastMarkdown)return;
  try{await navigator.clipboard.writeText(APP.lastMarkdown)}catch(_){
    const t=document.createElement('textarea');t.value=APP.lastMarkdown;t.style.position='fixed';t.style.opacity='0';document.body.append(t);t.select();try{document.execCommand('copy')}finally{t.remove()}
  }
}
function bindExplicitSearch(inputId,buttonId,action){const input=document.getElementById(inputId);const run=()=>action(input.value.trim().toLowerCase());document.getElementById(buttonId).onclick=run;input.addEventListener("keydown",e=>{if(e.key==="Enter"){e.preventDefault();run()}})}
function statusCN(s){return ({SUCCESS:"采集完成",NO_UPDATE:"暂无更新",NO_DATA:"未获取有效数据",PARTIAL_SUCCESS:"部分成功",PARTIAL_OR_FAILED:"采集失败",FAILED:"失败",ERROR:"失败",RESTRICTED_LOGGED:"访问受限",FAILED_RESTRICTED:"访问受限",NEEDS_INPUT:"需要补充信息",NEEDS_REVIEW:"待审核",SOURCE_UNVERIFIED:"官方来源未核实",CONNECTED:"已接入",PENDING_AUTH:"待授权",CATALOGED_ONLY:"仅盘点",RESTRICTED_CDN:"访问受限",APPROVED:"已通过",VERIFIED:"规则已核验",CATALOG_ONLY:"已编目",PENDING_REVIEW:"待审核",QUARANTINED:"已隔离",REJECTED:"已拒绝",PUBLISHED:"已发布",CONFIRMED_HANDLED:"已处理",OPEN_MONITORED:"待处理"})[s]||s||"";}
function popup(title,body){
  const modal=document.createElement("div");modal.className="modal-mask open";
  modal.innerHTML=`<div class="modal-panel compact-popup"><div class="chart-zoom-header"><strong>${esc(title)}</strong><button class="btn-flat" data-close>关闭</button></div>${body}</div>`;
  document.body.append(modal);modal.querySelector("[data-close]").onclick=()=>modal.remove();modal.addEventListener("click",e=>{if(e.target===modal)modal.remove()});return modal;
}
async function loadNativeTheme(theme){
  const fn={ltc:loadLTCView,"global-funds":loadGlobalFundsView,"cn-funds":()=>loadCNFundsView(false),am:loadAMView,"holdings-13f":loadHoldings13FView}[theme];
  if(!fn)throw Error("未知专题图表");await fn();
}
function renderNativeChart(host,spec){
  const original=document.getElementById(spec.native_chart.host), svg=original?.querySelector("svg");
  if(!svg)throw Error("原图表暂无数据");
  const cloned=svg.cloneNode(true);cloned.querySelectorAll("[onclick]").forEach(n=>n.removeAttribute("onclick"));cloned.querySelectorAll("[data-gfund-market],[data-cn-period],[data-cn-agg]").forEach(n=>{["data-gfund-market","data-gfund-year","data-cn-period","data-cn-agg"].forEach(a=>n.removeAttribute(a));n.style.opacity="";n.style.cursor=""});cloned.querySelectorAll("[data-tt]").forEach(n=>{try{const tt=JSON.parse(n.dataset.tt);delete tt.h;n.dataset.tt=JSON.stringify(tt)}catch(_){}});host.replaceChildren(cloned);host.classList.add("native-chart-host");bindInteractiveSVG(host);
  const source=original.closest(".chart-box")?.querySelector(".chart-source");if(source){const footer=source.cloneNode(true);host.append(footer);}
}
async function renderChartLibrary(){
  const grid=document.getElementById("chart-library-list");
  const term=APP.chartLibraryTerm;
  const charts=APP.biSavedCharts.filter(c=>c.title.toLowerCase().includes(term));
  grid.innerHTML=charts.map(c=>`<article class="chart-box"><div class="board-card-tools"><button type="button" class="btn-flat chart-zoom-btn">放大查看</button>${c.spec.native_chart?"":`<button class="btn-flat" onclick="editBoardChartInStudio('${esc(c.id)}')">编辑</button><button class="btn-flat remove-chart" onclick="removeLibraryChart('${esc(c.id)}')">删除</button>`}</div><div class="chart-head"><span class="chart-title">${esc(c.title)}</span></div><div class="echart-board-host"></div><div class="library-card-footer"><button type="button" class="btn-flat" data-add-chart="${esc(c.id)}">加入看板</button></div></article>`).join("") || "没有匹配的图表";
  grid.querySelectorAll("[data-add-chart]").forEach(b=>b.onclick=()=>openLibraryBoardPicker(b.dataset.addChart));
  const themes=new Map();
  await Promise.all(Array.from(grid.children,async(card,index)=>{
    const host=card.querySelector('.echart-board-host'),spec=charts[index].spec;
    try{
      if(spec.native_chart){
        const theme=spec.native_chart.theme;
        if(!themes.has(theme))themes.set(theme,loadNativeTheme(theme));
        await themes.get(theme);
        if(host.isConnected)renderNativeChart(host,spec);
      }else{
        const values=await fetchJSON('/api/bi/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({spec})});
        if(host.isConnected)renderEChartFromPayload(host,spec,values);
      }
    }catch(e){if(host.isConnected)host.textContent='图表加载异常：'+e.message;}
  }));
}
async function openLibraryBoardPicker(chartId){
  try{await ensureBoardsLoaded();const chart=APP.biSavedCharts.find(c=>c.id===chartId);if(!chart)throw Error("图表不存在");
    const boards=APP.customBoards.filter(b=>!b.board_id.startsWith("addon-")&&!b.charts.some(c=>c.chart_id===chartId));
    const opts=boards.map(b=>`<option value="${esc(b.board_id)}">${esc(b.title)}</option>`).join("");
    const m=popup("加入看板",`<div class="control-group"><select class="ctrl-select" data-target>${opts}<option value="__NEW__">+ 新建看板</option></select><button class="btn-flat btn-navy" type="button" data-confirm>确认加入</button></div><div data-msg role="status" hidden></div>`);
    const button=m.querySelector('[data-confirm]');button.onclick=async()=>{button.disabled=true;const msg=m.querySelector('[data-msg]');try{const target=m.querySelector('[data-target]').value;await ensureBoardsLoaded();if(target==="__NEW__"){const name=prompt("请输入新看板名称：","自选研究看板");if(!name)return;await fetchJSON('/api/custom-boards',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({title:name,charts:[{chart_id:chartId,width:1}]})});}else{const b=APP.customBoards.find(x=>x.board_id===target);if(!b)throw Error("看板不存在");const charts=b.charts.map(c=>({chart_id:c.chart_id,width:c.width||1}));if(charts.some(c=>c.chart_id===chartId)){m.remove();return}charts.push({chart_id:chartId,width:1});await fetchJSON(`/api/custom-boards/${encodeURIComponent(target)}`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({charts})});}await ensureBoardsLoaded();m.remove();}catch(e){msg.hidden=false;msg.textContent=e.message}finally{button.disabled=false}};
  }catch(e){alert(e.message)}
}
window.removeLibraryChart=async id=>{await deleteSavedChartById(id);renderChartLibrary()};
window.previewLibraryChart=async id=>{
  const c=APP.biSavedCharts.find(x=>x.id===id);if(!c)return;const m=popup(c.title,'<div class="echart-board-host" data-preview></div>');const h=m.querySelector("[data-preview]");
  try{if(c.spec.native_chart){await loadNativeTheme(c.spec.native_chart.theme);renderNativeChart(h,c.spec)}else{const r=await fetchJSON("/api/bi/preview",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({spec:c.spec})});renderEChartFromPayload(h,c.spec,r)}}catch(e){h.textContent=e.message}
};
window.openChartPicker=async function(){
  const bid=APP.activeBoardKey.slice(7);if(!APP.activeBoardKey.startsWith("custom:"))return;
  await ensureBoardsLoaded();const board=APP.customBoards.find(b=>b.board_id===bid);if(!board)return;
  const existing=new Set(board.charts.map(c=>c.chart_id));
  const modal=popup("添加图表",`<input class="ctrl-input" data-search placeholder="搜索图表"/><div class="chart-picker-list">${APP.biSavedCharts.map(c=>`<label class="picker-row"><input type="checkbox" value="${esc(c.id)}" ${existing.has(c.id)?"checked disabled":""}/> ${esc(c.title)}</label>`).join("")}</div><div class="control-group"><button class="btn-flat btn-navy" data-confirm>确认添加</button><button class="btn-flat" data-new>新建图表</button></div><div data-msg></div>`);
  modal.querySelector("[data-search]").oninput=e=>modal.querySelectorAll(".picker-row").forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(e.target.value.toLowerCase()));
  modal.querySelector("[data-new]").onclick=()=>{modal.remove();APP.editingChartId=null;switchView("studio")};
  modal.querySelector("[data-confirm]").onclick=async e=>{e.target.disabled=true;try{const charts=board.charts.map(c=>({chart_id:c.chart_id,width:c.width||1}));modal.querySelectorAll('input[type=checkbox]:checked:not(:disabled)').forEach(c=>charts.push({chart_id:c.value,width:1}));await fetchJSON(`/api/custom-boards/${encodeURIComponent(bid)}`,{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({charts})});modal.remove();await switchBoard(`custom:${bid}`)}catch(err){modal.querySelector("[data-msg]").textContent=err.message;e.target.disabled=false}};
};
window.openIndicatorEditor=async function(){
  await ensureBoardsLoaded();
  const dsList=APP.biDatasets, history=(await fetchJSON("/api/bi/indicators")).indicators||[];
  const historyWithFns=history.filter(x=>Object.keys(x.definition.functions||{}).length);
  const opts=(items,value,label)=>items.map(x=>`<option value="${esc(value(x))}">${esc(label(x))}</option>`).join("");
  const dsopts=opts(dsList,x=>x.id,x=>x.name), dimFields=d=>(d?.fields||[]).filter(f=>f.kind!=="number"), numFields=d=>(d?.fields||[]).filter(f=>f.kind==="number"), getDS=id=>dsList.find(d=>d.id===id);
  const importBlock = historyWithFns.length ? `<div class="field-line"><label>复用函数</label><div class="indicator-two"><select class="ctrl-select" data-import><option value="">选择已有指标</option>${opts(historyWithFns,x=>x.dataset_id,x=>`${x.definition.name} · v${x.version}`)}</select><button class="btn-flat" data-importbtn>载入函数</button></div></div>` : `<select class="ctrl-select" data-import hidden></select><button class="btn-flat" data-importbtn hidden>载入函数</button>`;
  const m=popup("新建指标",`
    <div class="field-line"><label>指标名称</label><input class="ctrl-input" data-name /></div>
    <div class="field-line"><label>主数据集</label><select class="ctrl-select" data-ds>${dsopts}</select></div>
    <div class="field-line"><label>计算方式</label><select class="ctrl-select" data-mode><option value="row">基础计算</option><option value="time">时间序列计算</option><option value="key">关联与汇总</option></select></div>
    <div data-align hidden>
      <div class="field-line" data-timebox><label>统计频率</label><div class="indicator-two"><select class="ctrl-select" data-freq><option value="annual">年度</option><option value="quarterly">季度</option><option value="monthly">月度</option><option value="daily">日度</option></select><select class="ctrl-select" data-time></select></div></div>
      <div class="field-line"><label>对齐维度</label><div data-groups class="indicator-groups"></div></div>
    </div>
    <div class="field-line"><label>计算字段</label><div data-inputs></div><button class="btn-flat" type="button" data-add>添加字段</button></div>
    <div class="field-line"><label>公式</label><input class="ctrl-input" data-expr placeholder="请输入公式"/></div>
    <details class="indicator-extra">
      <summary>高级设置</summary>
      <div class="field-line"><label>自定义参数</label><div data-params></div><div class="indicator-inline-actions"><button type="button" class="btn-flat" data-addparam>添加参数</button></div></div>
      <div class="field-line"><label>组合函数</label><div data-functions></div><div class="indicator-inline-actions"><button type="button" class="btn-flat" data-addfn>定义组合函数</button></div></div>
      ${importBlock}
    </details>
    <div class="field-line"><label>结果单位</label><input class="ctrl-input" data-unit placeholder="例如 %"/></div>
    <div class="field-line"><label>口径说明</label><input class="ctrl-input" data-desc placeholder="选填"/></div>
    <div class="control-group"><button class="btn-flat" data-test>预览</button><button class="btn-flat btn-navy" data-save>保存指标</button></div>
    <div data-msg></div>
    <div class="table-container" data-rows></div>`);
  m.querySelector('.modal-panel').classList.add('indicator-editor-wide');
  const q=k=>m.querySelector(`[data-${k}]`), aliases="ABCDEFGHIJKL", adv=()=>q("mode").value!=="row", temporal=()=>q("mode").value==="time", base=()=>getDS(q("ds").value), selectedGroups=()=>[...q("groups").querySelectorAll('input:checked')].map(e=>e.value), fdopts=fs=>opts(fs,f=>f.key,f=>f.label+(f.unit?` · ${f.unit}`:""));
  const invalidate=()=>{q("rows").innerHTML="";q("rows").classList.remove('has-preview');q("msg").textContent=""};
  function choose(el,v){if(el && [...el.options].some(o=>o.value===v))el.value=v;}
  function groupSetup(saved){const fs=dimFields(base());const old=saved??selectedGroups();q("time").innerHTML=fdopts(fs.filter(f=>f.kind==="date"));q("groups").innerHTML=fs.filter(f=>!temporal()||f.kind!=="date").map(f=>`<label><input type="checkbox" value="${esc(f.key)}" ${old.includes(f.key)?"checked":""}> ${esc(f.label)}</label>`).join("");q("align").hidden=!adv();q("timebox").hidden=!temporal();}
  function filterRow(host,d,field="",value="") {const r=document.createElement("div");r.className="indicator-two";r.innerHTML=`<select class="ctrl-select" data-filterkey><option value="">筛选字段</option>${fdopts(d.fields||[])}</select><input class="ctrl-input" data-filtervalue placeholder="筛选值"/><button class="btn-flat" type="button" data-removefilter>删除</button>`;choose(r.querySelector('[data-filterkey]'),field);r.querySelector('[data-filtervalue]').value=value;const select=r.querySelector('[data-filterkey]'),inp=r.querySelector('[data-filtervalue]');select.onchange=async()=>{invalidate();const k=select.value;if(!k)return;try{const result=await fetchJSON(`/api/bi/datasets/${encodeURIComponent(d.id)}/values/${encodeURIComponent(k)}`);if(select.value!==k)return;const dl=document.createElement('datalist');dl.id='ifilter-'+Math.random().toString(36).slice(2);dl.innerHTML=(result.values||[]).map(v=>`<option value="${esc(String(v))}"></option>`).join('');r.querySelector('datalist')?.remove();r.append(dl);inp.setAttribute('list',dl.id)}catch(_){}};r.querySelector('[data-removefilter]').onclick=()=>{r.remove();invalidate()};host.append(r);}
  function addRow(alias,initial={}){if(typeof initial==='string')initial={field:initial};const existing=new Set([...q('inputs').querySelectorAll('[data-alias]')].map(e=>e.dataset.alias));alias=alias||[...aliases].find(a=>!existing.has(a));if(!alias||existing.size>=12)return;const row=document.createElement('div');row.className='indicator-binding';row.dataset.alias=alias;row.innerHTML=`<div class="indicator-two"><strong>${esc(alias)}</strong><select class="ctrl-select" data-bindds>${dsopts}</select><select class="ctrl-select" data-bindfield></select><button class="btn-flat" data-rm type="button">删除</button></div><details data-bindadvanced><summary>高级设置</summary><div data-map></div><div data-filters></div><button class="btn-flat" data-addfilter type="button">添加筛选条件</button><div class="indicator-two"><select class="ctrl-select" data-agg><option value="">不汇总</option><option>SUM</option><option>AVG</option><option>MIN</option><option>MAX</option><option>COUNT</option></select><input class="ctrl-input" data-agnote placeholder="汇总说明"/></div><div class="indicator-two"><input class="ctrl-input" type="number" step="any" data-factor value="1" title="换算系数"/><input class="ctrl-input" data-bunit placeholder="换算后单位"/><input class="ctrl-input" data-bnote placeholder="换算说明"/></div></details>`;
    const r=k=>row.querySelector(`[data-${k}]`);choose(r('bindds'),initial.dataset||q('ds').value);if(!adv())r('bindds').value=q('ds').value;
    function rebuildMaps(old={}){const d=getDS(r('bindds').value);r('map').innerHTML=selectedGroups().map(k=>`<div class="indicator-two"><span>${esc(base().fields.find(f=>f.key===k)?.label||k)}</span><select class="ctrl-select" data-mapkey="${esc(k)}"><option value="">请选择对应字段</option>${fdopts(dimFields(d))}</select></div>`).join('')+(temporal()?`<div class="indicator-two"><span>时间字段</span><select class="ctrl-select" data-btime><option value="">请选择对应时间</option>${fdopts(dimFields(d).filter(f=>f.kind==='date'))}</select></div>`:'');r('map').querySelectorAll('[data-mapkey]').forEach(el=>choose(el,old.keys?.[el.dataset.mapkey]||el.dataset.mapkey));if(r('btime'))choose(r('btime'),old.time_field||q('time').value);}
    function refreshBinding(b={}){const d=getDS(r('bindds').value);r('bindfield').innerHTML=fdopts(numFields(d));choose(r('bindfield'),b.field);r('filters').replaceChildren();Object.entries(b.filters||{}).forEach(([k,v])=>filterRow(r('filters'),d,k,v));rebuildMaps(b);}
    row.refreshMaps=()=>rebuildMaps({keys:Object.fromEntries([...row.querySelectorAll('[data-mapkey]')].map(e=>[e.dataset.mapkey,e.value])),time_field:r('btime')?.value});r('bindds').hidden=!adv();r('bindadvanced').hidden=!adv();r('bindds').onchange=()=>{refreshBinding();invalidate()};r('addfilter').onclick=()=>filterRow(r('filters'),getDS(r('bindds').value));r('rm').onclick=()=>{row.remove();q('add').disabled=false;invalidate()};r('agg').value=initial.aggregate||'';r('agnote').value=initial.aggregation_note||'';r('factor').value=initial.factor??1;r('bunit').value=initial.unit||'';r('bnote').value=initial.conversion_note||'';refreshBinding(initial);q('inputs').append(row);q('add').disabled=q('inputs').children.length>=12;}
  function extraRow(kind,name="",def={}){const host=q(kind==='param'?'params':'functions');if(host.children.length>=(kind==='param'?12:8))return;const r=document.createElement('div');r.className='indicator-two';r.innerHTML=kind==='param'?`<input class="ctrl-input" data-xname placeholder="参数名"/><input class="ctrl-input" type="number" step="any" data-xvalue placeholder="数值"/><button class="btn-flat" type="button">删除</button>`:`<input class="ctrl-input" data-xname placeholder="函数名"/><input class="ctrl-input" data-xargs placeholder="参数 X,Y"/><input class="ctrl-input" data-xexpr placeholder="函数公式"/><button class="btn-flat" type="button">删除</button>`;r.querySelector('[data-xname]').value=name;if(kind==='param')r.querySelector('[data-xvalue]').value=def;else{r.querySelector('[data-xargs]').value=(def.arguments||[]).join(',');r.querySelector('[data-xexpr]').value=def.expression||''}r.querySelector('button').onclick=()=>{r.remove();invalidate()};host.append(r);}
  function resetInputs(){q('inputs').replaceChildren();addRow();invalidate();}
  q('ds').onchange=()=>{groupSetup([]);resetInputs()};q('mode').onchange=()=>{groupSetup([]);resetInputs()};q('time').onchange=()=>{[...q('inputs').children].forEach(r=>r.refreshMaps());invalidate()};q('groups').onchange=()=>{[...q('inputs').children].forEach(r=>r.refreshMaps());invalidate()};q('add').onclick=()=>addRow();q('addparam').onclick=()=>extraRow('param');q('addfn').onclick=()=>extraRow('fn');
  if(q('importbtn')) q('importbtn').onclick=()=>{const def=history.find(x=>x.dataset_id===q('import').value)?.definition;if(!def)return;const used=new Set([...q('functions').querySelectorAll('[data-xname]')].map(e=>e.value));for(const [k,v] of Object.entries(def.functions||{}))if(!used.has(k))extraRow('fn',k,v);q('msg').textContent='已载入组合函数';};
  function body(){const inputs={},parameters={},functions={};function put(obj,k,v){if(!k||Object.hasOwn(obj,k))throw Error('变量或函数名称为空或重复');obj[k]=v;}for(const row of q('inputs').children){const r=k=>row.querySelector(`[data-${k}]`);const field=r('bindfield').value;if(!adv()){put(inputs,row.dataset.alias,field);continue;}const filters={};for(const fr of r('filters').children){const k=fr.querySelector('[data-filterkey]').value,v=fr.querySelector('[data-filtervalue]').value;if(!k||!v)throw Error('请填写完整的筛选条件');put(filters,k,v)}put(inputs,row.dataset.alias,{dataset:r('bindds').value,field,keys:Object.fromEntries([...row.querySelectorAll('[data-mapkey]')].map(e=>[e.dataset.mapkey,e.value])),time_field:r('btime')?.value||'',filters,aggregate:r('agg').value,aggregation_note:r('agnote').value,factor:Number(r('factor').value),unit:r('bunit').value,conversion_note:r('bnote').value});}for(const r of q('params').children){const v=r.querySelector('[data-xvalue]').value;if(v==='')throw Error('请填写参数值');put(parameters,r.querySelector('[data-xname]').value.trim(),Number(v))}for(const r of q('functions').children)put(functions,r.querySelector('[data-xname]').value.trim(),{arguments:r.querySelector('[data-xargs]').value.split(',').map(x=>x.trim()),expression:r.querySelector('[data-xexpr]').value});return {name:q('name').value,dataset:q('ds').value,inputs,expression:q('expr').value,unit:q('unit').value,description:q('desc').value,aligned:adv(),frequency:temporal()?q('freq').value:'',time_field:temporal()?q('time').value:'',groups:adv()?selectedGroups():[],parameters,functions}}
  m.addEventListener('input',invalidate);groupSetup([]);resetInputs();
  q('test').onclick=async()=>{q('test').disabled=true;q('msg').textContent='正在计算…';try{const r=await fetchJSON('/api/bi/indicators/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body())});q('rows').innerHTML=renderAutoTable(r.rows);q('rows').classList.toggle('has-preview', !!(r.rows||[]).length);q('msg').textContent=`预览通过：${r.valid_count} / ${r.row_count} 条可计算`;}catch(e){q('rows').innerHTML='';q('rows').classList.remove('has-preview');q('msg').textContent=e.message}finally{q('test').disabled=false}};
  q('save').onclick=async e=>{e.target.disabled=true;q('msg').textContent='正在保存…';try{const r=await fetchJSON('/api/bi/indicators',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body())});m.remove();APP.pendingStudioDataset=r.dataset_id;APP.editingChartId=null;APP.biSeriesRows=[];APP.resourcesCache=null;await switchView('studio');document.getElementById('bi-title').value=r.name;document.getElementById('bi-status-msg').textContent='指标已保存，可生成图表并保存至图表库';await refreshStudioPreview()}catch(err){q('msg').textContent=err.message;e.target.disabled=false}};
};

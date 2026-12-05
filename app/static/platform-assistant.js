(() => {
  "use strict";
  const widget = document.createElement("div");
  widget.id = "drc-help";
  widget.innerHTML = `
    <button type="button" class="ph-launcher" aria-controls="ph-panel" aria-expanded="false"
            aria-label="打开平台助手" title="平台助手（可拖动）">
      <span class="ph-icon" aria-hidden="true"><i></i></span>
    </button>
    <section class="ph-panel" id="ph-panel" role="dialog" aria-labelledby="ph-title" hidden>
      <header class="ph-header">
        <div><h2 id="ph-title">平台助手</h2><p class="ph-context"></p></div>
        <button type="button" class="ph-close" aria-label="收起平台助手" title="收起">×</button>
      </header>
      <div class="ph-thread">
        <div class="ph-start">
          <p>你想在哪一步获得帮助？</p>
          <button type="button" class="ph-example">这个板块可以做什么？</button>
          <button type="button" class="ph-example ph-suggestion"></button>
        </div>
        <div class="ph-log" role="log" aria-label="与平台助手的对话" aria-live="polite"></div>
      </div>
      <form class="ph-form">
        <textarea class="ph-input" aria-label="向平台助手提问" placeholder="输入问题，也可以接着追问…"
                  maxlength="1600" rows="2"></textarea>
        <button type="submit" class="ph-send" disabled>发送</button>
      </form>
    </section>`;
  document.body.append(widget);
  const find = selector => widget.querySelector(selector);
  const launcher = find(".ph-launcher");
  const panel = find(".ph-panel");
  const field = find(".ph-input");
  const send = find(".ph-send");
  const thread = find(".ph-thread");
  const log = find(".ph-log");
  const suggestions = {
    boards: "怎么把自己做的图放到看板上？", collect: "采集结果显示待审核，下一步点哪里？",
    studio: "怎样用一句话生成图表？", query: "怎样问到刚发布的数据？",
    resources: "在哪里查指标的单位和统计口径？", governance: "怎样追溯一条数据的来源？",
    settings: "怎样测试当前模型能不能用？"
  };

  function locationInfo() {
    if (document.querySelector("#settings-modal.open")) {
      return {view: "settings", section: "", label: "模型设置"};
    }
    const nav = document.querySelector(".nav-item.active");
    const view = nav?.dataset.view || "boards";
    const name = nav?.querySelector(".nav-item-label span:last-child")?.textContent.trim() || "研究看板";
    let section = "", subtitle = "";
    if (view === "boards") {
      const active = document.querySelector(".board-tab-btn.active");
      if (active) {
        section = active.dataset.board;
        subtitle = active.textContent.trim();
      } else if (document.querySelector("#board-pane-library")?.style.display === "block") {
        section = "library"; subtitle = "图表库";
      } else if (document.querySelector("#board-pane-custom")?.style.display === "block") {
        section = "custom"; subtitle = "自建看板";
      }
    } else if (view === "resources" || view === "governance") {
      const key = view === "resources" ? "rtab" : "gtab";
      const tab = document.querySelector(`.sub-tab-btn.active[data-${key}]`);
      section = tab?.dataset[key] || "";
      subtitle = tab?.textContent.trim() || "";
    } else if (view === "query") {
      section = document.querySelector("#query-type-select")?.value === "sql" ? "sql" : "nl";
      subtitle = section === "sql" ? "只读 SQL" : "自然语言问数";
    }
    return {view, section, label: [name, subtitle].filter(Boolean).join(" / ")};
  }
  function refreshLocation() {
    if (panel.hidden) return;
    const {view, label} = locationInfo();
    find(".ph-context").textContent = label;
    find(".ph-suggestion").textContent = suggestions[view] || suggestions.boards;
  }
  const observer = new MutationObserver(refreshLocation);
  document.querySelectorAll(".nav-item,.board-tab-btn,.sub-tab-btn,#settings-modal,#board-pane-library,#board-pane-custom")
    .forEach(node => observer.observe(node, {attributes: true, attributeFilter: ["class", "style"]}));
  document.querySelector("#query-type-select")?.addEventListener("change", refreshLocation);

  const clamp = (value, low, high) => Math.max(low, Math.min(value, high));
  const positionKey = "drc.platformHelp.position";
  let position = null;
  try {
    const stored = JSON.parse(localStorage.getItem(positionKey));
    if (stored && [stored.x, stored.y].every(n => Number.isFinite(n) && n >= 0 && n <= 1)) position = stored;
  } catch { /* Storage may be disabled. */ }
  function bounds() {
    const vp = window.visualViewport;
    const margin = 10;
    const left = (vp?.offsetLeft || 0) + margin;
    const top = (vp?.offsetTop || 0) + margin;
    const width = Math.max(1, (vp?.width || document.documentElement.clientWidth) - 2 * margin);
    const height = Math.max(1, (vp?.height || window.innerHeight) - 2 * margin);
    return {left, top, width, height, dx: Math.max(0, width - launcher.offsetWidth),
            dy: Math.max(0, height - launcher.offsetHeight)};
  }
  function layout() {
    const b = bounds();
    const x = b.left + (position ? position.x * b.dx : Math.max(0, b.dx - 12));
    const y = b.top + (position ? position.y * b.dy : Math.max(0, b.dy - 12));
    launcher.style.left = x + "px";
    launcher.style.top = y + "px";
    if (panel.hidden) return;
    const width = Math.min(378, b.width);
    const above = y - b.top - 8;
    const below = b.top + b.height - y - launcher.offsetHeight - 8;
    const space = Math.max(above, below);
    const height = Math.min(470, space >= 220 ? space : b.height);
    const panelY = above >= below ? y - 8 - height : y + launcher.offsetHeight + 8;
    panel.style.width = width + "px";
    panel.style.height = height + "px";
    panel.style.left = clamp(x + launcher.offsetWidth - width, b.left, b.left + b.width - width) + "px";
    panel.style.top = clamp(panelY, b.top, b.top + b.height - height) + "px";
  }
  window.addEventListener("resize", layout);
  window.visualViewport?.addEventListener("resize", layout);
  window.visualViewport?.addEventListener("scroll", layout);
  layout();

  let drag = null, ignoreClick = false;
  launcher.addEventListener("pointerdown", event => {
    if (!event.isPrimary || event.button !== 0) return;
    ignoreClick = false;
    const rect = launcher.getBoundingClientRect();
    drag = {id: event.pointerId, x: event.clientX, y: event.clientY, left: rect.left, top: rect.top};
    launcher.setPointerCapture(event.pointerId);
  });
  launcher.addEventListener("pointermove", event => {
    if (drag?.id !== event.pointerId) return;
    const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    if (!ignoreClick && Math.hypot(dx, dy) < 6) return;
    ignoreClick = true;
    const b = bounds();
    position = {x: clamp((drag.left + dx - b.left) / (b.dx || 1), 0, 1),
                y: clamp((drag.top + dy - b.top) / (b.dy || 1), 0, 1)};
    launcher.classList.add("ph-dragging");
    layout();
  });
  function endDrag(event) {
    if (drag?.id !== event.pointerId) return;
    drag = null;
    launcher.classList.remove("ph-dragging");
    if (ignoreClick && position) {
      try { localStorage.setItem(positionKey, JSON.stringify(position)); } catch { /* Optional. */ }
    }
  }
  launcher.addEventListener("pointerup", endDrag);
  launcher.addEventListener("lostpointercapture", endDrag);
  launcher.addEventListener("pointercancel", endDrag);
  function setOpen(open) {
    panel.hidden = !open;
    launcher.setAttribute("aria-expanded", String(open));
    launcher.setAttribute("aria-label", open ? "收起平台助手" : "打开平台助手");
    if (open) {
      refreshLocation();
      layout();
      thread.scrollTop = thread.scrollHeight;
      field.focus({preventScroll: true});
    } else {
      launcher.focus({preventScroll: true});
    }
  }
  launcher.addEventListener("click", event => {
    if (event.detail && ignoreClick) return;
    setOpen(panel.hidden);
  });
  find(".ph-close").addEventListener("click", () => setOpen(false));
  widget.addEventListener("keydown", event => {
    if (event.key === "Escape" && !panel.hidden && !event.isComposing) {
      event.stopPropagation();
      setOpen(false);
    }
  });

  let history = [], busy = false, retryButton = null;
  function updateSend() { send.disabled = busy || !field.value.trim(); }
  function line(className, content) {
    const el = document.createElement("div");
    el.className = className;
    el.textContent = content;
    log.append(el);
    thread.scrollTop = thread.scrollHeight;
    return el;
  }
  async function answer(payload) {
    busy = true;
    updateSend();
    const progress = line("ph-progress", "正在回答…");
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 65000);
    try {
      let response;
      try {
        response = await fetch("/api/platform-assistant/chat", {
          method: "POST", headers: {"Content-Type": "application/json"},
          body: JSON.stringify(payload), signal: controller.signal
        });
      } catch (networkError) {
        if (networkError.name === "AbortError") throw networkError;
        throw new Error("暂时无法连接平台，请检查本地服务后重试。");
      }
      const result = await response.json().catch(() => ({}));
      if (!response.ok || typeof result.answer !== "string" || !result.answer.trim()) {
        throw new Error(typeof result.detail === "string" ? result.detail : "暂时没有收到有效回答，请重试。");
      }
      line("ph-bubble ph-assistant", result.answer);
      history = [...payload.history, {role: "user", content: payload.question},
                 {role: "assistant", content: result.answer.slice(0, 2000)}].slice(-8);
    } catch (error) {
      const message = error.name === "AbortError" ? "模型响应超时，请重试或到“模型设置”测试连通性。" : error.message;
      const problem = line("ph-bubble ph-error", message);
      const retry = document.createElement("button");
      retry.type = "button"; retry.className = "ph-retry"; retry.textContent = "重试";
      retry.addEventListener("click", () => {
        if (busy) return;
        problem.remove();
        retryButton = null;
        answer(payload);
      });
      problem.append(retry);
      retryButton = retry;
    } finally {
      clearTimeout(timer);
      progress.remove();
      busy = false;
      updateSend();
      thread.scrollTop = thread.scrollHeight;
    }
  }
  function ask(text) {
    const question = text.trim();
    if (!question || busy) return;
    if (retryButton) { retryButton.remove(); retryButton = null; }
    const {view, section} = locationInfo();
    find(".ph-start").hidden = true;
    line("ph-bubble ph-user", question);
    field.value = "";
    field.focus({preventScroll: true});
    answer({question, view, section, history});
  }
  find(".ph-form").addEventListener("submit", event => { event.preventDefault(); ask(field.value); });
  widget.querySelectorAll(".ph-example").forEach(button =>
    button.addEventListener("click", () => ask(button.textContent)));
  field.addEventListener("input", updateSend);
  let composing = false, compositionEnded = -Infinity;
  field.addEventListener("compositionstart", () => { composing = true; });
  field.addEventListener("compositionend", () => { composing = false; compositionEnded = performance.now(); });
  field.addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing && !composing &&
        event.keyCode !== 229 && performance.now() - compositionEnded > 40) {
      event.preventDefault();
      ask(field.value);
    }
  });
})();

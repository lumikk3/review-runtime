"use strict";

/* review-runtime 运行控制台：零依赖原生 JS。
   数据来自 window.REVIEW_BUNDLE（静态导出）或 GET /api/bundle（本地服务）。 */

let BUNDLE = null;
let selectedRunId = null;
let groupFilter = "ALL";
let searchQuery = "";
let globalView = null;
let runTab = "overview";

const GROUP_ORDER = ["A", "B", "C", "D", "D'"];
const METRIC_LABELS = {
  recall: "正例召回率",
  precision: "Finding 精确率",
  false_positive_rate: "Finding 误报率",
  negative_case_accuracy: "负例正确率",
  line_accuracy: "行号/类别合格率",
  hallucinated_findings: "被校验反驳的 finding",
  context_peak_tokens: "峰值上下文 token",
  cumulative_tokens: "累计 token",
  cost_usd: "成本 (USD)",
  latency_p95_ms: "P95 延迟 (ms)",
  stuck_or_overflow_events: "卡死/溢出事件",
};

const METRIC_ORDER = [
  "recall", "precision", "false_positive_rate", "negative_case_accuracy",
  "line_accuracy", "hallucinated_findings", "context_peak_tokens",
  "cumulative_tokens", "cost_usd", "latency_p95_ms", "stuck_or_overflow_events",
];

const AGENT_ROLE_LABELS = {
  orchestrator: "Orchestrator · 调度",
  bug_hunter: "Bug Hunter · 逻辑缺陷",
  security_auditor: "Security · 安全",
  style_perf_auditor: "Style/Perf · 风格性能",
  test_auditor: "Test Auditor · 测试有效性",
  verifier: "Verifier · 证据校验",
};

function formatMetric(key, value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "N/A";
  if (["recall", "precision", "false_positive_rate", "negative_case_accuracy",
       "line_accuracy"].includes(key)) return pct(value);
  if (key === "cost_usd") return `$${Number(value).toFixed(5)}`;
  if (key.includes("tokens") || key.endsWith("_count") ||
      key === "hallucinated_findings") return fmt(value, 0);
  return fmt(value, 1);
}

function provenanceBadge(provenance) {
  if (!provenance || !provenance.label) return null;
  const badge = h("span", `badge ${provenance.tone || "neutral"} prov-badge`,
    provenance.label);
  if (provenance.description) badge.title = provenance.description;
  return badge;
}


function h(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function fmt(value, digits = 1) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  const n = Number(value);
  if (Math.abs(n) >= 1000) return Math.round(n).toLocaleString();
  return n.toFixed(digits).replace(/\.0+$/, "");
}

function pct(value) {
  if (value === null || value === undefined) return "N/A";
  return (Number(value) * 100).toFixed(1) + "%";
}

function fmtTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleTimeString("zh-CN", { hour12: false });
}

function shortId(id, length = 18) {
  return String(id || "").replace(/^review-/, "").slice(0, length);
}

function stopKind(reason) {
  if (!reason || reason === "completed") return "ok";
  if (String(reason).includes("budget") || String(reason).includes("error") ||
      String(reason).includes("fail")) return "bad";
  return "warn";
}

function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

function jsonBlock(data) {
  const pre = h("pre", "json-view");
  pre.textContent = JSON.stringify(data, null, 2);
  return pre;
}

/* ---------------- 图表 ---------------- */

function lineChart(series, options = {}) {
  const width = 680, height = 230, padL = 46, padR = 16, padT = 16, padB = 30;
  const svgNS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.classList.add("chart-svg");

  const points = series.filter(p => p.y !== null && p.y !== undefined);
  if (!points.length) {
    const text = document.createElementNS(svgNS, "text");
    text.setAttribute("x", width / 2);
    text.setAttribute("y", height / 2);
    text.setAttribute("text-anchor", "middle");
    text.setAttribute("fill", "#97a0b5");
    text.textContent = "暂无足够数据";
    svg.appendChild(text);
    return svg;
  }
  const maxY = options.maxY ?? Math.max(1, ...points.map(p => p.y));
  const minX = points[0].x, maxX = Math.max(minX + 1, points[points.length - 1].x);
  const x = v => padL + (v - minX) / (maxX - minX) * (width - padL - padR);
  const y = v => height - padB - Math.min(v / maxY, 1) * (height - padT - padB);

  [0, 0.25, 0.5, 0.75, 1].forEach(t => {
    const gy = y(t * maxY);
    const line = document.createElementNS(svgNS, "line");
    line.setAttribute("x1", padL); line.setAttribute("x2", width - padR);
    line.setAttribute("y1", gy); line.setAttribute("y2", gy);
    line.setAttribute("stroke", "#eef1f7");
    svg.appendChild(line);
    const label = document.createElementNS(svgNS, "text");
    label.setAttribute("x", padL - 7); label.setAttribute("y", gy + 4);
    label.setAttribute("text-anchor", "end");
    label.setAttribute("font-size", "10"); label.setAttribute("fill", "#97a0b5");
    label.textContent = options.percent ? Math.round(t * maxY * 100) + "%" : fmt(t * maxY);
    svg.appendChild(label);
  });

  (options.thresholds || []).forEach(t => {
    const ty = y(t.value);
    const line = document.createElementNS(svgNS, "line");
    line.setAttribute("x1", padL); line.setAttribute("x2", width - padR);
    line.setAttribute("y1", ty); line.setAttribute("y2", ty);
    line.setAttribute("stroke", t.color || "#e0a93b");
    line.setAttribute("stroke-dasharray", "5 4");
    svg.appendChild(line);
    const label = document.createElementNS(svgNS, "text");
    label.setAttribute("x", width - padR - 4); label.setAttribute("y", ty - 4);
    label.setAttribute("text-anchor", "end");
    label.setAttribute("font-size", "10"); label.setAttribute("fill", t.color || "#b07416");
    label.textContent = t.label;
    svg.appendChild(label);
  });

  const path = points.map((p, i) => `${i === 0 ? "M" : "L"}${x(p.x).toFixed(1)},${y(p.y).toFixed(1)}`).join(" ");
  const pathEl = document.createElementNS(svgNS, "path");
  pathEl.setAttribute("d", path);
  pathEl.setAttribute("fill", "none");
  pathEl.setAttribute("stroke", options.color || "#3b5bdb");
  pathEl.setAttribute("stroke-width", "2");
  svg.appendChild(pathEl);

  points.forEach(p => {
    const c = document.createElementNS(svgNS, "circle");
    c.setAttribute("cx", x(p.x)); c.setAttribute("cy", y(p.y));
    c.setAttribute("r", 3); c.setAttribute("fill", options.color || "#3b5bdb");
    const title = document.createElementNS(svgNS, "title");
    title.textContent = p.tip || `step ${p.x}: ${p.y}`;
    c.appendChild(title);
    svg.appendChild(c);
  });

  const xLabel = document.createElementNS(svgNS, "text");
  xLabel.setAttribute("x", width - padR); xLabel.setAttribute("y", height - 8);
  xLabel.setAttribute("text-anchor", "end");
  xLabel.setAttribute("font-size", "10"); xLabel.setAttribute("fill", "#97a0b5");
  xLabel.textContent = "step →";
  svg.appendChild(xLabel);
  return svg;
}

function barRow(name, value, max, formatter, warn) {
  const row = h("div", "metric-bar-wrap");
  row.appendChild(h("div", "name", name));
  const track = h("div", "metric-bar");
  track.style.width = `${Math.max(2, (value / max) * 100)}%`;
  if (warn) track.classList.add("warn");
  row.appendChild(track);
  row.appendChild(h("div", "metric-val", formatter(value)));
  return row;
}

/* ---------------- 初始化 ---------------- */

async function init() {
  if (window.REVIEW_BUNDLE) {
    BUNDLE = window.REVIEW_BUNDLE;
    applyLocationState();
    render();
    return;
  }
  try {
    const resp = await fetch("/api/bundle");
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    BUNDLE = await resp.json();
    document.getElementById("refresh-btn").hidden = false;
    applyLocationState();
    render();
  } catch (err) {
    const main = document.getElementById("main");
    clear(main);
    const box = h("div", "empty-state");
    box.appendChild(h("h2", "没有找到运行数据"));
    box.appendChild(h("p", "两种方式生成数据："));
    box.appendChild(h("p", null, "1）本地服务：py -3.12 -m review_runtime.dashboard serve --root . --root E:\\review-playground"));
    box.appendChild(h("p", null, "2）静态导出：py -3.12 -m review_runtime.dashboard export --root . --root E:\\review-playground"));
    box.appendChild(h("p", "错误：" + err.message));
    main.appendChild(box);
  }
}

function applyLocationState() {
  // 支持 ?run=<id>&tab=<tab>&view=<global>，方便分享与截图时直接定位。
  const params = new URLSearchParams(window.location.search);
  const run = params.get("run");
  if (run && (BUNDLE.runs || []).some(item => item.id === run)) {
    selectedRunId = run;
  }
  const view = params.get("view");
  if (["experiments", "protocols", "faults", "audit"].includes(view)) {
    globalView = view;
  }
  const tab = params.get("tab");
  if (tab) runTab = tab;
}

document.getElementById("refresh-btn").addEventListener("click", async () => {
  const resp = await fetch("/api/bundle");
  BUNDLE = await resp.json();
  render();
});

function render() {
  const src = document.getElementById("data-source");
  const roots = (BUNDLE.roots || []).map(r => r.label).join(", ");
  src.textContent = `${roots || "未知目录"} · ${BUNDLE.generated_at || ""}`;
  renderFilters();
  renderRunList();
  renderMain();
}

/* ---------------- 侧栏 ---------------- */

function renderFilters() {
  const box = document.getElementById("group-filters");
  clear(box);
  ["ALL", ...GROUP_ORDER].forEach(g => {
    const chip = h("span", "chip" + (groupFilter === g ? " active" : ""),
      g === "ALL" ? "全部" : g);
    chip.addEventListener("click", () => { groupFilter = g; renderFilters(); renderRunList(); });
    box.appendChild(chip);
  });
  const input = document.getElementById("run-search");
  input.value = searchQuery;
  input.oninput = () => { searchQuery = input.value.trim().toLowerCase(); renderRunList(); };

  document.querySelectorAll(".nav-btn").forEach(btn => {
    btn.classList.toggle("active", globalView === btn.dataset.global);
    btn.onclick = () => {
      globalView = btn.dataset.global;
      selectedRunId = null;
      document.querySelectorAll(".run-item").forEach(n => n.classList.remove("active"));
      document.querySelectorAll(".nav-btn").forEach(n =>
        n.classList.toggle("active", n.dataset.global === globalView));
      renderMain();
    };
  });
}

function filteredRuns() {
  return (BUNDLE.runs || []).filter(run => {
    if (groupFilter !== "ALL" && run.group !== groupFilter) return false;
    if (!searchQuery) return true;
    const hay = [
      run.id, run.source, run.report_path,
      ...((run.series || []).map(e => e.tool)),
      ...((run.tools || []).map(t => t.tool)),
    ].filter(Boolean).join(" ").toLowerCase();
    return hay.includes(searchQuery);
  });
}

function renderRunList() {
  const list = document.getElementById("run-list");
  clear(list);
  const runs = filteredRuns();
  document.getElementById("run-count").textContent = `(${runs.length}/${BUNDLE.runs.length})`;
  if (!runs.length) {
    list.appendChild(h("div", "muted", "没有匹配的运行"));
    return;
  }
  runs.forEach(run => {
    const s = run.summary || {};
    const item = h("div", "run-item" + (selectedRunId === run.id && !globalView ? " active" : ""));
    const idLine = h("div", "run-id");
    const dot = h("span", "dot " + stopKind(s.stop_reason));
    dot.style.marginRight = "6px";
    idLine.appendChild(dot);
    idLine.appendChild(document.createTextNode(shortId(run.id)));
    item.appendChild(idLine);

    const sub = h("div", "run-sub");
    if (run.group) sub.appendChild(h("span", "badge group", run.group));
    const prov = provenanceBadge(run.provenance);
    if (prov) sub.appendChild(prov);
    sub.appendChild(h("span", null, run.source));
    if (s.steps != null) sub.appendChild(h("span", null, `${s.steps} 步`));
    if (s.findings != null) sub.appendChild(h("span", null, `${s.findings} 问题`));
    if (s.stop_reason) sub.appendChild(h("span", null, s.stop_reason));
    item.appendChild(sub);

    item.onclick = () => {
      selectedRunId = run.id;
      globalView = null;
      runTab = "overview";
      const url = new URL(window.location.href);
      url.searchParams.set("run", run.id);
      url.searchParams.delete("view");
      window.history.replaceState({}, "", url);
      document.querySelectorAll(".nav-btn").forEach(n => n.classList.remove("active"));
      renderRunList();
      renderMain();
    };
    list.appendChild(item);
  });
}

/* ---------------- 主区域路由 ---------------- */

function currentRun() {
  return (BUNDLE.runs || []).find(r => r.id === selectedRunId) || null;
}

function renderMain() {
  const main = document.getElementById("main");
  clear(main);
  if (globalView === "experiments") return renderExperiments(main);
  if (globalView === "protocols") return renderProtocols(main);
  if (globalView === "faults") return renderFaults(main);
  if (globalView === "audit") return renderAudit(main);

  const run = currentRun();
  if (!run) {
    const box = h("div", "empty-state");
    box.appendChild(h("h2", "选择一次运行"));
    box.appendChild(h("p", "左侧列出了本地 trace 与 CI 导出的评审记录；也可以查看消融实验和故障矩阵。"));
    main.appendChild(box);
    return;
  }
  renderRun(main, run);
}

function runHeader(run) {
  const s = run.summary || {};
  const head = h("div", "run-head");
  const left = h("div");
  left.appendChild(h("h1", null, run.id));
  const meta = h("div", "meta");
  if (run.group) {
    const g = h("span", "badge group", "实验组 " + run.group);
    meta.appendChild(g);
  }
  meta.appendChild(h("span", null, "来源：" + run.source));
  if (run.updated_at) meta.appendChild(h("span", null, run.updated_at));
  if (run.report_path) meta.appendChild(h("span", "mono", run.report_path));
  if (run.trace_file) meta.appendChild(h("span", "mono", run.trace_file));
  left.appendChild(meta);
  head.appendChild(left);

  const right = h("div");
  const kind = stopKind(s.stop_reason);
  right.appendChild(h("span", "badge " + (kind === "ok" ? "ok" : kind === "bad" ? "bad" : "warn"),
    s.stop_reason || "未知结束原因"));
  head.appendChild(right);
  return head;
}

function tabBar(active, onChange) {
  const tabs = ["overview", "timeline", "findings", "context", "tools", "raw"];
  const labels = {
    overview: "总览", timeline: "Agent 时间线", findings: "结论与裁决",
    context: "上下文管理", tools: "工具 / MCP", raw: "解析数据",
  };
  const bar = h("div", "tabs");
  tabs.forEach(t => {
    const btn = h("button", "tab" + (active === t ? " active" : ""), labels[t]);
    btn.onclick = () => onChange(t);
    bar.appendChild(btn);
  });
  return bar;
}

function renderRun(main, run) {
  main.appendChild(runHeader(run));
  main.appendChild(tabBar(runTab, t => { runTab = t; renderMain(); }));
  if (run.parse_error) {
    main.appendChild(h("div", "note", "该 trace 解析失败：" + run.parse_error));
  }
  if (runTab === "overview") renderOverview(main, run);
  if (runTab === "timeline") renderTimeline(main, run);
  if (runTab === "findings") renderFindings(main, run);
  if (runTab === "context") renderContext(main, run);
  if (runTab === "tools") renderTools(main, run);
  if (runTab === "raw") main.appendChild(jsonBlock(run));
}

/* ---------------- 总览 ---------------- */

function renderOverview(main, run) {
  const s = run.summary || {};
  const m = s.metrics || {};
  const cards = h("div", "cards");
  const cardData = [
    ["执行步数", s.steps ?? m.steps, "max_steps=20"],
    ["LLM 调用", s.llm_calls, "trace 中 response 数"],
    ["累计 token", m.cumulative_tokens ?? (s.input_tokens + s.output_tokens),
      `入 ${fmt(s.input_tokens)} / 出 ${fmt(s.output_tokens)}`],
    ["峰值上下文", m.context_peak_tokens, "checkpoint 记录"],
    ["水位峰值", s.peak_watermark != null ? pct(s.peak_watermark) : "—",
      "相对 token_budget"],
    ["最终问题", s.findings ?? "—", `裁决 ${s.verdicts ?? 0} · 冲突 ${s.conflicts ?? 0}`],
    ["误报拦截", m.false_positive_intercepted ?? "—", "Verifier 推翻的 finding"],
    ["工具错误", s.errors ?? 0, "error_code 非空的步骤"],
  ];
  cardData.forEach(([k, v, hint]) => {
    const c = h("div", "card");
    c.appendChild(h("div", "k", k));
    c.appendChild(h("div", "v" + (String(v).length > 9 ? " small" : ""), v ?? "—"));
    if (hint) c.appendChild(h("div", "hint", hint));
    cards.appendChild(c);
  });
  main.appendChild(cards);

  const grid = h("div", "grid-2");

  const funnelPanel = h("div", "panel");
  funnelPanel.appendChild(h("h3", null, "Finding 漏斗"));
  const findings = run.report?.findings || [];
  const verdicts = run.report?.verdicts || [];
  const intercepted = Number(m.false_positive_intercepted || 0);
  const produced = Math.max(findings.length + intercepted, verdicts.length, findings.length);
  const funnel = h("div", "funnel");
  [
    ["候选产生", produced],
    ["进入裁决", verdicts.length || findings.length],
    ["误报拦截", intercepted],
    ["写入报告", findings.length],
  ].forEach(([name, value]) => {
    const row = h("div", "funnel-row");
    row.appendChild(h("div", null, name));
    const bar = h("div", "funnel-bar");
    bar.style.width = `${Math.max(3, (value / Math.max(1, produced)) * 100)}%`;
    if (name === "误报拦截") bar.style.background = "var(--red-soft)";
    const span = h("span", null, String(value));
    if (name === "误报拦截") span.style.color = "var(--red)";
    bar.appendChild(span);
    row.appendChild(bar);
    row.appendChild(h("div", "mono", String(value)));
    funnel.appendChild(row);
  });
  funnelPanel.appendChild(funnel);
  grid.appendChild(funnelPanel);

  const wmPanel = h("div", "panel");
  wmPanel.appendChild(h("h3", null, "上下文水位曲线"));
  const series = (run.series || []).map(e => ({
    x: e.step, y: e.watermark, tip: `step ${e.step} ${e.role || ""} ${e.tool || ""}: ${pct(e.watermark)}`,
  }));
  wmPanel.appendChild(lineChart(series, {
    percent: true, maxY: 1,
    thresholds: [
      { value: 0.7, label: "摘要阈值 0.70", color: "#e0a93b" },
      { value: 0.9, label: "裁剪阈值 0.90", color: "#d24848" },
    ],
  }));
  wmPanel.appendChild(h("div", "legend", null));
  grid.appendChild(wmPanel);
  main.appendChild(grid);

  if (run.report?.stop_reason) {
    const note = h("div", "note " + (run.report.stop_reason === "completed" ? "info" : ""));
    note.textContent = "停止原因：" + run.report.stop_reason +
      "。指标来自 reports JSON；过程数据来自 trace JSONL。";
    main.appendChild(note);
  }
}

/* ---------------- 时间线 ---------------- */

function renderTimeline(main, run) {
  const events = run.series || [];
  const responses = run.responses || [];
  const checkpoints = run.checkpoints || [];
  if (!events.length && !responses.length) {
    main.appendChild(h("div", "note", "该运行没有 trace 事件（可能只保留了最终报告）。"));
    return;
  }

  const cpByStep = {};
  checkpoints.forEach(cp => { cpByStep[cp.step] = cp; });
  const respByStep = {};
  responses.forEach(r => { (respByStep[r.step] ||= []).push(r); });

  const timeline = h("div", "timeline");
  events.forEach((e, idx) => {
    const item = h("div", "tl-item");
    const head = h("div", "tl-head");
    head.appendChild(h("div", "tl-step", String(e.step ?? idx + 1)));
    const mainLine = h("div", "tl-main");
    const title = h("div", "tl-title");
    title.appendChild(h("span", "badge role", e.role || "unknown"));
    title.appendChild(document.createTextNode(
      ` ${e.phase || ""} ${e.tool ? "→ " + e.tool : ""}`));
    mainLine.appendChild(title);
    const sub = h("div", "tl-sub");
    sub.appendChild(h("span", null, `入 ${fmt(e.input_tokens)} / 出 ${fmt(e.output_tokens)}`));
    if (e.latency_ms != null) sub.appendChild(h("span", null, `${fmt(e.latency_ms)} ms`));
    sub.appendChild(h("span", null, `水位 ${pct(e.watermark)}`));
    if (e.budget) sub.appendChild(h("span", "badge neutral", e.budget));
    if (e.error_code) sub.appendChild(h("span", "badge bad", e.error_code));
    if (e.result_size) sub.appendChild(h("span", null, `结果 ${e.result_size} 字符`));
    mainLine.appendChild(sub);
    head.appendChild(mainLine);
    head.appendChild(h("span", "muted", "展开 ▾"));
    item.appendChild(head);

    const body = h("div", "tl-body");
    (respByStep[e.step] || []).forEach(r => {
      if (r.content) {
        body.appendChild(h("div", "label", "模型输出"));
        body.appendChild(h("pre", null, r.content));
      }
      (r.tool_calls || []).forEach(call => {
        body.appendChild(h("div", "label", "工具调用：" + (call.name || "")));
        if (call.args) body.appendChild(h("pre", null, call.args));
      });
    });
    const cp = cpByStep[e.step];
    if (cp) {
      body.appendChild(h("div", "label", "Checkpoint"));
      const kv = h("div", "kv");
      [
        ["phase", cp.phase], ["decisions", (cp.decisions || []).join("；")],
        ["hunks/findings", `${cp.counts.hunks} / ${cp.counts.findings}`],
        ["verdicts/conflicts", `${cp.counts.verdicts} / ${cp.counts.conflicts}`],
      ].forEach(([k, v]) => {
        kv.appendChild(h("div", "k", k));
        kv.appendChild(h("div", "mono", v ?? "—"));
      });
      body.appendChild(kv);
    }
    body.appendChild(h("div", "label", "TraceEvent"));
    body.appendChild(h("pre", null, JSON.stringify(e, null, 2)));
    item.appendChild(body);

    head.onclick = () => item.classList.toggle("open");
    timeline.appendChild(item);
  });
  main.appendChild(timeline);
}

/* ---------------- 结论 ---------------- */

function severityClass(sev) {
  return ["blocker", "critical", "major", "minor", "info"].includes(sev) ? sev : "minor";
}

function renderFindings(main, run) {
  const report = run.report;
  if (!report) {
    main.appendChild(h("div", "note", "没有匹配的 reports/review*.json，仅能展示 trace 中的 checkpoint。"));
    (run.checkpoints || []).slice(-1).forEach(cp => {
      main.appendChild(jsonBlock({ findings: cp.findings, verdicts: cp.verdicts, conflicts: cp.conflicts }));
    });
    return;
  }

  main.appendChild(h("div", "panel"));
  const fp = main.lastChild;
  fp.appendChild(h("h3", null, `Findings（${(report.findings || []).length}）`));
  (report.findings || []).forEach(f => {
    const card = h("div", "finding " + severityClass(f.severity));
    const head = h("div", "finding-head");
    head.appendChild(h("span", "badge " + (f.severity === "blocker" || f.severity === "critical" ? "bad" : "warn"),
      f.severity || "—"));
    head.appendChild(h("span", "finding-title", f.category || f.rule_id || "问题"));
    head.appendChild(h("span", "finding-loc",
      `${f.file}:${f.line_start}${f.line_end && f.line_end !== f.line_start ? "-" + f.line_end : ""}`));
    if (f.author_role) head.appendChild(h("span", "badge role", f.author_role));
    if (f.confidence != null) head.appendChild(h("span", "badge neutral", "置信度 " + fmt(f.confidence, 2)));
    card.appendChild(head);
    if (f.evidence) { card.appendChild(h("div", "label", "证据")); card.appendChild(h("pre", null, f.evidence)); }
    if (f.trigger) { card.appendChild(h("div", "label", "触发条件")); card.appendChild(h("p", null, f.trigger)); }
    if (f.suggestion) { card.appendChild(h("div", "label", "修复建议")); card.appendChild(h("p", null, f.suggestion)); }
    fp.appendChild(card);
  });
  if (!(report.findings || []).length) fp.appendChild(h("div", "muted", "无 finding。"));

  const grid = h("div", "grid-2");
  const vPanel = h("div", "panel");
  vPanel.appendChild(h("h3", null, `Verdicts 验证（${(report.verdicts || []).length}）`));
  if ((report.verdicts || []).length) {
    const table = h("table", "data");
    table.innerHTML = "<thead><tr><th>finding</th><th>状态</th><th>代码存在</th><th>触发有效</th><th>修复安全</th><th>理由</th></tr></thead>";
    const tbody = h("tbody");
    report.verdicts.forEach(v => {
      const tr = h("tr");
      [v.finding_id, v.status, v.code_exists, v.trigger_valid, v.fix_safe, v.reason].forEach(val => {
        tr.appendChild(h("td", null, val === null || val === undefined ? "—" : String(val)));
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    vPanel.appendChild(table);
  } else {
    vPanel.appendChild(h("div", "muted", "该组未启用独立 Verifier（如 A/B/C 组），或没有裁决记录。"));
  }
  grid.appendChild(vPanel);

  const cPanel = h("div", "panel");
  cPanel.appendChild(h("h3", null, `冲突 / 转人工（${(report.conflicts || []).length}）`));
  if ((report.conflicts || []).length) {
    report.conflicts.forEach(c => cPanel.appendChild(jsonBlock(c)));
  } else {
    cPanel.appendChild(h("div", "muted", "无冲突。"));
  }
  grid.appendChild(cPanel);
  main.appendChild(grid);
}

/* ---------------- 上下文 ---------------- */

function renderContext(main, run) {
  const events = (BUNDLE.context_events || []).filter(e => e.run_id === run.id);
  const note = h("div", events.length ? "note info" : "note");
  note.innerHTML = events.length
    ? "记录到的上下文压缩/裁剪动作如下；水位曲线来自每步 trace_event。"
    : "当前 trace 只有水位数值；摘要、裁剪、换出动作由新版埋点写入 context.jsonl，重新运行一次评审后此处会出现记录。";
  main.appendChild(note);

  const panel = h("div", "panel");
  panel.appendChild(h("h3", null, "水位曲线（阈值 0.70 摘要 / 0.90 裁剪）"));
  panel.appendChild(lineChart((run.series || []).map(e => ({
    x: e.step, y: e.watermark, tip: `step ${e.step}: ${pct(e.watermark)}`,
  })), {
    percent: true, maxY: 1,
    thresholds: [
      { value: 0.7, label: "summarize", color: "#e0a93b" },
      { value: 0.9, label: "crop", color: "#d24848" },
    ],
  }));
  main.appendChild(panel);

  if (events.length) {
    const actionLabel = {
      soft_summarize: "软阈值摘要",
      hard_summarize: "硬阈值合并摘要",
      crop_overflow: "溢出裁剪",
    };
    const evPanel = h("div", "panel");
    evPanel.appendChild(h("h3", null, `压缩动作（${events.length}）`));
    const table = h("table", "data");
    table.innerHTML = "<thead><tr><th>时间</th><th>step</th><th>动作</th><th>等级</th><th>影响</th><th>token 前→后</th><th>ref_id / 类型</th></tr></thead>";
    const tb = h("tbody");
    events.forEach(e => {
      const tr = h("tr");
      const refs = e.ref_ids && e.ref_ids.length
        ? e.ref_ids.join(", ")
        : (e.removed_kinds ? JSON.stringify(e.removed_kinds) : "—");
      [e.ts, e.step, actionLabel[e.action] || e.action, e.level,
       e.affected, `${fmt(e.before_tokens)} → ${fmt(e.after_tokens)}`, refs]
        .forEach(v => tr.appendChild(h("td", "mono", String(v ?? "—"))));
      tb.appendChild(tr);
    });
    table.appendChild(tb);
    evPanel.appendChild(table);
    main.appendChild(evPanel);
  }

  const grid = h("div", "grid-2");
  const budgetPanel = h("div", "panel");
  budgetPanel.appendChild(h("h3", null, "预算等级分布"));
  const counts = {};
  (run.series || []).forEach(e => { if (e.budget) counts[e.budget] = (counts[e.budget] || 0) + 1; });
  if (Object.keys(counts).length) {
    const max = Math.max(...Object.values(counts));
    Object.entries(counts).forEach(([k, v]) => budgetPanel.appendChild(barRow(k, v, max, x => x)));
  } else budgetPanel.appendChild(h("div", "muted", "无 budget 字段。"));
  grid.appendChild(budgetPanel);

  const decPanel = h("div", "panel");
  decPanel.appendChild(h("h3", null, "黑板决策与 ref_id"));
  const decisions = [];
  (run.checkpoints || []).forEach(cp => (cp.decisions || []).forEach(d => decisions.push([cp.step, d])));
  if (decisions.length) {
    const table = h("table", "data");
    table.innerHTML = "<thead><tr><th>step</th><th>decision</th></tr></thead>";
    const tb = h("tbody");
    decisions.forEach(([step, d]) => {
      const tr = h("tr");
      tr.appendChild(h("td", "mono", String(step)));
      tr.appendChild(h("td", "mono", d));
      tb.appendChild(tr);
    });
    table.appendChild(tb);
    decPanel.appendChild(table);
  } else decPanel.appendChild(h("div", "muted", "checkpoint 中没有决策记录。"));
  grid.appendChild(decPanel);
  main.appendChild(grid);
}

/* ---------------- 工具 ---------------- */

function renderTools(main, run) {
  const panel = h("div", "panel");
  panel.appendChild(h("h3", null, "工具调用统计（含 MCP 分发，若经 MCP 入口）"));
  const tools = run.tools || [];
  if (!tools.length) {
    panel.appendChild(h("div", "muted", "没有工具调用事件。"));
  } else {
    const table = h("table", "data");
    table.innerHTML = "<thead><tr><th>工具</th><th>调用次数</th><th>错误</th><th>平均耗时</th><th>最大结果字符</th></tr></thead>";
    const tb = h("tbody");
    tools.forEach(t => {
      const tr = h("tr");
      tr.appendChild(h("td", "mono", t.tool));
      tr.appendChild(h("td", null, String(t.calls)));
      tr.appendChild(h("td", t.errors ? "badge bad" : null, String(t.errors)));
      tr.appendChild(h("td", null, fmt(t.total_latency_ms / t.calls) + " ms"));
      tr.appendChild(h("td", null, fmt(t.max_result_size, 0)));
      tb.appendChild(tr);
    });
    table.appendChild(tb);
    panel.appendChild(table);
  }
  main.appendChild(panel);

  if ((run.errors || []).length) {
    const errPanel = h("div", "panel");
    errPanel.appendChild(h("h3", null, "错误与恢复"));
    const table = h("table", "data");
    table.innerHTML = "<thead><tr><th>step</th><th>角色</th><th>工具</th><th>错误码</th><th>耗时</th></tr></thead>";
    const tb = h("tbody");
    run.errors.forEach(e => {
      const tr = h("tr");
      [e.step, e.role, e.tool, e.error_code, fmt(e.latency_ms) + " ms"].forEach(v =>
        tr.appendChild(h("td", null, String(v ?? "—"))));
      tb.appendChild(tr);
    });
    table.appendChild(tb);
    errPanel.appendChild(table);
    main.appendChild(errPanel);
  }

  const audits = (BUNDLE.audit || []).filter(
    a => a.run_id === run.id && a.action === "tool_dispatch");
  if (audits.length) {
    const auditPanel = h("div", "panel");
    auditPanel.appendChild(h("h3", null, `分发审计（${audits.length}）`));
    const table = h("table", "data");
    table.innerHTML = "<thead><tr><th>step</th><th>角色</th><th>工具</th><th>决策</th><th>原因/错误</th><th>op_id</th><th>耗时</th><th>结果</th></tr></thead>";
    const tb = h("tbody");
    const decisionClass = {
      executed: "ok", idempotent_hit: "neutral", denied: "bad",
      invalid_args: "warn", error: "bad",
    };
    audits.forEach(a => {
      const tr = h("tr");
      const cells = [
        a.step, a.role, a.tool, a.decision,
        a.reason || a.error_code || "—", a.op_id || a.args_hash,
        a.latency_ms != null ? fmt(a.latency_ms) + " ms" : "—",
        a.truncated ? `截断/ref=${a.ref_id}` : (a.result_size ? `${a.result_size} 字符` : "—"),
      ];
      cells.forEach((v, i) => {
        const td = h("td", "mono", String(v ?? "—"));
        if (i === 3) { td.className = "badge " + (decisionClass[a.decision] || "neutral"); }
        tr.appendChild(td);
      });
      tb.appendChild(tr);
    });
    table.appendChild(tb);
    auditPanel.appendChild(table);
    main.appendChild(auditPanel);
  }

  main.appendChild(h("div", "note info",
    "审计记录包含权限拒绝、参数校验、幂等命中、超时与截断；MCP/A2A 协议级报文在 P3 入口埋点后补充。"));
}

/* ---------------- 消融实验 ---------------- */

function renderExperiments(main) {
  const exps = BUNDLE.experiments || [];
  main.appendChild(h("h2", null, "消融实验与评测结果"));
  const intro = h("div", "note info");
  intro.textContent = "先看数据来源，再看指标。脚本回放用于验证 Runtime 机制，不能等同于真实模型准确率；负例正确率与正例召回率分开统计。";
  main.appendChild(intro);
  if (!exps.length) {
    main.appendChild(h("div", "empty-state", "未找到 experiments.json。运行 evals runner 后重新导出。"));
    return;
  }
  exps.forEach(exp => {
    const data = exp.data || {};
    const provenance = exp.provenance || {};
    const panel = h("div", "panel experiment-panel");
    const head = h("div", "panel-head");
    head.appendChild(h("h3", null, exp.path || "experiments.json"));
    const badge = provenanceBadge(provenance);
    if (badge) head.appendChild(badge);
    panel.appendChild(head);

    if (provenance.description) panel.appendChild(h("div", "note", provenance.description));
    if (data.warning) panel.appendChild(h("div", "note warn-note", data.warning));
    if (!data.metric_schema_version) {
      panel.appendChild(h("div", "note warn-note",
        "历史指标口径提醒：旧版把“没有标注问题的负例”的 recall 记为 0，并与正例一起平均，因此 66.7%/75% 是混合 case 得分，不是纯召回率。新生成的评测已拆分为正例召回率和负例正确率。"));
    }

    const meta = h("div", "experiment-meta");
    if (data.dataset) meta.appendChild(h("span", "mono", `数据集：${data.dataset}`));
    if (data.evaluation_mode) meta.appendChild(h("span", null, `模式：${data.evaluation_mode}`));
    if (data.pricing && provenance.mode === "deterministic_replay") {
      meta.appendChild(h("span", null, "成本/延迟：脚本模拟或本地执行，不代表真实模型计费与网络延迟"));
    }
    if (meta.children.length) panel.appendChild(meta);

    const summaries = data.group_summaries || {};
    const groups = GROUP_ORDER.filter(g => summaries[g]);
    if (groups.length) {
      const metrics = METRIC_ORDER.filter(k =>
        groups.some(g => summaries[g] && summaries[g][k] !== undefined));
      const table = h("table", "data");
      const thead = h("thead");
      const hr = h("tr");
      hr.appendChild(h("th", null, "指标"));
      groups.forEach(g => hr.appendChild(h("th", null, g)));
      thead.appendChild(hr);
      table.appendChild(thead);
      const tb = h("tbody");
      metrics.forEach(k => {
        const tr = h("tr");
        const label = h("td", null, METRIC_LABELS[k] || k);
        if (k === "hallucinated_findings") {
          label.title = "仅在启用独立 verifier 的 D/D' 组中有完整判定；其他组的 0 不代表没有幻觉。";
        }
        tr.appendChild(label);
        groups.forEach(g => {
          tr.appendChild(h("td", "mono", formatMetric(k, summaries[g][k])));
        });
        tb.appendChild(tr);
      });
      table.appendChild(tb);
      panel.appendChild(table);

      const chartMetric = summaries.D && summaries.D.recall != null
        ? "recall"
        : metrics.find(k => ["recall", "negative_case_accuracy", "precision"].includes(k));
      if (chartMetric) {
        panel.appendChild(h("h4", null, METRIC_LABELS[chartMetric] || chartMetric));
        groups.forEach(g => {
          const v = Number(summaries[g][chartMetric]);
          if (!Number.isFinite(v)) return;
          panel.appendChild(barRow(g, v, 1, x => formatMetric(chartMetric, x)));
        });
      }
    }
    main.appendChild(panel);

    if (Array.isArray(data.runs) && data.runs.length) {
      const runPanel = h("div", "panel");
      runPanel.appendChild(h("h3", null, `逐 case 结果（${data.runs.length}）`));
      const table = h("table", "data");
      table.innerHTML = "<thead><tr><th>case</th><th>组</th><th>run_id</th><th>正例召回</th><th>负例正确</th><th>误报率</th><th>行号/类别</th><th>token</th></tr></thead>";
      const tb = h("tbody");
      data.runs.slice(0, 200).forEach(r => {
        const m = r.metrics || {};
        const tr = h("tr");
        [r.case_id, r.group, r.run_id,
         formatMetric("recall", m.recall),
         formatMetric("negative_case_accuracy", m.negative_case_accuracy),
         formatMetric("false_positive_rate", m.false_positive_rate),
         formatMetric("line_accuracy", m.line_accuracy),
         formatMetric("cumulative_tokens", m.cumulative_tokens)].forEach(v =>
          tr.appendChild(h("td", "mono", String(v ?? "—"))));
        tb.appendChild(tr);
      });
      table.appendChild(tb);
      runPanel.appendChild(table);
      main.appendChild(runPanel);
    }
  });
}

/* ---------------- MCP / A2A 协议 ---------------- */

function protocolItem(ev) {
  const item = h("div", "tl-item");
  const head = h("div", "tl-head");
  const proto = h("span", "badge " + (ev.protocol === "mcp" ? "group" : "ok"),
    (ev.protocol || "?").toUpperCase());
  head.appendChild(proto);

  const mainLine = h("div", "tl-main");
  const title = h("div", "tl-title");
  title.appendChild(document.createTextNode(
    `${ev.method || "event"}${ev.tool ? " → " + ev.tool : ""}`));
  mainLine.appendChild(title);
  const sub = h("div", "tl-sub");
  if (ev.direction) sub.appendChild(h("span", null, ev.direction));
  if (ev.state) sub.appendChild(h("span", "badge neutral", ev.state));
  if (ev.decision) sub.appendChild(h("span", "badge neutral", ev.decision));
  if (ev.role) sub.appendChild(h("span", "badge role", ev.role));
  if (ev.task_id) sub.appendChild(h("span", "mono", shortId(ev.task_id)));
  if (ev.run_id) sub.appendChild(h("span", "mono", shortId(ev.run_id)));
  if (ev.latency_ms != null) sub.appendChild(h("span", null, fmt(ev.latency_ms) + " ms"));
  if (ev.is_error || ev.error_code) {
    sub.appendChild(h("span", "badge bad",
      String(ev.error_code || "ERROR")));
  }
  mainLine.appendChild(sub);
  head.appendChild(mainLine);
  head.appendChild(h("span", "muted", "展开 ▾"));
  item.appendChild(head);

  const body = h("div", "tl-body");
  if (ev.message) {
    body.appendChild(h("div", "label", "消息"));
    body.appendChild(h("p", null, ev.message));
  }
  ["request", "response"].forEach(key => {
    if (ev[key] !== undefined && ev[key] !== null &&
        !(typeof ev[key] === "object" && !Object.keys(ev[key]).length)) {
      body.appendChild(h("div", "label", key === "request" ? "请求参数" : "响应摘要"));
      body.appendChild(h("pre", null, JSON.stringify(ev[key], null, 2)));
    }
  });
  const rest = { ...ev };
  ["ts", "protocol", "direction", "method", "tool", "state", "role", "task_id",
   "run_id", "latency_ms", "is_error", "error_code", "error_message", "message",
   "request", "response", "channel", "source", "context_id", "artifacts",
   "allow_write", "request_id", "group", "history_length"].forEach(k => delete rest[k]);
  if (Object.keys(rest).length) {
    body.appendChild(h("div", "label", "其他字段"));
    body.appendChild(h("pre", null, JSON.stringify(rest, null, 2)));
  }
  item.appendChild(body);
  head.onclick = () => item.classList.toggle("open");
  return item;
}

function roleLabel(role) {
  return AGENT_ROLE_LABELS[role] || role || "unknown";
}

function renderAgentFlows(main) {
  const flows = BUNDLE.agent_flows || [];
  const panel = h("div", "panel");
  panel.appendChild(h("h3", null, "内部多 Agent 协作（共享 Blackboard）"));
  const note = h("div", "note info");
  note.textContent = "这是评审进程内部的角色分工：Orchestrator 调度，三个 Reviewer 并行找问题，Verifier 回查证据，最后由确定性聚合代码生成报告。它们主要通过共享黑板和工具结果协作，不等同于外部 A2A 任务消息。";
  panel.appendChild(note);

  if (!flows.length) {
    panel.appendChild(h("div", "empty-state",
      "暂未发现 D 组 trace。运行一次 group=D 的评审或导出包含 traces 的数据后，这里会展示角色步骤、工具调用和校验过程。"));
    main.appendChild(panel);
    return;
  }

  const grid = h("div", "card-grid");
  flows.slice(0, 10).forEach(flow => {
    const card = h("div", "card agent-flow-card");
    const head = h("div", "card-head");
    head.appendChild(h("strong", "mono", shortId(flow.run_id)));
    head.appendChild(h("span", "badge group", flow.group || "—"));
    const stopClass = flow.stop_reason === "completed" ? "ok"
      : flow.stop_reason === "budget_exceeded" ? "warn" : "bad";
    head.appendChild(h("span", `badge ${stopClass}`, flow.stop_reason || "unknown"));
    const prov = provenanceBadge(flow.provenance);
    if (prov) head.appendChild(prov);
    card.appendChild(head);

    const stats = h("div", "card-stats");
    [
      ["角色步骤", flow.step_count],
      ["工具调用", flow.tool_call_count],
      ["Finding", flow.finding_count],
      ["校验调用", flow.verification_count],
      ["Token", fmt(flow.cumulative_tokens, 0)],
    ].forEach(([label, value]) => {
      const item = h("div", "stat");
      item.appendChild(h("b", null, String(value ?? 0)));
      item.appendChild(h("span", null, label));
      stats.appendChild(item);
    });
    card.appendChild(stats);

    const roles = h("div", "role-chips");
    (flow.roles || []).forEach(role => {
      roles.appendChild(h("span", "badge neutral", roleLabel(role)));
    });
    card.appendChild(roles);

    const timeline = h("div", "timeline compact");
    (flow.steps || []).slice(-80).forEach(step => {
      const item = h("div", "tl-item");
      const row = h("div", "tl-head");
      row.appendChild(h("span", "badge group", roleLabel(step.role)));
      if (step.tool) row.appendChild(h("span", "badge neutral", step.tool));
      if (step.error) row.appendChild(h("span", "badge bad", "error"));
      if (step.budget_level && step.budget_level !== "normal") {
        row.appendChild(h("span", "badge warn", `上下文 ${step.budget_level}`));
      }
      if (step.at) row.appendChild(h("span", "tl-time", fmtTime(step.at)));
      item.appendChild(row);
      if (step.text) item.appendChild(h("div", "tl-text", step.text));
      if (step.error) item.appendChild(h("pre", "json error-text", step.error));
      timeline.appendChild(item);
    });
    card.appendChild(timeline);
    grid.appendChild(card);
  });
  panel.appendChild(grid);
  main.appendChild(panel);
}

function renderProtocols(main) {
  main.appendChild(h("h2", null, "MCP 工具调用 与 A2A 任务协议"));
  renderAgentFlows(main);
  const tasks = BUNDLE.a2a_tasks || [];
  const events = (BUNDLE.protocol_events || []).slice().reverse();

  const note = h("div", "note info");
  note.textContent = "MCP 记录 initialize/tools/list/tools/call 的 JSON-RPC 报文与写门禁；A2A 记录外部调用方与评审服务之间 message/send 的 submitted→working→completed 任务状态、对话历史与 artifact。普通 CLI/CI 评审不经过这两个协议；下方内部 Agent 协作时间线才展示评审角色之间的执行过程。";
  main.appendChild(note);

  const a2aPanel = h("div", "panel");
  a2aPanel.appendChild(h("h3", null, `A2A 任务对话（${tasks.length}）`));
  if (!tasks.length) {
    a2aPanel.appendChild(h("div", "muted",
      "暂无 A2A 任务。运行 py -3.12 -m review_runtime.dashboard.demo_protocol 可生成离线演示。"));
  }
  tasks.forEach(task => {
    const card = h("div", "a2a-task");
    const head = h("div", "finding-head");
    head.appendChild(h("span", "badge " +
      (task.state === "completed" ? "ok" : task.state === "failed" ? "bad" : "warn"),
      task.state || "unknown"));
    const title = h("span", "finding-title mono", shortId(task.id, 12));
    title.title = task.id || "";
    head.appendChild(title);
    if (task.group) head.appendChild(h("span", "badge group", task.group));
    const prov = provenanceBadge(task.provenance);
    if (prov) head.appendChild(prov);
    if (task.run_id) head.appendChild(h("span", "finding-loc", shortId(task.run_id)));
    if (task.timestamp) head.appendChild(h("span", "finding-loc", task.timestamp));
    card.appendChild(head);

    const chat = h("div", "chat");
    (task.history || []).forEach(m => {
      const bubble = h("div", "chat-msg " + (m.role === "user" ? "user" : "agent"));
      bubble.appendChild(h("div", "chat-role", m.role || "unknown"));
      if (m.text) bubble.appendChild(h("div", "chat-text", m.text));
      (m.data || []).forEach(d => {
        bubble.appendChild(h("div", "chat-data",
          `[结构化数据：${(d.keys || []).join(", ")}` +
          (d.findings ? ` · ${d.findings} findings` : "") +
          (d.stop_reason ? ` · ${d.stop_reason}` : "") + "]"));
      });
      chat.appendChild(bubble);
    });
    card.appendChild(chat);

    if ((task.artifacts || []).length) {
      const arts = h("div", "pill-row");
      task.artifacts.forEach(a => arts.appendChild(h("span", "badge neutral", "📎 " + a.name)));
      card.appendChild(arts);
    }
    a2aPanel.appendChild(card);
  });
  main.appendChild(a2aPanel);

  const mcpEvents = events.filter(e => e.protocol === "mcp");
  const a2aEvents = events.filter(e => e.protocol === "a2a");
  [["MCP JSON-RPC 事件", mcpEvents], ["A2A 协议事件", a2aEvents]].forEach(([title, list]) => {
    const panel = h("div", "panel");
    panel.appendChild(h("h3", null, `${title}（${list.length}）`));
    if (!list.length) {
      panel.appendChild(h("div", "muted", "暂无记录。"));
    } else {
      const timeline = h("div", "timeline");
      list.slice(0, 300).forEach(e => timeline.appendChild(protocolItem(e)));
      panel.appendChild(timeline);
    }
    main.appendChild(panel);
  });
}

/* ---------------- 故障矩阵 ---------------- */

function renderFaults(main) {
  main.appendChild(h("h2", null, "故障注入与韧性验证矩阵"));
  const intro = h("div", "note info");
  intro.textContent = "这里不是业务 Bug 列表，而是主动向 Runtime 注入异常后，验证系统能否解析、降级、重试、终止或保持幂等。每张卡片同时给出人读解释和机器断言。";
  main.appendChild(intro);

  const sets = BUNDLE.faults || [];
  if (!sets.length) {
    main.appendChild(h("div", "empty-state", "未找到 reports/faults.csv 或 faults.yaml。"));
    return;
  }
  sets.forEach(set => {
    const panel = h("div", "panel");
    const head = h("div", "panel-head");
    head.appendChild(h("h3", null, set.source ? `故障结果（${set.source}）` : "故障结果"));
    const passed = Number(set.passed_count || 0);
    const total = (set.rows || []).length;
    head.appendChild(h("span", `badge ${passed === total && total ? "ok" : "warn"}`,
      `${passed}/${total} 通过`));
    panel.appendChild(head);

    const grid = h("div", "fault-grid");
    (set.rows || []).forEach(row => {
      const passed = row.passed === true ||
        (row.recovery_rate !== undefined && Number(row.recovery_rate) >= 1);
      const card = h("div", `fault-card ${passed ? "passed" : "failed"}`);
      const cardHead = h("div", "card-head");
      cardHead.appendChild(h("strong", null, row.title_zh || row.fault_key || "未知故障"));
      cardHead.appendChild(h("span", `badge ${passed ? "ok" : "bad"}`,
        passed ? "恢复符合预期" : "需要检查"));
      card.appendChild(cardHead);
      if (row.fault_key) card.appendChild(h("div", "mono fault-key", row.fault_key));
      if (row.scenario_zh) card.appendChild(h("p", "fault-text", row.scenario_zh));
      if (row.expected_zh) {
        const expected = h("div", "fault-expected");
        expected.appendChild(h("b", null, "预期行为："));
        expected.appendChild(document.createTextNode(row.expected_zh));
        card.appendChild(expected);
      }
      const machine = h("details", "fault-machine");
      const summary = h("summary", null, "查看机器字段与断言");
      machine.appendChild(summary);
      const pre = h("pre", "json");
      pre.textContent = JSON.stringify(row, null, 2);
      machine.appendChild(pre);
      card.appendChild(machine);
      grid.appendChild(card);
    });
    panel.appendChild(grid);

    const raw = h("details", "raw-table");
    raw.appendChild(h("summary", null, "查看原始 CSV / 表格"));
    const table = h("table", "data");
    const thead = h("thead");
    const hr = h("tr");
    (set.columns || []).forEach(c => hr.appendChild(h("th", null, c)));
    thead.appendChild(hr);
    table.appendChild(thead);
    const tb = h("tbody");
    (set.rows || []).forEach(row => {
      const tr = h("tr");
      (set.columns || []).forEach(c => tr.appendChild(h("td", "mono", row[c] || "")));
      tb.appendChild(tr);
    });
    table.appendChild(tb);
    raw.appendChild(table);
    panel.appendChild(raw);
    main.appendChild(panel);
  });
}

/* ---------------- 审计 ---------------- */

function renderAudit(main) {
  main.appendChild(h("h2", null, "审计日志"));
  const records = (BUNDLE.audit || []).slice().reverse();
  const note = h("div", "note info");
  note.textContent = "只追加的操作审计：谁（角色/入口）在哪个 run 被允许或拒绝执行什么、幂等键与错误码。普通 trace 面向调试与状态重建，审计面向追责，单独存为 audit.jsonl。";
  main.appendChild(note);

  if (!records.length) {
    const box = h("div", "empty-state");
    box.appendChild(h("h2", "还没有审计事件"));
    box.appendChild(h("p", "用新版运行一次评审（CLI / CI），工具分发、权限拒绝、幂等命中、超时等事件会写入 .review_data/audit.jsonl，重新导出后显示在这里。"));
    main.appendChild(box);
    return;
  }

  const panel = h("div", "panel");
  panel.appendChild(h("h3", null, `审计事件（${records.length}）`));
  const table = h("table", "data");
  table.innerHTML = "<thead><tr><th>时间</th><th>run</th><th>动作</th><th>角色</th><th>对象</th><th>决策</th><th>原因/错误</th><th>op_id</th></tr></thead>";
  const tb = h("tbody");
  const cls = {
    executed: "ok", idempotent_hit: "neutral", allowed: "ok",
    denied: "bad", invalid_args: "warn", error: "bad",
  };
  records.slice(0, 500).forEach(a => {
    const tr = h("tr");
    [a.ts, shortId(a.run_id), a.action, a.role, a.tool, a.decision,
     a.reason || a.error_code, a.op_id].forEach((v, i) => {
      const td = h("td", "mono", String(v ?? "—"));
      if (i === 5 && v) td.className = "badge " + (cls[v] || "neutral");
      tr.appendChild(td);
    });
    tb.appendChild(tr);
  });
  table.appendChild(tb);
  panel.appendChild(table);
  if (records.length > 500) panel.appendChild(h("div", "muted", "仅展示最近 500 条，完整数据见 audit.jsonl。"));
  main.appendChild(panel);

  const rawPanel = h("details", "panel");
  rawPanel.appendChild(h("summary", null, "查看原始 JSONL"));
  rawPanel.appendChild(jsonBlock(records.slice(0, 200)));
  main.appendChild(rawPanel);
}

init();

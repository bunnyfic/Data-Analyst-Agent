"use strict";

const pages = {
  overview: ["WORKSPACE", "Data Analyst Agent", "A controlled path from raw data to evidence-backed analysis."],
  dashboard: ["LIVE REPORT", "Dataset dashboard", "Explore recalculated measures, distributions, and verified findings."],
  profile: ["STAGE 01 / PROFILE", "Dataset profile", "Inspect inferred types, completeness, duplicates, and unusual values."],
  cleaning: ["STAGE 02 / CLEAN", "Cleaning audit", "Review each preparation decision and the schema validation result."],
  plan: ["STAGE 03 / PLAN", "Analysis plan", "Inspect the validated questions, summary measures, and predefined operations."],
  analysis: ["STAGE 04 / ANALYZE", "Analysis results", "Review locally computed metrics and the evidence behind each result."],
  visualize: ["STAGE 05 / VISUALIZE", "Interactive visualizations", "Explore charts generated from the validated analysis plan."],
  insights: ["STAGE 06 / INSIGHTS", "Verified insights", "Review evidence-backed findings and recommended next steps."],
  verify: ["STAGE 07 / VERIFY", "Verification and reporting", "Inspect value-level checks and export the filtered report."],
};

const stageLabels = [
  ["profile", "Profile"],
  ["clean", "Clean"],
  ["plan", "Plan"],
  ["analyze", "Analyze"],
  ["visualize", "Visualize"],
  ["insights", "Insights"],
  ["verify", "Verify"],
];

const analysisLabels = {
  segment: "Group comparison",
  trend: "Change over time",
  correlation: "Relationship",
  distribution: "Numeric distribution",
  frequency: "Category frequency",
};

const chartTypeLabels = {
  bar: "bar chart",
  pie: "donut chart",
  radial: "radial bar chart",
  histogram: "histogram",
  line: "line chart",
  scatter: "scatter plot",
};

const dashboardThemeDefinitions = [
  { id: "agriculture_environment", title: "Agriculture & environment", description: "Explore crop, soil, weather, and growing-condition patterns.", keywords: ["agriculture", "crop", "soil", "yield", "harvest", "farm", "field", "rainfall", "rain", "fertilizer", "irrigation", "temperature", "humidity", "nutrient", "pesticide"] },
  { id: "health_outcomes", title: "Health & outcomes", description: "Explore clinical measures, conditions, and health outcomes.", keywords: ["health", "medical", "patient", "diagnosis", "disease", "clinical", "treatment", "symptom", "pcos", "bmi", "blood", "glucose", "hospital", "mortality", "survival", "testosterone", "outcome"] },
  { id: "sales_revenue", title: "Sales & revenue", description: "Explore revenue, costs, orders, and transaction performance.", keywords: ["sales", "sale", "revenue", "profit", "price", "cost", "amount", "payment", "invoice", "order", "transaction", "discount", "margin", "quantity", "salary", "expense", "balance", "retail"] },
  { id: "people_customers", title: "People & customers", description: "Explore customer, patient, employee, and demographic patterns.", keywords: ["customer", "customerid", "client", "patient", "user", "employee", "staff", "age", "gender", "sex", "person", "student", "member", "demographic", "household"] },
  { id: "products_inventory", title: "Products & inventory", description: "Explore products, items, stock, and inventory patterns.", keywords: ["product", "item", "stock", "stockcode", "inventory", "sku", "brand", "model", "description"] },
  { id: "geography", title: "Geography", description: "Explore how measures vary by place or region.", keywords: ["region", "country", "state", "province", "city", "location", "district", "county", "latitude", "longitude", "postal", "postcode", "zip", "territory", "address", "geography"] },
  { id: "education_services", title: "Education & services", description: "Explore schools, education, and public-service measures.", keywords: ["school", "college", "kindergarten", "education", "classroom", "student", "pupil", "tuition", "attendance"] },
];
const fallbackDashboardTheme = {
  id: "dataset_insights",
  title: "Dataset insights",
  description: "Explore patterns across the available measures and categories.",
};

const state = {
  run: null,
  dashboard: null,
  dashboardPages: [],
  dashboardPageIndex: 0,
  schemes: {},
  schemeName: "Crystal",
  customAccent: null,
  customChartColors: null,
  page: "overview",
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined && text !== null) element.textContent = String(text);
  return element;
}

function displayColumnName(column) {
  return column.replace(/[_-]+/g, " ").replace(/\b[a-z]/gi, letter => letter.toUpperCase());
}

function businessGoalRequestsRadialCharts(goal) {
  const radialCharts = /\bradial(?:\s+bar)?\s*charts?\b/i;
  const rejectsRadialCharts = /\b(?:do not|don't|not|avoid|exclude|without|no)\b[\s\S]{0,40}\bradial(?:\s+bar)?\s*charts?\b/i;
  return radialCharts.test(goal) && !rejectsRadialCharts.test(goal);
}

function showNotice(message) {
  const notice = $("#notice");
  notice.textContent = message;
  notice.hidden = false;
  $("#error-notice").hidden = true;
}

function showError(message) {
  const error = $("#error-notice");
  error.textContent = message;
  error.hidden = false;
  $("#notice").hidden = true;
}

function clearMessages() {
  $("#notice").hidden = true;
  $("#error-notice").hidden = true;
}

async function requestJSON(url, options = {}) {
  const response = await fetch(url, options);
  let payload;
  try {
    payload = await response.json();
  } catch {
    payload = {};
  }
  if (!response.ok) {
    throw new Error(payload.detail || `Request failed (${response.status}).`);
  }
  return payload;
}

function formatNumber(value) {
  if (value === null || value === undefined || value === "") return "N/A";
  const number = Number(value);
  if (!Number.isFinite(number)) return String(value);
  return new Intl.NumberFormat(undefined, {
    maximumFractionDigits: Number.isInteger(number) ? 0 : 2,
  }).format(number);
}

function formatDuration(milliseconds) {
  if (milliseconds < 1000) return `${milliseconds} ms`;
  return `${(milliseconds / 1000).toFixed(milliseconds < 10000 ? 2 : 1)} s`;
}

function displayValue(value) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "object") return JSON.stringify(value);
  if (typeof value === "number") return formatNumber(value);
  return String(value);
}

function activeChartColors() {
  return state.customChartColors
    || state.schemes[state.schemeName]?.chart_colors
    || ["#2468a2"];
}

function renderTable(container, columns, rows, emptyMessage = "No records to display.") {
  container.replaceChildren();
  if (!rows.length) {
    container.append(node("div", "muted-empty", emptyMessage));
    return;
  }
  const table = node("table", "data-table");
  const head = node("thead");
  const headerRow = node("tr");
  for (const column of columns) {
    headerRow.append(node("th", "", column.label));
  }
  head.append(headerRow);
  const body = node("tbody");
  for (const row of rows) {
    const tableRow = node("tr");
    for (const column of columns) {
      const cell = node("td", column.numeric ? "number" : "");
      cell.textContent = displayValue(column.value ? column.value(row) : row[column.key]);
      tableRow.append(cell);
    }
    body.append(tableRow);
  }
  table.append(head, body);
  container.append(table);
}

function renderMetricCards(container, items) {
  container.replaceChildren();
  for (const item of items) {
    const card = node("article", "metric-card");
    card.append(node("div", "metric-label", item.label));
    card.append(node("div", "metric-value", item.value));
    if (item.detail) card.append(node("div", "metric-detail", item.detail));
    container.append(card);
  }
}

function renderTextList(container, items, emptyMessage) {
  container.replaceChildren();
  if (!items?.length) {
    container.append(node("div", "muted-empty", emptyMessage));
    return;
  }
  for (const item of items) {
    const row = node("div", "list-card");
    if (typeof item === "string") {
      row.textContent = item;
    } else {
      const heading = item.label || item.title || analysisLabels[item.kind] || item.kind || item.name || "";
      row.append(node("strong", "", heading));
      const detail = [
        item.column || item.metric,
        item.group_by && `grouped by ${item.group_by}`,
        item.date_column && `${item.time_grain || "month"} · ${item.date_column}`,
        item.second_metric && `with ${item.second_metric}`,
        ["segment", "trend"].includes(item.kind) && item.aggregation,
      ].filter(Boolean).join(" · ");
      row.append(node("span", "", detail));
    }
    container.append(row);
  }
}

function resolveChartType(chart) {
  const requestedType = chart.spec.chart_type;
  if (chartTypeLabels[requestedType]) return requestedType;

  const traceType = chart.figure?.data?.[0]?.type;
  if (traceType === "pie") return "pie";
  if (traceType === "barpolar") return "radial";
  if (traceType === "histogram") return "histogram";
  if (chart.spec.kind === "trend") return "line";
  if (chart.spec.kind === "correlation") return "scatter";
  if (chart.spec.kind === "distribution") return traceType === "bar" ? "bar" : "histogram";
  if (chart.spec.kind === "segment" || chart.spec.kind === "frequency") return "bar";
  return null;
}

function renderCharts(container, charts, previewable = false) {
  container.replaceChildren();
  if (!charts?.length) {
    container.append(node("div", "no-chart", "No chart is available for this data or filter selection."));
    return;
  }
  if (!window.Plotly) {
    container.append(node("div", "error-notice", "The local chart library did not load. Refresh the page and try again."));
    return;
  }
  charts.forEach((chart, index) => {
    const chartType = resolveChartType(chart);
    const card = node("article", "chart-card");
    card.dataset.chartType = chartType || "";
    const chartGuidance = {
      bar: chart.spec.kind === "segment"
        ? `Bar chart · compares ${chart.spec.metric} across ${chart.spec.group_by || "groups"}.`
        : chart.spec.kind === "frequency"
          ? `Ranked bar chart · compares category counts for ${chart.spec.metric}.`
          : `Value-count bar chart · compares discrete ${chart.spec.metric} values.`,
      pie: `Donut chart · shows category share for ${chart.spec.metric}; best for a few categories.`,
      radial: chart.spec.metrics?.length
        ? `Radial soil-nutrient profile · relative mean levels use a 0–100 scale; hover for raw means. Filter ${displayColumnName(chart.spec.group_by || "crop")} to focus on one crop.`
        : chart.spec.kind === "segment"
          ? `Radial bar chart · compares ${chart.spec.metric} across ${chart.spec.group_by || "groups"} around a circle.`
          : `Radial bar chart · shows ${chart.spec.metric} category counts around a circle.`,
      histogram: `Histogram · groups continuous ${chart.spec.metric} values into bins to show shape and spread.`,
      line: `Line chart · tracks ${chart.spec.metric} by ${chart.spec.time_grain || "month"} over ${chart.spec.date_column || "time"}.`,
      scatter: `Scatter plot · shows how ${chart.spec.metric} and ${chart.spec.second_metric || "the second measure"} move together; association is not causation.`,
    };
    const guidance = chartGuidance[chartType] || "Chart selected for the data type.";
    card.append(node(
      "p",
      "chart-guidance",
      previewable ? `${guidance} Click to open a focused preview.` : guidance,
    ));
    if (previewable) {
      card.classList.add("chart-card-previewable");
      card.setAttribute("aria-label", chart.spec.title);
      const openPreview = () => openChartPreview(chart, guidance);
      const previewButton = node("button", "chart-preview-trigger", "Expand");
      previewButton.type = "button";
      previewButton.setAttribute("aria-label", `${chart.spec.title}. Open chart preview.`);
      previewButton.addEventListener("click", event => {
        event.stopPropagation();
        openPreview();
      });
      card.append(previewButton);
      card.addEventListener("click", event => {
        if (!event.target.closest(".modebar")) openPreview();
      });
    }
    const chartElement = node("div", "chart-container");
    chartElement.id = `${container.id}-plot-${index}`;
    card.append(chartElement);
    container.append(card);
    window.Plotly.react(
      chartElement,
      chart.figure.data || [],
      chart.figure.layout || {},
      { responsive: true, displaylogo: false, scrollZoom: true },
    );
  });
}

function buildDashboardPages(dashboard) {
  const charts = dashboard.charts || [];
  const chartsById = new Map(charts.map(chart => [chart.spec.result_id, chart]));
  const overviewPage = {
    id: "overview",
    title: "Overview",
    description: "Key measures, record coverage, and verified insights.",
    charts: [],
    kpis: overviewDashboardKpis(dashboard.results),
  };
  if (Array.isArray(dashboard.dashboard_pages)) {
    const pages = dashboard.dashboard_pages
      .map(page => ({
        ...page,
        charts: (page.chart_ids || [])
          .map(resultId => chartsById.get(resultId))
          .filter(Boolean),
        kpis: page.kpis || [],
      }))
      .filter(page => page.id === "overview" || page.charts.length);
    if (!pages.some(page => page.id === "overview")) {
      pages.unshift({ ...overviewPage, charts: featuredDashboardCharts(charts) });
    }
    return pages;
  }

  const context = [
    state.run?.file_name,
    state.run?.business_goal,
    dashboard.analysis_context,
  ].filter(Boolean).join(" ");
  const contextThemes = dashboardThemesForText(context);
  const contextTheme = contextThemes.length === 1 ? contextThemes[0] : null;
  const { overviewCharts, themeGroups } = splitDashboardCharts(charts, contextTheme);
  return [
    { ...overviewPage, charts: overviewCharts },
    ...themeGroups.map(group => ({
      ...group.definition,
      charts: group.charts,
      kpis: themeDashboardKpis(group.charts, dashboard.results),
    })),
  ];
}

function splitDashboardCharts(charts, contextTheme) {
  const groups = new Map();
  const definitions = [
    ...dashboardThemeDefinitions,
    fallbackDashboardTheme,
  ];
  for (const definition of definitions) groups.set(definition.id, []);
  for (const chart of charts) {
    const fields = chart.spec.kind === "segment"
      ? [chart.spec.group_by, chart.spec.metric]
      : chart.spec.kind === "frequency"
        ? [chart.spec.metric]
        : [chart.spec.metric, chart.spec.second_metric];
    let themeId = null;
    for (const field of fields) {
      const matches = dashboardThemesForText(field || "");
      if (matches.length) {
        themeId = matches[0];
        break;
      }
    }
    groups.get(themeId || contextTheme || fallbackDashboardTheme.id).push(chart);
  }

  const themeGroups = definitions
    .map(definition => ({ definition, charts: groups.get(definition.id) }))
    .filter(group => group.charts.length);
  if (!themeGroups.length) return { overviewCharts: [], themeGroups: [] };

  const largest = themeGroups.reduce((current, candidate) =>
    candidate.charts.length > current.charts.length ? candidate : current,
  );
  const overviewCharts = featuredDashboardCharts(
    largest.charts,
    Math.min(2, largest.charts.length - 1),
  );
  const overviewIds = new Set(overviewCharts.map(chart => chart.spec.result_id));
  return {
    overviewCharts,
    themeGroups: themeGroups
      .map(group => ({
        ...group,
        charts: group.charts.filter(chart => !overviewIds.has(chart.spec.result_id)),
      }))
      .filter(group => group.charts.length),
  };
}

function overviewDashboardKpis(results) {
  return (results || [])
    .filter(result => result.kind === "kpi")
    .slice(0, 4)
    .map(result => ({
      label: result.title,
      value: result.value,
      detail: `${result.facts.aggregation || "count"} · ${formatNumber(result.facts.non_null_count)} observations`,
    }));
}

function themeDashboardKpis(charts, results) {
  const resultsById = new Map((results || []).map(result => [result.result_id, result]));
  const cards = [];
  const add = (label, value, detail, format) => {
    if (value === null || value === undefined || cards.length >= 4) return;
    cards.push({ label, value, detail, format });
  };
  for (const chart of charts) {
    const result = resultsById.get(chart.spec.result_id);
    if (!result) continue;
    const metric = displayColumnName(chart.spec.metric);
    if (chart.spec.kind === "segment" && result.rows?.length) {
      const top = result.rows[0];
      const bottom = result.rows[result.rows.length - 1];
      add(`Leading ${displayColumnName(chart.spec.group_by || "group")}`, top.group, `${metric}: ${formatNumber(top.value)}`);
      if (result.rows.length > 1 && Number.isFinite(top.value) && Number.isFinite(bottom.value)) {
        add(`${metric} range`, top.value - bottom.value, "Difference between the highest and lowest groups.");
      }
    } else if (chart.spec.kind === "frequency" && result.rows?.length) {
      const top = result.rows[0];
      add(`Leading ${metric}`, top.group, `${formatNumber(top.value)} records`);
      add("Leading category share", top.percent, `${top.group} of ${formatNumber(result.facts.record_count)} records.`, "percent");
    } else if (chart.spec.kind === "trend") {
      add(`Latest ${metric}`, result.facts.last_value, `${formatNumber(result.facts.period_count)} periods analyzed.`);
      add(`Change in ${metric}`, result.facts.change_percent, "Percent change from the first to the last period.", "percent");
    } else if (chart.spec.kind === "distribution") {
      add(`Mean ${metric}`, result.facts.mean, `Across ${formatNumber(result.facts.count)} non-missing values.`);
      add(`Median ${metric}`, result.facts.median, `Across ${formatNumber(result.facts.count)} non-missing values.`);
    } else if (chart.spec.kind === "correlation") {
      add(`${metric} / ${displayColumnName(chart.spec.second_metric || "measure")} correlation`, result.facts.correlation, "Association only; this does not establish causation.");
      add("Complete pairs", result.facts.pair_count, "Records with both measures available.");
    }
    if (cards.length >= 4) break;
  }
  return cards;
}

function dashboardThemesForText(value) {
  const tokens = new Set(
    String(value || "")
      .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
      .toLowerCase()
      .match(/[a-z0-9]+/g) || [],
  );
  return dashboardThemeDefinitions
    .filter(theme => theme.keywords.some(keyword => tokens.has(keyword)))
    .map(theme => theme.id);
}

function featuredDashboardCharts(charts, limit = 4) {
  if (limit <= 0) return [];
  const selected = [];
  const selectedKinds = new Set();
  for (const chart of charts) {
    if (selectedKinds.has(chart.spec.kind)) continue;
    selected.push(chart);
    selectedKinds.add(chart.spec.kind);
    if (selected.length === limit) return selected;
  }
  for (const chart of charts) {
    if (selected.includes(chart)) continue;
    selected.push(chart);
    if (selected.length === limit) break;
  }
  return selected;
}

function openChartPreview(chart, guidance) {
  const dialog = $("#chart-preview-dialog");
  const plot = $("#chart-preview-plot");
  $("#chart-preview-title").textContent = chart.spec.title;
  $("#chart-preview-guidance").textContent = guidance;
  dialog.showModal();

  const figure = JSON.parse(JSON.stringify(chart.figure || {}));
  const layout = { ...(figure.layout || {}), autosize: true, height: 340 };
  delete layout.width;
  window.Plotly.react(
    plot,
    figure.data || [],
    layout,
    { responsive: true, displaylogo: false, scrollZoom: true },
  );
  requestAnimationFrame(() => window.Plotly.Plots.resize(plot));
}

function closeChartPreview() {
  const dialog = $("#chart-preview-dialog");
  if (dialog.open) dialog.close();
}

function renderInsightCards(container, insights, compact = false) {
  container.replaceChildren();
  if (!insights?.length) {
    container.append(node("div", "muted-empty", "There is not enough data in this scope for verified findings."));
    return;
  }
  for (const insight of insights) {
    const card = node("article", "insight-card");
    const title = node("h4", "", insight.title);
    const value = node("div", "insight-value", formatNumber(insight.value));
    const why = node("p", "", insight.why_it_matters);
    const evidence = node("p", "", `${insight.evidence_label || insight.evidence_key} · ${insight.result_id}`);
    const action = node("p", "action-copy", `Next step: ${insight.recommended_action}`);
    if (compact) card.append(title, value, why, evidence);
    else card.append(title, value, why, evidence, action);
    container.append(card);
  }
}

function renderProfile(profile) {
  $("#profile-metrics").replaceChildren();
  renderMetricCards($("#profile-metrics"), [
    { label: "Rows", value: formatNumber(profile.row_count) },
    { label: "Columns", value: formatNumber(profile.column_count) },
    { label: "Missing cells", value: formatNumber(profile.missing_cells) },
    { label: "Duplicate rows", value: formatNumber(profile.duplicate_rows) },
  ]);
  renderTable(
    $("#profile-table"),
    [
      { key: "name", label: "Column" },
      { key: "semantic_type", label: "Detected type" },
      { key: "dtype", label: "Pandas dtype" },
      { key: "missing_count", label: "Missing", numeric: true },
      { key: "missing_percent", label: "Missing %", numeric: true, value: row => `${formatNumber(row.missing_percent)}%` },
      { key: "distinct_count", label: "Distinct", numeric: true },
      { key: "outlier_count", label: "Outliers", numeric: true },
    ],
    profile.columns || [],
  );
}

function renderCleaning(cleaning) {
  renderMetricCards($("#cleaning-metrics"), [
    { label: "Rows after cleaning", value: formatNumber(cleaning.row_count) },
    { label: "Columns checked", value: formatNumber(cleaning.column_count) },
    { label: "Audited changes", value: formatNumber(cleaning.change_log.length) },
  ]);
  const badge = $("#validation-badge");
  badge.className = "status-badge pass";
  badge.textContent = "SCHEMA VALIDATION PASSED";
  renderTable(
    $("#cleaning-table"),
    [
      { key: "action", label: "Operation" },
      { key: "column", label: "Column" },
      { key: "details", label: "Decision / details" },
      { key: "affected_rows", label: "Rows affected", numeric: true },
    ],
    cleaning.change_log || [],
    "No cleaning changes were required.",
  );
}

function renderPlan(plan, charts = []) {
  $("#plan-summary").textContent = plan.summary || "No plan summary was provided.";
  renderTextList($("#plan-kpis"), plan.kpis, "No summary measures selected.");
  const chartTypes = new Map(
    charts.map(chart => [chart.spec.result_id, resolveChartType(chart)]),
  );
  const operations = plan.analyses.map((operation, index) => {
    const chartType = chartTypes.get(`analysis_${index + 1}`);
    const operationName = analysisLabels[operation.kind] || operation.kind;
    const chartName = chartTypeLabels[chartType];
    return {
      ...operation,
      title: chartName ? `${operationName} · ${chartName}` : operationName,
    };
  });
  renderTextList($("#plan-analyses"), operations, "No analysis operations selected.");
  const questions = $("#plan-questions");
  questions.replaceChildren();
  for (const question of plan.questions || []) questions.append(node("li", "", question));
  if (!plan.questions?.length) questions.append(node("li", "muted", "No questions were returned."));
}

function renderAnalysis(results) {
  const kpis = results.filter(item => item.kind === "kpi");
  renderMetricCards($("#analysis-kpis"), kpis.map(item => ({
    label: item.title,
    value: formatNumber(item.value),
    detail: `${item.facts.aggregation || "count"} · ${formatNumber(item.facts.non_null_count)} observations`,
  })));
  renderTable(
    $("#analysis-table"),
    [
      { key: "kind", label: "Result type" },
      { key: "title", label: "Finding" },
      { key: "value", label: "Computed value", numeric: true, value: row => formatNumber(row.value) },
      { key: "facts", label: "Computed evidence", value: row => JSON.stringify(row.facts) },
    ],
    results.filter(item => item.kind !== "kpi"),
  );
}

function renderVerification(insights) {
  const verified = insights.filter(item => item.verified);
  const summary = $("#verification-summary");
  summary.textContent = `${verified.length} of ${insights.length} displayed finding(s) verified against their computed evidence.`;
  if (!insights.length) summary.textContent = "No findings were available to verify in this dataset.";
  renderTable(
    $("#verification-table"),
    [
      { key: "title", label: "Insight" },
      { key: "result_id", label: "Source result" },
      { key: "evidence_key", label: "Evidence field" },
      { key: "value", label: "Verified value", numeric: true, value: row => formatNumber(row.value) },
      { key: "verified", label: "Status", value: row => row.verified ? "Verified" : "Not verified" },
    ],
    insights,
  );
}

function renderStageStrip(stages) {
  const strip = $("#stage-strip");
  strip.replaceChildren();
  for (const [index, [id, label]] of stageLabels.entries()) {
    const stage = stages.find(item => item.id === id);
    const card = node("div", `stage-step${stage?.status === "complete" ? " complete" : ""}`);
    card.append(node("strong", "", `STAGE ${String(index + 1).padStart(2, "0")}`));
    card.append(node("span", "", label));
    strip.append(card);
  }
}

function renderTimings(run) {
  const container = $("#process-timings");
  container.replaceChildren();
  for (const stage of run.stages) {
    const row = node("div", "process-row");
    row.append(node("span", "", stage.label));
    row.append(node("span", "process-check", "Complete"));
    row.append(node("span", "process-duration", formatDuration(stage.duration_ms)));
    container.append(row);
  }
  $("#total-duration").textContent = `TOTAL · ${formatDuration(run.total_duration_ms)}`;
}

function renderQuality(profile) {
  const container = $("#quality-summary");
  container.replaceChildren();
  const values = [
    [profile.row_count, "input rows"],
    [profile.column_count, "columns inspected"],
    [profile.missing_cells, "missing cells"],
    [profile.duplicate_rows, "duplicate rows"],
    [profile.columns.reduce((count, column) => count + column.outlier_count, 0), "numeric outliers flagged"],
  ];
  for (const [value, label] of values) {
    const item = node("div", "quality-item");
    item.append(node("strong", "", formatNumber(value)));
    item.append(node("span", "", label));
    container.append(item);
  }
}

function renderFilterControls(filterMetadata) {
  const categoryRoot = $("#category-filter-controls");
  const dateRoot = $("#date-filter-controls");
  categoryRoot.replaceChildren();
  dateRoot.replaceChildren();
  for (const [column, values] of Object.entries(filterMetadata.category_options || {})) {
    const wrapper = node("div", "filter-control");
    const id = `category-${categoryRoot.children.length}`;
    const displayColumn = displayColumnName(column);
    const label = node("label", "", displayColumn);
    label.htmlFor = id;
    const select = node("select");
    select.id = id;
    select.multiple = true;
    select.dataset.column = column;
    select.setAttribute("aria-label", `Filter by ${displayColumn}`);
    for (const value of values) {
      const option = node("option", "", value);
      option.value = value;
      select.append(option);
    }
    wrapper.append(label, select);
    categoryRoot.append(wrapper);
  }
  for (const [column, range] of Object.entries(filterMetadata.date_ranges || {})) {
    const wrapper = node("div", "filter-control");
    const displayColumn = displayColumnName(column);
    const label = node("div", "filter-field-label", displayColumn);
    const dates = node("div", "filter-date-row");
    const start = node("input");
    start.type = "date";
    start.dataset.column = column;
    start.dataset.bound = "start";
    start.min = range[0];
    start.max = range[1];
    start.setAttribute("aria-label", `${displayColumn} start date`);
    const end = node("input");
    end.type = "date";
    end.dataset.column = column;
    end.dataset.bound = "end";
    end.min = range[0];
    end.max = range[1];
    end.setAttribute("aria-label", `${displayColumn} end date`);
    const startField = node("label", "filter-date-bound");
    startField.append(node("span", "filter-date-bound-label", "From"), start);
    const endField = node("label", "filter-date-bound");
    endField.append(node("span", "filter-date-bound-label", "To"), end);
    dates.append(startField, endField);
    wrapper.append(label, dates);
    dateRoot.append(wrapper);
  }
  if (!categoryRoot.children.length && !dateRoot.children.length) {
    const message = node("div", "muted-empty", "No categorical or date fields are available for filtering.");
    categoryRoot.append(message);
  }
}

function collectFilters() {
  const categories = {};
  for (const select of $$("#category-filter-controls select[multiple]")) {
    const values = Array.from(select.selectedOptions, option => option.value);
    if (values.length) categories[select.dataset.column] = values;
  }
  const dates = {};
  for (const input of $$("#date-filter-controls input[type=date]")) {
    if (!dates[input.dataset.column]) dates[input.dataset.column] = [];
    dates[input.dataset.column][input.dataset.bound === "start" ? 0 : 1] = input.value;
  }
  const dateFilters = {};
  for (const [column, bounds] of Object.entries(dates)) {
    if (bounds[0] && bounds[1]) dateFilters[column] = bounds;
  }
  return {
    category_filters: categories,
    date_filters: dateFilters,
    color_scheme: state.schemeName,
    chart_colors: state.customChartColors,
    include_radial_charts: $("#include-radial-charts").checked,
  };
}

function currentFilterRequest() {
  if (state.dashboard?.request) {
    return {
      ...state.dashboard.request,
      color_scheme: state.schemeName,
      chart_colors: state.customChartColors,
    };
  }
  return collectFilters();
}

async function refreshDashboard(request = collectFilters()) {
  if (!state.run) return;
  const button = $("#apply-filters");
  button.disabled = true;
  button.textContent = "Updating…";
  try {
    const dashboard = await requestJSON(`/api/runs/${encodeURIComponent(state.run.run_id)}/dashboard`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    });
    state.dashboard = { ...dashboard, request };
    renderDashboard(dashboard);
    renderCharts($("#all-charts"), dashboard.charts);
    if (state.page === "dashboard") clearMessages();
  } catch (error) {
    showError(error.message);
  } finally {
    button.disabled = false;
    button.textContent = "Apply filters";
  }
}

function renderDashboard(dashboard) {
  closeChartPreview();
  const currentPageId = state.dashboardPages[state.dashboardPageIndex]?.id;
  state.dashboardPages = buildDashboardPages(dashboard);
  const restoredPageIndex = state.dashboardPages.findIndex(page => page.id === currentPageId);
  state.dashboardPageIndex = restoredPageIndex >= 0 ? restoredPageIndex : 0;
  $("#dashboard-scope").textContent = dashboard.scope;
  $("#dashboard-analysis-context").textContent =
    dashboard.analysis_context || "No analysis context was recorded for this report.";
  const kpis = dashboard.results.filter(item => item.kind === "kpi");
  renderMetricCards($("#dashboard-kpis"), kpis.map(item => ({
    label: item.title,
    value: formatNumber(item.value),
    detail: `${item.facts.aggregation || "count"} · ${formatNumber(item.facts.non_null_count)} observations`,
  })));
  const summary = $("#dashboard-summary");
  summary.replaceChildren();
  [
    [dashboard.row_count, "FILTERED RECORDS"],
    [dashboard.profile.column_count, "DATA FIELDS"],
    [dashboard.insights.length, "VERIFIED INSIGHTS"],
  ].forEach(([value, label]) => {
    const pill = node("div", "summary-pill", label);
    pill.append(node("strong", "", formatNumber(value)));
    summary.append(pill);
  });
  $("#dashboard-preview-count").textContent = `Showing up to ${dashboard.preview.length} of ${formatNumber(dashboard.row_count)} filtered rows.`;
  renderTable(
    $("#dashboard-preview"),
    Object.keys(dashboard.preview[0] || {}).map(key => ({ key, label: key })),
    dashboard.preview,
    "No rows match the selected filters.",
  );
  renderDashboardPage();
}

function renderDashboardPage() {
  const page = state.dashboardPages[state.dashboardPageIndex];
  if (!page) return;
  const overview = page.id === "overview";
  $("#dashboard-overview-content").hidden = !overview;
  $("#dashboard-page-indicator").textContent =
    `Dashboard ${state.dashboardPageIndex + 1} of ${state.dashboardPages.length} · ${page.title}`;
  $("#previous-dashboard-page").disabled = state.dashboardPageIndex === 0;
  $("#next-dashboard-page").disabled = state.dashboardPageIndex >= state.dashboardPages.length - 1;
  $("#dashboard-category-title").textContent = page.title;
  $("#dashboard-category-description").textContent = page.description;
  const pageKpis = $("#dashboard-page-kpis");
  pageKpis.hidden = overview;
  if (page.kpis?.length) {
    renderMetricCards(pageKpis, page.kpis.map(item => ({
      label: item.label,
      value: item.format === "percent"
        ? `${formatNumber(item.value)}%`
        : typeof item.value === "number"
          ? formatNumber(item.value)
          : item.value,
      detail: item.detail,
    })));
  } else {
    pageKpis.replaceChildren(node("div", "muted-empty", "No page-specific measures are available for this view."));
  }
  renderCharts($("#dashboard-charts"), page.charts, true);
  const pageChartIds = new Set(page.charts.map(chart => chart.spec.result_id));
  const relevantInsights = page.id === "overview"
    ? (state.dashboard?.insights || []).slice(0, 2)
    : (state.dashboard?.insights || [])
      .filter(insight => pageChartIds.has(insight.result_id))
      .slice(0, 2);
  renderInsightCards($("#dashboard-page-insights"), relevantInsights, true);
  $("#dashboard-data-details").hidden = !overview;
}

function renderRun(run) {
  closeChartPreview();
  state.run = run;
  state.dashboard = null;
  state.dashboardPages = [];
  state.dashboardPageIndex = 0;
  sessionStorage.setItem("activeAnalysisRun", run.run_id);
  $("#empty-workspace").hidden = true;
  $("#workspace").hidden = false;
  $("#topbar-dataset").textContent = run.file_name;
  $("#dashboard-title").textContent = run.business_goal?.trim()
    || `${run.file_name.replace(/\.[^.]+$/, "")} overview`;
  $("#include-radial-charts").checked = businessGoalRequestsRadialCharts(
    run.business_goal || "",
  );
  renderStageStrip(run.stages);
  renderTimings(run);
  renderQuality(run.profile);
  renderMetricCards($("#overview-metrics"), [
    { label: "Input rows", value: formatNumber(run.profile.row_count) },
    { label: "Input columns", value: formatNumber(run.profile.column_count) },
    { label: "Verified findings", value: formatNumber(run.insights.length) },
    { label: "Cleaning decisions", value: formatNumber(run.cleaning.change_log.length) },
  ]);
  renderTable(
    $("#overview-preview"),
    Object.keys(run.cleaning.preview[0] || {}).map(key => ({ key, label: key })),
    run.cleaning.preview.slice(0, 100),
  );
  renderProfile(run.profile);
  renderCleaning(run.cleaning);
  renderPlan(run.plan, run.charts);
  renderAnalysis(run.results);
  renderCharts($("#all-charts"), run.charts);
  renderInsightCards($("#all-insights"), run.insights);
  renderVerification(run.insights);
  renderFilterControls(run.filters);
  $("#download-cleaned").href = `/api/runs/${encodeURIComponent(run.run_id)}/cleaned.csv`;
  $("#dashboard-download-cleaned").href = $("#download-cleaned").href;
  setPage(state.page === "overview" ? "dashboard" : state.page);
  if (run.history_warning) showNotice(`Analysis completed. Run history could not be saved: ${run.history_warning}`);
  else showNotice(`All seven workflow stages completed in ${formatDuration(run.total_duration_ms)}.`);
  loadHistory();
  refreshDashboard();
}

function setPage(page) {
  if (!pages[page]) return;
  state.page = page;
  const [eyebrow, title, description] = pages[page];
  $("#page-eyebrow").textContent = eyebrow;
  $("#page-title").textContent = title;
  $("#page-description").textContent = description;
  $("#topbar-page").textContent = title;
  $$(".nav-item").forEach(button => button.classList.toggle("active", button.dataset.page === page));
  $$(".page-panel").forEach(panel => panel.classList.toggle("active", panel.dataset.panel === page));
  $("#empty-workspace").hidden = Boolean(state.run);
  $("#workspace").hidden = !state.run;
  if (!state.run) $("#empty-workspace").hidden = false;
  clearMessages();
}

function setBusy(button, busy, label) {
  if (!button) return;
  if (busy) {
    button.dataset.originalText = button.textContent;
    button.disabled = true;
    button.replaceChildren(node("span", "spinner"), document.createTextNode(label || "Working…"));
  } else {
    button.disabled = false;
    button.textContent = button.dataset.originalText || "Run";
  }
}

function updateColorInputs() {
  const scheme = state.schemes[state.schemeName];
  if (!scheme) return;
  $("#custom-accent").value = state.customAccent || "#007acc";
  $$("[data-chart-color]").forEach(input => {
    const index = Number(input.dataset.chartColor);
    input.value = activeChartColors()[index];
  });
}

function applyColorScheme(name, rerender = true) {
  const scheme = state.schemes[name];
  if (!scheme) return;
  state.schemeName = name;
  localStorage.setItem("dashboardColorScheme", name);
  const root = document.documentElement;
  const workspaceAccent = state.customAccent;
  if (workspaceAccent) {
    root.style.setProperty("--accent", workspaceAccent);
    root.style.setProperty("--accent-secondary", `color-mix(in srgb, ${workspaceAccent} 72%, white)`);
    root.style.setProperty("--accent-border", workspaceAccent);
    root.style.setProperty("--accent-soft", `color-mix(in srgb, ${workspaceAccent} 18%, var(--paper))`);
  } else {
    ["--accent", "--accent-secondary", "--accent-border", "--accent-soft"]
      .forEach(property => root.style.removeProperty(property));
  }
  const accent = workspaceAccent || "#007acc";
  document.querySelector('meta[name="theme-color"]').content = accent;
  const select = $("#theme-select");
  if (select.value !== name) select.value = name;
  updateColorInputs();
  if (rerender && state.run) refreshDashboard(currentFilterRequest());
}

function renderRecentRuns(runs) {
  const list = $("#recent-runs-list");
  list.replaceChildren();
  if (!runs.length) {
    list.append(node("span", "muted", "No recent runs."));
    return;
  }
  for (const run of runs.slice(0, 4)) {
    const item = node("div", "recent-run", run.file_name);
    const detail = `${formatNumber(run.row_count)} rows · ${run.created_at.slice(0, 16).replace("T", " ")}`;
    item.append(node("small", "", detail));
    list.append(item);
  }
}

async function loadHistory() {
  try {
    renderRecentRuns(await requestJSON("/api/history"));
  } catch {
    renderRecentRuns([]);
  }
}

function collectReportFilters() {
  return state.dashboard?.request || collectFilters();
}

async function restoreRun() {
  const runId = sessionStorage.getItem("activeAnalysisRun");
  if (!runId) return;
  try {
    const run = await requestJSON(`/api/runs/${encodeURIComponent(runId)}`);
    renderRun(run);
  } catch {
    sessionStorage.removeItem("activeAnalysisRun");
  }
}

async function initializeColorSchemes() {
  const response = await requestJSON("/api/color-schemes");
  state.schemes = response.schemes;
  const selector = $("#theme-select");
  selector.replaceChildren();
  for (const name of Object.keys(response.schemes)) {
    const option = node("option", "", name);
    option.value = name;
    selector.append(option);
  }
  const saved = localStorage.getItem("dashboardColorScheme");
  const selected = saved && response.schemes[saved] ? saved : response.default;
  const savedAccent = localStorage.getItem("customDashboardAccent");
  state.customAccent = /^#[0-9a-fA-F]{6}$/.test(savedAccent || "") ? savedAccent : null;
  const savedColors = Array.from({ length: 5 }, (_, index) =>
    localStorage.getItem(`customDashboardChartColor${index}`),
  );
  state.customChartColors = savedColors.every(color => /^#[0-9a-fA-F]{6}$/.test(color || ""))
    ? savedColors
    : null;
  applyColorScheme(selected, false);
  selector.addEventListener("change", () => {
    state.customChartColors = null;
    for (let index = 0; index < 5; index += 1) {
      localStorage.removeItem(`customDashboardChartColor${index}`);
    }
    applyColorScheme(selector.value);
  });
}

function bindEvents() {
  $$(".nav-item").forEach(button => button.addEventListener("click", () => setPage(button.dataset.page)));

  $("#previous-dashboard-page").addEventListener("click", () => {
    if (state.dashboardPageIndex === 0) return;
    closeChartPreview();
    state.dashboardPageIndex -= 1;
    renderDashboardPage();
  });
  $("#next-dashboard-page").addEventListener("click", () => {
    if (state.dashboardPageIndex >= state.dashboardPages.length - 1) return;
    closeChartPreview();
    state.dashboardPageIndex += 1;
    renderDashboardPage();
  });

  const chartPreviewDialog = $("#chart-preview-dialog");
  $("#close-chart-preview").addEventListener("click", closeChartPreview);
  chartPreviewDialog.addEventListener("click", event => {
    if (event.target === chartPreviewDialog) closeChartPreview();
  });
  chartPreviewDialog.addEventListener("close", () => {
    const plot = $("#chart-preview-plot");
    if (window.Plotly) window.Plotly.purge(plot);
    plot.replaceChildren();
  });

  const fileInput = $("#data-file");
  const dropzone = $("#upload-dropzone");
  dropzone.addEventListener("dragover", event => {
    event.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", event => {
    event.preventDefault();
    dropzone.classList.remove("dragover");
    if (event.dataTransfer.files.length) {
      fileInput.files = event.dataTransfer.files;
      dropzone.querySelector("strong").textContent = event.dataTransfer.files[0].name;
    }
  });
  fileInput.addEventListener("change", () => {
    const file = fileInput.files[0];
    if (file) dropzone.querySelector("strong").textContent = file.name;
  });

  $("#upload-form").addEventListener("submit", async event => {
    event.preventDefault();
    clearMessages();
    const file = fileInput.files[0];
    if (!file) {
      showError("Choose a file before starting the analysis.");
      return;
    }
    const button = event.currentTarget.querySelector('button[type="submit"]');
    const form = new FormData();
    form.append("file", file);
    form.append("business_goal", $("#analysis-goal").value.trim());
    setBusy(button, true, "Running the seven-stage analysis…");
    showNotice("Processing locally. Profiling, cleaning, planning, analysis, visualization, insights, and verification will be reported when complete.");
    try {
      const result = await requestJSON("/api/runs", { method: "POST", body: form });
      state.page = "dashboard";
      renderRun(result);
    } catch (error) {
      showError(error.message);
      $("#empty-workspace").hidden = false;
      $("#workspace").hidden = true;
    } finally {
      setBusy(button, false);
    }
  });

  $("#apply-filters").addEventListener("click", () => refreshDashboard(collectFilters()));
  $("#include-radial-charts").addEventListener("change", () => {
    if (state.run) refreshDashboard(collectFilters());
  });
  $("#reset-filters").addEventListener("click", () => {
    $$("#category-filter-controls select[multiple]").forEach(select => {
      Array.from(select.options).forEach(option => { option.selected = false; });
    });
    $$("#date-filter-controls input[type=date]").forEach(input => { input.value = ""; });
    refreshDashboard(collectFilters());
  });
  $("#custom-accent").addEventListener("change", event => {
    state.customAccent = event.currentTarget.value;
    localStorage.setItem("customDashboardAccent", state.customAccent);
    applyColorScheme(state.schemeName);
  });
  $$("[data-chart-color]").forEach(input => input.addEventListener("change", () => {
    const colors = $$("[data-chart-color]").map(colorInput => colorInput.value);
    state.customChartColors = colors;
    colors.forEach((color, index) => {
      localStorage.setItem(`customDashboardChartColor${index}`, color);
    });
    if (state.run) refreshDashboard(currentFilterRequest());
  }));
  $("#reset-colors").addEventListener("click", () => {
    state.customAccent = null;
    state.customChartColors = null;
    localStorage.removeItem("customDashboardAccent");
    for (let index = 0; index < 5; index += 1) {
      localStorage.removeItem(`customDashboardChartColor${index}`);
    }
    applyColorScheme(state.schemeName);
  });
  $("#new-analysis").addEventListener("click", () => {
    state.run = null;
    state.dashboard = null;
    sessionStorage.removeItem("activeAnalysisRun");
    $("#data-file").value = "";
    $("#upload-dropzone").querySelector("strong").textContent = "Choose a file";
    setPage("overview");
  });

  $("#download-report").addEventListener("click", async event => {
    const button = event.currentTarget;
    if (!state.run) return;
    setBusy(button, true, "Preparing verified report…");
    $("#download-report-link").hidden = true;
    try {
      const response = await fetch(`/api/runs/${encodeURIComponent(state.run.run_id)}/report`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(collectReportFilters()),
      });
      if (!response.ok) {
        const payload = await response.json();
        throw new Error(payload.detail || `Report could not be prepared (${response.status}).`);
      }
      const blob = await response.blob();
      const link = $("#download-report-link");
      link.href = URL.createObjectURL(blob);
      link.download = `${state.run.file_name.replace(/\.[^.]+$/, "")}_analysis_report.html`;
      link.hidden = false;
      showNotice("The standalone HTML report is ready to download.");
    } catch (error) {
      showError(error.message);
    } finally {
      setBusy(button, false);
    }
  });

  $("#export-powerbi").addEventListener("click", async event => {
    const button = event.currentTarget;
    if (!state.run) return;
    setBusy(button, true, "Preparing Power BI project…");
    try {
      const response = await fetch(`/api/runs/${encodeURIComponent(state.run.run_id)}/powerbi`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(collectReportFilters()),
      });
      if (!response.ok) {
        const payload = await response.json();
        throw new Error(payload.detail || `Power BI project could not be prepared (${response.status}).`);
      }
      const blob = await response.blob();
      const download = document.createElement("a");
      download.href = URL.createObjectURL(blob);
      download.download = `${state.run.file_name.replace(/\.[^.]+$/, "")}_powerbi_project.zip`;
      download.click();
      setTimeout(() => URL.revokeObjectURL(download.href), 1000);
      showNotice("Power BI project downloaded with the full dataset and interactive slicers. Slicers start cleared; extract the ZIP and open its .pbip file in Power BI Desktop.");
    } catch (error) {
      showError(error.message);
    } finally {
      setBusy(button, false);
    }
  });

}

async function main() {
  bindEvents();
  try {
    await initializeColorSchemes();
    await loadHistory();
    await restoreRun();
  } catch (error) {
    showError(error.message);
  }
}

main();

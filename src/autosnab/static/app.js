const UNIT_LABELS = {
  l: "л",
  kg: "кг",
  pcs: "шт",
};

const STATUS_LABELS = {
  exact: "Точное совпадение",
  analog: "Разрешённый аналог",
  no_match: "Подходящего предложения нет",
};

const OUTCOME_LABELS = {
  selected: "Выбран",
  alternative: "Альтернатива",
  out_of_stock: "Мало остатка",
  analog_not_allowed: "Замена не разрешена",
  unit_mismatch: "Другая единица",
  rejected: "Отклонён",
  skipped_exact_exists: "Есть точное совпадение",
  not_evaluated: "Не оценивался",
};

const state = {
  offers: [],
  selectedCategory: "",
  selectedSupplier: "",
  filterText: "",
  onlyLastCandidates: false,
  lastSearch: null,
  activeRequestId: 0,
};

const els = {
  catalogSummary: document.getElementById("catalog-summary"),
  catalogCount: document.getElementById("catalog-count"),
  catalogGrid: document.getElementById("catalog-grid"),
  catalogEmpty: document.getElementById("catalog-empty"),
  categoryTabs: document.getElementById("category-tabs"),
  supplierFilter: document.getElementById("supplier-filter"),
  filterInput: document.getElementById("catalog-filter-input"),
  onlyCandidatesWrap: document.getElementById("only-candidates-wrap"),
  onlyCandidatesToggle: document.getElementById("only-candidates-toggle"),
  searchForm: document.getElementById("search-form"),
  queryInput: document.getElementById("query-input"),
  searchSubmit: document.getElementById("search-submit"),
  searchError: document.getElementById("search-error"),
  resultPanel: document.getElementById("result-panel"),
  openTraceTop: document.getElementById("open-trace-top"),
  traceBackdrop: document.getElementById("trace-backdrop"),
  traceDrawer: document.getElementById("trace-drawer"),
  traceSubtitle: document.getElementById("trace-subtitle"),
  traceBody: document.getElementById("trace-body"),
  closeTrace: document.getElementById("close-trace"),
};

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatQty(value, unit) {
  if (value === null || value === undefined) {
    return "—";
  }
  const unitText = UNIT_LABELS[unit] || unit || "";
  return `${value} ${unitText}`.trim();
}

function formatPrice(value) {
  if (value === null || value === undefined) {
    return "—";
  }
  return `${Number(value).toLocaleString("ru-RU")} ₽`;
}

function getCandidateTraceMap() {
  const map = new Map();
  const trace = state.lastSearch && state.lastSearch.trace;
  if (!trace || !Array.isArray(trace.candidates)) {
    return map;
  }
  for (const item of trace.candidates) {
    map.set(item.offer.offer_id, item);
  }
  return map;
}

function renderCatalogControls() {
  const categories = new Map();
  const suppliers = new Set();
  for (const offer of state.offers) {
    categories.set(offer.category, (categories.get(offer.category) || 0) + 1);
    suppliers.add(offer.supplier_id);
  }

  els.catalogSummary.textContent = `${state.offers.length} позиций · ${suppliers.size} поставщиков`;

  const currentSupplier = els.supplierFilter.value;
  els.supplierFilter.innerHTML = `<option value="">Все поставщики</option>`;
  for (const supplier of Array.from(suppliers).sort()) {
    const option = document.createElement("option");
    option.value = supplier;
    option.textContent = supplier;
    els.supplierFilter.appendChild(option);
  }
  els.supplierFilter.value = currentSupplier;

  const tabs = [
    `<button type="button" class="cat-tab ${state.selectedCategory === "" ? "is-active" : ""}" data-category="">Все <span class="cat-tab-count">${state.offers.length}</span></button>`,
  ];
  for (const [category, count] of categories.entries()) {
    const active = state.selectedCategory === category ? "is-active" : "";
    tabs.push(
      `<button type="button" class="cat-tab ${active}" data-category="${escapeHtml(category)}">${escapeHtml(category)} <span class="cat-tab-count">${count}</span></button>`
    );
  }
  els.categoryTabs.innerHTML = tabs.join("");
}

function renderCatalogGrid() {
  const needle = state.filterText.trim().toLowerCase();
  const traceMap = getCandidateTraceMap();
  const selectedId =
    state.lastSearch && state.lastSearch.selected
      ? state.lastSearch.selected.offer.offer_id
      : null;

  const filtered = state.offers.filter((offer) => {
    if (state.selectedCategory && offer.category !== state.selectedCategory) {
      return false;
    }
    if (state.selectedSupplier && offer.supplier_id !== state.selectedSupplier) {
      return false;
    }
    if (state.onlyLastCandidates && !traceMap.has(offer.offer_id)) {
      return false;
    }
    if (needle) {
      const hay = `${offer.offer_id} ${offer.supplier_id} ${offer.category} ${offer.name}`.toLowerCase();
      if (!hay.includes(needle)) {
        return false;
      }
    }
    return true;
  });

  els.catalogCount.textContent = `Показано ${filtered.length} из ${state.offers.length}`;
  els.catalogEmpty.hidden = filtered.length > 0;

  els.catalogGrid.innerHTML = filtered
    .map((offer) => {
      const traceItem = traceMap.get(offer.offer_id);
      const isWinner = offer.offer_id === selectedId;
      let cardClass = "offer-card";
      if (isWinner && state.lastSearch.status === "analog") {
        cardClass += " is-analog-selected";
      } else if (isWinner) {
        cardClass += " is-selected";
      } else if (traceItem) {
        cardClass += " is-candidate";
      }

      let traceBadge = "";
      if (traceItem) {
        const outcomeLabel = OUTCOME_LABELS[traceItem.outcome] || traceItem.outcome;
        traceBadge = `<span class="card-trace-badge outcome-${escapeHtml(traceItem.outcome)}">${escapeHtml(outcomeLabel)} · rapidfuzz ${traceItem.fuzzy_score}</span>`;
      }

      return `
        <article class="${cardClass}">
          <div>
            <div class="card-top">
              <div class="card-ids">
                <span class="offer-code">${escapeHtml(offer.offer_id)}</span>
                <span class="supplier-tag">${escapeHtml(offer.supplier_id)}</span>
              </div>
              <span class="category-tag">${escapeHtml(offer.category)}</span>
            </div>
            <h3 class="card-name">${escapeHtml(offer.name)}</h3>
            ${traceBadge}
          </div>
          <div class="card-specs">
            <div>
              <span class="spec-label">Фасовка</span>
              <span class="spec-val">${escapeHtml(formatQty(offer.pack_quantity, offer.base_unit))}</span>
            </div>
            <div>
              <span class="spec-label">Упаковка</span>
              <span class="spec-val">${escapeHtml(formatPrice(offer.pack_price_rub))}</span>
            </div>
            <div>
              <span class="spec-label">Остаток</span>
              <span class="spec-val">${offer.stock_packs} уп.</span>
            </div>
          </div>
        </article>
      `;
    })
    .join("");
}

function renderResultPanel() {
  const res = state.lastSearch;
  if (!res) {
    els.resultPanel.hidden = true;
    els.openTraceTop.disabled = true;
    els.onlyCandidatesWrap.hidden = true;
    return;
  }

  els.resultPanel.hidden = false;
  els.openTraceTop.disabled = !res.trace;
  const hasCandidates = Boolean(res.trace && res.trace.candidates.length > 0);
  els.onlyCandidatesWrap.hidden = !hasCandidates;
  if (!hasCandidates && state.onlyLastCandidates) {
    state.onlyLastCandidates = false;
    els.onlyCandidatesToggle.checked = false;
  }

  if (res.trace && res.trace.timings_ms) {
    els.openTraceTop.textContent = `Ход поиска · ${res.trace.timings_ms.total} мс`;
  } else {
    els.openTraceTop.textContent = "Ход поиска";
  }

  const need = res.parsed_need;
  const chips = [
    `<span class="status-badge status-${escapeHtml(res.status)}">${escapeHtml(STATUS_LABELS[res.status] || res.status)}</span>`,
  ];
  if (need.product_name) {
    chips.push(`<span class="need-chip">Товар: ${escapeHtml(need.product_name)}</span>`);
  }
  if (need.quantity !== null && need.unit) {
    chips.push(`<span class="need-chip">Нужно: ${escapeHtml(formatQty(need.quantity, need.unit))}</span>`);
  }
  for (const attr of need.required_attributes || []) {
    chips.push(`<span class="need-chip">${escapeHtml(attr)}</span>`);
  }
  for (const sub of need.allowed_substitutions || []) {
    chips.push(`<span class="need-chip">Разрешено: ${escapeHtml(sub)}</span>`);
  }

  let winnerHtml = "";
  if (res.selected) {
    const sel = res.selected;
    winnerHtml = `
      <div class="winner-box">
        <div>
          <div class="winner-meta">
            <span class="offer-code">${escapeHtml(sel.offer.offer_id)}</span>
            <span>Поставщик <strong class="mono">${escapeHtml(sel.offer.supplier_id)}</strong></span>
            <span>·</span>
            <span>${escapeHtml(sel.offer.category)}</span>
          </div>
          <h3 class="winner-title">${escapeHtml(sel.offer.name)}</h3>
          <p class="winner-explanation">${escapeHtml(res.explanation)}</p>
        </div>
        <div class="winner-metrics">
          <div class="metric-cell">
            <span class="metric-label">Упаковок</span>
            <span class="metric-value">${sel.packs} × ${escapeHtml(formatQty(sel.offer.pack_quantity, sel.offer.base_unit))}</span>
          </div>
          <div class="metric-cell">
            <span class="metric-label">Факт</span>
            <span class="metric-value">${escapeHtml(formatQty(sel.actual_quantity, sel.offer.base_unit))}</span>
          </div>
          <div class="metric-cell">
            <span class="metric-label">Излишек</span>
            <span class="metric-value">${escapeHtml(formatQty(sel.surplus, sel.offer.base_unit))}</span>
          </div>
          <div class="metric-cell">
            <span class="metric-label">Итого</span>
            <span class="metric-value">${escapeHtml(formatPrice(sel.total_rub))}</span>
          </div>
        </div>
      </div>
    `;
  } else {
    winnerHtml = `
      <div class="winner-box">
        <div>
          <h3 class="winner-title">Подходящее предложение не выбрано</h3>
          <p class="winner-explanation">${escapeHtml(res.explanation)}</p>
        </div>
      </div>
    `;
  }

  let alternativesHtml = "";
  if (res.alternatives && res.alternatives.length > 1) {
    const cards = res.alternatives
      .map((alt, idx) => {
        const isWin = idx === 0;
        return `
          <div class="alt-card ${isWin ? "is-winner" : ""}">
            <div class="alt-top">
              <div>
                <span class="offer-code">${escapeHtml(alt.offer.offer_id)}</span>
                <span class="supplier-tag">${escapeHtml(alt.offer.supplier_id)}</span>
              </div>
              <span class="alt-price">${escapeHtml(formatPrice(alt.total_rub))}</span>
            </div>
            <div class="alt-name">${escapeHtml(alt.offer.name)}</div>
            <div class="alt-specs">
              ${alt.packs} уп. · факт ${escapeHtml(formatQty(alt.actual_quantity, alt.offer.base_unit))} · излишек ${escapeHtml(formatQty(alt.surplus, alt.offer.base_unit))}
            </div>
          </div>
        `;
      })
      .join("");

    alternativesHtml = `
      <div class="alternatives-block">
        <div class="alternatives-label">Сравнение допустимых вариантов (до 3 лучших по цене)</div>
        <div class="alternatives-grid">${cards}</div>
      </div>
    `;
  }

  els.resultPanel.innerHTML = `
    <div class="result-header">
      <div class="result-badges">${chips.join("")}</div>
      <div class="result-actions">
        <button id="open-trace-inline" type="button" class="btn-ghost">Как прошёл поиск</button>
        <button id="clear-result" type="button" class="btn-icon" aria-label="Скрыть результат">×</button>
      </div>
    </div>
    ${winnerHtml}
    ${alternativesHtml}
  `;

  document.getElementById("open-trace-inline")?.addEventListener("click", openTraceDrawer);
  document.getElementById("clear-result")?.addEventListener("click", () => {
    state.lastSearch = null;
    state.onlyLastCandidates = false;
    els.onlyCandidatesToggle.checked = false;
    renderResultPanel();
    renderCatalogGrid();
  });
}

function renderTraceDrawer() {
  const res = state.lastSearch;
  if (!res || !res.trace) {
    return;
  }
  const trace = res.trace;
  const need = res.parsed_need;
  const timings = trace.timings_ms || {};

  els.traceSubtitle.textContent = `Запрос: «${res.query}» · общее время ${timings.total ?? 0} мс`;

  const variantsHtml = (trace.search_queries || [])
    .map((q) => `<span class="variant-pill">${escapeHtml(q)}</span>`)
    .join("");

  const rowsHtml = (trace.candidates || [])
    .map((item) => {
      const packsText =
        item.packs_needed !== null
          ? `${item.packs_needed} / ${item.offer.stock_packs} уп.`
          : `— / ${item.offer.stock_packs} уп.`;
      const totalText = item.total_rub !== null ? formatPrice(item.total_rub) : "—";
      const tierBadge = item.judge_tier
        ? `<span class="status-badge status-${item.judge_tier === "reject" ? "no_match" : item.judge_tier}">${escapeHtml(item.judge_tier)}</span>`
        : "—";
      const outcomeLabel = OUTCOME_LABELS[item.outcome] || item.outcome;

      return `
        <tr>
          <td>
            <div><span class="offer-code">${escapeHtml(item.offer.offer_id)}</span> <span class="supplier-tag">${escapeHtml(item.offer.supplier_id)}</span></div>
            <div>${escapeHtml(item.offer.name)}</div>
          </td>
          <td>
            <div class="mono">${item.fuzzy_score}</div>
            <div class="category-tag">${escapeHtml(item.matched_query || "—")}</div>
          </td>
          <td>
            <div>${tierBadge}</div>
            <div class="category-tag">${escapeHtml(item.judge_reason || "—")}</div>
          </td>
          <td class="mono">${escapeHtml(packsText)}</td>
          <td class="mono">${escapeHtml(totalText)}</td>
          <td><span class="outcome-pill outcome-${escapeHtml(item.outcome)}">${escapeHtml(outcomeLabel)}</span></td>
        </tr>
      `;
    })
    .join("");

  els.traceBody.innerHTML = `
    <section class="trace-stage">
      <div class="stage-head">
        <h4 class="stage-title">1. LLM-разбор и расширение запроса</h4>
        <span class="stage-time">${timings.parse ?? 0} мс</span>
      </div>
      <div class="kv-grid">
        <div class="kv-item">
          <span class="kv-label">Товар</span>
          <span class="kv-value">${escapeHtml(need.product_name || "—")}</span>
        </div>
        <div class="kv-item">
          <span class="kv-label">Потребность</span>
          <span class="kv-value">${escapeHtml(formatQty(need.quantity, need.unit))}</span>
        </div>
        <div class="kv-item">
          <span class="kv-label">Обязательные признаки</span>
          <span class="kv-value">${escapeHtml((need.required_attributes || []).join(", ") || "нет")}</span>
        </div>
        <div class="kv-item">
          <span class="kv-label">Разрешённые замены</span>
          <span class="kv-value">${escapeHtml((need.allowed_substitutions || []).join(", ") || "нет")}</span>
        </div>
      </div>
      <div>
        <span class="kv-label">Поисковые варианты для rapidfuzz</span>
        <div class="variants-list">${variantsHtml || '<span class="category-tag">нет</span>'}</div>
      </div>
    </section>

    <section class="trace-stage">
      <div class="stage-head">
        <h4 class="stage-title">2. Нечёткий поиск rapidfuzz · 3. LLM-фильтр · 4. Выбор в Python</h4>
        <span class="stage-time">fuzzy ${timings.fuzzy ?? 0} мс · judge ${timings.judge ?? 0} мс · select ${timings.select ?? 0} мс</span>
      </div>
      <div class="trace-table-wrap">
        <table class="trace-table">
          <thead>
            <tr>
              <th>Кандидат (${trace.fuzzy_candidates_count})</th>
              <th>rapidfuzz</th>
              <th>Решение LLM</th>
              <th>Упаковки / остаток</th>
              <th>Сумма</th>
              <th>Итог</th>
            </tr>
          </thead>
          <tbody>
            ${rowsHtml || '<tr><td colspan="6">Кандидаты не найдены.</td></tr>'}
          </tbody>
        </table>
      </div>
    </section>
  `;
}

function openTraceDrawer() {
  if (!state.lastSearch || !state.lastSearch.trace) {
    return;
  }
  renderTraceDrawer();
  els.traceBackdrop.hidden = false;
  els.traceDrawer.hidden = false;
  document.body.style.overflow = "hidden";
  els.closeTrace.focus();
}

function closeTraceDrawer() {
  els.traceBackdrop.hidden = true;
  els.traceDrawer.hidden = true;
  document.body.style.overflow = "";
}

async function loadCatalog() {
  const resp = await fetch("/catalog");
  if (!resp.ok) {
    throw new Error(`Ошибка загрузки каталога: ${resp.status}`);
  }
  state.offers = await resp.json();
  renderCatalogControls();
  renderCatalogGrid();
}

async function runSearch(query) {
  const trimmed = query.trim();
  if (!trimmed) {
    return;
  }
  const requestId = ++state.activeRequestId;
  els.searchError.hidden = true;
  els.searchSubmit.disabled = true;
  els.searchSubmit.textContent = "Подбор…";

  try {
    const resp = await fetch("/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: trimmed }),
    });
    const payload = await resp.json().catch(() => ({}));
    if (requestId !== state.activeRequestId) {
      return;
    }
    if (!resp.ok) {
      throw new Error(payload.detail || `Ошибка сервера: ${resp.status}`);
    }
    state.lastSearch = payload;
    renderResultPanel();
    renderCatalogGrid();
  } catch (err) {
    if (requestId !== state.activeRequestId) {
      return;
    }
    els.searchError.textContent = err instanceof Error ? err.message : "Не удалось выполнить поиск";
    els.searchError.hidden = false;
  } finally {
    if (requestId === state.activeRequestId) {
      els.searchSubmit.disabled = false;
      els.searchSubmit.textContent = "Подобрать";
    }
  }
}

els.searchForm.addEventListener("submit", (event) => {
  event.preventDefault();
  runSearch(els.queryInput.value);
});

document.querySelectorAll(".chip-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    const query = btn.dataset.query || "";
    els.queryInput.value = query;
    runSearch(query);
  });
});

els.categoryTabs.addEventListener("click", (event) => {
  const button = event.target.closest(".cat-tab");
  if (!button) {
    return;
  }
  state.selectedCategory = button.dataset.category || "";
  renderCatalogControls();
  renderCatalogGrid();
});

els.supplierFilter.addEventListener("change", () => {
  state.selectedSupplier = els.supplierFilter.value;
  renderCatalogGrid();
});

els.filterInput.addEventListener("input", () => {
  state.filterText = els.filterInput.value;
  renderCatalogGrid();
});

els.onlyCandidatesToggle.addEventListener("change", () => {
  state.onlyLastCandidates = els.onlyCandidatesToggle.checked;
  renderCatalogGrid();
});

els.openTraceTop.addEventListener("click", openTraceDrawer);
els.closeTrace.addEventListener("click", closeTraceDrawer);
els.traceBackdrop.addEventListener("click", closeTraceDrawer);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !els.traceDrawer.hidden) {
    closeTraceDrawer();
  }
});

loadCatalog().catch((err) => {
  els.searchError.textContent = err instanceof Error ? err.message : "Ошибка загрузки";
  els.searchError.hidden = false;
});

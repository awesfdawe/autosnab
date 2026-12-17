const API_BASE =
  window.location.hostname === "localhost" ||
  window.location.hostname === "127.0.0.1" ||
  window.location.hostname === "::1"
    ? ""
    : "/__space/backend";

function apiUrl(path) {
  return `${API_BASE}${path}`;
}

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
  clarification_option: "Доступный вариант",
  out_of_stock: "Мало остатка",
  analog_not_allowed: "Замена не разрешена",
  unit_mismatch: "Другая единица",
  rejected: "Отклонён",
  skipped_exact_exists: "Есть точное совпадение",
  not_evaluated: "Не оценивался",
};

const state = {
  mode: "single",
  offers: [],
  tariffs: [],
  selectedCategory: "",
  selectedSupplier: "",
  filterText: "",
  onlyLastCandidates: false,
  lastSearch: null,
  lastBasket: null,
  importedData: null,
  importBasket: null,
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
  modeTabs: document.querySelectorAll(".mode-tab"),
  paneSingle: document.getElementById("mode-single"),
  paneBasket: document.getElementById("mode-basket"),
  paneImport: document.getElementById("mode-import"),
  searchForm: document.getElementById("search-form"),
  queryInput: document.getElementById("query-input"),
  searchSubmit: document.getElementById("search-submit"),
  dialogueBar: document.getElementById("dialogue-bar"),
  dialogueContextText: document.getElementById("dialogue-context-text"),
  resetDialogue: document.getElementById("reset-dialogue"),
  searchError: document.getElementById("search-error"),
  resultPanel: document.getElementById("result-panel"),
  basketForm: document.getElementById("basket-form"),
  basketInput: document.getElementById("basket-input"),
  basketSubmit: document.getElementById("basket-submit"),
  tariffsStrip: document.getElementById("tariffs-strip"),
  basketError: document.getElementById("basket-error"),
  basketPanel: document.getElementById("basket-panel"),
  importFile: document.getElementById("import-file"),
  importFileName: document.getElementById("import-file-name"),
  importText: document.getElementById("import-text"),
  importParseBtn: document.getElementById("import-parse-btn"),
  importError: document.getElementById("import-error"),
  importPreviewPanel: document.getElementById("import-preview-panel"),
  importResultPanel: document.getElementById("import-result-panel"),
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

function getHighlightedOfferIds() {
  const winners = new Map();
  const candidates = new Map();

  if (state.mode === "single" && state.lastSearch) {
    if (state.lastSearch.selected) {
      winners.set(
        state.lastSearch.selected.offer.offer_id,
        state.lastSearch.status
      );
    }
    const trace = state.lastSearch.trace;
    if (trace && Array.isArray(trace.candidates)) {
      for (const item of trace.candidates) {
        candidates.set(item.offer.offer_id, item);
      }
    }
  } else if (state.mode === "basket" && state.lastBasket && state.lastBasket.status === "ok") {
    for (const line of state.lastBasket.items || []) {
      if (line.selected) {
        winners.set(line.selected.offer.offer_id, line.status);
      }
    }
  } else if (state.mode === "import" && state.importBasket && state.importBasket.status === "ok") {
    for (const line of state.importBasket.items || []) {
      if (line.selected) {
        winners.set(line.selected.offer.offer_id, line.status);
      }
    }
  }

  return { winners, candidates };
}

function renderCatalogControls() {
  const categories = new Map();
  const suppliers = new Set();
  for (const offer of state.offers) {
    categories.set(offer.category, (categories.get(offer.category) || 0) + 1);
    suppliers.add(offer.supplier_id);
  }

  if (els.catalogSummary) {
    els.catalogSummary.textContent = `${state.offers.length} позиций · ${suppliers.size} поставщиков`;
  }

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
  const { winners, candidates } = getHighlightedOfferIds();

  const filtered = state.offers.filter((offer) => {
    if (state.selectedCategory && offer.category !== state.selectedCategory) {
      return false;
    }
    if (state.selectedSupplier && offer.supplier_id !== state.selectedSupplier) {
      return false;
    }
    if (state.onlyLastCandidates && !candidates.has(offer.offer_id)) {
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
      const traceItem = candidates.get(offer.offer_id);
      const winnerStatus = winners.get(offer.offer_id);
      let cardClass = "offer-card";
      if (winnerStatus === "analog") {
        cardClass += " is-analog-selected";
      } else if (winnerStatus) {
        cardClass += " is-selected";
      } else if (traceItem) {
        cardClass += " is-candidate";
      }

      let traceBadge = "";
      if (traceItem) {
        const outcomeLabel = OUTCOME_LABELS[traceItem.outcome] || traceItem.outcome;
        traceBadge = `<span class="card-trace-badge outcome-${escapeHtml(traceItem.outcome)}">${escapeHtml(outcomeLabel)} · rapidfuzz ${traceItem.fuzzy_score}</span>`;
      } else if (winnerStatus) {
        traceBadge = `<span class="card-trace-badge outcome-selected">В корзине</span>`;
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

function renderDialogueBar() {
  if (!state.lastSearch || !state.lastSearch.parsed_need) {
    els.dialogueBar.hidden = true;
    return;
  }
  const need = state.lastSearch.parsed_need;
  const parts = [need.product_name];
  if (need.quantity !== null && need.unit) {
    parts.push(formatQty(need.quantity, need.unit));
  } else if (need.pack_count) {
    parts.push(`${need.pack_count} уп.`);
  }
  if (need.required_attributes && need.required_attributes.length) {
    parts.push(need.required_attributes.join(", "));
  }
  els.dialogueBar.hidden = false;
  els.dialogueContextText.textContent = `Контекст диалога: ${parts.join(" · ")} — введите уточнение (например: «давай 900 г вместо 750» или «по 1 кг»)`;
}

function renderResultPanel() {
  const res = state.lastSearch;
  renderDialogueBar();

  if (!res) {
    els.resultPanel.hidden = true;
    els.onlyCandidatesWrap.hidden = true;
    return;
  }

  els.resultPanel.hidden = false;
  const hasCandidates = Boolean(
    state.mode === "single" && res.trace && res.trace.candidates.length > 0
  );
  els.onlyCandidatesWrap.hidden = !hasCandidates;
  if (!hasCandidates && state.onlyLastCandidates) {
    state.onlyLastCandidates = false;
    els.onlyCandidatesToggle.checked = false;
  }

  const traceLabel =
    res.trace && res.trace.timings_ms
      ? `Как прошёл поиск · ${res.trace.timings_ms.total} мс`
      : "Как прошёл поиск";

  const need = res.parsed_need;
  const chips = [
    `<span class="status-badge status-${escapeHtml(res.status)}">${escapeHtml(STATUS_LABELS[res.status] || res.status)}</span>`,
  ];
  if (need.product_name) {
    chips.push(`<span class="need-chip">Товар: ${escapeHtml(need.product_name)}</span>`);
  }
  if (need.quantity !== null && need.unit) {
    chips.push(`<span class="need-chip">Нужно: ${escapeHtml(formatQty(need.quantity, need.unit))}</span>`);
  } else if (need.pack_count) {
    chips.push(`<span class="need-chip">Упаковок: ${need.pack_count}</span>`);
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

  let clarificationHtml = "";
  if (res.needs_clarification) {
    const optionButtons = (res.clarification_options || [])
      .map(
        (opt) =>
          `<button type="button" class="clarify-btn" data-followup="${escapeHtml(opt.follow_up_query)}">${escapeHtml(opt.label)} · ${escapeHtml(opt.offer_name)} (${escapeHtml(formatPrice(opt.pack_price_rub))})</button>`
      )
      .join("");
    clarificationHtml = `
      <div class="clarification-box">
        <p class="clarification-title">${escapeHtml(res.clarification_question || "Уточните параметры запроса")}</p>
        ${optionButtons ? `<div class="clarification-chips">${optionButtons}</div>` : ""}
      </div>
    `;
  }

  let alternativesHtml = "";
  if (res.alternatives && res.alternatives.length > 1) {
    const cards = res.alternatives
      .map((alt, idx) => {
        const isWin = idx === 0;
        const badgeText = isWin ? "Рекомендация MVP" : `Вариант #${idx + 1}`;
        return `
          <div class="alt-card ${isWin ? "is-winner" : ""}">
            <div class="alt-top">
              <div>
                <span class="offer-code">${escapeHtml(alt.offer.offer_id)}</span>
                <span class="supplier-tag">${escapeHtml(alt.offer.supplier_id)} · ${badgeText}</span>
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

    const noteHtml = res.comparison_note
      ? `<p class="comparison-note">${escapeHtml(res.comparison_note)}</p>`
      : "";

    alternativesHtml = `
      <div class="alternatives-block">
        <div class="alternatives-label">Сравнение допустимых вариантов (до 3 вариантов)</div>
        <div class="alternatives-grid">${cards}</div>
        ${noteHtml}
      </div>
    `;
  }

  els.resultPanel.innerHTML = `
    <div class="result-header">
      <div class="result-badges">${chips.join("")}</div>
      <div class="result-actions">
        <button id="open-trace-inline" type="button" class="btn-ghost">${escapeHtml(traceLabel)}</button>
        <button id="clear-result" type="button" class="btn-icon" aria-label="Скрыть результат">×</button>
      </div>
    </div>
    ${winnerHtml}
    ${clarificationHtml}
    ${alternativesHtml}
  `;

  document.getElementById("open-trace-inline")?.addEventListener("click", openTraceDrawer);
  document.getElementById("clear-result")?.addEventListener("click", resetDialogueState);
  els.resultPanel.querySelectorAll(".clarify-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const followUp = btn.dataset.followup || "";
      if (!followUp) {
        return;
      }
      els.queryInput.value = followUp;
      runSearch(followUp, state.lastSearch?.parsed_need || null);
    });
  });
}

function renderBasketView(panel, basketData) {
  if (!basketData) {
    panel.hidden = true;
    return;
  }
  panel.hidden = false;

  if (basketData.status !== "ok") {
    const itemRows = (basketData.items || [])
      .map(
        (item) => `
        <tr>
          <td>${escapeHtml(item.item_query)}</td>
          <td><span class="status-badge status-${escapeHtml(item.status)}">${escapeHtml(STATUS_LABELS[item.status] || item.status)}</span></td>
          <td>${item.candidates_count}</td>
          <td class="issue-text">${escapeHtml(item.error || "Нет допустимой комбинации с учётом минималок поставщиков.")}</td>
        </tr>
      `
      )
      .join("");

    panel.innerHTML = `
      <div class="result-header">
        <div class="result-badges">
          <span class="status-badge status-no_match">Полная корзина не собрана</span>
        </div>
      </div>
      <div class="winner-box">
        <div>
          <h3 class="winner-title">Не удалось подобрать полный заказ</h3>
          <p class="winner-explanation">${escapeHtml(basketData.explanation)}</p>
        </div>
      </div>
      <div class="trace-table-wrap">
        <table class="trace-table">
          <thead>
            <tr>
              <th>Позиция</th>
              <th>Статус</th>
              <th>Кандидатов</th>
              <th>Причина</th>
            </tr>
          </thead>
          <tbody>${itemRows}</tbody>
        </table>
      </div>
    `;
    return;
  }

  const ordersHtml = (basketData.supplier_orders || [])
    .map((order) => {
      const rows = order.items
        .map((line) => {
          const sel = line.selected;
          return `
            <tr>
              <td>${escapeHtml(line.item_query)}</td>
              <td><span class="offer-code">${escapeHtml(sel.offer.offer_id)}</span> ${escapeHtml(sel.offer.name)}</td>
              <td><span class="status-badge status-${escapeHtml(line.status)}">${escapeHtml(line.status)}</span></td>
              <td class="mono">${sel.packs} уп.</td>
              <td class="mono">${escapeHtml(formatQty(sel.actual_quantity, sel.offer.base_unit))} (изл. ${escapeHtml(formatQty(sel.surplus, sel.offer.base_unit))})</td>
              <td class="mono">${escapeHtml(formatPrice(sel.total_rub))}</td>
            </tr>
          `;
        })
        .join("");

      return `
        <div class="supplier-order-card">
          <div class="supplier-order-head">
            <div>
              <strong>Поставщик <span class="mono">${escapeHtml(order.supplier_id)}</span></strong>
              <span class="category-tag"> · минимум ${escapeHtml(formatPrice(order.min_order_rub))}</span>
            </div>
            <div class="mono">
              Товары: ${escapeHtml(formatPrice(order.goods_rub))} + доставка ${escapeHtml(formatPrice(order.delivery_rub))} = <strong>${escapeHtml(formatPrice(order.subtotal_rub))}</strong>
            </div>
          </div>
          <div class="trace-table-wrap">
            <table class="trace-table">
              <thead>
                <tr>
                  <th>Позиция из заявки</th>
                  <th>Выбранное предложение</th>
                  <th>Тип</th>
                  <th>Упаковок</th>
                  <th>Количество</th>
                  <th>Сумма</th>
                </tr>
              </thead>
              <tbody>${rows}</tbody>
            </table>
          </div>
        </div>
      `;
    })
    .join("");

  panel.innerHTML = `
    <div class="result-header">
      <div class="result-badges">
        <span class="status-badge status-exact">Полный заказ собран</span>
      </div>
      <div class="result-actions">
        <button type="button" class="btn-ghost export-csv-btn">Выгрузить CSV</button>
      </div>
    </div>
    <p class="winner-explanation">${escapeHtml(basketData.explanation)}</p>
    <div class="basket-summary-grid">
      <div class="metric-cell">
        <span class="metric-label">Стоимость товаров</span>
        <span class="metric-value">${escapeHtml(formatPrice(basketData.goods_total_rub))}</span>
      </div>
      <div class="metric-cell">
        <span class="metric-label">Доставка</span>
        <span class="metric-value">${escapeHtml(formatPrice(basketData.delivery_total_rub))}</span>
      </div>
      <div class="metric-cell">
        <span class="metric-label">Общий итог</span>
        <span class="metric-value">${escapeHtml(formatPrice(basketData.grand_total_rub))}</span>
      </div>
    </div>
    <div class="supplier-orders-list">${ordersHtml}</div>
  `;

  panel.querySelector(".export-csv-btn")?.addEventListener("click", () => {
    exportBasketCsv(basketData);
  });
}

function renderImportPreview() {
  const data = state.importedData;
  if (!data) {
    els.importPreviewPanel.hidden = true;
    return;
  }
  els.importPreviewPanel.hidden = false;

  const rowsHtml = (data.rows || [])
    .map((row) => {
      const normText =
        row.normalized_quantity !== null && row.normalized_unit
          ? formatQty(row.normalized_quantity, row.normalized_unit)
          : "—";
      const statusHtml = row.is_valid
        ? `<span class="status-badge status-exact">Готово</span>`
        : `<span class="status-badge status-no_match">Ошибка</span>`;
      const issuesHtml = row.issues.length
        ? `<div class="issue-text">${escapeHtml(row.issues.join(" "))}</div>`
        : "";
      return `
        <tr class="${row.is_valid ? "" : "row-invalid"}">
          <td class="mono">${row.row_number}</td>
          <td>${escapeHtml(row.product_text || "—")}</td>
          <td class="mono">${escapeHtml(row.quantity_raw || "—")} ${escapeHtml(row.unit_raw || "")}</td>
          <td class="mono">${escapeHtml(normText)}</td>
          <td>${statusHtml}${issuesHtml}</td>
        </tr>
      `;
    })
    .join("");

  const canRun = data.valid_rows > 0;
  els.importPreviewPanel.innerHTML = `
    <div class="result-header">
      <div class="result-badges">
        <span class="need-chip">Источник: ${escapeHtml(data.source_name)}</span>
        <span class="need-chip">Строк: ${data.total_rows}</span>
        <span class="status-badge status-exact">Валидных: ${data.valid_rows}</span>
        ${data.invalid_rows > 0 ? `<span class="status-badge status-no_match">С ошибками: ${data.invalid_rows}</span>` : ""}
      </div>
      <div class="result-actions">
        <button id="run-imported-basket" type="button" class="btn-primary" ${canRun ? "" : "disabled"}>
          Рассчитать закупку (${data.valid_rows})
        </button>
      </div>
    </div>
    <div class="trace-table-wrap">
      <table class="trace-table">
        <thead>
          <tr>
            <th>#</th>
            <th>Товар</th>
            <th>Исходное кол-во</th>
            <th>Нормализовано</th>
            <th>Проверка</th>
          </tr>
        </thead>
        <tbody>
          ${rowsHtml || '<tr><td colspan="5">Строки не найдены.</td></tr>'}
        </tbody>
      </table>
    </div>
  `;

  document.getElementById("run-imported-basket")?.addEventListener("click", runImportedBasket);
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
          <span class="kv-value">${escapeHtml(need.quantity !== null && need.unit ? formatQty(need.quantity, need.unit) : need.pack_count ? `${need.pack_count} уп.` : "—")}</span>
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

function resetDialogueState() {
  state.lastSearch = null;
  state.onlyLastCandidates = false;
  els.onlyCandidatesToggle.checked = false;
  renderResultPanel();
  renderCatalogGrid();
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

function renderTariffsStrip() {
  els.tariffsStrip.innerHTML = state.tariffs
    .map(
      (t) =>
        `<span class="tariff-pill"><strong class="mono">${escapeHtml(t.supplier_id)}</strong>: мин. ${t.min_order_rub} / дост. ${t.delivery_rub} ₽</span>`
    )
    .join("");
}

function switchMode(mode) {
  state.mode = mode;
  els.modeTabs.forEach((tab) => {
    const active = tab.dataset.mode === mode;
    tab.classList.toggle("is-active", active);
    tab.setAttribute("aria-selected", active ? "true" : "false");
  });
  els.paneSingle.hidden = mode !== "single";
  els.paneBasket.hidden = mode !== "basket";
  els.paneImport.hidden = mode !== "import";
  if (mode !== "single") {
    state.onlyLastCandidates = false;
    els.onlyCandidatesToggle.checked = false;
    els.onlyCandidatesWrap.hidden = true;
  } else {
    renderResultPanel();
  }
  renderCatalogGrid();
}

async function loadInitialData() {
  const [catalogResp, tariffsResp] = await Promise.all([
    fetch(apiUrl("/catalog")),
    fetch(apiUrl("/tariffs")),
  ]);
  if (!catalogResp.ok) {
    throw new Error(`Ошибка загрузки каталога: ${catalogResp.status}`);
  }
  state.offers = await catalogResp.json();
  if (tariffsResp.ok) {
    state.tariffs = await tariffsResp.json();
    renderTariffsStrip();
  }
  renderCatalogControls();
  renderCatalogGrid();
}

async function runSearch(query, previousNeed = null) {
  const trimmed = query.trim();
  if (!trimmed) {
    return;
  }
  const requestId = ++state.activeRequestId;
  els.searchError.hidden = true;
  els.searchSubmit.disabled = true;
  els.searchSubmit.textContent = "Подбор…";

  try {
    const resp = await fetch(apiUrl("/search"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        query: trimmed,
        previous_need: previousNeed,
      }),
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
    els.searchError.textContent =
      err instanceof Error ? err.message : "Не удалось выполнить поиск";
    els.searchError.hidden = false;
  } finally {
    if (requestId === state.activeRequestId) {
      els.searchSubmit.disabled = false;
      els.searchSubmit.textContent = "Подобрать";
    }
  }
}

async function runBasket(query) {
  const trimmed = query.trim();
  if (!trimmed) {
    return;
  }
  els.basketError.hidden = true;
  els.basketSubmit.disabled = true;
  els.basketSubmit.textContent = "Расчёт…";

  try {
    const resp = await fetch(apiUrl("/basket"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: trimmed }),
    });
    const payload = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(payload.detail || `Ошибка сервера: ${resp.status}`);
    }
    state.lastBasket = payload;
    renderBasketView(els.basketPanel, payload);
    renderCatalogGrid();
  } catch (err) {
    els.basketError.textContent =
      err instanceof Error ? err.message : "Не удалось рассчитать корзину";
    els.basketError.hidden = false;
  } finally {
    els.basketSubmit.disabled = false;
    els.basketSubmit.textContent = "Рассчитать корзину";
  }
}

async function handleImportFile(file) {
  els.importError.hidden = true;
  els.importFileName.textContent = file.name;
  const formData = new FormData();
  formData.append("data", file);

  try {
    const resp = await fetch(apiUrl("/import/parse"), {
      method: "POST",
      body: formData,
    });
    const payload = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(payload.detail || `Ошибка разбора файла: ${resp.status}`);
    }
    state.importedData = payload;
    state.importBasket = null;
    els.importResultPanel.hidden = true;
    renderImportPreview();
  } catch (err) {
    els.importError.textContent =
      err instanceof Error ? err.message : "Не удалось разобрать файл";
    els.importError.hidden = false;
  }
}

async function handleImportText() {
  const text = els.importText.value.trim();
  if (!text) {
    return;
  }
  els.importError.hidden = true;
  els.importParseBtn.disabled = true;

  try {
    const resp = await fetch(apiUrl("/import/parse-text"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
    const payload = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(payload.detail || `Ошибка разбора текста: ${resp.status}`);
    }
    state.importedData = payload;
    state.importBasket = null;
    els.importResultPanel.hidden = true;
    renderImportPreview();
  } catch (err) {
    els.importError.textContent =
      err instanceof Error ? err.message : "Не удалось разобрать текст";
    els.importError.hidden = false;
  } finally {
    els.importParseBtn.disabled = false;
  }
}

async function runImportedBasket() {
  if (!state.importedData) {
    return;
  }
  const validQueries = state.importedData.rows
    .filter((row) => row.is_valid && row.query_text)
    .map((row) => row.query_text);
  if (!validQueries.length) {
    return;
  }

  const btn = document.getElementById("run-imported-basket");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Расчёт…";
  }
  els.importError.hidden = true;

  try {
    const resp = await fetch(apiUrl("/basket"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items: validQueries }),
    });
    const payload = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(payload.detail || `Ошибка расчёта: ${resp.status}`);
    }
    state.importBasket = payload;
    renderBasketView(els.importResultPanel, payload);
    renderCatalogGrid();
  } catch (err) {
    els.importError.textContent =
      err instanceof Error ? err.message : "Не удалось рассчитать закупку";
    els.importError.hidden = false;
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = `Рассчитать закупку (${validQueries.length})`;
    }
  }
}

async function exportBasketCsv(basketData) {
  const lines = (basketData.items || [])
    .filter((item) => item.selected)
    .map((item) => ({
      offer_id: item.selected.offer.offer_id,
      packs: item.selected.packs,
      supplier_id: item.selected.offer.supplier_id,
      name: item.selected.offer.name,
      quantity: item.selected.actual_quantity,
      unit: item.selected.offer.base_unit,
      total_rub: item.selected.total_rub,
    }));
  if (!lines.length) {
    return;
  }
  const resp = await fetch(apiUrl("/export/csv"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ lines }),
  });
  if (!resp.ok) {
    return;
  }
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "autosnab_order.csv";
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

els.modeTabs.forEach((tab) => {
  tab.addEventListener("click", () => {
    switchMode(tab.dataset.mode || "single");
  });
});

els.searchForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const prevNeed = state.lastSearch ? state.lastSearch.parsed_need : null;
  runSearch(els.queryInput.value, prevNeed);
});

els.resetDialogue.addEventListener("click", () => {
  resetDialogueState();
  els.queryInput.value = "";
  els.queryInput.focus();
});

els.basketForm.addEventListener("submit", (event) => {
  event.preventDefault();
  runBasket(els.basketInput.value);
});

els.importFile.addEventListener("change", () => {
  const file = els.importFile.files?.[0];
  if (file) {
    handleImportFile(file);
  }
});

els.importParseBtn.addEventListener("click", handleImportText);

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

els.closeTrace.addEventListener("click", closeTraceDrawer);
els.traceBackdrop.addEventListener("click", closeTraceDrawer);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !els.traceDrawer.hidden) {
    closeTraceDrawer();
  }
});

loadInitialData().catch((err) => {
  els.searchError.textContent =
    err instanceof Error ? err.message : "Ошибка загрузки";
  els.searchError.hidden = false;
});

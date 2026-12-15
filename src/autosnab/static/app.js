const $ = id => document.getElementById(id)
const state = { index: [], results: [], cart: null, telemetry: null, response: null, overrides: {} }
const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const money = value => `${Number(value || 0).toLocaleString('ru-RU', {maximumFractionDigits: 2})} ₽`
const request = async (url, options = {}) => {
  const response = await fetch(url, options)
  if (!response.ok) throw new Error(`${response.status}: ${await response.text()}`)
  return response.json()
}
const post = (url, data) => request(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)})
const fail = error => { $('error').textContent = error.message; $('error').classList.remove('d-none') }
const run = async action => {
  if ($('submit').disabled) return
  $('error').classList.add('d-none')
  $('submit').disabled = true
  $('spinner').classList.remove('d-none')
  try {
    await action()
  } catch (error) {
    fail(error)
  } finally {
    $('submit').disabled = false
    $('spinner').classList.add('d-none')
  }
}
const presets = [
  ['Масло 750 г', 'Масло сливочное 82,5% 750 г'],
  ['Молоко 1 л', 'Молоко 1 л'],
  ['Куриное филе', 'Филе куриной грудки охл. 25 кг, можно замороженное'],
  ['Масло 500 г', 'Сливочное масло 500 г'],
  ['Общая корзина', '12 л пастеризованного молока 3,2% и 45 куриных яиц С1', true]
]
presets.forEach(([label, value, cart = false]) => {
  const button = document.createElement('button')
  button.className = 'btn btn-sm btn-outline-secondary rounded-pill'
  button.textContent = label
  button.onclick = () => {
    $('text').value = value
    $('cart').checked = cart
    $('suggestions').replaceChildren()
  }
  $('presets').append(button)
})
const normalize = text => text.toLowerCase().replaceAll('ё', 'е').trim()
function suggest() {
  const area = $('text'), start = area.value.lastIndexOf('\n', area.selectionStart - 1) + 1, endIndex = area.value.indexOf('\n', area.selectionStart), end = endIndex < 0 ? area.value.length : endIndex
  const line = area.value.slice(start, end), suffix = line.match(/\s+\d+(?:[.,]\d+)?\s*(?:кг|г|гр|л|мл|шт|pcs|kg|ml|l|g)\.?\s*$/i)?.[0] || '', query = normalize(line.slice(0, line.length - suffix.length))
  $('suggestions').replaceChildren()
  if (!query) return
  state.index.filter(item => item.search_name.includes(query) || normalize(item.name).includes(query)).slice(0, 8).forEach(item => { const button = document.createElement('button'); button.className = 'btn btn-sm btn-outline-success pill'; button.textContent = item.name; button.onclick = () => { area.setRangeText(item.name + suffix, start, end, 'end'); area.focus(); $('suggestions').replaceChildren() }; $('suggestions').append(button) })
}
$('text').addEventListener('input', suggest); $('text').addEventListener('click', suggest); $('text').addEventListener('keyup', suggest)
function updateSummary() {
  const total = state.cart ? Number(state.cart.total_rub || 0) : state.results.reduce((sum, item) => sum + Number(item.selected?.total_rub || 0), 0)
  $('total').textContent = money(total); $('approval').classList.toggle('d-none', total <= Number($('budget').value))
  const t = state.telemetry
  const source = t?.cache_hit ? 'кэш' : t?.llm_error ? 'сбой LLM, правила' : t?.used_llm ? 'LLM' : 'правила'
  $('telemetry').textContent = t ? `${t.latency_ms} мс · ${source} · ${t.tokens_used} ток. · ${money(t.cost_rub)}` : ''
  $('telemetry').title = t?.llm_error || ''
}
$('budget').oninput = updateSummary
const units = {kg: 'кг', g: 'г', l: 'л', ml: 'мл', pcs: 'шт.', des: 'дес.'}
const attributeNames = {
  uht: 'ультрапастеризованное', pasteurized: 'пастеризованное', sterilized: 'стерилизованное',
  dairy: 'молочное', oat: 'овсяное', goat: 'козье', spread: 'спред', plant: 'растительное',
  condensed: 'сгущённое', chicken: 'куриное', quail: 'перепелиное', turkey: 'индейка', duck: 'утка',
  wheat: 'пшеничная', rye: 'ржаная', corn: 'кукурузное', highest: 'высший сорт',
  first: 'первый сорт', second: 'второй сорт', plum: 'сливовидные', round: 'круглые',
  cherry: 'черри', canned: 'консервированные', fresh: 'свежее', frozen: 'замороженное',
  chilled: 'охлаждённое', breast: 'грудка', thigh: 'бедро', wing: 'крыло', leg: 'голень',
  product: 'сырный продукт', mozzarella: 'моцарелла', suluguni: 'сулугуни',
  parmesan: 'пармезан', cheddar: 'чеддер', pizza: 'для пиццы', brine: 'в рассоле',
  sunflower: 'подсолнечное', olive: 'оливковое', rapeseed: 'рапсовое', refined: 'рафинированное',
  unrefined: 'нерафинированное', parboiled: 'пропаренный', long: 'длиннозёрный',
  basmati: 'басмати', jasmine: 'жасмин', rice: 'рисовая'
}
function attributeLabel(name, value) {
  if (name === 'fat_pct') return `${value}%`
  if (name === 'lactose_free' && value === 'true') return 'без лактозы'
  if (name === 'grain' && value === 'corn') return 'кукурузная'
  if (name === 'rice_type' && value === 'round') return 'круглозёрный'
  return attributeNames[value] || value
}
function attributeBadges(parsed) {
  const labels = Object.entries(parsed.hard_constraints).map(([name, value]) => attributeLabel(name, value))
  if (parsed.quantity != null) labels.push(`${parsed.quantity} ${units[parsed.unit] || parsed.unit}`)
  return labels.length ? `<div class="d-flex flex-wrap gap-1 my-2">${labels.map(label => `<span class="badge rounded-pill text-bg-light">${escapeHtml(label)}</span>`).join('')}</div>` : ''
}
function candidate(c) { return `<strong>${escapeHtml(c.name)}</strong><div class="small">${escapeHtml(c.offer_id)} · ${escapeHtml(c.supplier_id)} · ${c.packs} уп. × ${Number(c.quantity) / c.packs} ${escapeHtml(c.unit)} = ${c.quantity} ${escapeHtml(c.unit)} · излишек ${c.surplus} ${escapeHtml(c.unit)}</div><strong>${money(c.total_rub)}</strong>` }
function render() {
  $('results').replaceChildren()
  if (state.cart) {
    const cart = state.cart, card = document.createElement('div'); card.className = `card ${cart.valid ? 'border-success' : 'border-danger'}`
    const thresholds = {S1: 600, S2: 600, S3: 1000, S4: 1000, S5: 0}
    card.innerHTML = `<div class="card-body"><h2 class="h5">Общая корзина</h2>${cart.valid ? Object.entries(cart.subtotals).map(([id, amount]) => `<p><strong>${escapeHtml(id)}</strong>: товары ${money(amount)} · минимум ${money(thresholds[id])} выполнен</p>`).join('') + cart.items.map(c => `<div class="mb-2">${candidate(c)}</div>`).join('') + `<div>Доставка всего: ${money(cart.delivery_rub)}</div><strong>Итого: ${money(cart.total_rub)}</strong>` : `<p>${escapeHtml(cart.reason || 'Не удалось собрать полную корзину.')}</p>`}</div>`; $('results').append(card)
  } else state.results.forEach((result, index) => {
    const card = document.createElement('div'), color = result.status === 'exact' ? 'success' : ['analog', 'needs_clarification'].includes(result.status) ? 'warning' : 'danger'
    card.className = `card border-${color}`
    const title = {exact:'Точное совпадение', analog:'Разрешённый аналог', needs_clarification:'Нужно уточнение', no_match:'Не найдено'}[result.status] || result.status
    const options = (result.facets || []).filter(f => f.status === 'needs_clarification').flatMap(f => f.options.map(o => `<button class="btn btn-outline-success pill facet" data-attr="${escapeHtml(f.attr_name)}" data-value="${escapeHtml(o.value)}">${escapeHtml(attributeLabel(f.attr_name, o.value))} · от ${money(o.min_pack_price)}</button>`)).join(' ')
    const alternatives = result.alternatives || []
    card.innerHTML = `<div class="card-body"><span class="badge text-bg-${color}">${title}</span><div class="mt-2 fw-semibold">${escapeHtml(result.original || result.parsed_request.product_core)}</div>${attributeBadges(result.parsed_request)}${result.selected ? `<div class="my-2">${candidate(result.selected)}</div>` : ''}<p class="mb-2">${escapeHtml(result.explanation)}</p><div class="d-flex flex-wrap gap-1">${options}${result.quick_fix ? `<button class="btn btn-outline-danger pill fix">${escapeHtml(result.quick_fix.label)}</button>` : ''}</div>${alternatives.length ? `<details class="mt-2"><summary>Сравнить альтернативы</summary>${alternatives.slice(0,3).map((c, i) => `<div class="border-top py-2">${candidate(c)} <button class="btn btn-outline-success pill choose" data-index="${i}">Выбрать</button></div>`).join('')}</details>` : ''}</div>`
    card.querySelectorAll('.facet').forEach(button => {
      button.onclick = () => {
        const {attr, value} = button.dataset
        const parsed = structuredClone(result.parsed_request)
        parsed.hard_constraints[attr] = value
        parsed.missing_attrs = parsed.missing_attrs.filter(field => field !== attr)
        parsed.allow_substitutions = parsed.allow_substitutions.filter(
          variant => !(attr in variant) || variant[attr] === value
        )
        recalculate(index, parsed)
      }
    })
    card.querySelector('.fix')?.addEventListener('click', () => recalculate(index, result.quick_fix.parsed_request))
    card.querySelectorAll('.choose').forEach(button => button.onclick = () => { const chosen = alternatives[Number(button.dataset.index)]; result.alternatives = [result.selected, ...alternatives.filter(c => c !== chosen)].filter(Boolean); result.selected = chosen; result.status = chosen.status; render() })
    $('results').append(card)
  })
  $('json').textContent = JSON.stringify(state.response, null, 2); updateSummary()
}
async function recalculate(index, parsed) { await run(async () => { const result = await post('/api/recalculate', {parsed_request: parsed}); result.original = state.results[index].original; state.results[index] = result; state.telemetry = result.telemetry; state.response = result; render() }) }
$('submit').onclick = () => run(async () => { const text = $('text').value; const cart = $('cart').checked; const data = await post(cart ? '/api/cart' : '/api/match', cart ? {text} : {text, budget_limit: Number($('budget').value)}); state.response = data; state.cart = cart ? data : null; state.results = cart ? [] : data.results; if (!cart) state.results.forEach((r, i) => { r.original = text.split('\n').filter(x => x.trim())[i] }); state.telemetry = data.telemetry || null; render() })
$('upload').onchange = () => run(async () => { const form = new FormData(); form.append('file', $('upload').files[0]); const data = await request('/api/upload', {method:'POST', body:form}); $('text').value = data.rows.join('\n'); $('cart').checked = false; state.cart = null; state.results = data.results; state.results.forEach((r, i) => { r.original = data.rows[i] }); state.telemetry = data.telemetry; state.response = data; render() })
$('export').onclick = () => run(async () => { const items = state.cart ? state.cart.items : state.results.map(r => r.selected).filter(Boolean); const fields = ['offer_id','supplier_id','name','packs','quantity','unit','total_rub']; const response = await fetch('/api/export/csv', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(items.map(item => Object.fromEntries(fields.map(key => [key, item[key]]))))}); if (!response.ok) throw new Error(await response.text()); const url = URL.createObjectURL(await response.blob()); const link = document.createElement('a'); link.href = url; link.download = 'autosnab.csv'; link.click(); URL.revokeObjectURL(url) })
function showDictionary(data) { state.overrides = data.custom_overrides; $('dictHash').textContent = `dict_hash: ${data.dict_hash}`; $('rules').innerHTML = `<h3 class="h6 mt-3">Базовые правила</h3>${Object.entries({...data.unambiguous, ...data.ambiguous}).map(([k,v]) => `<div>${escapeHtml(k)} — ${escapeHtml(v)}</div>`).join('')}`; $('overrides').replaceChildren(); Object.entries(state.overrides).forEach(([key, value]) => { const row = document.createElement('div'); row.className = 'd-flex justify-content-between align-items-center'; row.append(document.createTextNode(`${key} — ${value}`)); const button = document.createElement('button'); button.className = 'btn btn-sm btn-outline-danger'; button.textContent = 'Удалить'; button.onclick = () => run(async () => { const overrides = {...state.overrides}; delete overrides[key]; await saveDictionary(overrides) }); row.append(button); $('overrides').append(row) }) }
async function saveDictionary(overrides) { showDictionary(await request('/api/abbreviations', {method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({custom_overrides: overrides})})) }
$('dictionary').addEventListener('show.bs.modal', () => run(async () => showDictionary(await request('/api/abbreviations'))))
$('dictForm').onsubmit = event => { event.preventDefault(); run(async () => { await saveDictionary({...state.overrides, [$('dictKey').value]: $('dictValue').value}); $('dictForm').reset() }) }
request('/api/autocomplete').then(data => { state.index = data.map(item => ({...item, search_name: normalize(item.search_name)})) }).catch(fail)

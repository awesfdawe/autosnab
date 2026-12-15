const $ = id => document.getElementById(id)
const state = { index: [], results: [], cart: null, telemetry: null, sharedPreset: false, dictionary: null }
const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const money = value => `${Number(value || 0).toLocaleString('ru-RU', {maximumFractionDigits: 2})} ₽`
const request = async (url, options = {}) => {
  const response = await fetch(url, options)
  if (!response.ok) throw new Error("Не удалось выполнить запрос. Проверьте данные и повторите попытку.")
  return response.json()
}
const post = (url, data) => request(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)})
const fail = error => { $('error').textContent = error instanceof TypeError ? 'Не удалось подключиться к сервису.' : error.message; $('error').classList.remove('d-none') }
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
    state.sharedPreset = cart
    $('cart').checked = cart
    updateCartSwitch()
    closeSuggestions()
  }
  $('presets').append(button)
})

function updateCartSwitch() {
  const multiple = $('text').value.split('\n').filter(line => line.trim()).length > 1
  $('cartSwitch').hidden = !multiple && !state.sharedPreset
  if ($('cartSwitch').hidden) $('cart').checked = false
}

const normalize = text => text.toLowerCase().replaceAll('ё', 'е').replace(/(?<=\d),(?=\d)/g, '.').trim()
const amountPattern = /(?<![\d.-])\d+(?:[.,]\d+)?\s*(?:кг|килограмм\p{L}*|кило|г|гр|грамм\p{L}*|мл|миллилитр\p{L}*|л|литр\p{L}*|шт|штук\p{L}*|дес|десятк\p{L}*|десяток|pcs|kg|ml|l|g)(?![\p{L}\d])/iu

function closeSuggestions() {
  $('suggestions').hidden = true
  $('suggestions').replaceChildren()
}

function suggest() {
  const area = $('text')
  const start = area.selectionStart ? area.value.lastIndexOf('\n', area.selectionStart - 1) + 1 : 0
  const next = area.value.indexOf('\n', area.selectionStart)
  const end = next < 0 ? area.value.length : next
  const line = area.value.slice(start, end)
  const amount = line.match(amountPattern)
  const query = normalize(line.replace(amountPattern, ' '))
  const words = query.match(/[\p{L}\d.]+/gu) || []
  closeSuggestions()
  if (query.length < 2 || !words.length) return
  const matches = state.index.filter(item => words.every(word => item.words.some(part => part.startsWith(word))))
  matches.sort((a, b) =>
    Number(b.search_name.startsWith(query)) - Number(a.search_name.startsWith(query))
    || Number(a.min_pack_price) - Number(b.min_pack_price)
  )
  for (const item of matches.slice(0, 4)) {
    const button = document.createElement('button')
    button.type = 'button'
    button.className = 'list-group-item list-group-item-action'
    const title = document.createElement('span')
    title.textContent = item.name
    const hint = document.createElement('small')
    hint.className = 'text-secondary'
    hint.textContent = `от ${money(item.min_pack_price)}`
    button.append(title, hint)
    button.onclick = () => {
      const replacement = !amount ? item.name : amount.index === line.search(/\S/)
        ? `${amount[0]} ${item.name}`
        : `${item.name} ${amount[0]}`
      area.setRangeText(replacement, start, end, 'end')
      area.focus()
      closeSuggestions()
    }
    $('suggestions').append(button)
  }
  $('suggestions').hidden = matches.length === 0
}

$('text').addEventListener('input', () => {
  state.sharedPreset = false
  updateCartSwitch()
  suggest()
})
$('text').addEventListener('click', suggest)
$('text').addEventListener('keyup', event => {
  if (['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) suggest()
})
$('productInput').addEventListener('keydown', event => {
  if (event.key === 'Escape' && !$('suggestions').hidden) {
    event.preventDefault()
    $('text').focus()
    closeSuggestions()
  }
})
for (const eventName of ['pointerdown', 'focusin']) {
  document.addEventListener(eventName, event => {
    if (!$('productInput').contains(event.target)) closeSuggestions()
  })
}

function updateSummary() {
  const total = state.cart ? state.cart.total_rub : state.results.reduce(
    (sum, item) => sum + Number(item.selected?.total_rub || 0), 0
  )
  $('total').textContent = money(total)
  const t = state.telemetry
  const source = t?.cache_hit ? 'из памяти' : t?.llm_error ? 'сбой распознавания, использованы правила'
    : t?.used_llm ? 'автоматический разбор' : 'по правилам'
  $('telemetry').textContent = t ? `${t.latency_ms} мс · ${source} · ${t.tokens_used} ток. · ${money(t.cost_rub)}` : ''
}

const units = {kg: 'кг', g: 'г', l: 'л', ml: 'мл', pcs: 'шт', des: 'дес'}
const decimal = value => String(value).replace('.', ',')
function attributeBadges(result) {
  const labels = [...result.attribute_labels]
  const {quantity, unit} = result.parsed_request
  if (quantity != null && units[unit]) labels.push(`${decimal(quantity)} ${units[unit]}`)
  if (quantity == null && result.selected) labels.push('1 уп.')
  return labels.length
    ? `<div class="d-flex flex-wrap gap-1 my-2">${labels.map(label =>
      `<span class="badge rounded-pill text-bg-light">${escapeHtml(label)}</span>`
    ).join('')}</div>`
    : ''
}

function candidate(c) {
  const unit = units[c.unit] || ''
  const packSize = (Number(c.quantity) / c.packs).toLocaleString('ru-RU', {maximumFractionDigits: 6})
  return `<strong>${escapeHtml(c.name)}</strong>
    <div class="small">Поставщик ${escapeHtml(c.supplier_id)} · ${c.packs} уп. × ${packSize} ${unit} · всего ${decimal(c.quantity)} ${unit}
    · излишек ${decimal(c.surplus)} ${unit}</div>
    <strong>${money(c.total_rub)}</strong>`
}
function render() {
  $('results').replaceChildren()
  if (state.cart) {
    const cart = state.cart
    const card = document.createElement('div')
    card.className = `card ${cart.valid ? 'border-success' : 'border-danger'}`
    const minimums = {S1: 600, S2: 600, S3: 1000, S4: 1000, S5: 0}
    const suppliers = Object.entries(cart.subtotals).map(([id, amount]) =>
      `<p><strong>Поставщик ${escapeHtml(id)}</strong> · товары ${money(amount)} · минимум ${money(minimums[id])} выполнен</p>`
    ).join('')
    const items = cart.items.map(item => `<div class="mb-2">${candidate(item)}</div>`).join('')
    const content = cart.valid
      ? `${suppliers}${items}<div>Доставка ${money(cart.delivery_rub)}</div>
        <strong>Итого: ${money(cart.total_rub)}</strong>`
      : `<p>${escapeHtml(cart.reason || 'Не удалось собрать полную корзину.')}</p>`
    card.innerHTML = `<div class="card-body"><h2 class="h5">Общая корзина</h2>${content}</div>`
    $('results').append(card)
  } else state.results.forEach((result, index) => {
    const card = document.createElement('div')
    const statuses = {
      exact: ['success', 'Точное совпадение'],
      analog: ['warning', 'Разрешённый аналог'],
      needs_clarification: ['warning', 'Нужно уточнение'],
      no_match: ['danger', 'Не найдено']
    }
    const [color, title] = statuses[result.status] || statuses.no_match
    card.className = `card border-${color}`
    const options = result.facets.filter(facet => facet.status === 'needs_clarification')
      .flatMap(facet => facet.options.map(option => `<button class="btn btn-outline-success pill facet"
        data-attr="${escapeHtml(facet.attr_name)}" data-value="${escapeHtml(option.value)}">
        ${escapeHtml(option.label || 'Уточнить')} · от ${money(option.min_pack_price)}
      </button>`)).join('')
    const alternatives = result.alternatives
    const choices = alternatives.map((item, index) => `<div class="border-top py-2">
      ${candidate(item)} <button class="btn btn-outline-success pill choose" data-index="${index}">Выбрать</button>
    </div>`).join('')
    const selected = result.selected ? `<div class="my-2">${candidate(result.selected)}</div>` : ''
    const quickFix = result.quick_fix
      ? `<button class="btn btn-outline-danger pill fix">${escapeHtml(result.quick_fix.label)}</button>`
      : ''
    card.innerHTML = `<div class="card-body">
      <span class="badge text-bg-${color}">${title}</span>
      <div class="mt-2 fw-semibold">${escapeHtml(result.original || 'Товар')}</div>
      ${attributeBadges(result)}${selected}
      <p class="mb-2">${escapeHtml(result.explanation)}</p>
      <div class="d-flex flex-wrap gap-1">${options}${quickFix}</div>
      ${choices ? `<details class="mt-2"><summary>Сравнить альтернативы</summary>${choices}</details>` : ''}
    </div>`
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
    card.querySelectorAll('.choose').forEach(button => {
      button.onclick = () => {
        const chosen = alternatives[Number(button.dataset.index)]
        result.alternatives = [result.selected, ...alternatives.filter(item => item !== chosen)]
          .filter(Boolean)
        result.selected = chosen
        result.status = chosen.status
        render()
      }
    })
    $('results').append(card)
  })
  updateSummary()
}

async function recalculate(index, parsed) {
  await run(async () => {
    const result = await post('/api/recalculate', {parsed_request: parsed})
    result.original = state.results[index].original
    state.results[index] = result
    state.telemetry = result.telemetry
    render()
  })
}

$('submit').onclick = () => run(async () => {
  const text = $('text').value
  const cart = $('cart').checked
  const data = await post(cart ? '/api/cart' : '/api/match', {text})
  state.cart = cart ? data : null
  state.results = cart ? [] : data.results
  const lines = text.split('\n').filter(line => line.trim())
  state.results.forEach((result, index) => { result.original = lines[index] })
  state.telemetry = data.telemetry || null
  render()
})

$('upload').onchange = () => {
  const file = $('upload').files[0]
  if (!file) return
  run(async () => {
    const form = new FormData()
    form.append('file', file)
    const data = await request('/api/upload', {method: 'POST', body: form})
    $('text').value = data.rows.join('\n')
    $('cart').checked = false
    state.sharedPreset = false
    updateCartSwitch()
    state.cart = null
    state.results = data.results
    state.results.forEach((result, index) => { result.original = data.rows[index] })
    state.telemetry = data.telemetry
    render()
  })
}

$('export').onclick = () => run(async () => {
  const items = state.cart ? state.cart.items : state.results.map(result => result.selected).filter(Boolean)
  const fields = ['offer_id', 'supplier_id', 'name', 'packs', 'quantity', 'unit', 'total_rub']
  const rows = items.map(item => Object.fromEntries(fields.map(key => [key, item[key]])))
  const response = await fetch('/api/export/csv', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(rows)
  })
  if (!response.ok) throw new Error('Не удалось скачать файл заказа.')
  const url = URL.createObjectURL(await response.blob())
  const link = document.createElement('a')
  link.href = url
  link.download = 'autosnab.csv'
  link.click()
  URL.revokeObjectURL(url)
})

function editAbbreviation(key, value) {
  $('dictKey').value = key
  $('dictValue').value = value
  $('dictForm').scrollIntoView({block: 'nearest'})
  $('dictValue').focus()
}

function showDictionary(data) {
  state.dictionary = data
  const defaults = {...data.unambiguous, ...data.ambiguous}
  const entries = {...defaults, ...data.custom_overrides}
  $('rules').replaceChildren()
  for (const [key, value] of Object.entries(entries).sort(([a], [b]) => a.localeCompare(b, 'ru'))) {
    const row = document.createElement('div')
    row.className = 'list-group-item px-0 d-flex flex-wrap justify-content-between align-items-center gap-2'
    const caption = document.createElement('span')
    caption.textContent = `${key} — ${value}`
    const actions = document.createElement('div')
    actions.className = 'd-flex gap-2'
    const edit = document.createElement('button')
    edit.type = 'button'
    edit.className = 'btn btn-sm btn-outline-secondary'
    edit.textContent = 'Изменить'
    edit.setAttribute('aria-label', `Изменить ${key}`)
    edit.onclick = () => editAbbreviation(key, value)
    actions.append(edit)
    if (Object.hasOwn(data.custom_overrides, key)) {
      const reset = document.createElement('button')
      reset.type = 'button'
      reset.className = 'btn btn-sm btn-outline-secondary'
      reset.textContent = Object.hasOwn(defaults, key) ? 'Сбросить' : 'Удалить'
      reset.onclick = () => {
        const overrides = {...state.dictionary.custom_overrides}
        delete overrides[key]
        updateDictionary({custom_overrides: overrides})
      }
      actions.append(reset)
    }
    row.append(caption, actions)
    $('rules').append(row)
  }
}

let dictionaryBusy = false
async function updateDictionary(data) {
  if (dictionaryBusy) return
  dictionaryBusy = true
  $('dictError').hidden = true
  const buttons = [...$('dictionary').querySelectorAll('button:not(.btn-close)')]
  buttons.forEach(button => { button.disabled = true })
  try {
    const response = await request('/api/abbreviations', data ? {
      method: 'PUT',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(data)
    } : {})
    showDictionary(response)
    if (data) $('dictForm').reset()
  } catch {
    $('dictError').textContent = 'Не удалось обновить словарь. Проверьте данные и повторите попытку.'
    $('dictError').hidden = false
  } finally {
    buttons.forEach(button => { button.disabled = false })
    dictionaryBusy = false
  }
}

$('dictionary').addEventListener('show.bs.modal', () => updateDictionary())
$('resetDictionary').onclick = () => updateDictionary({reset: true})
$('dictForm').onsubmit = event => {
  event.preventDefault()
  const key = normalize($('dictKey').value)
  const value = $('dictValue').value.trim()
  if (!key || !value || !state.dictionary) return
  updateDictionary({custom_overrides: {...state.dictionary.custom_overrides, [key]: value}})
}

request('/api/autocomplete').then(data => {
  state.index = data.map(item => {
    const searchName = normalize(item.search_name)
    return {...item, search_name: searchName, words: searchName.match(/[\p{L}\d.]+/gu) || []}
  })
  if (document.activeElement === $('text')) suggest()
}).catch(fail)
updateCartSwitch()

const handleKeyDown = (event) => {
  if (event.key !== "a" && event.key !== "A") {
    return
  }
  const tag = event.target.tagName
  if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") {
    return
  }
  const card = document.querySelector(".review-card")
  if (!card) {
    return
  }
  const button = card.querySelector("[data-accept]")
  if (button) {
    event.preventDefault()
    button.click()
  }
}

const handleRowClick = (event) => {
  const row = event.target.closest("tr[data-href]")
  if (!row || event.target.closest("a, button, input, select, label")) {
    return
  }
  window.location.href = row.dataset.href
}

const CURRENCY_STORAGE_KEY = "yugioh-collection-currency"

const setCollectionCurrency = (currency) => {
  if (!document.querySelector(`.currency-switch [data-currency="${CSS.escape(currency)}"]`)) {
    currency = "usd"
  }
  for (const value of document.querySelectorAll(".currency-value")) {
    value.textContent = value.dataset[currency] || value.dataset.usd
  }
  for (const button of document.querySelectorAll(".currency-switch [data-currency]")) {
    button.setAttribute("aria-pressed", String(button.dataset.currency === currency))
  }
  for (const label of document.querySelectorAll(".currency-table-label")) {
    label.textContent = `Price (${currency.toUpperCase()})`
  }
  for (const rate of document.querySelectorAll("[data-fx-rate]")) {
    rate.hidden = currency !== "try"
  }
  try {
    localStorage.setItem(CURRENCY_STORAGE_KEY, currency)
  } catch (_error) {
    // The switch still works when browser storage is unavailable.
  }
}

const handleCurrencySwitch = (event) => {
  const button = event.target.closest(".currency-switch [data-currency]")
  if (button) {
    setCollectionCurrency(button.dataset.currency)
  }
}

const EXPORT_CURRENCY_KEY = "yugioh-export-currencies"
const exportCurrencies = [...document.querySelectorAll(".export-currencies input")]

const syncExportCurrencies = () => {
  const chosen = exportCurrencies.filter((box) => box.checked).map((box) => box.value)
  for (const box of exportCurrencies) {
    // Two at most, one at least.
    box.disabled = box.checked ? chosen.length === 1 : chosen.length >= 2
  }
  for (const link of document.querySelectorAll(".export-menu-list a")) {
    const url = new URL(link.href)
    url.searchParams.set("cur", chosen.join(","))
    link.href = url
  }
  try {
    localStorage.setItem(EXPORT_CURRENCY_KEY, chosen.join(","))
  } catch (_error) {
    // The picker still works when browser storage is unavailable.
  }
}

const handleExportMenu = (event) => {
  const menu = document.querySelector(".export-menu")
  if (!menu || !menu.open) {
    return
  }
  if (!menu.contains(event.target)) {
    menu.open = false
  }
}

const zoom = document.getElementById("zoom")
const handleZoom = (event) => {
  if (!zoom) {
    return
  }
  const open = event.target.closest(".zoom-open")
  if (open) {
    const img = open.querySelector("img")
    if (!img) {
      return
    }
    const view = zoom.querySelector("img")
    view.src = img.currentSrc || img.src
    view.alt = img.alt
    zoom.showModal()
    return
  }
  if (event.target === zoom) {
    zoom.close()
  }
}

const handlePriceToggle = (event) => {
  const button = event.target.closest("[data-hide-prices]")
  if (!button) {
    return
  }
  const hidden = button.getAttribute("aria-pressed") === "false"
  if (hidden) {
    document.cookie = "hide_prices=; Path=/; Max-Age=0"
    const url = new URL(window.location.href)
    url.searchParams.delete("public")
    window.location.assign(url.pathname + url.search + url.hash)
    return
  }
  document.cookie = "hide_prices=1; Path=/; Max-Age=31536000; SameSite=Lax"
  window.location.reload()
}

document.addEventListener("keydown", handleKeyDown)
document.addEventListener("click", handleRowClick)
document.addEventListener("click", handleCurrencySwitch)
document.addEventListener("click", handleExportMenu)
document.addEventListener("click", handleZoom)
document.addEventListener("click", handlePriceToggle)

if (exportCurrencies.length) {
  try {
    const saved = (localStorage.getItem(EXPORT_CURRENCY_KEY) || "").split(",")
    const known = exportCurrencies.filter((box) => saved.includes(box.value)).slice(0, 2)
    if (known.length) {
      exportCurrencies.forEach((box) => { box.checked = known.includes(box) })
    }
  } catch (_error) {
    // Keep the server-rendered defaults.
  }
  exportCurrencies.forEach((box) => box.addEventListener("change", syncExportCurrencies))
  syncExportCurrencies()
}

const currencySwitch = document.querySelector(".currency-switch")
if (currencySwitch) {
  let savedCurrency = "usd"
  try {
    savedCurrency = localStorage.getItem(CURRENCY_STORAGE_KEY) || "usd"
  } catch (_error) {
    // Keep the server-rendered USD default.
  }
  setCollectionCurrency(savedCurrency)
}

const job = document.getElementById("job-status")
if (job) {
  const poll = async () => {
    const res = await fetch("/api/status")
    const data = await res.json()
    job.textContent = data.message + (data.running ? " …" : "")
    if (data.running) {
      setTimeout(poll, 2000)
    }
  }
  setTimeout(poll, 2000)
}

const handleCardSearch = async (event) => {
  const input = event.target
  if (!input.classList.contains("card-search")) {
    return
  }
  const q = input.value.trim()
  const select = document.getElementById(input.dataset.results)
  if (!select) {
    return
  }
  if (q.length < 2) {
    select.innerHTML = ""
    return
  }
  const res = await fetch(`/api/search-cards?q=${encodeURIComponent(q)}`)
  const data = await res.json()
  select.innerHTML = ""
  for (const row of data.results) {
    const opt = document.createElement("option")
    opt.value = row.printing_id
    opt.textContent = `${row.name} · ${row.set_code} · ${row.rarity || ""}`
    select.appendChild(opt)
  }
  if (select.options.length) {
    select.selectedIndex = 0
  }
}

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
  if (!["usd", "eur", "try"].includes(currency)) {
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

document.addEventListener("input", handleCardSearch)
document.addEventListener("keydown", handleKeyDown)
document.addEventListener("click", handleRowClick)
document.addEventListener("click", handleCurrencySwitch)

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

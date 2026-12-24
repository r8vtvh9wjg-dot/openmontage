const $ = (s) => document.querySelector(s);
const state = { deals: [], me: null, shop: null, calc: null };
const markers = new Map();

const map = L.map("map").setView([35.24, 33.45], 9);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19, attribution: "&copy; OpenStreetMap katkıcıları",
}).addTo(map);
const layer = L.layerGroup().addTo(map);

const money = (v, c) => new Intl.NumberFormat("tr-TR", { style: "currency", currency: c, maximumFractionDigits: 2 }).format(v);
const pct = (d) => Math.floor((1 - d.new_price / d.old_price) * 100);
const km = (d) => state.me ? map.distance(state.me, [d.lat, d.lng]) / 1000 : null;
const fold = (s) => s.toLocaleLowerCase("tr-TR");

// Kullanıcı metni her zaman textContent ile yazılır, HTML olarak yorumlanmaz.
function el(tag, props = {}, ...kids) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...kids);
  return node;
}

function voter() {
  let id = localStorage.getItem("voter");
  if (!id) {
    id = [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");
    localStorage.setItem("voter", id);
  }
  return id;
}

async function api(path, body) {
  const res = await fetch(path, body && {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "Kayıt artık yok");
  return data;
}

function position() {
  return new Promise((ok, fail) => {
    if (!navigator.geolocation) return fail(new Error("Bu cihaz konum vermiyor"));
    navigator.geolocation.getCurrentPosition(
      (p) => ok([p.coords.latitude, p.coords.longitude]),
      () => fail(new Error("Konum alınamadı. Tarayıcı iznini kontrol et.")), { timeout: 10000 });
  });
}

function visible() {
  const q = fold($("#q").value.trim()), city = $("#city").value, min = +$("#min").value, sort = $("#sort").value;
  const rows = state.deals.filter((d) =>
    (!city || d.city === city) && pct(d) >= min && (!q || fold(`${d.title} ${d.store}`).includes(q)));
  if (sort === "pct") rows.sort((a, b) => pct(b) - pct(a));
  if (sort === "near" && state.me) rows.sort((a, b) => km(a) - km(b));
  return rows;
}

function card(d) {
  const away = km(d);
  const place = [d.store, d.city, away !== null && `${d.exact ? "" : "yaklaşık "}${away.toFixed(1)} km`].filter(Boolean).join(" · ");
  const vote = (kind, text) => el("button", {
    type: "button", textContent: text,
    onclick: async () => {
      try { await api(`/api/deals/${d.id}/vote`, { voter: voter(), kind }); await load(); }
      catch (e) { $("#status").textContent = e.message; }
    },
  });
  const show = el("button", {
    type: "button", className: "title", textContent: d.title,
    onclick: () => { map.setView([d.lat, d.lng], 15); markers.get(d.id)?.openPopup(); },
  });
  const item = el("li", {},
    el("div", { className: "top" }, show, el("strong", { className: "pct", textContent: `%${pct(d)}` })),
    el("div", { className: "price" }, el("b", { textContent: money(d.new_price, d.currency) }), " ",
      el("s", { textContent: money(d.old_price, d.currency) })),
    el("div", { className: "meta", textContent: place }));
  if (d.demo) item.append(el("div", { className: "demo", textContent: "Örnek kayıt, gerçek değil" }));
  if (d.note) item.append(el("div", { className: "note", textContent: d.note }));
  item.append(
    el("div", { className: "meta", textContent: `Son gün ${d.expires.split("-").reverse().join(".")}` }),
    el("div", { className: "actions" }, vote("var", `Hâlâ var (${d.var_count})`),
      vote("bitti", `Bitti (${d.gone_count})`),
      el("button", { type: "button", textContent: "Kâr hesabı", onclick: () => openCalc(d) })));
  return item;
}

function render() {
  const rows = visible();
  $("#list").replaceChildren(...rows.map(card));
  $("#status").textContent = rows.length ? `${rows.length} fırsat`
    : state.deals.length ? "Bu filtreye uyan fırsat yok." : "Henüz fırsat yok. İlkini sen bildir.";
  layer.clearLayers(); markers.clear();
  for (const d of rows) {
    const label = el("span", { textContent: `%${pct(d)}` });
    const popup = el("div", {}, el("b", { textContent: d.title }), el("br"), `${d.store}: ${money(d.new_price, d.currency)}`);
    if (!d.exact) popup.append(el("br"), "Konum yaklaşık (şehir merkezi)");
    markers.set(d.id, L.marker([d.lat, d.lng], {
      title: d.title, icon: L.divIcon({ className: "pin", html: label, iconSize: [46, 26] }),
    }).bindPopup(popup).addTo(layer));
  }
}

async function load() {
  const data = await api("/api/deals");
  state.deals = data.deals;
  if ($("#city").options.length === 1) {
    for (const name of Object.keys(data.cities)) {
      $("#city").add(new Option(name, name));
      $("#form").elements.city.add(new Option(name, name));
    }
  }
  render();
}

function openCalc(d) {
  const f = $("#calc").elements;
  state.calc = d;
  $("#calc-item").textContent = `${d.title}, alış ${money(d.new_price, d.currency)}`;
  f.sale.value = "";
  updateCalc();
  $("#calc-dialog").showModal();
}

function updateCalc() {
  const f = $("#calc").elements, d = state.calc, out = $("#calc-out");
  const n = (k) => Math.max(0, +f[k].value || 0);
  const v = { cost: d.new_price, qty: n("qty"), sold: n("sold"), sale: n("sale"), fee: n("fee"), ship: n("ship"), other: n("other") };
  out.className = "";
  if (!f.sale.value) { out.textContent = "Birim satış fiyatını yaz."; return; }
  if (v.sold > v.qty) { out.textContent = "Satılan adet, alınan adetten fazla olamaz."; return; }
  const r = profit(v);
  out.className = r.net >= 0 ? "good" : "bad";
  const even = r.breakEven === null || r.breakEven > v.qty ? "Bu fiyatla hepsi satılsa da zarar."
    : `Başa baş: ${r.breakEven} satış.`;
  out.textContent = `${r.net >= 0 ? "Net kâr" : "Net zarar"} ${money(Math.abs(r.net), d.currency)}. Toplam gider ${money(r.spent, d.currency)}. ${even}`;
}

$("#filters").addEventListener("submit", (e) => e.preventDefault());
$("#filters").addEventListener("input", render);
$("#sort").addEventListener("change", async () => {
  if ($("#sort").value !== "near" || state.me) return;
  try { state.me = await position(); render(); }
  catch (e) { $("#sort").value = "new"; render(); $("#status").textContent = e.message; }
});
$("#calc").addEventListener("input", updateCalc);
$("#add").onclick = () => { $("#form-msg").textContent = ""; $("#form-dialog").showModal(); };
$("[data-close]").onclick = () => $("#form-dialog").close();
$("#locate").onclick = async () => {
  try { state.shop = await position(); $("#form-msg").textContent = "Konum eklendi."; }
  catch (e) { $("#form-msg").textContent = e.message; }
};
$("#form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  if (state.shop) [data.lat, data.lng] = state.shop;
  try {
    await api("/api/deals", data);
    e.target.reset(); state.shop = null;
    $("#form-dialog").close();
    await load();
  } catch (err) { $("#form-msg").textContent = err.message; }
});
load().catch(() => { $("#status").textContent = "Fırsatlar yüklenemedi. Sayfayı yenile."; });

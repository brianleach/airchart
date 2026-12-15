// Each archive page sets window.ARCHIVE: { data: url, regions: { CODE: display name } }.
const ARCHIVE = window.ARCHIVE || {};
const DATA_URL = ARCHIVE.data;
// Matches config.REVIEW_THRESHOLD: entries below it are in the review queue and are marked as uncertain.
const REVIEW_THRESHOLD = 0.75;

const REGIONS = ARCHIVE.regions || {};
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
  "November", "December"];

const $ = (id) => document.getElementById(id);

function formatDate(iso) {
  if (!iso) return "Undated";
  const [y, m, d] = iso.split("-");
  if (!m) return y;
  const month = MONTHS[Number(m) - 1];
  return d ? `${month} ${Number(d)}, ${y}` : `${month} ${y}`;
}

// Every value from the archive goes through text nodes, never innerHTML: titles came from OCR and speech.
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else node.setAttribute(k, v);
  }
  for (const c of children) node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return node;
}

function artist(e) { return e.artist_normalized || e.artist_raw; }
function song(e) { return e.song_normalized || e.song_raw; }

function uncertain(e) { return e.confidence < REVIEW_THRESHOLD; }

function watchLink(e) {
  if (!e.source_url) return "";
  const label = e.source_timestamp ? `Watch at ${e.source_timestamp}` : "Watch source";
  return el("a", { href: e.source_url, target: "_blank", rel: "noopener noreferrer", class: "watch" }, label);
}

function entryRow(e) {
  const li = el("li", { class: uncertain(e) ? "entry uncertain" : "entry", value: e.rank });
  li.append(
    el("span", { class: "rank", "aria-hidden": "true" }, e.rank),
    el("span", { class: "who" }, el("strong", {}, artist(e)), el("span", { class: "song" }, song(e))),
  );
  if (uncertain(e)) li.append(el("span", { class: "flag", title: "Low confidence: in the review queue" }, "unconfirmed"));
  const link = watchLink(e);
  if (link) li.append(link);
  return li;
}

function renderBroadcasts(broadcasts) {
  const root = $("broadcasts");
  const tpl = $("broadcast-tpl");
  root.replaceChildren();
  for (const b of broadcasts) {
    const node = tpl.content.cloneNode(true);
    node.querySelector("article").id = `b-${b.broadcast_id}`;
    node.querySelector("h2").textContent = formatDate(b.air_date);
    const host = b.vj ? `, hosted by ${b.vj}` : "";
    node.querySelector(".sub").textContent = `${REGIONS[b.region] || b.region}${host}`;
    const chart = node.querySelector(".chart");
    for (const e of [...b.entries].sort((a, z) => a.rank - z.rank)) chart.append(entryRow(e));
    node.querySelector(".notes").textContent = b.notes || "";
    root.append(node);
  }
}

// Fold case and accents so "motley" finds "Mötley Crüe" and "beyonce" finds "Beyoncé".
function fold(text) {
  return (text || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLocaleLowerCase();
}

function matches(text, q) { return fold(text).includes(q); }

function applyFilters(all) {
  const q = fold($("q").value.trim());
  const region = $("region").value;
  const year = $("year").value;

  const inScope = all.filter((b) => (!region || b.region === region) && (!year || (b.air_date || "").startsWith(year)));

  if (!q) {
    $("results").hidden = true;
    $("results-body").replaceChildren();
    $("broadcasts").hidden = false;
    renderBroadcasts(inScope);
    const n = inScope.length;
    $("status").textContent = `${n} broadcast${n === 1 ? "" : "s"}`;
    return;
  }

  const rows = [];
  for (const b of inScope) {
    for (const e of b.entries) {
      if ([artist(e), song(e), e.artist_raw, e.song_raw].some((t) => matches(t, q))) rows.push({ b, e });
    }
  }
  rows.sort((x, y) => (x.b.air_date || "9999").localeCompare(y.b.air_date || "9999") || x.e.rank - y.e.rank);

  const body = $("results-body");
  body.replaceChildren(...rows.map(({ b, e }) => {
    const tr = el("tr", { class: uncertain(e) ? "uncertain" : "" });
    const dateLink = el("a", { href: `#b-${b.broadcast_id}` }, formatDate(b.air_date));
    dateLink.addEventListener("click", (ev) => {
      ev.preventDefault();
      $("q").value = "";
      applyFilters(all);
      document.getElementById(`b-${b.broadcast_id}`)?.scrollIntoView({ behavior: "smooth" });
    });
    tr.append(
      el("td", {}, dateLink),
      el("td", {}, REGIONS[b.region] || b.region),
      el("td", { class: "num" }, `#${e.rank}`),
      el("td", {}, artist(e)),
      el("td", {}, song(e), uncertain(e) ? el("span", { class: "flag" }, "unconfirmed") : ""),
      el("td", {}, watchLink(e)),
    );
    return tr;
  }));
  $("results").hidden = rows.length === 0;
  $("broadcasts").hidden = true;
  $("status").textContent = rows.length
    ? `${rows.length} entr${rows.length === 1 ? "y" : "ies"} matching "${$("q").value.trim()}"`
    : `No entries match "${$("q").value.trim()}"`;
}

function fillYears(all) {
  const years = [...new Set(all.map((b) => (b.air_date || "").slice(0, 4)).filter(Boolean))].sort();
  $("year").append(...years.map((y) => el("option", { value: y }, y)));
}

async function main() {
  let all;
  try {
    const res = await fetch(DATA_URL);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    all = await res.json();
  } catch (err) {
    $("status").textContent = `Could not load the archive (${err.message}).`;
    return;
  }
  all.sort((a, z) => (a.air_date || "9999").localeCompare(z.air_date || "9999"));
  fillYears(all);
  const entries = all.reduce((n, b) => n + b.entries.length, 0);
  $("meta").textContent = `${all.length} broadcasts, ${entries} chart entries.`;
  for (const id of ["q", "region", "year"]) $(id).addEventListener("input", () => applyFilters(all));
  applyFilters(all);
}

main();

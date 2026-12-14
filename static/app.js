// Hackathon Radar web UI. Plain JavaScript, no build step.
// Every value shown comes from a page TinyFish read; it is inserted with textContent (never innerHTML).
"use strict";

const $ = (id) => document.getElementById(id);
const state = { meta: null, interests: new Set(), scan: null, view: "list", calMonth: null, started: 0, timer: null };

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "href") { if (/^https?:\/\//i.test(v)) el.href = v; }
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}
const link = (url, text, cls) => (url && /^https?:\/\//i.test(url) ? h("a", { href: url, target: "_blank", rel: "noopener noreferrer", class: cls }, text) : null);
const nice = (s) => (s || "").replace(/_/g, " ");
const host = (u) => { try { return new URL(u).hostname.replace(/^www\./, ""); } catch { return u; } };
const fmtDate = (iso) => {
  if (!iso || iso === "not stated") return "not stated";
  const hasTime = iso.length > 10;
  const d = new Date(hasTime ? iso : iso + "T00:00:00+05:30");
  const opts = { day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" };
  if (hasTime) Object.assign(opts, { hour: "2-digit", minute: "2-digit" });
  return d.toLocaleString("en-IN", opts) + (hasTime ? " IST" : "");
};

// ---------------------------------------------------------------- form
async function loadMeta() {
  const res = await fetch("/api/meta");
  state.meta = await res.json();
  const ks = $("keyStatus");
  ks.textContent = state.meta.tinyfish_key_configured ? "TinyFish connected" : "TINYFISH_API_KEY missing: see README";
  ks.classList.toggle("bad", !state.meta.tinyfish_key_configured);

  state.meta.defaults.interests.forEach((t) => state.interests.add(t));
  const box = $("interests");
  for (const [tag, label] of Object.entries(state.meta.interests)) {
    const b = h("button", { type: "button", class: "chip" + (state.interests.has(tag) ? " on" : ""), "data-tag": tag }, label);
    b.addEventListener("click", () => {
      if (state.interests.has(tag)) state.interests.delete(tag); else state.interests.add(tag);
      b.classList.toggle("on", state.interests.has(tag));
    });
    box.append(b);
  }
  const sbox = $("sources");
  for (const s of state.meta.sources) {
    sbox.append(h("label", {}, h("input", { type: "checkbox", value: s.id, ...(s.enabled ? { checked: "" } : {}) }), s.label, h("span", { class: "kind" }, s.kind)));
  }
}

function readRequest() {
  const women = $("women").value;
  return {
    window_days: Number($("windowDays").value),
    interests: [...state.interests],
    mode: $("mode").value,
    region: $("region").value.trim(),
    profile: {
      institution: $("institution").value.trim(),
      year_of_study: Number($("year").value),
      degree_level: $("degree").value,
      team_size: Number($("team").value) || 1,
      women_only_eligible: women === "" ? null : women === "yes",
    },
    sources: [...document.querySelectorAll("#sources input:checked")].map((i) => i.value),
  };
}

// ---------------------------------------------------------------- scan (streamed NDJSON)
async function startScan(ev) {
  ev.preventDefault();
  const req = readRequest();
  if (!req.interests.length) return alert("Pick at least one interest.");
  if (!req.sources.length) return alert("Pick at least one source.");
  $("scanBtn").disabled = true;
  $("scanBtn").textContent = "Scanning the live web…";
  $("empty").classList.add("hidden");
  $("progress").classList.remove("hidden");
  $("log").replaceChildren();
  $("partialList").replaceChildren();
  $("partial").classList.add("hidden");
  state.started = Date.now();
  clearInterval(state.timer);
  state.timer = setInterval(() => ($("elapsed").textContent = `${Math.round((Date.now() - state.started) / 1000)} s`), 1000);

  try {
    const res = await fetch("/api/scan", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(req) });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(typeof err.detail === "string" ? err.detail : JSON.stringify(err.detail || err));
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let nl;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (line) handle(JSON.parse(line));
      }
    }
  } catch (e) {
    addLog("Scan failed: " + e.message);
  } finally {
    clearInterval(state.timer);
    $("scanBtn").disabled = false;
    $("scanBtn").textContent = "Scan the live web";
  }
}

const sourceRows = {};
function handle(msg) {
  if (msg.type === "start") {
    $("sourceRows").replaceChildren();
    for (const s of msg.sources) upsertSource(s);
  } else if (msg.type === "source") upsertSource(msg.source);
  else if (msg.type === "log" || msg.type === "stage") addLog(msg.message);
  else if (msg.type === "partial") {
    $("partial").classList.remove("hidden");
    for (const e of msg.events) $("partialList").append(h("li", {}, e.name, h("span", { class: "muted" }, ` · ${e.source}`)));
  } else if (msg.type === "done") {
    addLog(`Done in ${Math.round((Date.now() - state.started) / 1000)} s.`);
    state.scan = msg.result;
    $("rescoreBtn").disabled = false;
    render();
  }
}

function upsertSource(s) {
  let row = sourceRows[s.source];
  if (!row || !row.isConnected) {
    row = h("div", { class: "srow" });
    sourceRows[s.source] = row;
    $("sourceRows").append(row);
  }
  const right = s.status === "running" ? "working…" : s.status === "pending" ? "queued" :
    `${s.events_found} events${s.duration_s != null ? ` · ${s.duration_s}s` : ""}`;
  row.replaceChildren(...[
    h("span", { class: "dot " + s.status }),
    h("span", {}, h("b", {}, s.label), s.method ? h("span", { class: "muted" }, ` · ${s.method}`) : null),
    h("span", { class: "muted" }, right),
    s.message && s.status !== "running" ? h("div", { class: "msg" }, s.message) : null,
  ].filter(Boolean));
}
function addLog(t) { $("log").append(h("li", {}, t)); }

async function rescore() {
  if (!state.scan) return;
  const req = readRequest();
  if (!req.interests.length) return alert("Pick at least one interest.");
  const res = await fetch(`/api/scan/${state.scan.scan_id}/rescore`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(req) });
  if (!res.ok) return alert("Could not re-rank: " + (await res.text()));
  state.scan = await res.json();
  render();
}

// ---------------------------------------------------------------- results
function filtered() {
  const q = $("q").value.trim().toLowerCase();
  const fe = $("fElig").value, fs = $("fStatus").value, fm = $("fMode").value, ft = $("fType").value;
  return state.scan.events.filter((e) => {
    if (fe === "hide_not" && e.eligibility_label === "not_eligible") return false;
    if (fe && fe !== "hide_not" && e.eligibility_label !== fe) return false;
    if (fs && e.status !== fs) return false;
    if (fm && e.mode !== fm) return false;
    if (ft && e.type !== ft) return false;
    if (q && ![e.event_name, e.organiser, e.venue, ...(e.themes || [])].join(" ").toLowerCase().includes(q)) return false;
    return true;
  });
}

function render() {
  const r = state.scan;
  $("summary").classList.remove("hidden");
  $("toolbar").classList.remove("hidden");
  const s = r.stats || {};
  const okSources = r.sources.filter((x) => x.status === "ok").length;
  $("stats").replaceChildren(
    ...[
      [r.events.length, "upcoming events"],
      [r.events.filter((e) => e.status === "open").length, "verified open"],
      [r.events.filter((e) => ["eligible", "likely_eligible"].includes(e.eligibility_label)).length, "you can likely join"],
      [`${okSources}/${r.sources.length}`, "sources returned events"],
      [s.duplicates_merged ?? 0, "duplicates merged"],
      [`${s.tinyagent_runs ?? 0} / ${s.tinyfetch_urls ?? 0} / ${s.tinysearch_calls ?? 0}`, "TinyAgent / Fetch URLs / Search"],
    ].map(([n, l]) => h("div", { class: "stat" }, h("b", {}, n), h("span", {}, l))),
  );
  $("explanation").textContent = `${r.explanation} Scanned ${fmtDate(r.started_at)}.`;
  for (const [id, ext] of [["xCsv", "csv"], ["xJson", "json"], ["xIcs", "ics"]]) $(id).href = `/api/scan/${r.scan_id}/export.${ext}`;

  const list = filtered();
  const results = $("results");
  results.replaceChildren();
  $("calendar").classList.toggle("hidden", state.view !== "calendar");
  results.classList.toggle("hidden", state.view !== "list");
  if (state.view === "list") {
    if (!list.length) results.append(h("div", { class: "panel" }, r.events.length ? "No events match these filters." : r.explanation));
    list.forEach((e, i) => results.append(card(e, i + 1)));
  } else renderCalendar(list);

  const ex = r.excluded || [];
  $("excludedBox").classList.toggle("hidden", !ex.length);
  $("excludedTitle").textContent = `Closed, cancelled or outside the window (${ex.length}): shown for transparency, never as open`;
  $("excluded").replaceChildren(...ex.map((e) => card(e, null, true)));
}

function card(e, n, dim) {
  const urgent = e.days_remaining !== null && e.days_remaining <= 3 && e.status === "open";
  const deadline = e.registration_deadline === "not stated" ? "not stated"
    : `${fmtDate(e.registration_deadline)}${e.days_remaining !== null && e.days_remaining >= 0 ? ` (${e.days_remaining} days left)` : ""}`;
  const dates = e.start_date ? fmtDate(e.start_date) + (e.end_date && e.end_date !== e.start_date ? ` → ${fmtDate(e.end_date)}` : "") : "not stated";
  return h("article", { class: "card" + (dim ? " dim" : "") },
    h("div", { class: "rank" },
      n ? h("div", { class: "n" }, `#${n}`) : null,
      h("div", { class: "score" }, Math.round(e.rank_score)),
      h("div", { class: "bar" }, h("i", { style: `width:${Math.max(0, Math.min(100, e.rank_score))}%` })),
    ),
    h("div", {},
      h("h3", {}, e.event_name),
      h("div", { class: "org" }, e.organiser === "not stated" ? "Organiser not stated" : e.organiser),
      h("div", { class: "pills" },
        h("span", { class: "pill " + e.status, title: e.status_reason }, e.status === "open" ? "✓ open (verified)" : e.status),
        h("span", { class: "pill " + e.eligibility_label }, nice(e.eligibility_label)),
        h("span", { class: "pill" }, e.type),
        h("span", { class: "pill" }, e.mode),
        urgent ? h("span", { class: "pill urgent" }, e.days_remaining === 0 ? "closes today" : `closes in ${e.days_remaining}d`) : null,
      ),
      h("div", { class: "facts" },
        h("div", {}, h("b", {}, "Dates"), dates),
        h("div", {}, h("b", {}, "Register by"), deadline),
        h("div", {}, h("b", {}, "Where"), e.venue === "not stated" ? e.region : e.venue),
        h("div", {}, h("b", {}, "Team"), e.team_size),
        h("div", {}, h("b", {}, "Fee"), e.fee),
        h("div", {}, h("b", {}, "Prizes"), e.prize_pool),
      ),
      e.themes && e.themes.length ? h("div", { class: "themes" }, e.themes.map((t) => h("span", {}, t))) : null,
      h("div", { class: "reason" }, h("b", {}, "Eligibility: "), e.eligibility_reason,
        e.eligibility_text !== "not stated" ? h("div", { class: "muted" }, "Source says: ", h("q", {}, e.eligibility_text)) : null),
      h("div", { class: "why" }, h("b", {}, "Why this rank: "), e.rank_rationale),
      h("div", { class: "actions" },
        link(e.status === "open" ? e.registration_url : null, "Register on official page ↗", "go"),
        link(e.event_url, "Event page ↗"),
        h("span", { class: "muted" }, e.status_reason),
      ),
      h("div", { class: "prov" }, "Found on: ",
        e.sources.flatMap((s, i) => [i ? ", " : "", link(s.url, `${s.source} (${host(s.url)})`) || s.source]),
        ` · retrieved ${fmtDate(e.retrieved_at)}`, e.verified_at ? ` · link checked ${fmtDate(e.verified_at)}` : ""),
      e.notes && e.notes.length ? h("div", { class: "notes" }, "⚠ " + e.notes.join(" ")) : null,
    ),
  );
}

// ---------------------------------------------------------------- calendar view
function renderCalendar(list) {
  const cal = $("calendar");
  const nowIst = new Date(new Date().toLocaleString("en-US", { timeZone: "Asia/Kolkata" }));
  if (!state.calMonth) state.calMonth = new Date(nowIst.getFullYear(), nowIst.getMonth(), 1);
  const m = state.calMonth;
  const byDay = {};
  const add = (iso, e, kind) => { if (!iso || iso === "not stated") return; const k = iso.slice(0, 10); (byDay[k] ||= []).push([e, kind]); };
  list.forEach((e) => { add(e.start_date, e, "start"); add(e.registration_deadline, e, "dl"); });

  const first = new Date(m.getFullYear(), m.getMonth(), 1);
  const startOffset = (first.getDay() + 6) % 7; // Monday first
  const gridStart = new Date(first); gridStart.setDate(1 - startOffset);
  const key = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const todayKey = key(nowIst);
  const cells = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d) => h("div", { class: "dow" }, d));
  for (let i = 0; i < 42; i++) {
    const d = new Date(gridStart); d.setDate(gridStart.getDate() + i);
    const k = key(d);
    cells.push(h("div", { class: "day" + (d.getMonth() !== m.getMonth() ? " out" : "") + (k === todayKey ? " today" : "") },
      h("div", {}, d.getDate()),
      (byDay[k] || []).map(([e, kind]) => {
        const label = kind === "dl" ? `⏰ ${e.event_name}` : e.event_name;
        return link(e.registration_url || e.event_url, label, "ev" + (kind === "dl" ? " dl" : "")) || h("span", { class: "ev" + (kind === "dl" ? " dl" : "") }, label);
      })));
  }
  const nav = (delta) => () => { state.calMonth = new Date(m.getFullYear(), m.getMonth() + delta, 1); render(); };
  cal.replaceChildren(
    h("div", { class: "calhead" },
      h("button", { type: "button", class: "btn", onclick: nav(-1) }, "‹ Prev"),
      h("b", {}, m.toLocaleString("en-IN", { month: "long", year: "numeric" })),
      h("button", { type: "button", class: "btn", onclick: nav(1) }, "Next ›")),
    h("div", { class: "calgrid" }, cells),
    h("p", { class: "muted" }, "Blue: event starts · Red ⏰: registration deadline. Times are IST."),
  );
}

// ---------------------------------------------------------------- wiring
$("windowDays").addEventListener("input", (e) => ($("windowOut").textContent = `${e.target.value} days`));
$("scanForm").addEventListener("submit", startScan);
$("rescoreBtn").addEventListener("click", rescore);
for (const id of ["q", "fElig", "fStatus", "fMode", "fType"]) $(id).addEventListener("input", () => state.scan && render());
document.querySelectorAll(".seg button").forEach((b) => b.addEventListener("click", () => {
  state.view = b.dataset.view;
  document.querySelectorAll(".seg button").forEach((x) => x.classList.toggle("on", x === b));
  if (state.scan) render();
}));
$("xDigest").addEventListener("click", async () => {
  if (!state.scan) return;
  const text = await (await fetch(`/api/scan/${state.scan.scan_id}/digest.txt`)).text();
  try { await navigator.clipboard.writeText(text); $("xDigest").textContent = "Copied ✓"; }
  catch { window.prompt("Copy the digest:", text); }
  setTimeout(() => ($("xDigest").textContent = "Copy digest"), 2000);
});
loadMeta();

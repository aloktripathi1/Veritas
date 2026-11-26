/* Veritas UI. No build step, no dependencies. Every value from the server is inserted with textContent or escaped first;
   the page is served with a CSP that forbids inline script, so a malicious brief or quote cannot run code. */
"use strict";

function esc(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

/* Inline markdown on an already-escaped line: citations become hoverable chips, then **bold**, `code`, _emphasis_. */
function inline(escaped) {
  return escaped
    .replace(/\[(E\d+|C\d+)\]/g, '<span class="cite" tabindex="0" data-id="$1">$1</span>')
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>");
}

/* Minimal, safe markdown: #, ##, ### headings, "- " lists, paragraphs, a whole-line _italic_ audit note. Escapes first. */
function mdToHtml(text) {
  const out = [];
  let list = false;
  const close = () => { if (list) { out.push("</ul>"); list = false; } };
  for (const raw of String(text).split("\n")) {
    const line = esc(raw.trimEnd());
    let m;
    if ((m = /^(#{1,3})\s+(.*)$/.exec(line))) { close(); out.push(`<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`); }
    else if ((m = /^[-*]\s+(.*)$/.exec(line))) { if (!list) { out.push("<ul>"); list = true; } out.push(`<li>${inline(m[1])}</li>`); }
    else if (!line.trim()) { close(); }
    else if ((m = /^_(.*)_$/.exec(line))) { close(); out.push(`<p class="muted"><em>${inline(m[1])}</em></p>`); }
    else { close(); out.push(`<p>${inline(line)}</p>`); }
  }
  close();
  return out.join("\n");
}

function fmtMoney(x) { return x == null ? "n/a" : "$" + Number(x).toFixed(4).replace(/0+$/, "0").replace(/\.0$/, ".00"); }

if (typeof module !== "undefined") { module.exports = { esc, inline, mdToHtml, fmtMoney }; }

if (typeof document !== "undefined") {
  (function () {
    const $ = (id) => document.getElementById(id);
    const KEY = "veritas_key";
    let key = null;
    try { key = sessionStorage.getItem(KEY); } catch (e) { key = null; }
    let current = null;       // {run, evidence, calcs, conflicts}
    let pollTimer = null;

    function setHealth(text, cls) { const h = $("health"); h.textContent = text; h.className = "badge " + cls; }
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

    /* The free host sleeps when idle and takes about a minute to wake. Retry, and say so, instead of showing a broken page. */
    async function waitForServer() {
      const t0 = Date.now();
      const banner = $("wake");
      for (;;) {
        try {
          const r = await fetch("/healthz", { cache: "no-store" });
          if (r.ok) { banner.hidden = true; setHealth("server ready", "ok"); return true; }
          setHealth("database waking", "wait");
        } catch (e) { setHealth("server waking", "wait"); }
        banner.hidden = false;
        banner.textContent = "Waking the server up (free tier, usually about a minute). Waited " + Math.round((Date.now() - t0) / 1000) + " s. This page retries by itself.";
        if (Date.now() - t0 > 300000) { banner.textContent = "The server did not come up after 5 minutes. Reload later."; setHealth("unavailable", "bad"); return false; }
        await sleep(3000);
      }
    }

    async function api(path, opts) {
      opts = opts || {};
      const headers = Object.assign({ Authorization: "Bearer " + key }, opts.body ? { "Content-Type": "application/json" } : {}, opts.headers || {});
      for (let attempt = 0; ; attempt++) {
        let r;
        try { r = await fetch(path, Object.assign({}, opts, { headers })); }
        catch (e) { if (attempt < 3) { await waitForServer(); continue; } throw e; }
        if ((r.status === 502 || r.status === 503) && attempt < 3) { await waitForServer(); continue; }
        let body = null;
        try { body = await r.json(); } catch (e) { body = null; }
        return { status: r.status, body };
      }
    }

    function showGate(msg) {
      $("gate").hidden = false; $("app").hidden = true; $("forget").hidden = true;
      const e = $("keyerr"); e.hidden = !msg; e.textContent = msg || "";
    }

    async function enter() {
      const r = await api("/me/usage");
      if (r.status !== 200) {
        try { sessionStorage.removeItem(KEY); } catch (e) { /* storage may be blocked */ }
        key = null; showGate(r.status === 401 ? "That key was not accepted." : "Server error (" + r.status + ").");
        return;
      }
      $("gate").hidden = true; $("app").hidden = false; $("forget").hidden = false;
      renderUsage(r.body);
      await loadRuns();
      if (!$("runs").children.length) { $("empty").textContent = "No briefs yet. Run one on the left."; }
    }

    function renderUsage(u) {
      $("usage").textContent = "today: " + fmtMoney(u.usd) + " of " + fmtMoney(u.daily_usd) + ", " + u.runs + " run(s)" + (u.demo_mode ? " · demo mode: cached briefs only" : "");
    }
    async function refreshUsage() { const r = await api("/me/usage"); if (r.status === 200) renderUsage(r.body); }

    async function loadRuns() {
      const r = await api("/briefs?limit=50");
      const ul = $("runs"); ul.textContent = "";
      for (const x of (r.body || [])) {
        const li = document.createElement("li"), b = document.createElement("button");
        b.type = "button"; b.dataset.id = x.id;
        const st = document.createElement("span"); st.className = "st-" + x.status; st.textContent = x.status + (x.status === "done" ? (x.passed ? " ✓" : " ✗") : "");
        b.append(document.createTextNode(x.ticker + " · "), st);
        const when = document.createElement("div"); when.className = "muted"; when.textContent = String(x.created_at || "").replace("T", " ").slice(0, 16) + " · " + x.id;
        b.append(when);
        b.addEventListener("click", () => openRun(x.id));
        li.append(b); ul.append(li);
      }
    }

    async function openRun(id) {
      clearTimeout(pollTimer);
      for (const b of $("runs").querySelectorAll("button")) b.setAttribute("aria-current", String(b.dataset.id === id));
      const r = await api("/briefs/" + encodeURIComponent(id));
      if (r.status !== 200) { $("runmsg").textContent = "Could not load " + id + " (" + r.status + ")."; return; }
      current = { run: r.body, evidence: [], calcs: [], conflicts: [] };
      if (r.body.status === "done") {
        const e = await api("/briefs/" + encodeURIComponent(id) + "/evidence");
        if (e.status === 200) { current.evidence = e.body.evidence; current.calcs = e.body.calculations; current.conflicts = e.body.conflicts; }
      }
      renderView();
      if (r.body.status === "queued" || r.body.status === "running") pollTimer = setTimeout(() => openRun(id), 4000);
      else { loadRuns(); refreshUsage(); }
    }

    function el(tag, text, cls) { const n = document.createElement(tag); if (text != null) n.textContent = text; if (cls) n.className = cls; return n; }

    function chips(ids) {
      const f = document.createDocumentFragment();
      for (const id of ids) { const s = el("span", id, "cite"); s.tabIndex = 0; s.dataset.id = id; f.append(s, document.createTextNode(" ")); }
      return f;
    }

    function renderView() {
      const { run, evidence, calcs, conflicts } = current;
      $("empty").hidden = true; $("view").hidden = false;
      $("vtitle").textContent = run.ticker + " · " + run.status;
      $("vmeta").textContent = (run.source === "demo" ? "recorded demo run, not live data · " : "") + run.run_id;

      const brief = $("tab-brief");
      if (run.brief) brief.innerHTML = mdToHtml(run.brief);   // mdToHtml escapes everything first
      else brief.textContent = run.status === "failed" ? "Run failed: " + (run.error || "unknown error") : "Working... this page checks again every few seconds.";

      const ev = $("tab-evidence"); ev.textContent = "";
      if (!evidence.length) ev.textContent = "No evidence yet.";
      else {
        const wrap = el("div", null, "tablewrap"), t = document.createElement("table");
        t.innerHTML = "<thead><tr><th>id</th><th>doc</th><th>lines</th><th>metric</th><th>value</th><th>period</th><th>type</th><th>verbatim quote</th></tr></thead>";
        const tb = document.createElement("tbody");
        for (const e of evidence) {
          const tr = document.createElement("tr"); tr.id = "row-" + e.evidence_id;
          for (const v of [e.evidence_id, e.doc_id, e.line_start + (e.line_end !== e.line_start ? "-" + e.line_end : ""), e.metric, e.value == null ? "" : e.value + (e.unit ? " " + e.unit : ""), e.period, e.claim_type, e.quote]) tr.append(el("td", v));
          tb.append(tr);
        }
        t.append(tb); wrap.append(t); ev.append(wrap);
      }

      const cf = $("tab-conflicts"); cf.textContent = "";
      if (!conflicts.length) cf.textContent = "No cross-source conflicts were detected.";
      for (const c of conflicts) {
        const d = el("div", null, "conf");
        d.append(el("strong", c.kind.replace("_", " ") + ": " + c.metric + (c.period ? " (" + c.period + ")" : "")), el("div", "values: " + c.values.join(" vs ")), chips(c.evidence_ids), el("p", c.explanation, "muted"));
        cf.append(d);
      }

      const ca = $("tab-calcs"); ca.textContent = "";
      if (!calcs.length) ca.textContent = "No calculations.";
      const ul = document.createElement("ul");
      for (const c of calcs) { const li = el("li", c.text); li.prepend(chips([c.calc_id])); ul.append(li); }
      ca.append(ul);

      const rn = $("tab-run"); rn.textContent = "";
      const dl = document.createElement("dl");
      const rows = [["status", run.status], ["passed validation", run.passed == null ? "n/a" : String(run.passed)], ["source", run.source], ["LLM calls", run.llm_calls], ["repairs", run.repairs],
        ["seconds", run.seconds], ["input tokens", run.input_tokens], ["output tokens", run.output_tokens], ["cost", fmtMoney(run.cost_usd)], ["evidence items", run.evidence_count]];
      for (const [k, v] of rows) { dl.append(el("dt", k), el("dd", v == null ? "n/a" : String(v))); }
      rn.append(dl);
      for (const [label, list] of [["Errors", run.errors], ["Warnings", run.warnings]]) {
        if (list && list.length) { rn.append(el("h3", label)); const u = document.createElement("ul"); for (const i of list) u.append(el("li", i.code + ": " + i.message)); rn.append(u); }
      }
      if (run.error) rn.append(el("h3", "Error"), el("p", run.error));
    }

    /* hover or focus a citation chip: show the quote it points at, and highlight its evidence row */
    const tip = $("tip");
    function showTip(target) {
      if (!current) return;
      const id = target.dataset.id; tip.textContent = "";
      const e = current.evidence.find((x) => x.evidence_id === id), c = current.calcs.find((x) => x.calc_id === id);
      if (e) {
        tip.append(el("strong", id + " · " + e.doc_id + " lines " + e.line_start + (e.line_end !== e.line_start ? "-" + e.line_end : "")));
        tip.append(el("div", [e.metric, e.value == null ? "" : e.value + " " + e.unit, e.period, e.claim_type].filter(Boolean).join(" · "), "muted"));
        tip.append(el("q", e.quote));
        const row = document.getElementById("row-" + id); if (row) row.classList.add("hl");
      } else if (c) { tip.append(el("strong", id + " · calculated in code")); tip.append(el("div", c.text)); }
      else { tip.append(el("span", id + ": not available (the run is not finished or the item was not stored)")); }
      target.classList.add("hl"); tip.hidden = false;
      const r = target.getBoundingClientRect();
      tip.style.left = Math.max(8, Math.min(r.left, window.innerWidth - tip.offsetWidth - 8)) + "px";
      tip.style.top = (r.bottom + 6 + tip.offsetHeight > window.innerHeight ? Math.max(8, r.top - tip.offsetHeight - 6) : r.bottom + 6) + "px";
    }
    function hideTip(target) { tip.hidden = true; target.classList.remove("hl"); for (const r of document.querySelectorAll("tr.hl")) r.classList.remove("hl"); }
    document.addEventListener("mouseover", (ev) => { const t = ev.target.closest && ev.target.closest(".cite"); if (t) showTip(t); });
    document.addEventListener("mouseout", (ev) => { const t = ev.target.closest && ev.target.closest(".cite"); if (t) hideTip(t); });
    document.addEventListener("focusin", (ev) => { const t = ev.target.closest && ev.target.closest(".cite"); if (t) showTip(t); });
    document.addEventListener("focusout", (ev) => { const t = ev.target.closest && ev.target.closest(".cite"); if (t) hideTip(t); });

    for (const b of document.querySelectorAll(".tabs button")) {
      b.addEventListener("click", () => {
        for (const x of document.querySelectorAll(".tabs button")) x.setAttribute("aria-selected", String(x === b));
        for (const t of document.querySelectorAll(".tab")) t.hidden = t.id !== "tab-" + b.dataset.tab;
      });
    }

    $("keyform").addEventListener("submit", (ev) => {
      ev.preventDefault(); key = $("keyin").value.trim(); $("keyin").value = "";
      try { sessionStorage.setItem(KEY, key); } catch (e) { /* storage may be blocked; the key then lives in memory only */ }
      enter();
    });
    $("forget").addEventListener("click", () => { try { sessionStorage.removeItem(KEY); } catch (e) { /* ignore */ } key = null; current = null; $("view").hidden = true; showGate(""); });

    $("runform").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const btn = $("runbtn"), msg = $("runmsg"); btn.disabled = true; msg.textContent = "Submitting...";
      const r = await api("/briefs", { method: "POST", headers: { "Idempotency-Key": "ui-" + Date.now() + "-" + Math.random().toString(36).slice(2, 8) },
        body: JSON.stringify({ ticker: $("ticker").value.trim(), company: $("company").value.trim(), docs_dir: $("docs").value.trim(), use_entailment: $("entail").checked, engine: "graph" }) });
      btn.disabled = false;
      if (r.status === 200 || r.status === 202) {
        msg.textContent = r.status === 200 ? "Demo mode: showing the cached brief." : "Queued. A live run takes about two minutes.";
        await loadRuns(); openRun(r.body.run_id);
      } else {
        const d = r.body && r.body.detail; msg.textContent = r.status + ": " + (typeof d === "string" ? d : JSON.stringify(d || r.body));
      }
    });

    (async function start() {
      if (!(await waitForServer())) return;
      if (key) enter(); else showGate("");
    })();
  })();
}

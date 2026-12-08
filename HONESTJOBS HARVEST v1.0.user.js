// ==UserScript==
// @name         HONESTJOBS HARVEST v1.0
// @namespace    http://tampermonkey.net/
// @version      1.0
// @description  Build a list of Honest Jobs postings (with full descriptions), copy/save one job or export all as your ATS JSON (same format as INDEED HARVEST), Markdown or raw JSON. Firefox + Tampermonkey.
// @author       The Architect
// @match        *://app.honestjobs.com/*
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_deleteValue
// @grant        unsafeWindow
// @grant        GM_setClipboard
// @run-at       document-start
// @noframes
// ==/UserScript==
/*
  Same panel and export format as INDEED HARVEST v1.4.
  Panel (bottom-right): ADD JOBS (Add this page | Add all pages [also get full descriptions] | Get full descriptions | [Auto-add jobs I click])
  · THIS JOB (Add to list | Copy JSON | Copy MD | Save JSON | Save MD) · MY LIST (rows, ✕, Clear list) · EXPORT ALL (format + Save/Copy)
  · Advanced (keep raw junk, Debug). Stop shows only while something runs.

  How Honest Jobs works (mapped from saved pages + the app bundle, 2026-12-08):
  - Angular SPA. Result cards (<app-job-search-result-card>) carry NO job id or link, and only a ~200 char snippet.
  - The page gets its jobs from api.honestjobs.com/api/1.0/jobPost/Search (logged in) or /jobPost/SearchAnonymous
    (POST JSON {keywords, location, radius, latitude, longitude, sortLogic, honestJobsOnly, startingPage, resultsPerPage}).
    Each result already has the FULL description HTML, pay, address, employer, ids. More results = startingPage + 1 (0-based).
  - Clicking a card opens a MatDialog (<app-hj-job-detail>) from that same data (paragraphs visually truncated).
  - Detail: POST /jobPost/GetJobPostDetail/{id}. Public job link: /job-post/{id}/{company-slug}-{title-slug}.
  This script hooks the page's XHR/fetch (document-start) to capture those API responses, matches cards to them,
  and calls SearchAnonymous / GetJobPostDetail itself (1.5–3 s apart) for "Add all pages" / "Get full descriptions".
  Cards it can't match get a temporary key "hj-xxxxxxxx" and are looked up by title on "Get full descriptions".
  Store: Tampermonkey storage (GM_setValue), falls back to localStorage.
  Key "honestjobsHarvestV1" = { jobs: { id: rawEntry }, order: [id...] }.
  Test hook: window.__honestjobsHarvestV1
*/
(function () {
  "use strict";
  const VERSION = "1.0";
  const W = (typeof unsafeWindow !== "undefined" && unsafeWindow) ? unsafeWindow : window;
  const D = document;
  const STORE_KEY = "honestjobsHarvestV1";
  const HAS_GM = typeof GM_getValue === "function" && typeof GM_setValue === "function";
  const SITE = "https://app.honestjobs.com";
  const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const UUID_IN = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;

  // ---------- page hook (runs in the PAGE context; must not use closure vars) ----------
  function PAGE_HOOK() {
    if (window.__hjhHooked) return; window.__hjhHooked = true;
    var RE = /\/jobPost\/(Search|SearchAnonymous|GetJobPostDetail|GetJobsBy\w+)\b/i;
    function emit(o) { try { window.dispatchEvent(new CustomEvent("hjh-capture", { detail: JSON.stringify(o) })); } catch (e) {} }
    try {
      var X = XMLHttpRequest.prototype, oOpen = X.open, oSend = X.send;
      X.open = function (m, u) { try { this.__hjh = { method: String(m), url: String(u) }; } catch (e) {} return oOpen.apply(this, arguments); };
      X.send = function (body) {
        var x = this, info = x.__hjh;
        try {
          if (info && RE.test(info.url)) {
            info.body = typeof body === "string" ? body : null;
            x.addEventListener("load", function () {
              var t = null;
              try { t = (x.responseType === "" || x.responseType === "text") ? x.responseText : (x.responseType === "json" ? JSON.stringify(x.response) : null); } catch (e) {}
              emit({ url: info.url, method: info.method, body: info.body, status: x.status, text: t, via: "xhr" });
            });
          }
        } catch (e) {}
        return oSend.apply(this, arguments);
      };
    } catch (e) {}
    try {
      var oFetch = window.fetch;
      if (oFetch) window.fetch = function (input, init) {
        var url = "", body = null, method = "GET";
        try { url = typeof input === "string" ? input : (input && input.url) || String(input); } catch (e) {}
        try { if (init) { body = typeof init.body === "string" ? init.body : null; method = init.method || "GET"; } } catch (e) {}
        var p = oFetch.apply(this, arguments);
        if (RE.test(url)) p.then(function (r) { r.clone().text().then(function (t) { emit({ url: url, method: method, body: body, status: r.status, text: t, via: "fetch" }); }).catch(function () {}); }).catch(function () {});
        return p;
      };
    } catch (e) {}
  }
  function injectHook() {
    try {
      const sc = D.createElement("script");
      sc.textContent = "(" + PAGE_HOOK.toString() + ")();";
      (D.head || D.documentElement).appendChild(sc); sc.remove();
    } catch (e) { console.warn("[honestjobs-harvest] hook inject failed", e); }
  }
  const hookActive = () => { try { return !!W.__hjhHooked; } catch (e) { return false; } };

  // ---------- storage ----------
  function emptyStore() { return { jobs: {}, order: [] }; }
  function loadStore() {
    try {
      let raw = HAS_GM ? GM_getValue(STORE_KEY, null) : W.localStorage.getItem(STORE_KEY);
      if (!raw) return emptyStore();
      const s = typeof raw === "string" ? JSON.parse(raw) : raw;
      if (!s || typeof s.jobs !== "object") return emptyStore();
      if (!Array.isArray(s.order)) s.order = Object.keys(s.jobs);
      return s;
    } catch (e) { console.warn("[honestjobs-harvest] load failed", e); return emptyStore(); }
  }
  function saveStore(s) {
    const txt = JSON.stringify(s);
    try {
      if (HAS_GM) GM_setValue(STORE_KEY, txt); else W.localStorage.setItem(STORE_KEY, txt);
      return true;
    } catch (e) {
      setStatus("SAVE FAILED (storage full?) — export your list now. " + e.message);
      return false;
    }
  }
  function clearStore() {
    try { if (HAS_GM && typeof GM_deleteValue === "function") GM_deleteValue(STORE_KEY); else W.localStorage.removeItem(STORE_KEY); } catch (e) {}
  }

  // ---------- generic helpers (same as INDEED HARVEST) ----------
  const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const str = (v) => (typeof v === "string" ? v.trim() : (typeof v === "number" ? String(v) : ""));
  const first = (...vals) => { for (const v of vals) { if (v !== undefined && v !== null && v !== "") return v; } return null; };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const txt = (el) => (el ? (el.textContent || "").replace(/\s+/g, " ").trim() : "");

  const ENT = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " ", ndash: "–", mdash: "—", rsquo: "’", lsquo: "‘", rdquo: "”", ldquo: "“", hellip: "…", bull: "•", middot: "·", trade: "™", reg: "®", copy: "©" };
  function decodeEntities(s) {
    return s.replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (m, e) => {
      if (e[0] === "#") { const n = e[1] === "x" || e[1] === "X" ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10); try { return String.fromCodePoint(n); } catch (x) { return m; } }
      const v = ENT[e.toLowerCase()]; return v !== undefined ? v : m;
    });
  }
  function htmlToText(html) {
    if (!html) return "";
    let s = String(html);
    s = s.replace(/<(script|style|noscript)[^>]*>[\s\S]*?<\/\1>/gi, "");
    s = s.replace(/<br\s*\/?>/gi, "\n");
    s = s.replace(/<li[^>]*>/gi, "\n- ");
    s = s.replace(/<\/(p|div|li|ul|ol|h[1-6]|tr|table|section|article|header|footer|blockquote)>/gi, "\n");
    s = s.replace(/<(p|div|ul|ol|h[1-6]|tr|table|section|article|blockquote)(\s[^>]*)?>/gi, "\n");
    s = s.replace(/<[^>]+>/g, "");
    s = decodeEntities(s).replace(/\u00a0/g, " ");
    s = s.split("\n").map((l) => l.replace(/[ \t\r\f\v]+/g, " ").trim()).join("\n");
    s = s.replace(/\n{3,}/g, "\n\n").trim();
    return s;
  }
  const isEmptyVal = (v) => v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length) || (isObj(v) && !Object.keys(v).length);
  // Shallow merge: next wins unless its value is empty (null/""/[]/{}).
  function mergeKeep(prev, next) {
    const out = Object.assign({}, prev || {});
    for (const [k, v] of Object.entries(next || {})) if (!isEmptyVal(v) || !(k in out)) out[k] = v;
    return out;
  }
  // Fill-only merge for the detail endpoint (it returns zeros/false/0001 dates for fields search had).
  const isBlankish = (v) => isEmptyVal(v) || v === 0 || v === false || (typeof v === "string" && /^0001-01-01/.test(v));
  function mergeFill(prev, next) {
    const out = Object.assign({}, prev || {});
    for (const [k, v] of Object.entries(next || {})) if (!(k in out) || (isBlankish(out[k]) && !isBlankish(v))) out[k] = v;
    return out;
  }

  // ---------- normalize helpers (same as INDEED HARVEST) ----------
  const UNIT_MAP = { YEAR: "YEAR", YEARLY: "YEAR", ANNUAL: "YEAR", ANNUALLY: "YEAR", YR: "YEAR", MONTH: "MONTH", MONTHLY: "MONTH", WEEK: "WEEK", WEEKLY: "WEEK", DAY: "DAY", DAILY: "DAY", HOUR: "HOUR", HOURLY: "HOUR", HR: "HOUR" };
  function normUnit(u) { if (!u) return null; return UNIT_MAP[String(u).trim().toUpperCase().replace(/^PER_?|S$/g, "")] || UNIT_MAP[String(u).trim().toUpperCase()] || null; }
  function parseSalaryText(text, currency) {
    if (!text) return null;
    const t = decodeEntities(String(text)).replace(/,/g, "");
    const nums = [];
    const re = /(?:[$£€₹]|\b(?:USD|CAD|GBP|EUR|AUD|INR)\s?)?\s*(\d+(?:\.\d+)?)\s*([kK])?\b/g;
    let m;
    while ((m = re.exec(t)) && nums.length < 2) { let n = parseFloat(m[1]); if (m[2]) n *= 1000; nums.push(n); }
    if (!nums.length) return null;
    let unit = null;
    if (/\b(an?\s+hour|per\s+hour|hourly|\/\s*h(ou)?r)\b/i.test(t)) unit = "HOUR";
    else if (/\b(a\s+day|per\s+day|daily|\/\s*day)\b/i.test(t)) unit = "DAY";
    else if (/\b(a\s+week|per\s+week|weekly|\/\s*w(ee)?k)\b/i.test(t)) unit = "WEEK";
    else if (/\b(a\s+month|per\s+month|monthly|\/\s*mo(nth)?)\b/i.test(t)) unit = "MONTH";
    else if (/\b(a\s+year|per\s+year|yearly|annual(ly)?|\/\s*y(ea)?r)\b/i.test(t)) unit = "YEAR";
    const hasMoney = /[$£€₹]|\b(USD|CAD|GBP|EUR|AUD|INR)\b/.test(t);
    if (!unit && !hasMoney) return null;
    if (!unit) unit = nums[0] >= 1000 ? "YEAR" : "HOUR";
    let min = nums[0], max = nums.length > 1 ? nums[1] : nums[0];
    if (/\bup\s+to\b/i.test(t) && nums.length === 1) { min = null; max = nums[0]; }
    else if (/\b(from|starting\s+at)\b/i.test(t) && nums.length === 1) { min = nums[0]; max = null; }
    let cur = currency || null;
    if (/£|\bGBP\b/.test(t)) cur = "GBP"; else if (/€|\bEUR\b/.test(t)) cur = "EUR"; else if (/₹|\bINR\b/.test(t)) cur = "INR";
    else if (/\bCAD\b/.test(t)) cur = "CAD"; else if (/\bAUD\b/.test(t)) cur = "AUD"; else if (!cur && /\$/.test(t)) cur = "USD";
    return { min, max, unitOfWork: unit, currencyCode: cur || "USD" };
  }
  function parseLocationString(s) {
    const out = { city: null, admin1Code: null };
    if (!s) return out;
    let t = decodeEntities(String(s)).replace(/\s+/g, " ").trim();
    t = t.replace(/\s+\d+(\.\d+)?\s*mi$/i, "").trim(); // HJ cards: "Turlock, CA 2mi"
    t = t.replace(/^(remote|hybrid( work| remote)?|temporarily remote)\s+in\s+/i, "");
    t = t.replace(/\s*\+\d+\s+locations?$/i, "").replace(/\s*\([^)]*\)\s*$/, "").trim();
    const m = /^(.*?),\s*([A-Z]{2})(?:\s+[A-Z0-9]{3,5}(?:[- ][A-Z0-9]{3,4})?)?$/.exec(t);
    if (m) { out.city = m[1].split(",").pop().trim() || null; out.admin1Code = m[2]; return out; }
    const z = /^(.*?)\s+\d{5}(?:-\d{4})?$/.exec(t);
    out.city = (z ? z[1] : t) || null;
    return out;
  }
  function toIso(v, refMs) {
    if (v === null || v === undefined || v === "") return null;
    if (typeof v === "number" || (/^\d{9,13}$/.test(String(v)))) { let n = Number(v); if (n < 1e11) n *= 1000; const d = new Date(n); return isNaN(d) ? null : d.toISOString(); }
    const s = String(v).trim();
    const rel = relativeToIso(s, refMs);
    if (rel) return rel;
    if (/^\d{4}-\d{2}-\d{2}/.test(s)) { const d = new Date(s.length === 10 ? s + "T00:00:00Z" : s); return isNaN(d) ? null : d.toISOString(); }
    const d = new Date(s); return isNaN(d) ? null : d.toISOString();
  }
  function relativeToIso(s, refMs) {
    if (!s) return null;
    const t = String(s).toLowerCase(); const ref = refMs || Date.now();
    let days = null;
    if (/just posted|today|hours? ago|minutes? ago|just now/.test(t)) days = 0;
    else { const m = /(\d+)\+?\s*days?\s+ago/.exec(t); if (m) days = parseInt(m[1], 10); }
    if (days === null) return null;
    return new Date(ref - days * 86400000).toISOString();
  }
  // HJ dates: "2026-10-07T21:03:36.879Z" (search) or "2026-10-07T21:03:36.879" (detail, UTC w/o zone); "0001-01-01..." = none.
  function hjDate(v) {
    if (!v || typeof v !== "string" || /^0001-01-01/.test(v)) return null;
    const s = /T\d{2}:\d{2}/.test(v) && !/(Z|[+-]\d{2}:?\d{2})$/i.test(v) ? v + "Z" : v;
    return toIso(s);
  }
  function toSlug(g) { return String(g == null ? "" : g).toLowerCase().replace(/\s+/g, "-").replace(/[^\w\-]+/g, "").replace(/\-\-+/g, "-").replace(/^-+/, "").replace(/-+$/, ""); }
  function jobPostSlug(co, title) { let s = ""; if (co) s += toSlug(co); if (title) s += (co ? "-" : "") + toSlug(title); return s; }
  const fixCase = (c) => (c && /^[A-Z\s.'-]+$/.test(c) && /[A-Z]{2}/.test(c) ? c.toLowerCase().replace(/(^|[\s.'-])([a-z])/g, (m, a, b) => a + b.toUpperCase()) : c || null);
  function normTitle(s) { return decodeEntities(String(s || "")).toLowerCase().replace(/[^a-z0-9]+/g, " ").trim(); }
  function normCo(s) { return normTitle(s).replace(/\b(llc|inc|corp|corporation|co|company|ltd|usa|us)\b/g, "").replace(/\s+/g, " ").trim(); }
  const coMatch = (a, b) => { const x = normCo(a), y = normCo(b); return !!x && !!y && (x === y || x.startsWith(y) || y.startsWith(x)); };
  function fnv(s) { let h = 0x811c9dc5; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; } return ("0000000" + h.toString(16)).slice(-8); }
  function synthId(card) { return "hj-" + fnv([normTitle(card.title), normCo(card.company), normTitle(card.location)].join("|")); }

  const JOB_TYPES_TEXT = [[/\bfull[- ]?time\b/i, "Full-time"], [/\bpart[- ]?time\b/i, "Part-time"], [/\bper[- ]diem\b|\bPRN\b/, "Per diem"]];
  const JOB_TYPES_TITLE = [[/\btemporary\b|\btemp\b(?![- ]to)/i, "Temporary"], [/\bseasonal\b/i, "Seasonal"], [/\bcontract(or)?\b/i, "Contract"], [/\bintern(ship)?\b/i, "Internship"], [/\btemp[- ]to[- ]hire\b/i, "Temp-to-hire"]];
  const FREQ_UNIT = { Hourly: "HOUR", Daily: "DAY", Weekly: "WEEK", Monthly: "MONTH", Yearly: "YEAR" };
  // Pay from the API fields (payRate / maxPayRate / frequency / payRateDisplayOption).
  function salaryFromApi(a) {
    if (!a) return null;
    const p = Number(a.payRate) || 0, mx = Number(a.maxPayRate) || 0, opt = a.payRateDisplayOption || "Fixed";
    if (!(p > 0 || mx > 0) || opt === "DOE" || opt === "Unknown") return null;
    let min = null, max = null;
    if (opt === "StartingAt") min = p || mx;
    else if (opt === "UpTo") max = mx || p;
    else if (opt === "Range") { min = p || null; max = mx || null; }
    else { min = p || mx; max = mx > p ? mx : min; } // Fixed, WagePlusTip
    const ref = first(min, max);
    const unit = FREQ_UNIT[a.frequency] || (ref >= 1000 ? "YEAR" : "HOUR");
    return { min, max, unitOfWork: unit, currencyCode: "USD" };
  }
  // Pay phrase inside the description ("Pay Range: $87,230.00/Yr. - $127,897.00/Yr.").
  function salaryFromText(text) {
    if (!text) return null;
    const re = /\b(pay(?:\s*range)?|salary(?:\s*range)?|compensation|wages?|hourly\s+rate|starting\s+(?:pay|wage)|base\s+pay|pay\s+rate|rate\s+of\s+pay)\b[^$\n]{0,40}(\$\s?\d[\d,]*(?:\.\d+)?\s*[kK]?(?:[^\n$\d]{0,25}\$?\s?\d[\d,]*(?:\.\d+)?\s*[kK]?)?[^\n$\d]{0,22})/i;
    const m = re.exec(text);
    if (!m) return null;
    const bs = parseSalaryText(m[2]);
    if (!bs) return null;
    const ref = first(bs.min, bs.max);
    if (!ref || ref < 7 || (bs.unitOfWork === "HOUR" && ref > 500)) return null;
    return bs;
  }

  // ---------- normalize raw entry -> ATS record (same keys/order as INDEED HARVEST normalizeRaw) ----------
  function employerOf(e) {
    const a = e.api || {}, dm = e.dom || {};
    const emp = a.employer || {};
    const name = first(str(a.companyName), str(emp.name), dm.company, dm.paneCompany);
    const empId = first(a.employerId, emp.id);
    const slug = toSlug(first(str(emp.name), name)) || null;
    const companyPageUrl = empId && UUID_RE.test(empId) ? SITE + "/company/" + (slug || "employer") + "/" + empId : null;
    return { name, companyPageUrl, cmpSlug: slug };
  }
  const jobCompany = (e) => !!(e && employerOf(e).name);
  function normalizeRaw(e) {
    const a = e.api || null, dm = e.dom || null;
    const key = e.id;
    const real = UUID_RE.test(String(key || ""));
    const addr = (a && a.address) || {};
    const pl = parseLocationString(first(dm && dm.paneLocation, dm && dm.location));
    const location = {
      city: first(fixCase(str(addr.city)), fixCase(pl.city)),
      admin1Code: first(str(addr.state).toUpperCase(), pl.admin1Code),
      countryName: "United States",
      countryCode: "US",
    };
    const employer = employerOf(e);
    const title = first(a && str(a.title), dm && dm.title);
    let html = first(a && a.description ? String(a.description).replace(/<script\b[\s\S]*?<\/script>/gi, "") : null);
    let text = html ? htmlToText(html) : null;
    let isSnippet = false;
    if (!text) {
      const sn = first(dm && dm.paneDescriptionHtml, dm && dm.snippetHtml);
      if (sn) { html = sn; text = htmlToText(sn); isSnippet = true; }
    }
    let baseSalary = salaryFromApi(a) || parseSalaryText(dm && dm.payText) || (dm && parseSalaryText(dm.panePay)) || salaryFromText(text);
    if (baseSalary && baseSalary.min != null && baseSalary.max != null && baseSalary.min > baseSalary.max) { const t = baseSalary.min; baseSalary.min = baseSalary.max; baseSalary.max = t; }

    const jobTypes = {}, attributes = {}, benefits = {}, occupations = {};
    const addType = (label) => { if (!Object.values(jobTypes).includes(label)) { jobTypes[label] = label; attributes[label] = label; } };
    for (const [re, label] of JOB_TYPES_TITLE) if (re.test(title || "")) addType(label);
    for (const [re, label] of JOB_TYPES_TEXT) if (re.test(title || "") || re.test((text || "").slice(0, 3000))) addType(label);
    const fc = first(a && a.fairChanceInfo && str(a.fairChanceInfo.label), a && a.isFairChance ? "Fair Chance" : null, dm && dm.fairChance ? "Fair Chance" : null);
    if (fc) attributes[fc] = fc;

    const dPub = first(hjDate(a && a.updateDate), hjDate(a && a.sponsoredDate), dm && dm.paneUpdated ? toIso(dm.paneUpdated) : null);
    const rec = {
      key,
      url: real ? SITE + "/job-post/" + key + "/" + jobPostSlug(employer.name, title) : (e.sourceUrl || SITE + "/jobs"),
      title,
      jobUrl: first(a && str(a.sourceUrl)) || null,
      refNum: a && str(a.sourceIdentifier) ? String(a.sourceIdentifier) : null,
      datePublished: dPub,
      dateOnIndeed: dPub,
      expired: !!e.expired,
      language: "en",
      location,
      employer,
    };
    if (baseSalary) rec.baseSalary = baseSalary;
    rec.jobTypes = jobTypes; rec.attributes = attributes; rec.benefits = benefits; rec.occupations = occupations;
    rec.description = { text: text || "", html: html || "" };
    if (isSnippet) rec.descriptionIsSnippet = true;
    return rec;
  }

  // ---------- settings ----------
  const SET_KEY = STORE_KEY + ".settings";
  const DEFAULT_SETTINGS = { auto: true, thenEnrich: false, keepJunk: false, collapsed: false };
  function loadSettings() {
    try { const r = HAS_GM ? GM_getValue(SET_KEY, null) : W.localStorage.getItem(SET_KEY); return Object.assign({}, DEFAULT_SETTINGS, r ? (typeof r === "string" ? JSON.parse(r) : r) : {}); }
    catch (e) { return Object.assign({}, DEFAULT_SETTINGS); }
  }
  function saveSettings(s) { try { const t = JSON.stringify(s); if (HAS_GM) GM_setValue(SET_KEY, t); else W.localStorage.setItem(SET_KEY, t); } catch (e) {} }
  let settings = loadSettings();

  // Tunables (tests shrink these).
  const config = {
    fetch: (u, o) => W.fetch(u, (typeof cloneInto === "function") ? cloneInto(o, W) : o),
    apiBase: "https://api.honestjobs.com/api/1.0",            // replaced by whatever the page itself calls
    minGap: 1500,                                             // min ms between our own API calls
    debounce: 300,                                            // ms after a card click before auto-capture
    poll: 1000,                                               // route poll ms
    pageDelay: () => 1500 + Math.floor(Math.random() * 1500), // between result pages (1.5–3 s)
    jobDelay: () => 1500 + Math.floor(Math.random() * 1500),  // between description lookups (1.5–3 s)
    maxPages: 20,
    perPage: 10,                                              // what the site itself asks for
    allPerPage: 100,                                          // page size for "Add all pages" (site serves max 2 pages per search)
  };

  // ---------- captured API data ----------
  const apiCache = new Map();          // id -> job object from the API
  let results = [];                    // ids in the order the page shows them (current search)
  let lastSearch = null, lastSearchMaxPage = -1, lastViewDetailId = null;
  const ownBodies = new Set();         // request bodies we sent ourselves (not the page's search)
  const captureLog = [];               // for Debug
  function cacheJob(job, fillOnly) {
    if (!job || !job.id) return null;
    const prev = apiCache.get(job.id);
    apiCache.set(job.id, prev ? (fillOnly ? mergeFill(prev, job) : mergeKeep(prev, job)) : job);
    return apiCache.get(job.id);
  }
  const jobArray = (data) => (data && Array.isArray(data.result) ? data.result : Array.isArray(data) ? data : (data && data.result && Array.isArray(data.result.items) ? data.result.items : []));
  function ingestCapture(c) {
    if (!c || !c.url) return null;
    const u = String(c.url);
    const m = /^(https?:\/\/[^?#]*?)\/jobPost\/(\w+)/i.exec(u);
    if (m && /^https?:\/\/api\./i.test(m[1])) config.apiBase = m[1];
    let data = null; try { data = c.text ? JSON.parse(c.text) : null; } catch (e) {}
    const kind = m ? m[2] : "?";
    const entry = { at: new Date().toISOString(), url: u, status: c.status, via: c.via || null, kind, bytes: c.text ? c.text.length : 0, count: null, own: ownBodies.has(c.body || "") };
    captureLog.push(entry); if (captureLog.length > 40) captureLog.shift();
    lastResponses.push({ url: u, body: c.body || null, status: c.status, text: c.text && c.text.length > 300000 ? c.text.slice(0, 300000) : c.text }); if (lastResponses.length > 6) lastResponses.shift();
    if (!data) return entry;
    let touched = [];
    if (/^GetJobPostDetail$/i.test(kind)) {
      const job = data.result && data.result.id ? data.result : null;
      if (job) { cacheJob(job, true); touched.push(job.id); lastViewDetailId = job.id; }
      entry.count = job ? 1 : 0;
    } else {
      const arr = jobArray(data).filter((j) => j && j.id);
      entry.count = arr.length;
      if (!entry.own && /^Search(Anonymous)?$/i.test(kind)) {
        let body = null; try { body = c.body ? JSON.parse(c.body) : null; } catch (e) {}
        const sp = body ? (parseInt(body.startingPage, 10) || 0) : 0;
        if (body) { if (sp === 0) { results = []; lastSearchMaxPage = -1; } lastSearch = body; lastSearchMaxPage = Math.max(lastSearchMaxPage, sp); }
        for (const j of arr) { cacheJob(j); if (!results.includes(j.id)) results.push(j.id); touched.push(j.id); }
      } else for (const j of arr) { cacheJob(j); touched.push(j.id); }
    }
    // jobs already in the list get any data they were missing
    if (touched.length) {
      const s = loadStore(); let ch = false;
      for (const id of touched) if (s.jobs[id]) { s.jobs[id].api = mergeFill(s.jobs[id].api, apiCache.get(id)); ch = true; }
      if (reconcileSynthetic(s)) ch = true;
      if (ch) { saveStore(s); updateCount(s); }
    }
    return entry;
  }
  const lastResponses = [];
  window.addEventListener("hjh-capture", (ev) => { try { ingestCapture(JSON.parse(ev.detail)); } catch (e) { console.warn("[honestjobs-harvest] capture", e); } });

  // ---------- DOM cards / dialog ----------
  const CARD_SEL = "app-job-search-result-card";
  function cardEls(doc) {
    let els = Array.from(doc.querySelectorAll(CARD_SEL));
    if (!els.length) els = Array.from(doc.querySelectorAll(".job-search-result-item"));
    return els.filter((x) => !x.closest("[data-honestjobs-harvest]"));
  }
  function parseCard(el, i) {
    const title = txt(el.querySelector("h3"));
    if (!title) return null;
    const location = txt(el.querySelector(".label-helper-text")) || null;
    const coEl = el.querySelector("h4.text-right") || Array.from(el.querySelectorAll("h4")).find((h) => !/verified-hire/.test(h.className) && txt(h) && !/learn more/i.test(txt(h)));
    const snip = el.querySelector("p.description");
    const hires = el.querySelector(".verified-hire-number");
    const badgeText = Array.from(el.querySelectorAll("h4")).map(txt).join(" ");
    const item = el.matches(".job-search-result-item") ? el : el.querySelector(".job-search-result-item");
    return {
      index: i, title, company: coEl ? txt(coEl) : null, location,
      payText: txt(el.querySelector(".job-rate-color")) || null,
      snippetHtml: snip ? snip.innerHTML.trim() : null,
      verifiedHires: hires ? parseInt(txt(hires), 10) || null : null,
      fairChance: /fair chance/i.test(badgeText) || null,
      featured: !!(item && /featured-jobcard/.test(item.className)) || null,
    };
  }
  function getDomCards(doc) { return cardEls(doc || D).map(parseCard).filter(Boolean); }
  // Open job dialog / detail component (<app-hj-job-detail>): labelled spans + .job-desc.
  function readPane(doc) {
    doc = doc || D;
    const root = doc.querySelector("app-hj-job-detail");
    if (!root) return null;
    const dlg = root.closest("mat-dialog-container, app-hj-job-detail-dialog");
    const tEl = (dlg && dlg.querySelector(".mat-dialog-title h3, h3")) || root.querySelector("h1, h2, h3");
    const lab = {};
    // label <span class="font-weight-bold">Company </span> sits in one column, the value span in the next column of the same .row
    for (const b of root.querySelectorAll("span.font-weight-bold")) {
      const k = txt(b).toLowerCase(); if (!k || lab[k] !== undefined) continue;
      const row = b.closest(".row");
      const v = row && Array.from(row.querySelectorAll("span")).find((x) => x !== b && !x.contains(b) && !b.contains(x) && !x.classList.contains("font-weight-bold") && txt(x));
      lab[k] = v ? txt(v) : (b.nextElementSibling ? txt(b.nextElementSibling) : null);
    }
    const desc = root.querySelector(".job-desc, .description");
    return { title: txt(tEl) || null, company: lab.company || null, location: lab.location || null, pay: lab["pay rate"] || null, updated: lab["last updated"] || null, descriptionHtml: desc ? desc.innerHTML.trim() : null };
  }
  function findApiJob(title, company, location, pool) {
    const nt = normTitle(title); if (!nt) return null;
    const cands = [];
    for (const [id, j] of (pool || apiCache)) if (normTitle(j.title) === nt && (!company || coMatch(j.companyName || (j.employer && j.employer.name), company))) cands.push(j);
    if (cands.length <= 1) return cands[0] || null;
    const city = normTitle(parseLocationString(location).city);
    return cands.find((j) => j.address && normTitle(j.address.city) === city) || cands[0];
  }
  function matchCard(card) {
    const byIdx = results[card.index] && apiCache.get(results[card.index]);
    if (byIdx && normTitle(byIdx.title) === normTitle(card.title)) return byIdx.id;
    const j = findApiJob(card.title, card.company, card.location);
    return j ? j.id : null;
  }

  // ---------- list upkeep ----------
  function upsert(store, id, patch) {
    let e = store.jobs[id];
    if (!e) { e = store.jobs[id] = { id, capturedAt: patch.capturedAt || new Date().toISOString(), sourceUrl: patch.sourceUrl || W.location.href }; store.order.push(id); }
    for (const [k, v] of Object.entries(patch)) {
      if (v === undefined) continue;
      if (k === "api" || k === "dom") e[k] = mergeKeep(e[k], v); else if (k !== "capturedAt" && k !== "sourceUrl") e[k] = v;
    }
    return e;
  }
  function replaceKey(store, oldId, job) {
    const old = store.jobs[oldId]; if (!old || !job || !job.id) return null;
    const ex = store.jobs[job.id];
    const merged = Object.assign({}, old, ex || {}, { id: job.id, api: mergeKeep(ex && ex.api, job), dom: mergeKeep(old.dom, ex && ex.dom), synthetic: undefined });
    delete merged.synthetic; delete merged.enrichSkip; delete merged.enrichError;
    delete store.jobs[oldId];
    if (ex) store.order = store.order.filter((x) => x !== oldId); else store.order = store.order.map((x) => (x === oldId ? job.id : x));
    store.jobs[job.id] = merged;
    return merged;
  }
  function reconcileSynthetic(store) {
    let n = 0;
    for (const id of store.order.slice()) {
      const e = store.jobs[id];
      if (!e || !e.synthetic || !e.dom) continue;
      const j = findApiJob(e.dom.title, e.dom.company, e.dom.location);
      if (j) { replaceKey(store, id, j); n++; }
    }
    return n;
  }
  const hasApiDesc = (e) => !!(e && e.api && e.api.description);
  const hasFull = (e) => hasApiDesc(e);
  const needsFetch = (e) => !hasApiDesc(e);
  const fullSet = (store) => new Set(store.order.filter((id) => hasFull(store.jobs[id])));
  const cardTitle = (e) => e && first(e.api && e.api.title, e.dom && e.dom.title);

  // "Add this page": every card shown, matched to captured API data (full description) where possible.
  function grabPage(store) {
    const own = !store;
    store = store || loadStore();
    const before = new Set(store.order);
    const now = new Date().toISOString(), src = W.location.href;
    const cards = getDomCards(D);
    let matched = 0, snippet = 0;
    for (const c of cards) {
      const id = matchCard(c);
      if (id) { upsert(store, id, { capturedAt: now, sourceUrl: src, api: apiCache.get(id), dom: c }); matched++; }
      else {
        const sid = synthId(c);
        const known = store.order.find((k) => store.jobs[k] && !store.jobs[k].synthetic && normTitle(cardTitle(store.jobs[k])) === normTitle(c.title) && coMatch(employerOf(store.jobs[k]).name, c.company));
        if (known) { upsert(store, known, { dom: c }); matched++; }
        else { upsert(store, sid, { capturedAt: now, sourceUrl: src, dom: c, synthetic: true }); snippet++; }
      }
    }
    if (!cards.length) for (const id of results) { upsert(store, id, { capturedAt: now, sourceUrl: src, api: apiCache.get(id) }); matched++; }
    // the open job dialog (fills title/company/partial description for unmatched cards)
    const pane = readPane(D);
    if (pane && pane.title) {
      const id = currentJobId(store);
      if (id && store.jobs[id]) upsert(store, id, { dom: { paneCompany: pane.company, paneLocation: pane.location, panePay: pane.pay, paneUpdated: pane.updated, paneDescriptionHtml: pane.descriptionHtml } });
    }
    reconcileSynthetic(store);
    const added = store.order.filter((k) => !before.has(k)).length;
    if (own) { saveStore(store); updateCount(store); }
    return { store, added, cards: cards.length, matched, snippet };
  }
  function grabPageFull() {
    const r = grabPage();
    const st = stats(r.store);
    const msg = `Added ${r.added} new job${r.added === 1 ? "" : "s"} from this page (${r.cards} cards, ${r.matched} with full description` + (r.snippet ? `, ${r.snippet} snippet only — click Get full descriptions` : "") + `) · list: ${st.jobs}` + (hookActive() || apiCache.size ? "" : " · no API data captured yet: reload the page with this script on, then search again");
    setStatus(msg); toast(msg);
    return r;
  }

  // ---------- API calls ----------
  let lastFetchAt = 0;
  async function gap() { const w = lastFetchAt + config.minGap - Date.now(); if (w > 0) await sleep(w); lastFetchAt = Date.now(); }
  function looksBlocked(status, finalUrl, text) {
    if (status === 401 || status === 403 || status === 429 || status === 503) return "HTTP " + status;
    if (finalUrl && /captcha|challenge|\/connect\/authorize|\/account\/login/i.test(finalUrl)) return "redirected to " + finalUrl;
    if (text && /^\s*</.test(text) && /h-?captcha|g-recaptcha|cf-chl|challenge-platform|Just a moment|verify you are human/i.test(text)) return "captcha page";
    return null;
  }
  async function apiPost(path, bodyObj, opts) {
    opts = opts || {};
    const fetchFn = opts.fetch || config.fetch;
    const body = bodyObj == null ? null : JSON.stringify(bodyObj);
    if (body) ownBodies.add(body);
    const url = config.apiBase + path;
    const init = { method: "POST", headers: { Accept: "application/json, text/plain, */*" }, credentials: "omit" };
    if (body) { init.body = body; init.headers["Content-Type"] = "application/json"; }
    const res = await fetchFn(url, init);
    const text = await res.text();
    lastResponses.push({ url, body, status: res.status, text: text && text.length > 300000 ? text.slice(0, 300000) : text, own: true }); if (lastResponses.length > 6) lastResponses.shift();
    const blocked = looksBlocked(res.status, res.url, text);
    let data = null; try { data = JSON.parse(text); } catch (e) {}
    return { status: res.status, ok: res.ok, blocked, data, notJson: !data && !!text };
  }
  // Search request for the current page: what the page itself sent, else rebuilt from the URL / search box.
  function searchFromPage() {
    let keywords = "", location = "", radius = 0;
    try {
      const u = new URL(W.location.href);
      const m = /\/job-search\/([^/]+)\/([^/]+)(?:\/(\d+))?(?:\/([^/?#]+))?/i.exec(u.pathname) || /\/jobs\/search\/([^/]+)\/([^/]+)(?:\/(\d+))?(?:\/([^/?#]+))?/i.exec(u.pathname);
      const dec = (x) => { try { return decodeURIComponent(x).replace(/[-+]/g, " ").trim(); } catch (e) { return x; } };
      if (m) { location = dec(m[2]) + ", " + dec(m[1]).toUpperCase(); if (m[3]) radius = parseInt(m[3], 10); if (m[4]) keywords = dec(m[4]); }
      if (u.searchParams.get("query")) keywords = u.searchParams.get("query");
      if (u.searchParams.get("location")) location = u.searchParams.get("location");
      if (u.searchParams.get("radius")) radius = parseInt(u.searchParams.get("radius"), 10) || radius;
    } catch (e) {}
    const box = D.querySelector("#jobSearchContainerDesktop") || D.querySelector("#jobSearchContainerMobile") || D;
    const inputs = Array.from(box.querySelectorAll("input[type='text'], input:not([type])"));
    if (inputs[0] && inputs[0].value) keywords = inputs[0].value.trim();
    if (inputs[1] && inputs[1].value) location = inputs[1].value.trim();
    if (!radius) for (const v of D.querySelectorAll(".mat-select-value-text")) { const r = /(\d+)\s*mi\b/i.exec(txt(v)); if (r) { radius = parseInt(r[1], 10); break; } }
    if (!keywords && !location) return null;
    return { jobSeekerId: "", keywords, location, radius: radius || 20, latitude: 0, longitude: 0, sortLogic: "", honestJobsOnly: false, startingPage: 0, resultsPerPage: config.perPage };
  }
  function baseSearch() {
    if (lastSearch) { const b = Object.assign({}, lastSearch); b.jobSeekerId = ""; return { body: b, from: "page", nextPage: lastSearchMaxPage + 1 }; }
    const b = searchFromPage();
    return b ? { body: b, from: "search box", nextPage: 0 } : null;
    // note: nextPage is informational; Add all pages re-reads from page 0 with a bigger page size
  }
  async function searchJobs(body, opts) {
    const r = await apiPost("/jobPost/SearchAnonymous", body, opts);
    const arr = r.data && r.data.success !== false ? jobArray(r.data).filter((j) => j && j.id) : [];
    for (const j of arr) cacheJob(j);
    return Object.assign(r, { jobs: arr });
  }
  // Full job for one list entry: detail by id, or a title search for cards we couldn't match.
  async function fetchJob(e, opts) {
    if (!e) return { status: 0 };
    if (!e.synthetic && UUID_RE.test(e.id)) {
      const r = await apiPost("/jobPost/GetJobPostDetail/" + e.id, null, opts);
      const job = r.data && r.data.success !== false && r.data.result && r.data.result.id ? r.data.result : null;
      if (job) cacheJob(job, true);
      return Object.assign(r, { job: job ? apiCache.get(job.id) : null, notFound: !job && r.ok });
    }
    const dm = e.dom || {};
    const base = (baseSearch() || { body: { jobSeekerId: "", radius: 20, latitude: 0, longitude: 0, sortLogic: "", honestJobsOnly: false } }).body;
    const pl = parseLocationString(dm.location);
    const body = Object.assign({}, base, { keywords: dm.title, location: pl.city ? pl.city + (pl.admin1Code ? ", " + pl.admin1Code : "") : (base.location || ""), startingPage: 0, resultsPerPage: 20 });
    const r = await searchJobs(body, opts);
    const pool = new Map(r.jobs.map((j) => [j.id, j]));
    const job = findApiJob(dm.title, dm.company, dm.location, pool);
    return Object.assign(r, { job: job ? apiCache.get(job.id) : null, notFound: !job && r.ok });
  }
  function applyJob(store, id, job) {
    const e = store.jobs[id]; if (!e || !job) return e;
    if (e.id !== job.id) return Object.assign(replaceKey(store, id, job), { enrichedAt: new Date().toISOString() });
    e.api = mergeFill(e.api, job); e.enrichedAt = new Date().toISOString(); e.enrichError = null;
    return e;
  }

  // ---------- auto capture ----------
  let lastClicked = null, lastClickedCard = null, lastRouteId = null, autoChain = Promise.resolve(), pollTimer = null, hooked = false, autoPaused = null, autoTimer = null;
  const routeId = () => { const m = UUID_IN.exec(W.location.pathname || ""); return m ? m[0].toLowerCase() : null; };
  function onCardClick(index) {
    const card = getDomCards(D)[index]; if (!card) return;
    const id = matchCard(card);
    lastClicked = id || synthId(card); lastClickedCard = card;
    try { renderThisJob(true); } catch (e) {}
    if (settings.auto && !autoPaused) autoCapture(lastClicked, card);
  }
  function autoCapture(id, card) {
    const s = loadStore();
    const job = apiCache.get(id);
    if (job) upsert(s, id, { api: job, dom: card || undefined });
    else if (card) upsert(s, id, { dom: card, synthetic: !UUID_RE.test(id) || undefined });
    else upsert(s, id, {});
    reconcileSynthetic(s); saveStore(s); updateCount(s);
    const cur = s.jobs[id] || s.jobs[(apiCache.get(id) || {}).id];
    if (cur && !needsFetch(cur)) { setStatus("Auto: added " + (cardTitle(cur) || id) + " (full description)"); return autoChain; }
    autoChain = autoChain.then(async () => {
      if (autoPaused) return;
      const st = loadStore(); const e = st.jobs[id]; if (!e || !needsFetch(e)) return;
      await gap();
      try {
        const f = await fetchJob(e);
        if (f.blocked) { autoPaused = f.blocked; setStatus("Auto paused: Honest Jobs blocked the request (" + f.blocked + "). Turn Auto back on later."); toast("Auto paused (blocked)"); return; }
        const s2 = loadStore();
        if (f.job) { const ne = applyJob(s2, id, f.job); saveStore(s2); updateCount(s2); setStatus("Auto: got " + (cardTitle(ne) || id) + " (full description)"); }
        else setStatus("Auto: added " + (cardTitle(e) || id) + " (no full description found — snippet only)", "HTTP " + f.status);
      } catch (err) { setStatus("Auto: couldn't load the job (" + err.message + ")"); }
    });
    return autoChain;
  }
  function onRoute() {
    const id = routeId();
    if (!id || id === lastRouteId) return;
    lastRouteId = id; lastClicked = id;
    try { renderThisJob(true); } catch (e) {}
    if (settings.auto && !autoPaused && /job-post|jobs/i.test(W.location.pathname)) { clearTimeout(autoTimer); autoTimer = setTimeout(() => autoCapture(id, null), config.debounce + 600); }
  }
  function installAuto() {
    if (!hooked) {
      hooked = true;
      D.addEventListener("click", (ev) => {
        const t = ev.target && ev.target.closest && ev.target.closest(CARD_SEL + ", .job-search-result-item");
        if (!t || t.closest("[data-honestjobs-harvest]")) return;
        const host = t.closest(CARD_SEL) || t;
        const idx = cardEls(D).indexOf(host);
        if (idx >= 0) setTimeout(() => onCardClick(idx), config.debounce);
      }, true);
    }
    if (!pollTimer) pollTimer = setInterval(onRoute, config.poll);
    onRoute();
  }
  function stopAuto() { if (pollTimer) clearInterval(pollTimer); pollTimer = null; }
  function setAuto(on) { settings.auto = !!on; saveSettings(settings); autoPaused = null; if (on) installAuto(); else stopAuto(); }

  // ---------- grab all result pages ----------
  let busy = null, stopFlag = false;
  function setBusy(v) { busy = v; try { renderBusy(); } catch (e) {} }
  async function grabAllPages(opts) {
    opts = opts || {};
    if (busy) return { stopped: busy + " already running" };
    const bs = baseSearch();
    if (!bs) { const m = "Add all pages: run a search first (job title or City and State)"; setStatus(m); toast(m); return { stopped: "no search" }; }
    setBusy("grab-all"); stopFlag = false;
    const maxPages = opts.maxPages || config.maxPages;
    const pageDelay = opts.pageDelay || config.pageDelay;
    // Honest Jobs only ever serves 2 pages per search (startingPage 0 and 1, 0-based), at any page size,
    // so we re-read the search from page 0 with big pages (2 × 100 = up to 200 jobs per search).
    const per = opts.perPage || config.allPerPage;
    let stopped = null, pages = 0, total = 0, blocked = false, pageIdx = 0;
    try {
      const r = grabPage(); saveStore(r.store); updateCount(r.store);
      total = r.added;
      setStatus(`Adding pages: this page · +${r.added} new (search: ${bs.body.keywords || "any job"} · ${bs.body.location || "?"})`);
      while (true) {
        if (stopFlag) { stopped = "stopped by you"; break; }
        if (pages >= maxPages) { stopped = `max ${maxPages} pages`; break; }
        await sleep(pageDelay());
        if (stopFlag) { stopped = "stopped by you"; break; }
        const res = await searchJobs(Object.assign({}, bs.body, { startingPage: pageIdx, resultsPerPage: per }), opts);
        if (res.blocked) { stopped = "BLOCKED: " + res.blocked; blocked = true; break; }
        if (!res.ok) { stopped = "HTTP " + res.status; break; }
        if (res.notJson) { stopped = "API answered with something that isn't JSON (site change?)"; break; }
        if (!res.jobs.length) { stopped = pageIdx >= 2 ? "end of results (Honest Jobs serves max 2 pages per search — widen the radius or change keywords for more)" : "no more results"; break; }
        const s = loadStore(); const before = s.order.length; const now = new Date().toISOString();
        for (const j of res.jobs) upsert(s, j.id, { capturedAt: now, sourceUrl: W.location.href, api: j });
        reconcileSynthetic(s);
        const added = s.order.length - before;
        saveStore(s); updateCount(s);
        pages++; total += added; pageIdx++;
        setStatus(`Adding pages: results page ${pageIdx} · +${added} new · list: ${s.order.length}`);
        if (res.jobs.length < per) { stopped = "last page"; break; }
        if (!added && pageIdx > 1) { stopped = "page added no new jobs"; break; }
      }
    } catch (e) { stopped = "error: " + e.message; }
    finally { setBusy(null); }
    const msg = `Added ${total} new jobs from ${pages + 1} page${pages ? "s" : ""} (stopped: ${stopped})`;
    setStatus(msg); toast(msg);
    let enrichResult = null;
    const thenEnrich = opts.thenEnrich !== undefined ? opts.thenEnrich : settings.thenEnrich;
    if (thenEnrich && !blocked && stopped !== "stopped by you") enrichResult = await enrich(opts.enrichOpts);
    return { pages: pages + 1, added: total, stopped, enrich: enrichResult };
  }

  // ---------- enrich ----------
  async function enrich(opts) {
    opts = opts || {};
    const delay = opts.delay || config.jobDelay;
    if (busy) return { stopped: busy + " already running" };
    setBusy("enrich"); stopFlag = false;
    const todo = (() => { const s = loadStore(); return s.order.filter((id) => s.jobs[id] && needsFetch(s.jobs[id]) && !s.jobs[id].enrichSkip); })();
    let done = 0, ok = 0, fails = 0, consecutive = 0, stopped = null;
    try {
      for (const id of todo) {
        if (stopFlag) { stopped = "stopped by you"; break; }
        setStatus(`Getting full descriptions: ${done + 1} of ${todo.length}…`, id);
        let f;
        const e0 = loadStore().jobs[id];
        if (!e0) { done++; continue; }
        try { f = await fetchJob(e0, opts); }
        catch (err) { fails++; consecutive++; const s = loadStore(); if (s.jobs[id]) { s.jobs[id].enrichError = "fetch: " + err.message; saveStore(s); } done++; if (consecutive >= 3) { stopped = "3 fetch errors in a row"; break; } continue; }
        if (f.blocked) { stopped = "BLOCKED: " + f.blocked + " — wait a bit, then click Get full descriptions again"; break; }
        const s = loadStore(); const e = s.jobs[id];
        if (!e && f.job && s.jobs[f.job.id]) { applyJob(s, f.job.id, f.job); saveStore(s); updateCount(s); ok++; consecutive = 0; } // already re-keyed by the capture listener
        else if (e) {
          if (f.job) { applyJob(s, id, f.job); ok++; consecutive = 0; }
          else { e.enrichError = "HTTP " + f.status + (f.ok ? (e.synthetic ? " no matching job found by title" : " no job data") : ""); if (f.notFound || f.status === 404 || f.status === 410) { e.enrichSkip = true; if (!e.synthetic) e.expired = true; } fails++; if (!f.notFound) consecutive++; }
          saveStore(s); updateCount(s);
        }
        done++;
        if (consecutive >= 3) { stopped = "3 failures in a row (site change or soft block?)"; break; }
        if (done < todo.length && !stopFlag) await sleep(delay());
      }
    } finally { setBusy(null); }
    const msg = (todo.length ? `Got ${ok} full description${ok === 1 ? "" : "s"}` + (fails ? `, ${fails} failed` : "") + (todo.length - done ? `, ${todo.length - done} left` : "") : "Every job in your list already has a full description") + (stopped ? " — " + stopped : "");
    setStatus(msg); toast(msg); updateCount();
    return { ok, fails, left: todo.length - done, stopped, total: todo.length };
  }

  // ---------- export ----------
  function stamp(d) { d = d || new Date(); const p = (n) => String(n).padStart(2, "0"); return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}`; }
  // Analytics / plan / internal junk dropped from raw exports unless "keep raw junk" is ticked. None of it is used by the normalizer.
  const JUNK_KEYS = new Set(["views", "clicks", "applications", "jobApplications", "score", "isJobSeekerInvited", "hasJobSeekerApplied", "updatedBy", "heldDate",
    "passCheck", "passCheckId", "passCheckValue", "preferredWorkHistory", "educationLevelId", "educationLevel", "minimumEducation", "organizationNumJobsAfterConviction"]);
  const EMP_JUNK = new Set(["subscriptionPlan", "subscriptionPlanId", "subscriptionType", "users", "passChecks", "jobPostVms", "isChildAccount", "annualCohort", "quarterlyCohort", "monthlyCohort", "weeklyCohort", "type", "companySize"]);
  function stripJunk(e) {
    const out = JSON.parse(JSON.stringify(e));
    if (out.api) {
      for (const k of Object.keys(out.api)) { const v = out.api[k]; if (JUNK_KEYS.has(k) || v === null) delete out.api[k]; }
      if (isObj(out.api.employer)) { const emp = out.api.employer; for (const k of Object.keys(emp)) { const v = emp[k]; if (EMP_JUNK.has(k) || v === null || v === false || v === 0 || (typeof v === "string" && /^0001-01-01/.test(v)) || (Array.isArray(v) && !v.length)) delete emp[k]; } }
    }
    return out;
  }
  function rawExport(store, opts) {
    store = store || loadStore(); opts = opts || {};
    const keep = opts.keepJunk !== undefined ? opts.keepJunk : !!settings.keepJunk;
    const jobs = store.order.map((id) => store.jobs[id]).filter(Boolean).map((e) => (keep ? e : stripJunk(e)));
    return { tool: "honestjobs-harvest", version: VERSION, exportedAt: new Date().toISOString(), count: jobs.length, junkStripped: !keep, jobs };
  }
  function atsExport(store) { store = store || loadStore(); return store.order.map((id) => store.jobs[id]).filter(Boolean).map(normalizeRaw); }

  // ---------- markdown (same as INDEED HARVEST) ----------
  function htmlToMd(html) {
    if (!html) return "";
    let s = String(html);
    s = s.replace(/<(script|style|noscript)[^>]*>[\s\S]*?<\/\1>/gi, "");
    s = s.replace(/<h[1-6][^>]*>([\s\S]*?)<\/h[1-6]>/gi, (m, t) => "\n\n### " + t.replace(/<[^>]+>/g, "").trim() + "\n\n");
    s = s.replace(/<(b|strong)(\s[^>]*)?>([^<]*?)<\/\1>/gi, (m, tag, at, t) => (t.trim() ? "**" + t.trim() + "**" : t));
    s = s.replace(/<br\s*\/?>/gi, "\n");
    s = s.replace(/<li[^>]*>/gi, "\n- ").replace(/<\/li>/gi, "").replace(/<\/(ul|ol)>/gi, "\n\n");
    s = s.replace(/<\/(p|div|ul|ol|tr|table|section|article|header|footer|blockquote)>/gi, "\n");
    s = s.replace(/<(p|div|ul|ol|tr|table|section|article|blockquote)(\s[^>]*)?>/gi, "\n");
    s = s.replace(/<[^>]+>/g, "");
    s = decodeEntities(s).replace(/\u00a0/g, " ");
    s = s.split("\n").map((l) => l.replace(/[ \t\r\f\v]+/g, " ").trim()).join("\n");
    s = s.replace(/^-[ \t]*$/gm, "").replace(/\n{3,}/g, "\n\n").trim();
    return s;
  }
  function fmtNum(n) {
    const neg = n < 0; n = Math.abs(n);
    const [i, d] = (Number.isInteger(n) ? String(n) : n.toFixed(2)).split(".");
    return (neg ? "-" : "") + i.replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (d ? "." + d : "");
  }
  const UNIT_WORD = { YEAR: "a year", MONTH: "a month", WEEK: "a week", DAY: "a day", HOUR: "an hour" };
  function fmtPay(bs) {
    if (!bs || (bs.min == null && bs.max == null)) return null;
    const cur = !bs.currencyCode || bs.currencyCode === "USD" ? "$" : bs.currencyCode + " ";
    const m = (v) => cur + fmtNum(v);
    const u = UNIT_WORD[bs.unitOfWork] ? " " + UNIT_WORD[bs.unitOfWork] : "";
    if (bs.min != null && bs.max != null) return (bs.min === bs.max ? m(bs.min) : m(bs.min) + " - " + m(bs.max)) + u;
    return (bs.min != null ? "From " + m(bs.min) : "Up to " + m(bs.max)) + u;
  }
  function toMarkdown(rec) {
    const L = [];
    const co = rec.employer && rec.employer.name;
    L.push("## " + (rec.title || "(untitled)") + (co ? " — " + co : ""));
    L.push("");
    const loc = rec.location ? [rec.location.city, rec.location.admin1Code].filter(Boolean).join(", ") : "";
    const types = rec.jobTypes ? Object.values(rec.jobTypes).join(", ") : "";
    const posted = (rec.datePublished || rec.dateOnIndeed || "").slice(0, 10);
    L.push("- **Location:** " + (loc || "—"));
    L.push("- **Pay:** " + (fmtPay(rec.baseSalary) || "—"));
    L.push("- **Type:** " + (types || "—"));
    L.push("- **Posted:** " + (posted || "—"));
    L.push("- **Link:** " + (rec.url || "—"));
    if (rec.jobUrl) L.push("- **Apply:** " + rec.jobUrl);
    L.push("");
    const d = rec.description || {};
    const body = d.html ? htmlToMd(d.html) : (d.text || "");
    if (rec.descriptionIsSnippet) L.push("_Snippet only — full description not loaded yet._", "");
    L.push(body || "_No description loaded yet — use “Get full descriptions”._");
    return L.join("\n");
  }
  function toMarkdownAll(recs) { return recs.map(toMarkdown).join("\n\n---\n\n") + "\n"; }

  // ---------- files / clipboard ----------
  function downloadText(text, name, type) {
    const blob = new Blob([text], { type: type || "text/html" });
    const a = D.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name; a.setAttribute("data-honestjobs-harvest", "dl");
    D.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 2000);
    return name;
  }
  function downloadJson(obj, name) { return downloadText(JSON.stringify(obj, null, 2), name, "application/json"); }
  async function copyText(text) {
    try { if (navigator.clipboard && navigator.clipboard.writeText) { await navigator.clipboard.writeText(text); return "clipboard"; } } catch (e) { /* no user activation after a fetch, etc. */ }
    if (typeof GM_setClipboard === "function") { GM_setClipboard(text, "text"); return "GM_setClipboard"; }
    throw new Error("no clipboard access");
  }
  // Saves the live page DOM and the last API requests/responses for offline mapping.
  function saveDebug() {
    const st = stamp(); const files = [];
    downloadText("<!doctype html>\n" + D.documentElement.outerHTML, `honestjobs-page-${st}.html`); files.push("page");
    const dbg = { url: W.location.href, version: VERSION, hookActive: hookActive(), apiBase: config.apiBase, lastSearch, lastSearchMaxPage, results, cached: apiCache.size, captureLog, lastResponses, cards: getDomCards(D), pane: readPane(D), currentJobId: currentJobId() };
    downloadJson(dbg, `honestjobs-api-${st}.json`); files.push("API log (" + captureLog.length + " captures)");
    try { console.log("[honestjobs-harvest] debug", dbg); } catch (e) {}
    setStatus("Debug saved: " + files.join(" + ") + (captureLog.length ? "" : " (no API traffic captured yet — run a search with the script on)")); toast("Debug files saved");
    return files;
  }

  // ---------- "this job" (open / last clicked job) ----------
  function currentJobId(store) {
    const r = routeId(); if (r) return r;
    if (lastClicked) {
      store = store || loadStore();
      if (!store.jobs[lastClicked] && lastClickedCard) { const id = matchCard(lastClickedCard); if (id) lastClicked = id; }
      return lastClicked;
    }
    const pane = readPane(D);
    if (pane && pane.title) { const j = findApiJob(pane.title, pane.company, pane.location); if (j) return j.id; const c = getDomCards(D).find((x) => normTitle(x.title) === normTitle(pane.title) && (!pane.company || coMatch(x.company, pane.company))); if (c) return matchCard(c) || synthId(c); }
    return null;
  }
  async function thisJobEntry(addToList) {
    let id = currentJobId();
    if (!id) return { error: "No job is open — click a job first." };
    const s0 = loadStore();
    const tmp = emptyStore();
    if (s0.jobs[id]) { tmp.jobs[id] = JSON.parse(JSON.stringify(s0.jobs[id])); tmp.order.push(id); }
    const card = lastClickedCard && (lastClicked === id || synthId(lastClickedCard) === id) ? lastClickedCard : getDomCards(D).find((c) => matchCard(c) === id || synthId(c) === id);
    upsert(tmp, id, { api: apiCache.get(id), dom: card || undefined, synthetic: UUID_RE.test(id) ? undefined : true });
    const pane = readPane(D);
    if (pane && pane.title && normTitle(pane.title) === normTitle(cardTitle(tmp.jobs[id]))) upsert(tmp, id, { dom: { paneCompany: pane.company, paneLocation: pane.location, panePay: pane.pay, paneUpdated: pane.updated, paneDescriptionHtml: pane.descriptionHtml } });
    let e = tmp.jobs[id], note = "";
    if (!hasFull(e)) {
      setStatus("Getting the full description for this job…");
      try {
        await gap();
        const f = await fetchJob(e);
        if (f.blocked) note = " (Honest Jobs blocked the request: " + f.blocked + ")";
        else if (f.job) { e = applyJob(tmp, id, f.job); id = e.id; }
        else note = " (full description not found — snippet only)";
      } catch (err) { note = " (couldn't load the job: " + err.message + ")"; }
    }
    const s = loadStore();
    const oldId = tmp.jobs[id] ? (Object.keys(s.jobs).includes(id) ? id : null) : null;
    if (addToList || s.jobs[id] || (e.id !== id && s.jobs[e.id])) {
      if (!s.jobs[e.id]) s.order.push(e.id);
      s.jobs[e.id] = Object.assign({}, s.jobs[e.id] || {}, e, { api: mergeFill(s.jobs[e.id] && s.jobs[e.id].api, e.api), dom: mergeKeep(s.jobs[e.id] && s.jobs[e.id].dom, e.dom) });
      for (const k of ["api", "dom"]) if (isEmptyVal(s.jobs[e.id][k])) delete s.jobs[e.id][k];
      reconcileSynthetic(s); saveStore(s); updateCount(s);
      e = s.jobs[e.id] || e;
    }
    void oldId;
    lastClicked = e.id;
    return { jk: e.id, id: e.id, entry: e, rec: normalizeRaw(e), note };
  }
  async function thisJobAction(kind) {
    const r = await thisJobEntry(kind === "add");
    if (r.error) { setStatus(r.error); toast(r.error); return r; }
    const name = (r.rec.title || r.id).replace(/[^\w\- ]+/g, "").trim().replace(/\s+/g, "-").slice(0, 50) || r.id;
    let msg;
    if (kind === "add") msg = "Added to list: " + (r.rec.title || r.id);
    else if (kind === "copy-json") msg = "Copied JSON (via " + (await copyText(JSON.stringify([r.rec], null, 2))) + "): " + r.rec.title;
    else if (kind === "copy-md") msg = "Copied Markdown (via " + (await copyText(toMarkdown(r.rec) + "\n")) + "): " + r.rec.title;
    else if (kind === "save-json") msg = "Saved " + downloadJson([r.rec], `honestjobs-job-${name}-${r.id}.json`);
    else if (kind === "save-md") msg = "Saved " + downloadText(toMarkdown(r.rec) + "\n", `honestjobs-job-${name}-${r.id}.md`, "text/markdown");
    msg += r.note; setStatus(msg); toast(msg); renderThisJob(true);
    return Object.assign(r, { msg });
  }

  // ---------- export all ----------
  async function exportAll(format, action) {
    format = format || "ats"; action = action || "save";
    const s = loadStore();
    if (!s.order.length) { const m = "Your list is empty — add some jobs first."; setStatus(m); toast(m); return { error: m }; }
    let text, name, type = "application/json", label;
    if (format === "md") { text = toMarkdownAll(atsExport(s)); name = `honestjobs-jobs-${stamp()}.md`; type = "text/markdown"; label = "Markdown"; }
    else if (format === "raw") { const rx = rawExport(s); text = JSON.stringify(rx, null, 2); name = `honestjobs-raw-${stamp()}.json`; label = "raw JSON" + (rx.junkStripped ? " (junk stripped)" : " (with junk)"); }
    else { text = JSON.stringify(atsExport(s), null, 2); name = `honestjobs-ats-${stamp()}.json`; label = "ATS JSON"; }
    let msg;
    if (action === "copy") msg = `Copied ${label} for ${s.order.length} jobs (via ${await copyText(text)})`;
    else { downloadText(text, name, type); msg = `Saved ${label} for ${s.order.length} jobs → ${name}`; }
    setStatus(msg); toast(msg);
    return { format, action, name, text, msg };
  }
  function removeJob(id) {
    const s = loadStore(); if (!s.jobs[id]) return false;
    const t = cardTitle(s.jobs[id]) || id;
    delete s.jobs[id]; s.order = s.order.filter((x) => x !== id); saveStore(s); updateCount(s);
    toast("Removed: " + t); return true;
  }
  function clearList(skipConfirm) {
    if (!skipConfirm && !W.confirm("Remove ALL jobs from your list? (Export first if you want to keep them.)")) return false;
    clearStore(); updateCount(emptyStore()); setStatus("List cleared"); toast("List cleared"); return true;
  }

  // ---------- UI (same layout as INDEED HARVEST v1.4) ----------
  let ui = null, lastThisId = undefined, toastTimer = null;
  function setStatus(m, detail) { if (!ui) return; ui.status.textContent = m; ui.detail.textContent = detail || ""; ui.detail.style.display = detail ? "" : "none"; }
  function toast(m) {
    if (!ui) return;
    ui.toast.textContent = m; ui.toast.style.opacity = "1"; ui.toast.style.display = "";
    clearTimeout(toastTimer); toastTimer = setTimeout(() => { ui.toast.style.opacity = "0"; setTimeout(() => { ui.toast.style.display = "none"; }, 300); }, 3500);
  }
  function stats(store) {
    store = store || loadStore();
    const jobs = store.order.filter((id) => store.jobs[id]);
    const noCo = jobs.filter((id) => !jobCompany(store.jobs[id]));
    return { jobs: jobs.length, full: fullSet(store).size, noCompany: noCo.length, noCompanyKeys: noCo };
  }
  function renderBusy() { if (ui) ui.stop.style.display = busy ? "" : "none"; }
  function updateCount(store) {
    if (!ui) return; store = store || loadStore();
    const st = stats(store);
    ui.count.textContent = `My list: ${st.jobs} job${st.jobs === 1 ? "" : "s"} (${st.full} with full description)`;
    ui.noco.textContent = st.noCompany ? `${st.noCompany} missing company` : ""; ui.noco.style.display = st.noCompany ? "" : "none";
    renderList(store); renderThisJob(true, store);
  }
  function el(tag, css, text, attrs) { const e = D.createElement(tag); if (css) e.style.cssText = css; if (text != null) e.textContent = text; if (attrs) for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); return e; }
  const C = { bg: "#15171a", sec: "#1e2125", line: "#2c3036", text: "#e8e8e8", dim: "#9aa0a6", acc: "#4ea1ff", ok: "#3ecf6e", warn: "#f0b429" };
  const BTN = `background:#2a2f36;color:${C.text};border:1px solid #3a4049;border-radius:5px;padding:4px 8px;cursor:pointer;font:inherit;font-size:12px`;
  const BTN_MAIN = `background:#1f4f86;color:#fff;border:1px solid #2d6cb5;border-radius:5px;padding:5px 9px;cursor:pointer;font:inherit;font-size:12.5px;font-weight:600`;
  function renderList(store) {
    if (!ui) return; store = store || loadStore();
    const box = ui.list; box.textContent = "";
    if (!store.order.length) { box.appendChild(el("div", `color:${C.dim};padding:6px 2px`, "Empty. Use Add this page, or click jobs with Auto-add on.")); return; }
    for (const id of store.order.slice().reverse()) {
      const e = store.jobs[id]; if (!e) continue;
      const r = normalizeRaw(e);
      const row = el("div", `display:flex;align-items:center;gap:5px;padding:3px 2px;border-bottom:1px solid ${C.line}`, null, { "data-ih-row": id });
      const full = hasFull(e);
      row.appendChild(el("span", `color:${full ? C.ok : C.dim};font-size:11px;flex:none`, full ? "●" : "○", { title: full ? "full description" : "snippet only — use Get full descriptions" }));
      const a = el("a", `color:${C.text};text-decoration:none;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap`, null, { href: r.url, target: "_blank", rel: "noopener", title: [r.title, r.employer.name, fmtPay(r.baseSalary)].filter(Boolean).join(" — ") });
      a.appendChild(el("span", "font-weight:600", r.title || id));
      const extra = [r.employer.name, fmtPay(r.baseSalary)].filter(Boolean).join(" — ");
      if (extra) a.appendChild(el("span", `color:${C.dim}`, " — " + extra));
      row.appendChild(a);
      const x = el("button", `background:none;border:none;color:${C.dim};cursor:pointer;font-size:13px;flex:none;padding:0 3px`, "✕", { title: "Remove from list", "data-ih-remove": id });
      x.addEventListener("click", (ev) => { ev.preventDefault(); ev.stopPropagation(); removeJob(id); });
      row.appendChild(x);
      box.appendChild(row);
    }
  }
  function renderThisJob(force, store) {
    if (!ui) return;
    const id = currentJobId(store);
    if (!force && id === lastThisId) return;
    lastThisId = id;
    store = store || loadStore();
    if (!id) { ui.thisTitle.textContent = "No job open — click a job on the page."; ui.thisMeta.textContent = ""; ui.thisBtns.style.display = "none"; return; }
    let title = null, co = null;
    const e = store.jobs[id];
    if (e) { const r = normalizeRaw(e); title = r.title; co = r.employer.name; }
    if (!title && apiCache.get(id)) { const j = apiCache.get(id); title = j.title; co = j.companyName; }
    if (!title && lastClickedCard) { title = lastClickedCard.title; co = lastClickedCard.company; }
    if (!title) { const p = readPane(D); if (p) { title = p.title; co = p.company; } }
    ui.thisTitle.textContent = (title || id) + (co ? " — " + co : "");
    ui.thisMeta.textContent = e ? (hasFull(e) ? "✓ in your list, full description" : "✓ in your list, snippet only") : "not in your list yet";
    ui.thisBtns.style.display = "flex";
  }
  function buildUI() {
    for (const old of D.querySelectorAll("[data-honestjobs-harvest='panel']")) { if (old.getAttribute("data-ih-version") === VERSION && ui) return; old.remove(); }
    const p = el("div", `position:fixed;right:12px;bottom:12px;z-index:2147483647;width:320px;max-height:calc(100vh - 24px);overflow:auto;background:${C.bg};color:${C.text};font:12.5px/1.35 system-ui,-apple-system,"Segoe UI",sans-serif;border:1px solid ${C.line};border-radius:10px;box-shadow:0 6px 24px rgba(0,0,0,.5)`, null, { "data-honestjobs-harvest": "panel", "data-ih-version": VERSION });
    const head = el("div", `display:flex;align-items:center;gap:6px;padding:8px 10px;background:${C.sec};border-bottom:1px solid ${C.line};cursor:move;border-radius:10px 10px 0 0`);
    head.appendChild(el("b", "letter-spacing:.5px;font-size:12px", "HONESTJOBS HARVEST"));
    head.appendChild(el("span", `color:${C.dim};font-size:11px`, "v" + VERSION));
    head.appendChild(el("span", "flex:1"));
    const min = el("button", `background:none;border:none;color:${C.text};cursor:pointer;font-size:14px;padding:0 2px`, "▾", { title: "Collapse / expand", "data-ih-btn": "collapse" });
    head.appendChild(min);
    const count = el("div", "font-size:15px;font-weight:700;padding:8px 10px 0", "My list: 0 jobs");
    const noco = el("div", `color:${C.warn};font-size:11.5px;padding:0 10px`, "");
    const statusWrap = el("div", "padding:4px 10px 6px");
    const status = el("div", `color:${C.acc};word-break:break-word`, "Ready. Search, then Add this page.", { "data-ih-status": "1" });
    const detail = el("div", `color:${C.dim};font-size:11px;word-break:break-word;display:none`, "");
    const stop = el("button", BTN + `;background:#7a1f1f;border-color:#a33;margin-top:4px;display:none`, "■ Stop", { "data-ih-btn": "stop" });
    stop.addEventListener("click", () => { stopFlag = true; setStatus("Stopping after the current request…"); });
    statusWrap.append(status, detail, stop);
    const toastEl = el("div", `position:sticky;bottom:0;margin:0 8px 8px;padding:6px 8px;background:#243b55;color:#fff;border-radius:6px;font-size:12px;transition:opacity .3s;display:none;opacity:0`, "", { "data-ih-toast": "1" });
    const body = el("div", "");
    const section = (title) => { const sct = el("div", `margin:6px 8px;padding:7px 8px;background:${C.sec};border:1px solid ${C.line};border-radius:7px`); sct.appendChild(el("div", `font-size:10.5px;letter-spacing:1px;color:${C.dim};font-weight:700;margin-bottom:5px`, title)); body.appendChild(sct); return sct; };
    const action = (parent, id, label, hint, fn, main) => {
      const wrap = el("div", "margin-bottom:6px");
      const b = el("button", main ? BTN_MAIN : BTN, label, { "data-ih-btn": id });
      b.addEventListener("click", (ev) => { ev.preventDefault(); ev.stopPropagation(); (() => { try { return Promise.resolve(fn()); } catch (e) { return Promise.reject(e); } })().catch((e) => { setStatus("Error: " + e.message); toast("Error: " + e.message); }); });
      wrap.appendChild(b);
      if (hint) wrap.appendChild(el("div", `color:${C.dim};font-size:11.5px;margin-top:2px`, hint));
      parent.appendChild(wrap); return wrap;
    };
    const check = (parent, key, label, onChange, hint) => {
      const l = el("label", "display:flex;align-items:center;gap:6px;cursor:pointer;margin:2px 0");
      const c = el("input", "", null, { type: "checkbox", "data-ih-chk": key }); c.checked = !!settings[key];
      c.addEventListener("change", () => onChange(c.checked));
      l.append(c, D.createTextNode(label)); parent.appendChild(l);
      if (hint) parent.appendChild(el("div", `color:${C.dim};font-size:11.5px;margin:0 0 4px 20px`, hint));
      return c;
    };
    // ADD JOBS
    const add = section("ADD JOBS");
    action(add, "add-page", "Add this page", "Adds every job card on this page to your list (full descriptions come with them).", () => grabPageFull(), true);
    const ap = action(add, "add-all", "Add all pages", "Loads every result of this search (100 per request, 1.5–3 s apart). Honest Jobs caps a search at 2 pages.", () => grabAllPages());
    check(ap, "thenEnrich", "also get full descriptions", (v) => { settings.thenEnrich = v; saveSettings(settings); });
    action(add, "enrich", "Get full descriptions", "Looks up each job that only has a card snippet (about 2 s each).", () => enrich());
    check(add, "auto", "Auto-add jobs I click", (v) => { setAuto(v); const m = v ? "Auto-add is on: jobs you click are added with full descriptions" : "Auto-add is off"; setStatus(m); toast(m); }, "Each job you open gets added with its full description.");
    // THIS JOB
    const tj = section("THIS JOB");
    const thisTitle = el("div", "font-weight:600;word-break:break-word", "No job open", { "data-ih-this": "title" });
    const thisMeta = el("div", `color:${C.dim};font-size:11.5px;margin-bottom:5px`, "", { "data-ih-this": "meta" });
    const thisBtns = el("div", "display:none;flex-wrap:wrap;gap:4px");
    for (const [id, label, kind] of [["job-add", "Add to list", "add"], ["job-copy-json", "Copy JSON", "copy-json"], ["job-copy-md", "Copy MD", "copy-md"], ["job-save-json", "Save JSON", "save-json"], ["job-save-md", "Save MD", "save-md"]]) {
      const b = el("button", id === "job-add" ? BTN_MAIN : BTN, label, { "data-ih-btn": id });
      b.addEventListener("click", (ev) => { ev.preventDefault(); ev.stopPropagation(); thisJobAction(kind).catch((e) => { setStatus("Error: " + e.message); toast("Error: " + e.message); }); });
      thisBtns.appendChild(b);
    }
    tj.append(thisTitle, thisMeta, thisBtns);
    tj.appendChild(el("div", `color:${C.dim};font-size:11px;margin-top:4px`, "JSON = your app's ATS format. Fetches the full description first if needed."));
    // MY LIST
    const ml = section("MY LIST");
    const list = el("div", "max-height:200px;overflow-y:auto;font-size:12px", null, { "data-ih-list": "1" });
    ml.appendChild(list);
    const legend = el("div", `display:flex;align-items:center;gap:8px;margin-top:5px;color:${C.dim};font-size:11px`);
    legend.append(el("span", "", "● full  ○ snippet · click a title to open it"), el("span", "flex:1"));
    const clr = el("button", BTN + ";font-size:11px;padding:2px 6px", "Clear list", { "data-ih-btn": "clear-list" });
    clr.addEventListener("click", (ev) => { ev.preventDefault(); clearList(); });
    legend.appendChild(clr); ml.appendChild(legend);
    // EXPORT ALL
    const ex = section("EXPORT ALL");
    const row = el("div", "display:flex;gap:4px;flex-wrap:wrap;align-items:center");
    const sel = (id, opts) => { const s = el("select", `background:#2a2f36;color:${C.text};border:1px solid #3a4049;border-radius:5px;padding:3px;font:inherit;font-size:12px`, null, { "data-ih-sel": id }); for (const [v, l] of opts) { const o = el("option", "", l, { value: v }); s.appendChild(o); } return s; };
    const fmt = sel("format", [["ats", "ATS JSON (your app's format)"], ["md", "Markdown"], ["raw", "Raw JSON"]]);
    const act = sel("action", [["save", "Save file"], ["copy", "Copy to clipboard"]]);
    const exb = el("button", BTN_MAIN, "Export", { "data-ih-btn": "export" });
    exb.addEventListener("click", (ev) => { ev.preventDefault(); exportAll(fmt.value, act.value).catch((e) => { setStatus("Export failed: " + e.message); toast("Export failed: " + e.message); }); });
    row.append(fmt, act, exb); ex.appendChild(row);
    // ADVANCED
    const adv = el("details", `margin:6px 8px 10px;color:${C.dim};font-size:11.5px`);
    adv.appendChild(el("summary", "cursor:pointer", "Advanced"));
    const advIn = el("div", "padding:5px 2px");
    check(advIn, "keepJunk", "keep raw junk (analytics/plan fields) in Raw JSON", (v) => { settings.keepJunk = v; saveSettings(settings); });
    action(advIn, "debug", "Debug", "Saves this page as .html plus the captured API traffic as .json so they can be checked.", () => saveDebug());
    adv.appendChild(advIn); body.appendChild(adv);
    min.addEventListener("click", (ev) => { ev.stopPropagation(); const h = body.style.display === "none"; body.style.display = h ? "" : "none"; min.textContent = h ? "▾" : "▸"; settings.collapsed = !h; saveSettings(settings); });
    if (settings.collapsed) { body.style.display = "none"; min.textContent = "▸"; }
    head.addEventListener("mousedown", (ev) => {
      if (ev.target === min) return;
      const r = p.getBoundingClientRect(); const dx = ev.clientX - r.left, dy = ev.clientY - r.top;
      const mv = (e) => { p.style.left = Math.max(0, e.clientX - dx) + "px"; p.style.top = Math.max(0, e.clientY - dy) + "px"; p.style.right = "auto"; p.style.bottom = "auto"; };
      const up = () => { D.removeEventListener("mousemove", mv); D.removeEventListener("mouseup", up); };
      D.addEventListener("mousemove", mv); D.addEventListener("mouseup", up); ev.preventDefault();
    });
    p.append(head, count, noco, statusWrap, body, toastEl);
    (D.body || D.documentElement).appendChild(p);
    ui = { panel: p, count, noco, status, detail, stop, toast: toastEl, list, thisTitle, thisMeta, thisBtns, fmt, act };
    updateCount(); renderBusy();
    setInterval(() => { try { renderThisJob(false); } catch (e) {} }, 1000);
    // Angular can re-render <body> children; put the panel back if it disappears.
    setInterval(() => { if (ui && !ui.panel.isConnected) (D.body || D.documentElement).appendChild(ui.panel); }, 2000);
  }

  const api = { version: VERSION, config, decodeEntities, htmlToText, parseSalaryText, parseLocationString, toIso, relativeToIso, hjDate, normUnit, toSlug, jobPostSlug,
    salaryFromApi, salaryFromText, getDomCards, parseCard, readPane, matchCard, findApiJob, synthId, ingestCapture, getApiCache: () => apiCache, getResults: () => results.slice(),
    getLastSearch: () => lastSearch, baseSearch, searchFromPage, searchJobs, fetchJob, apiPost, looksBlocked, normalizeRaw, grabPage, grabPageFull, mergeKeep, mergeFill, employerOf,
    grabAllPages, enrich, autoCapture, onCardClick, setAuto, getSettings: () => settings, stats, currentJobId, saveDebug, hookActive, getCaptureLog: () => captureLog.slice(),
    stop: () => { stopFlag = true; }, loadStore, saveStore, clearStore, rawExport, atsExport, stamp, buildUI, reconcileSynthetic, replaceKey,
    stripJunk, htmlToMd, fmtPay, toMarkdown, toMarkdownAll, copyText, thisJobEntry, thisJobAction, exportAll, removeJob, clearList, renderThisJob, JUNK_KEYS };
  try { W.__honestjobsHarvestV1 = (typeof cloneInto === "function" && typeof exportFunction === "function") ? api : api; } catch (e) {}
  try { window.__honestjobsHarvestV1 = api; } catch (e) {}

  injectHook();
  const start = () => { buildUI(); if (settings.auto) installAuto(); };
  if (D.readyState === "loading") D.addEventListener("DOMContentLoaded", start); else start();
})();

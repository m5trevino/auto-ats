// ==UserScript==
// @name         INDEED HARVEST v1.4
// @namespace    http://tampermonkey.net/
// @version      1.4
// @description  Build a list of Indeed jobs (with full descriptions), copy/save one job or export all as your ATS JSON, Markdown or raw JSON. Firefox + Tampermonkey.
// @author       The Architect
// @match        *://*.indeed.com/*
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_deleteValue
// @grant        unsafeWindow
// @grant        GM_setClipboard
// @run-at       document-idle
// @noframes
// ==/UserScript==
/*
  Panel (bottom-right, v1.4): ADD JOBS (Add this page | Add all pages [also get full descriptions] | Get full descriptions | [Auto-add jobs I click])
  · THIS JOB (Add to list | Copy JSON | Copy MD | Save JSON | Save MD) · MY LIST (rows, ✕, Clear list) · EXPORT ALL (format + Save/Copy)
  · Advanced (keep raw junk, Debug). Stop shows only while something runs.
  v1.1: Grab page on ?vjk/selected job also fetches /viewjob for full info; Auto captures the selected job
  on every selection change; Grab all pages walks result pages via same-origin fetch.
  v1.2: company name/link/cmpSlug from [data-testid=company-info-metadata] a (rnvj home-page pane, cards,
  fetched /viewjob); merges never overwrite a value with an empty one; regrab patches jobs missing a company.
  v1.3: mapped from a real saved home page (see indeed-harvest/live/STRUCTURE.md): rnvj pane (vj-job-title,
  company-info-metadata, structured-job-summary, .simple-job-description-html), pane jk from fromjk links,
  compact carousel cards, space-separated data-testid lists; viewjob parser scans every script (JSON-LD,
  application/json, __NEXT_DATA__, window.X = {...}, JSON.parse("...")) + DOM; Debug button saves HTML.
  v1.4: redesigned panel (Add jobs / This job / My list / Export all), single-job copy/save as ATS JSON or
  Markdown, Markdown export, raw export strips ad/tracking junk; normalizer maps live card fields seen in a
  real dump (jobTypes strings, jobCardRequirementsModel, remoteWorkModel, DOM "+N" attribute suffixes).
  Store: Tampermonkey storage (GM_setValue, no 5MB cap), falls back to localStorage.
  Key "indeedHarvestV1" = { jobs: { jk: rawEntry }, order: [jk...] }.
  Test hook: window.__indeedHarvestV1
*/
(function () {
  "use strict";
  const VERSION = "1.4";
  const W = (typeof unsafeWindow !== "undefined" && unsafeWindow) ? unsafeWindow : window;
  const D = document;
  const STORE_KEY = "indeedHarvestV1";
  const HAS_GM = typeof GM_getValue === "function" && typeof GM_setValue === "function";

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
    } catch (e) { console.warn("[indeed-harvest] load failed", e); return emptyStore(); }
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

  // ---------- generic helpers ----------
  const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const str = (v) => (typeof v === "string" ? v.trim() : (typeof v === "number" ? String(v) : ""));
  const first = (...vals) => { for (const v of vals) { if (v !== undefined && v !== null && v !== "") return v; } return null; };

  // Find the JSON object literal assigned right after a regex marker. String-aware brace matcher.
  function extractJsonAfter(text, markerRe) {
    if (!text) return null;
    const m = markerRe.exec(text);
    if (!m) return null;
    return extractObjectAt(text, m.index + m[0].length);
  }
  function extractObjectAt(text, i) {
    while (i < text.length && /\s/.test(text[i])) i++;
    if (text[i] !== "{") return null;
    let depth = 0, inStr = false, esc = false, q = "";
    for (let j = i; j < text.length; j++) {
      const c = text[j];
      if (inStr) {
        if (esc) esc = false;
        else if (c === "\\") esc = true;
        else if (c === q) inStr = false;
        continue;
      }
      if (c === '"' || c === "'") { inStr = true; q = c; continue; }
      if (c === "{") depth++;
      else if (c === "}") { depth--; if (depth === 0) { try { return JSON.parse(text.slice(i, j + 1)); } catch (e) { return null; } } }
    }
    return null;
  }
  const RE_INITIAL = /window\._initialData\s*=\s*/;
  const RE_MOSAIC = /window\.mosaic\.providerData\[\s*["']mosaic-provider-jobcards["']\s*\]\s*=\s*/;

  // Depth-limited search for the first value under any of the given keys.
  function deepFind(obj, keys, test, maxDepth) {
    const want = new Set(keys); maxDepth = maxDepth || 8;
    const seen = new Set();
    const stack = [[obj, 0]];
    while (stack.length) {
      const [o, d] = stack.shift();
      if (!o || typeof o !== "object" || seen.has(o) || d > maxDepth) continue;
      seen.add(o);
      for (const k of Object.keys(o)) {
        const v = o[k];
        if (want.has(k) && v !== null && v !== undefined && v !== "" && (!test || test(v))) return v;
      }
      for (const k of Object.keys(o)) { const v = o[k]; if (v && typeof v === "object") stack.push([v, d + 1]); }
    }
    return null;
  }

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

  // ---------- company helpers (mirrored in indeed_to_ats.py) ----------
  // Drop tracking params (fromjk, tk, campaignid, from); keep everything else as-is.
  function stripFromjk(u) {
    if (!u) return u;
    const [beforeHash, ...h] = String(u).split("#");
    const qi = beforeHash.indexOf("?");
    let out = beforeHash;
    if (qi >= 0) { const q = beforeHash.slice(qi + 1).split("&").filter((x) => x && !/^(fromjk|tk|campaignid|from)=/i.test(x)); out = beforeHash.slice(0, qi) + (q.length ? "?" + q.join("&") : ""); }
    return out + (h.length ? "#" + h.join("#") : "");
  }
  function cmpSlugOf(u) {
    const m = u && /\/cmp\/([^/?#]+)/.exec(String(u));
    if (!m) return null;
    try { return decodeURIComponent(m[1]); } catch (e) { return m[1]; }
  }
  function deslug(slug) {
    if (!slug) return null;
    return String(slug).replace(/[-_+]+/g, " ").replace(/\s+,/g, ",").replace(/\s+\d+$/, "").replace(/\s+/g, " ").trim() || null;
  }
  // Company name + href from a card, pane or viewjob document. loose=true also allows the card-level company-name testid.
  const CO_ANCHOR = "[data-testid='company-info-metadata'] a";
  const CO_TESTIDS = "[data-testid='inlineHeader-companyName'], [data-testid='jobsearch-JobInfoHeader-companyName'], [data-company-name='true']";
  function companyFromDom(root, loose) {
    if (!root || !root.querySelector) return { name: null, href: null };
    let name = null, href = null;
    const a = root.querySelector(CO_ANCHOR);
    if (a) {
      name = txt(a) || ((a.getAttribute("aria-label") || "").replace(/\s*\(opens in a new tab\)\s*$/i, "").trim()) || null;
      href = a.getAttribute("href") || null;
    }
    if (!name || !href) {
      const el = root.querySelector(CO_TESTIDS + (loose ? ", [data-testid='company-name']" : ""));
      if (el) {
        if (!name) name = txt(el) || null;
        const l = el.matches("a[href]") ? el : (el.querySelector("a[href]") || el.closest("a[href]"));
        if (!href && l) href = l.getAttribute("href");
      }
    }
    return { name, href };
  }
  // Shallow merge: next wins unless its value is empty (null/""/[]/{}).
  const isEmptyVal = (v) => v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length) || (isObj(v) && !Object.keys(v).length);
  function mergeKeep(prev, next) {
    const out = Object.assign({}, prev || {});
    for (const [k, v] of Object.entries(next || {})) if (!isEmptyVal(v) || !(k in out)) out[k] = v;
    return out;
  }

  // ---------- normalize helpers (mirrored in indeed_to_ats.py) ----------
  const UNIT_MAP = { YEAR: "YEAR", YEARLY: "YEAR", ANNUAL: "YEAR", ANNUALLY: "YEAR", YR: "YEAR", MONTH: "MONTH", MONTHLY: "MONTH", WEEK: "WEEK", WEEKLY: "WEEK", DAY: "DAY", DAILY: "DAY", HOUR: "HOUR", HOURLY: "HOUR", HR: "HOUR" };
  function normUnit(u) { if (!u) return null; return UNIT_MAP[String(u).trim().toUpperCase().replace(/^PER_?|S$/g, "")] || UNIT_MAP[String(u).trim().toUpperCase()] || null; }

  function parseSalaryText(text, currency) {
    if (!text) return null;
    const t = decodeEntities(String(text)).replace(/,/g, "");
    const nums = [];
    const re = /(?:[$£€₹]|\b(?:USD|CAD|GBP|EUR|AUD|INR)\s?)?\s*(\d+(?:\.\d+)?)\s*([kK])?\b/g;
    let m;
    while ((m = re.exec(t)) && nums.length < 2) {
      let n = parseFloat(m[1]); if (m[2]) n *= 1000;
      nums.push(n);
    }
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

  const COUNTRY_BY_SUB = { www: ["US", "United States", "USD"], "": ["US", "United States", "USD"], ca: ["CA", "Canada", "CAD"], uk: ["GB", "United Kingdom", "GBP"], au: ["AU", "Australia", "AUD"], in: ["IN", "India", "INR"], ie: ["IE", "Ireland", "EUR"], nz: ["NZ", "New Zealand", "NZD"] };
  function countryFromUrl(u) {
    try { const h = new URL(u).hostname.toLowerCase(); const sub = h.replace(/\.?indeed\.com$/, "").replace(/^www\./, "").split(".").pop() || "www"; return COUNTRY_BY_SUB[sub] || COUNTRY_BY_SUB.www; } catch (e) { return COUNTRY_BY_SUB.www; }
  }

  function parseLocationString(s) {
    const out = { city: null, admin1Code: null };
    if (!s) return out;
    let t = decodeEntities(String(s)).replace(/\s+/g, " ").trim();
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
    if (typeof v === "number" || (/^\d{9,13}$/.test(String(v)))) {
      let n = Number(v); if (n < 1e11) n *= 1000;
      const d = new Date(n); return isNaN(d) ? null : d.toISOString();
    }
    const s = String(v).trim();
    const rel = relativeToIso(s, refMs);
    if (rel) return rel;
    if (/^\d{4}-\d{2}-\d{2}/.test(s)) { const d = new Date(s.length === 10 ? s + "T00:00:00Z" : s); return isNaN(d) ? null : d.toISOString(); }
    const d = new Date(s); return isNaN(d) ? null : d.toISOString();
  }
  function relativeToIso(s, refMs) {
    if (!s) return null;
    const t = String(s).toLowerCase();
    const ref = refMs || Date.now();
    let days = null;
    if (/just posted|today|hours? ago|minutes? ago|just now/.test(t)) days = 0;
    else { const m = /(\d+)\+?\s*days?\s+ago/.exec(t); if (m) days = parseInt(m[1], 10); }
    if (days === null) return null;
    return new Date(ref - days * 86400000).toISOString();
  }

  const JOB_TYPE_RE = /^(full[- ]time|part[- ]time|contract|contractor|temporary|temp|internship|permanent|seasonal|per diem|prn|freelance|temp[- ]to[- ]hire|apprenticeship|volunteer|fixed term)$/i;
  function pairsToDict(list) {
    const out = {};
    if (!list) return out;
    if (isObj(list)) { for (const [k, v] of Object.entries(list)) out[k] = typeof v === "string" ? v : str(v && v.label) || k; return out; }
    if (!Array.isArray(list)) return out;
    for (const a of list) {
      if (typeof a === "string") { if (a.trim()) out[a.trim()] = a.trim(); continue; }
      if (!isObj(a)) continue;
      const label = str(first(a.label, a.name, a.text, a.value));
      const code = str(first(a.suid, a.key, a.code, a.id)) || label;
      if (label) out[code] = label;
    }
    return out;
  }

  // ---------- card extraction ----------
  function getMosaicCards(win, doc) {
    let results = null;
    try { results = win.mosaic.providerData["mosaic-provider-jobcards"].metaData.mosaicProviderJobCardsModel.results; } catch (e) {}
    if (!Array.isArray(results)) {
      for (const sc of doc.querySelectorAll("script")) {
        const t = sc.textContent || "";
        if (t.indexOf("mosaic-provider-jobcards") < 0) continue;
        const data = extractJsonAfter(t, RE_MOSAIC);
        const r = data && data.metaData && data.metaData.mosaicProviderJobCardsModel && data.metaData.mosaicProviderJobCardsModel.results;
        if (Array.isArray(r)) { results = r; break; }
      }
    }
    if (!Array.isArray(results)) {
      // provider key / model path changed? collect any array of objects carrying a jobkey.
      const found = [];
      try { const pd = win.mosaic && win.mosaic.providerData; if (pd) for (const k of Object.keys(pd)) found.push(...jobArrays(pd[k])); } catch (e) {}
      if (!found.length) for (const sc of doc.querySelectorAll("script")) {
        const t = sc.textContent || "";
        if (t.indexOf("jobkey") < 0) continue;
        const re = /providerData\[\s*["'][^"']+["']\s*\]\s*=\s*/g; let m;
        while ((m = re.exec(t))) { const o = extractObjectAt(t, m.index + m[0].length); if (o) found.push(...jobArrays(o)); }
      }
      if (found.length) { const seen = new Set(); results = found.filter((c) => !seen.has(c.jobkey) && seen.add(c.jobkey)); }
    }
    return Array.isArray(results) ? results.filter((c) => c && c.jobkey) : [];
  }
  function jobArrays(obj) {
    const out = []; const stack = [[obj, 0]]; const seen = new Set();
    while (stack.length) {
      const [o, d] = stack.pop();
      if (!o || typeof o !== "object" || seen.has(o) || d > 7) continue; seen.add(o);
      if (Array.isArray(o)) { if (o.some((x) => isObj(x) && typeof x.jobkey === "string")) { out.push(...o.filter((x) => isObj(x) && x.jobkey)); continue; } for (const x of o) stack.push([x, d + 1]); }
      else for (const k of Object.keys(o)) stack.push([o[k], d + 1]);
    }
    return out;
  }

  function txt(el) { return el ? (el.textContent || "").replace(/\u00a0/g, " ").replace(/\s+/g, " ").trim() : ""; }
  function getDomCards(doc) {
    const out = []; const seen = new Set();
    const els = [...doc.querySelectorAll("[data-jk]")];
    const hidden = (el) => !!el.closest("[aria-hidden='true']");
    els.sort((x, y) => hidden(x) - hidden(y)); // visible cards win over aria-hidden clones
    for (const a of els) {
      if (a.closest("[data-indeed-harvest]")) continue;
      const jk = a.getAttribute("data-jk");
      if (!jk || seen.has(jk)) continue;
      const card = a.closest(".job_seen_beacon, .tapItem, [data-testid='slider_item'], [data-testid='simple-carousel-item'], .cardOutline, li") || a.parentElement;
      if (!card) continue;
      seen.add(jk);
      const titleEl = card.querySelector("[id^='jobTitle-']") || card.querySelector("h2.jobTitle span[title]") || card.querySelector("[data-testid='jobTitle']") || card.querySelector("h2.jobTitle") || a;
      // data-testid is often a space-separated list ("attribute_snippet_testid salary-snippet-container ...") -> use ~=
      const attrs = [...new Set([...card.querySelectorAll("[data-testid~='attribute_snippet_testid'], ul.metadataContainer > li")].map(txt).filter(Boolean))];
      const salaryText = txt(card.querySelector("[data-testid~='salary-snippet-container'], li.salary-snippet-container, [data-testid='salary-snippet']")) || attrs.find((x) => /[$£€₹]\s?\d/.test(x)) || null;
      const compactCo = card.querySelector(".jobcard-compact-company, .company-info-container");
      const snip = card.querySelector("[data-testid='belowJobSnippet'], .job-snippet, [data-testid='jobsnippet_footer']");
      const link = card.querySelector("a[href*='jk=']");
      const href = a.getAttribute("href") || (link && link.getAttribute("href")) || null;
      out.push({
        jk,
        title: (titleEl && (titleEl.getAttribute("title") || txt(titleEl))) || null,
        company: companyFromDom(card, true).name || txt(compactCo) || null,
        companyUrl: companyFromDom(card, true).href,
        location: txt(card.querySelector("[data-testid='text-location']")) || (compactCo && txt((compactCo.closest(".jobcard-compact-company") || compactCo).nextElementSibling)) || null,
        salaryText,
        attributes: attrs,
        snippetHtml: snip ? snip.innerHTML : null,
        dateText: txt(card.querySelector("[data-testid='myJobsStateDate'], span.date")) || null,
        href,
      });
    }
    return out;
  }

  // ---------- viewjob extraction ----------
  function descFrom(v) {
    if (!v) return null;
    if (typeof v === "string") return v;
    if (isObj(v)) return first(v.html, v.content, v.text, v.sanitizedJobDescription) || null;
    return null;
  }
  function parseViewjobData(init, doc, pageUrl, extra) {
    extra = extra || {};
    const out = {};
    const jkFromUrl = (() => { try { return new URL(pageUrl).searchParams.get("jk"); } catch (e) { return null; } })();
    const i = init || {};
    const gqlJob = (() => { try { return i.hostQueryExecutionResult.data.jobData.results[0].job; } catch (e) { return null; } })() || extra.jobObj || null;
    const jiw = i.jobInfoWrapperModel || {};
    const jim = jiw.jobInfoModel || i.jobInfoModel || {};
    const hdr = jim.jobInfoHeaderModel || i.jobInfoHeaderModel || {};
    const sal = i.salaryInfoModel || jim.salaryInfoModel || (i.salaryInfoAndJobTypeModel && i.salaryInfoAndJobTypeModel.salaryInfoModel) || {};

    out.jk = first(i.jobKey, gqlJob && gqlJob.key, deepFind(i, ["jobKey", "jobkey"], (v) => typeof v === "string" && /^[0-9a-f]{16}$/.test(v), 5), jkFromUrl);
    out.title = first(gqlJob && gqlJob.title, hdr.jobTitle, i.jobTitle, deepFind(i, ["jobTitle"], (v) => typeof v === "string", 5));
    const domCo = doc ? companyFromDom(doc.querySelector("[data-testid='viewjob-main-content'], #rnvjContainerDesktop, [data-testid='desktop-job-header']") || doc, false) : { name: null, href: null };
    out.company = first(domCo.name, gqlJob && gqlJob.employer && gqlJob.employer.name, hdr.companyName, i.companyName, gqlJob && gqlJob.sourceEmployerName, deepFind(i, ["companyName"], (v) => typeof v === "string", 6));
    out.companyPageUrl = first(domCo.href, gqlJob && gqlJob.employer && (gqlJob.employer.relativeCompanyPageUrl || gqlJob.employer.companyPageUrl), hdr.companyOverviewLink, i.companyOverviewLink, deepFind(i, ["companyOverviewLink", "companyPageUrl", "relativeCompanyPageUrl"], (v) => typeof v === "string", 6));
    // description
    let html = first(descFrom(gqlJob && gqlJob.description), descFrom(jim.sanitizedJobDescription), descFrom(jim.jobDescriptionText), descFrom(i.sanitizedJobDescription),
      deepFind(i, ["sanitizedJobDescription", "jobDescriptionText", "jobDescription"], (v) => (typeof v === "string" && v.length > 40) || (isObj(v) && (v.content || v.html)), 8));
    if (html && isObj(html)) html = descFrom(html);
    if (!html && doc) { const el = doc.querySelector("#jobDescriptionText"); if (el) html = el.innerHTML; }
    out.descriptionHtml = html || null;
    out.cmpSlug = cmpSlugOf(out.companyPageUrl);
    out.descriptionText = (gqlJob && gqlJob.description && typeof gqlJob.description.text === "string" && gqlJob.description.text) || (html ? htmlToText(html) : null);
    // location
    const gl = (gqlJob && gqlJob.location) || {};
    out.city = first(gl.city, hdr.jobLocationCity, i.jobLocationCity) || null;
    out.state = first(gl.admin1Code, hdr.jobLocationState, i.jobLocationState) || null;
    out.countryCode = first(gl.countryCode) || null;
    out.countryName = first(gl.countryName) || null;
    out.location = first(gl.formatted && (gl.formatted.long || gl.formatted.short), hdr.formattedLocation, i.jobLocation, i.formattedLocation, deepFind(i, ["formattedLocation", "jobLocation"], (v) => typeof v === "string", 6),
      doc && txt(doc.querySelector("[data-testid='inlineHeader-companyLocation'], [data-testid='job-location'], [data-testid='jobsearch-JobInfoHeader-companyLocation']"))) || null;
    // salary
    const gc = (gqlJob && gqlJob.compensation) || {};
    const gbs = gc.baseSalary || {};
    out.salary = {
      min: first(gbs.range && gbs.range.min, sal.salaryMin, sal.min),
      max: first(gbs.range && gbs.range.max, sal.salaryMax, sal.max),
      type: first(gbs.unitOfWork, sal.salaryType, sal.type),
      currency: first(gc.currencyCode, sal.salaryCurrency, sal.currency),
      text: first(sal.salaryText, gc.formattedText, doc && txt(doc.querySelector("#salaryInfoAndJobType span, [data-testid='jobsearch-OtherJobDetailsContainer'] [aria-label*='Pay'], #salaryInfoAndJobType"))) || null,
    };
    // attributes
    const attrs = [];
    const pushAttrs = (list, group) => { if (!Array.isArray(list)) return; for (const a of list) { if (!a) continue; const label = str(first(a.label, a.name, a.text)); const suid = str(first(a.key, a.suid, a.code)); if (label) attrs.push({ suid: suid || label, label, group: group || a.group || null }); } };
    if (gqlJob) { pushAttrs(gqlJob.attributes, null); }
    const tax = first(i.taxonomyAttributes, jim.taxonomyAttributes);
    if (Array.isArray(tax)) for (const g of tax) pushAttrs(g && g.attributes, g && g.label);
    const jtm = i.jobDetailsSection || i.jobTagModel || null;
    if (jtm) { const l = deepFind(jtm, ["attributes", "tags"], Array.isArray, 4); pushAttrs(l, null); }
    out.attributes = attrs;
    const bens = [];
    const bl = first(gqlJob && gqlJob.benefits, i.benefitsModel && i.benefitsModel.benefits, jim.benefitsModel && jim.benefitsModel.benefits);
    if (Array.isArray(bl)) for (const b of bl) { const label = str(first(b && b.label, b && b.name, b)); if (label) bens.push({ suid: str(first(b.key, b.suid)) || label, label }); }
    out.benefits = bens;
    const jt = first(i.jobMetadataHeaderModel && i.jobMetadataHeaderModel.jobType, jim.jobType);
    out.jobTypesText = jt ? String(jt).split(/\s*,\s*/).filter(Boolean) : [];
    // misc
    out.applyUrl = first(gqlJob && gqlJob.url && !/indeed\.com/.test(gqlJob.url) ? gqlJob.url : null, i.applyButtonLinkModel && i.applyButtonLinkModel.href,
      deepFind(i, ["thirdPartyApplyUrl", "applyUrl", "externalApplyUrl"], (v) => typeof v === "string" && v.length > 5, 6)) || null;
    out.refNum = first(gqlJob && (gqlJob.requisitionId || gqlJob.refNum), deepFind(i, ["requisitionId", "refNum", "jobReferenceNumber"], (v) => typeof v === "string" || typeof v === "number", 6)) || null;
    out.datePublished = first(gqlJob && gqlJob.datePublished, i.datePublished, deepFind(i, ["datePublished", "pubDate"], null, 6)) || null;
    out.dateOnIndeed = first(gqlJob && gqlJob.dateOnIndeed, deepFind(i, ["dateOnIndeed", "createDate"], null, 6)) || null;
    out.relativeTime = first(i.hiringInsightsModel && i.hiringInsightsModel.age, deepFind(i, ["formattedRelativeTime", "age"], (v) => typeof v === "string" && /ago|posted|today/i.test(v), 6)) || null;
    const exp = first(gqlJob && gqlJob.expired, jim.expired, i.expired, i.isExpired);
    out.expired = exp === null ? null : !!exp;
    out.language = first(gqlJob && gqlJob.language, i.language, doc && doc.documentElement && doc.documentElement.getAttribute("lang")) || null;
    out.isUrgentHire = !!first(gqlJob && gqlJob.isUrgentHire, i.urgentlyHiring) || null;
    // keep raw model picks (description stored once above)
    const raw = {};
    for (const k of ["jobKey", "jobTitle", "salaryInfoModel", "benefitsModel", "jobMetadataHeaderModel", "hiringInsightsModel", "applyButtonLinkModel", "taxonomyAttributes", "jobLocation", "companyOverviewLink"]) if (i[k] !== undefined) raw[k] = i[k];
    if (jiw && jiw.jobInfoModel) { const c = Object.assign({}, jiw.jobInfoModel); delete c.sanitizedJobDescription; delete c.jobDescriptionText; raw.jobInfoModel = c; }
    if (gqlJob) { const g = Object.assign({}, gqlJob); if (g.description) g.description = "[see descriptionHtml]"; raw.gqlJob = g; }
    out.raw = raw;
    // gaps: JSON-LD JobPosting, then page DOM (same components as the rnvj pane)
    const fill = (k, v) => { if (isEmptyVal(out[k]) && !isEmptyVal(v)) out[k] = v; };
    const ld = extra.ld ? ldToFields(extra.ld) : null;
    const dm = extra.dom || null;
    if (ld) {
      for (const k of ["title", "company", "companyPageUrl", "location", "city", "state", "countryCode", "datePublished", "refNum", "descriptionHtml"]) fill(k, ld[k]);
      if (out.salary.min == null && out.salary.max == null && ld.salary) out.salary = Object.assign({}, out.salary, ld.salary);
      if (!out.jobTypesText.length) out.jobTypesText = ld.jobTypes;
      raw.jsonLd = Object.assign({}, extra.ld, { description: "[see descriptionHtml]" });
    }
    if (dm) {
      fill("title", dm.title); fill("company", dm.company); fill("companyPageUrl", dm.companyUrl); fill("location", dm.location); fill("descriptionHtml", dm.descriptionHtml);
      if (!out.salary.text && dm.salaryText) out.salary.text = dm.salaryText;
      for (const t of dm.jobTypes || []) if (!out.jobTypesText.includes(t)) out.jobTypesText.push(t);
      if (!out.attributes.length) out.attributes = (dm.attributes || []).map((l) => ({ suid: l, label: l, group: null }));
    }
    if (out.descriptionHtml && !out.descriptionText) out.descriptionText = htmlToText(out.descriptionHtml);
    if (!out.cmpSlug) out.cmpSlug = cmpSlugOf(out.companyPageUrl);
    return out;
  }

  const EMP_TYPE = { FULL_TIME: "Full-time", PART_TIME: "Part-time", CONTRACTOR: "Contract", TEMPORARY: "Temporary", INTERN: "Internship", PER_DIEM: "Per diem", VOLUNTEER: "Volunteer" };
  function ldToFields(j) {
    const org = isObj(j.hiringOrganization) ? j.hiringOrganization : {};
    const loc0 = Array.isArray(j.jobLocation) ? j.jobLocation[0] : j.jobLocation;
    const ad = (loc0 && loc0.address) || {};
    const bs = isObj(j.baseSalary) ? j.baseSalary : null;
    const bv = bs && (isObj(bs.value) ? bs.value : { value: bs.value });
    let desc = typeof j.description === "string" ? j.description : null;
    if (desc && /&lt;\/?[a-z]/i.test(desc) && !/<[a-z]/i.test(desc)) desc = decodeEntities(desc);
    const et = [].concat(j.employmentType || []).map((x) => EMP_TYPE[String(x).toUpperCase()] || String(x));
    return {
      title: str(j.title) || null, company: str(org.name) || null, companyPageUrl: null,
      location: [ad.addressLocality, ad.addressRegion].filter(Boolean).join(", ") || null,
      city: ad.addressLocality || null, state: ad.addressRegion || null, countryCode: (isObj(ad.addressCountry) ? ad.addressCountry.name : ad.addressCountry) || null,
      datePublished: j.datePosted || null, refNum: (isObj(j.identifier) ? j.identifier.value : j.identifier) || null, descriptionHtml: desc,
      salary: bv ? { min: first(bv.minValue, bv.value), max: first(bv.maxValue, bv.value), type: bv.unitText || null, currency: bs.currency || null } : null,
      jobTypes: et,
    };
  }

  // Scan every <script> of a page for job data. Returns { init, jobObj, ld, strategies }.
  function scanScripts(doc, html, jk) {
    const strategies = [];
    const cands = [];
    let init = extractJsonAfter(html || "", RE_INITIAL);
    strategies.push("_initialData=" + (init ? "found" : "none"));
    const scripts = doc ? [...doc.querySelectorAll("script")] : [];
    let nJson = 0, nAssign = 0, nParse = 0;
    for (const sc of scripts) {
      const t = sc.textContent || ""; if (!t.trim()) continue;
      const type = (sc.getAttribute("type") || "").toLowerCase();
      if (/json/.test(type) || sc.id === "__NEXT_DATA__") { try { cands.push({ src: (sc.id || type), obj: JSON.parse(t) }); nJson++; } catch (e) {} continue; }
      if (type && !/javascript|module|^text\/js/.test(type)) continue;
      const re = /(?:window\.[\w$]+|window\[\s*["'][^"']+["']\s*\]|[\w$]+(?:\.[\w$]+)*(?:\[\s*["'][^"']+["']\s*\])+|(?:var|let|const)\s+[\w$]+)\s*=\s*(?=\{)/g;
      let m, guard = 0;
      while ((m = re.exec(t)) && guard++ < 80) { const o = extractObjectAt(t, m.index + m[0].length); if (o) { cands.push({ src: m[0].trim(), obj: o }); nAssign++; } }
      const rp = /JSON\.parse\(\s*"((?:[^"\\]|\\.)*)"\s*\)/g;
      guard = 0;
      while ((m = rp.exec(t)) && guard++ < 40) { try { const o = JSON.parse(JSON.parse('"' + m[1] + '"')); if (o && typeof o === "object") { cands.push({ src: "JSON.parse", obj: o }); nParse++; } } catch (e) {} }
    }
    strategies.push(`scripts=${scripts.length} json=${nJson} assigns=${nAssign} JSON.parse=${nParse}`);
    let ld = null, jobObj = null;
    for (const c of cands) {
      const posts = []; const st = [c.obj];
      while (st.length && posts.length < 5) { const o = st.pop(); if (Array.isArray(o)) st.push(...o); else if (isObj(o)) { if (o["@type"] === "JobPosting" || (Array.isArray(o["@type"]) && o["@type"].includes("JobPosting"))) posts.push(o); if (o["@graph"]) st.push(o["@graph"]); } }
      if (!ld && posts.length) ld = posts[0];
      if (!init && isObj(c.obj) && (c.obj.jobInfoWrapperModel || c.obj.hostQueryExecutionResult)) { init = c.obj; strategies.push("init-like object in " + c.src); }
      if (!jobObj) jobObj = findJobObj(c.obj, jk);
    }
    strategies.push("jsonLd=" + (ld ? "JobPosting" : "none"), "jobObj=" + (jobObj ? "found" : "none"));
    return { init, jobObj, ld, strategies };
  }
  // An object that looks like one job: matching key/jobKey (if jk known) and a description.
  function findJobObj(obj, jk) {
    const st = [[obj, 0]]; const seen = new Set(); let loose = null;
    while (st.length) {
      const [o, d] = st.shift();
      if (!o || typeof o !== "object" || seen.has(o) || d > 10) continue; seen.add(o);
      if (isObj(o)) {
        const desc = o.description || o.sanitizedJobDescription || o.jobDescription;
        const hasDesc = (typeof desc === "string" && desc.length > 80) || (isObj(desc) && (desc.html || desc.text));
        const id = first(o.key, o.jobKey, o.jobkey, o.jk);
        if (hasDesc && jk && id === jk) return o;
        if (hasDesc && !loose && (o.title || o.jobTitle) && !jk) loose = o;
      }
      for (const k of Object.keys(o)) { const v = o[k]; if (v && typeof v === "object") st.push([v, d + 1]); }
    }
    return loose;
  }

  let lastStrategies = [];
  function parseViewjobHtml(html, url, jk) {
    let doc = null;
    try { doc = new DOMParser().parseFromString(html, "text/html"); } catch (e) {}
    if (!jk) { try { jk = new URL(url).searchParams.get("jk"); } catch (e) {} }
    const sc = scanScripts(doc, html, jk);
    const root = doc ? (doc.querySelector(PANE_ROOT) || doc) : null;
    const dom = root ? paneFields(root) : null;
    const strategies = sc.strategies.concat(["dom: title=" + !!(dom && dom.title) + " company=" + !!(dom && dom.company) + " desc=" + !!(dom && dom.descriptionHtml)]);
    lastStrategies = strategies;
    if (!sc.init && !sc.jobObj && !sc.ld && !(dom && (dom.descriptionHtml || dom.title || dom.company))) return null;
    const vj = parseViewjobData(sc.init, doc, url, { jobObj: sc.jobObj, ld: sc.ld, dom });
    vj.strategies = strategies;
    return vj;
  }

  function looksBlocked(status, finalUrl, html, okRe) {
    okRe = okRe || RE_INITIAL;
    if (status === 403 || status === 429 || status === 503) return "HTTP " + status;
    if (finalUrl && /captcha|\/auth|secure\.indeed\.com|challenge/i.test(finalUrl)) return "redirected to " + finalUrl;
    if (html && !okRe.test(html) && /h-?captcha|g-recaptcha|cf-chl|challenge-platform|Just a moment|verify you are human|Additional Verification Required/i.test(html)) return "captcha page";
    return null;
  }

  function employerOf(e, abs) {
    const c = e.card || {}, vj = e.viewjob || {}, dm = e.dom || {};
    const url = first(vj.companyPageUrl, dm.paneCompanyUrl, c.companyOverviewLink, dm.companyUrl);
    const companyPageUrl = url ? stripFromjk(abs ? abs(url) : url) : null;
    const cmpSlug = first(vj.cmpSlug, cmpSlugOf(companyPageUrl));
    const name = first(vj.company, dm.paneCompany, c.company, c.truncatedCompany, dm.company, deslug(cmpSlug));
    return { name, companyPageUrl, cmpSlug };
  }
  const jobCompany = (e) => !!(e && employerOf(e).name);

  const REMOTE_LABEL = { REMOTE_HYBRID: "Hybrid remote", REMOTE_ALWAYS: "Remote", REMOTE: "Remote", REMOTE_TEMPORARY: "Temporarily remote", FULLY_REMOTE: "Remote" };

  // ---------- normalize raw entry -> ATS record ----------
  function normalizeRaw(e) {
    const c = e.card || null, vj = e.viewjob || null, dm = e.dom || null;
    const capMs = Date.parse(e.capturedAt || "") || Date.now();
    const [cc, cname, ccur] = countryFromUrl(e.sourceUrl || "https://www.indeed.com/");
    const origin = (() => { try { return new URL(e.sourceUrl).origin; } catch (x) { return "https://www.indeed.com"; } })();
    const abs = (u) => { if (!u) return null; try { return new URL(u, origin).href; } catch (x) { return u; } };
    const key = e.jk;

    // location
    const locStr = first(vj && vj.location, c && c.formattedLocation, dm && dm.location, dm && dm.paneLocation);
    const pl = parseLocationString(locStr);
    const location = {
      city: first(vj && vj.city, c && c.jobLocationCity, pl.city),
      admin1Code: first(vj && vj.state, c && c.jobLocationState, pl.admin1Code),
      countryName: first(vj && vj.countryName, cname),
      countryCode: first(vj && vj.countryCode, cc),
    };

    // salary
    let baseSalary = null;
    const vs = vj && vj.salary;
    if (vs && (vs.min != null || vs.max != null) && normUnit(vs.type)) baseSalary = { min: vs.min ?? null, max: vs.max ?? null, unitOfWork: normUnit(vs.type), currencyCode: vs.currency || ccur };
    if (!baseSalary && c && c.extractedSalary && (c.extractedSalary.min != null || c.extractedSalary.max != null)) {
      const es = c.extractedSalary; baseSalary = { min: es.min ?? null, max: es.max ?? null, unitOfWork: normUnit(es.type) || "YEAR", currencyCode: (c.salarySnippet && c.salarySnippet.currency) || ccur };
    }
    if (!baseSalary) baseSalary = parseSalaryText(first(vs && vs.text, c && c.salarySnippet && (c.salarySnippet.text || c.salarySnippet.salaryTextFormatted), dm && dm.salaryText), ccur);
    if (baseSalary && baseSalary.min != null && baseSalary.max != null && baseSalary.min > baseSalary.max) { const t = baseSalary.min; baseSalary.min = baseSalary.max; baseSalary.max = t; }

    // attributes / types / benefits / occupations
    const attributes = {}, jobTypes = {}, benefits = {}, occupations = {};
    const addAttr = (suid, label, group) => {
      if (!label) return;
      // label-only duplicates (pane/DOM chips repeating card taxonomy) are skipped
      if ((!suid || suid === label) && [attributes, benefits, occupations, jobTypes].some((o) => Object.values(o).includes(label))) return;
      suid = suid || label; const g = (group || "").toLowerCase();
      if (/benefit/.test(g)) benefits[suid] = label;
      else if (/occupation/.test(g)) occupations[suid] = label;
      else attributes[suid] = label;
      if (/job-?types?/.test(g) || JOB_TYPE_RE.test(label)) { jobTypes[suid] = label; attributes[suid] = label; }
    };
    if (c && Array.isArray(c.taxonomyAttributes)) for (const g of c.taxonomyAttributes) for (const a of (g && g.attributes) || []) addAttr(a.suid, a.label, g.label);
    if (c) {
      for (const t of Array.isArray(c.jobTypes) ? c.jobTypes : []) if (typeof t === "string" && t && !Object.values(jobTypes).includes(t)) addAttr(t, t, "job-types");
      const reqs = c.jobCardRequirementsModel && c.jobCardRequirementsModel.jobOnlyRequirements;
      for (const q of Array.isArray(reqs) ? reqs : []) if (q && q.label) addAttr(q.attrSuid || q.label, q.label, "requirements");
      const rt = c.remoteWorkModel && c.remoteWorkModel.type;
      if (rt) addAttr(String(rt), REMOTE_LABEL[rt] || String(rt).toLowerCase().replace(/_/g, " ").replace(/^\w/, (x) => x.toUpperCase()), "remote");
      else if (c.remoteLocation === true && !Object.values(attributes).includes("Remote")) addAttr("REMOTE", "Remote", "remote");
    }
    if (vj) { for (const a of vj.attributes || []) addAttr(a.suid, a.label, a.group); for (const b of vj.benefits || []) benefits[b.suid || b.label] = b.label; for (const t of vj.jobTypesText || []) if (!Object.values(jobTypes).includes(t)) { jobTypes[t] = t; } }
    if (dm) for (const a0 of dm.attributes || []) { const a = String(a0).replace(/\s*\+\d+$/, "").trim(); if (!a || /[$£€₹]\s?\d/.test(a)) continue; if (!Object.values(attributes).includes(a)) addAttr(null, a, null); }

    // description
    let html = first(vj && vj.descriptionHtml, dm && dm.descriptionHtml);
    let text = first(vj && vj.descriptionText, html ? htmlToText(html) : null);
    let isSnippet = false;
    if (!text) {
      const sn = first(c && c.snippet, dm && dm.snippetHtml);
      if (sn) { html = sn; text = htmlToText(sn); isSnippet = true; }
    }

    const relTime = first(vj && vj.relativeTime, c && c.formattedRelativeTime, dm && dm.dateText);
    const rec = {
      key,
      url: "https://www.indeed.com/viewjob?jk=" + key,
      title: first(vj && vj.title, c && (c.displayTitle || c.title), dm && dm.title),
      jobUrl: abs(first(vj && vj.applyUrl, c && c.thirdPartyApplyUrl)),
      refNum: first(vj && vj.refNum, c && c.refNum) ? String(first(vj && vj.refNum, c && c.refNum)) : null,
      datePublished: toIso(first(vj && vj.datePublished, c && c.pubDate), capMs) || relativeToIso(relTime, capMs),
      dateOnIndeed: toIso(first(vj && vj.dateOnIndeed, c && c.createDate), capMs),
      expired: !!first(vj && vj.expired, c && c.expired),
      language: first(vj && vj.language, e.lang && String(e.lang).slice(0, 2), "en"),
      location,
      employer: employerOf(e, abs),
    };
    if (origin !== "https://www.indeed.com") rec.url = origin + "/viewjob?jk=" + key;
    if (baseSalary) rec.baseSalary = baseSalary;
    rec.jobTypes = jobTypes; rec.attributes = attributes; rec.benefits = benefits; rec.occupations = occupations;
    rec.description = { text: text || "", html: html || "" };
    if (isSnippet) rec.descriptionIsSnippet = true;
    if ((vj && vj.isUrgentHire) || (c && c.urgentlyHiring)) rec.isUrgentHire = true;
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
    fetch: (u, o) => W.fetch(u, o),
    origin: null,                                             // null = location.origin
    minGap: 1500,                                             // min ms between auto/vjk viewjob fetches
    debounce: 400,                                            // ms after a selection change before auto-capture
    poll: 1000,                                               // location poll ms
    pageDelay: () => 2000 + Math.floor(Math.random() * 2000), // between result pages
    maxPages: 20,
  };
  const originOf = () => config.origin || W.location.origin;

  // ---------- page capture ----------
  function pageKind(loc) {
    const p = loc.pathname;
    if (/^\/viewjob/.test(p) || /^\/rc\/clk/.test(p) || /^\/m\/viewjob/.test(p)) return "viewjob";
    return "list";
  }
  function upsert(store, jk, patch) {
    let e = store.jobs[jk];
    if (!e) { e = store.jobs[jk] = { jk, capturedAt: patch.capturedAt, sourceUrl: patch.sourceUrl }; store.order.push(jk); }
    for (const [k, v] of Object.entries(patch)) { if (v !== undefined) e[k] = v; }
    return e;
  }
  const hasViewjobDesc = (e) => !!(e && e.viewjob && (e.viewjob.descriptionHtml || e.viewjob.descriptionText));
  // Fetch /viewjob if no full description yet, or (once) if we still have no company.
  const needsFetch = (e) => !hasViewjobDesc(e) || (!jobCompany(e) && !e.companyTried);
  const hasFull = (e) => hasViewjobDesc(e) || !!(e && e.dom && e.dom.descriptionHtml);
  const fullSet = (store) => new Set(store.order.filter((jk) => hasFull(store.jobs[jk])));
  const cardTitle = (e) => e && first(e.card && (e.card.displayTitle || e.card.title), e.dom && e.dom.title, e.viewjob && e.viewjob.title);
  function normTitle(s) { return String(s || "").toLowerCase().replace(/\s*-\s*job post\s*$/, "").replace(/[^a-z0-9]+/g, " ").trim(); }
  function titlesMatch(a, b) {
    a = normTitle(a); b = normTitle(b);
    if (!a || !b) return false;
    if (a === b) return true;
    const [s, l] = a.length < b.length ? [a, b] : [b, a];
    return s.length >= 8 && l.indexOf(s) === 0;
  }

  function ingestCards(store, cards, domCards, meta) {
    let added = 0, seen = 0, domOnly = 0;
    const touch = (jk, patch) => { if (!store.jobs[jk]) added++; seen++; upsert(store, jk, Object.assign({}, meta, patch)); };
    for (const c of cards) touch(c.jobkey, { card: mergeKeep(store.jobs[c.jobkey] && store.jobs[c.jobkey].card, c) });
    for (const d of domCards) {
      if (!cards.some((c) => c.jobkey === d.jk)) domOnly++;
      touch(d.jk, { dom: mergeKeep(store.jobs[d.jk] && store.jobs[d.jk].dom, d) });
    }
    return { added, seen, domOnly };
  }

  // Selected job on a list page: ?vjk= first, then a highlighted card.
  function selectedJk(win, doc) {
    win = win || W; doc = doc || D;
    try { const v = new URL(win.location.href).searchParams.get("vjk"); if (v) return v; } catch (e) {}
    const el = doc.querySelector("a[data-jk][aria-pressed='true'], .vjs-highlight [data-jk], [data-jk].vjs-highlight, [aria-current='true'] [data-jk], [data-jk][aria-current='true'], .jobCard-selected [data-jk], [data-testid='selected-job-card'] [data-jk]");
    return el ? el.getAttribute("data-jk") : null;
  }

  // Right-pane DOM read. Only trusted when the pane title matches the card title for jk.
  const PANE_ROOT = "[data-testid='jobsearch-ViewjobPaneWrapper'], #jobsearch-ViewjobPaneWrapper, #rnvjContainerDesktop, [data-testid='viewjob-main-content'], [data-testid='desktop-job-header'], .jobsearch-RightPane, .jobsearch-ViewJobLayout--embedded";
  const PANE_TITLE = "[data-testid='vj-job-title'], [data-testid='vj-job-title-compact'], [data-testid='jobsearch-JobInfoHeader-title'], .jobsearch-JobInfoHeader-title, h2[class*='JobInfoHeader-title'], h1[class*='JobInfoHeader-title'], [data-testid='desktop-job-header'] h1, [data-testid='desktop-job-header'] h2";
  const PANE_COMPANY = "[data-testid='jobsearch-JobInfoHeader-companyName'], [data-testid='inlineHeader-companyName'], [data-company-name='true']";
  const PANE_LOC = "[data-testid='jobsearch-JobInfoHeader-companyLocation'], [data-testid='inlineHeader-companyLocation'], [data-testid='job-location']";
  const PANE_DESC = "#jobDescriptionText, [data-testid='jobsearch-JobComponent-description'], .jobsearch-jobDescriptionText, .jobsearch-JobComponent-description, .simple-job-description-html, [data-testid='vj-job-description-heading'] ~ .react-native-html-content, [data-testid='viewjob-job-content'] .react-native-html-content";
  const PANE_META = "#salaryInfoAndJobType, [data-testid='jobsearch-JobMetadataHeader-item'], .jobsearch-JobMetadataHeader-item, [data-testid='jobsearch-OtherJobDetailsContainer']";
  function cleanHtml(el) {
    const c = el.cloneNode(true);
    for (const x of c.querySelectorAll("style, script, noscript, svg, button, link")) x.remove();
    return c.innerHTML.trim();
  }
  // Which job a pane shows: fromjk= on the company link, else jk= in header links (apply pingback).
  function paneJkOf(root) {
    // Only look inside the job header; a whole document (cards, similar jobs) would give the wrong jk.
    const header = root.querySelector("[data-testid='desktop-job-header']") || root.querySelector("[data-testid='company-info-metadata']");
    const scope = header || (root.nodeType === 1 ? root : null);
    if (!scope) return null;
    let jk = null;
    for (const a of scope.querySelectorAll("a[href]")) {
      const h = a.getAttribute("href") || "";
      let m = /[?&]fromjk=([0-9a-f]{16})/i.exec(h); if (m) return m[1];
      if (header) { m = /(?:[?&]jk=|jk%3D)([0-9a-f]{16})/i.exec(h); if (m && !jk) jk = m[1]; }
    }
    return jk;
  }
  const LEAF = "[dir='ltr'], span";
  function leafTexts(el) {
    if (!el) return [];
    const out = [];
    for (const x of el.querySelectorAll(LEAF)) {
      if (x.querySelector(LEAF) || x.closest("a, button, [aria-hidden='true'], [role='heading'], h1, h2, h3, h4, h5")) continue;
      if (x.closest("[role='link']") || /^edit location/i.test(x.getAttribute("aria-label") || "")) continue;
      const t = txt(x); if (t && t.length > 1 && !out.includes(t)) out.push(t);
    }
    return out;
  }
  const looksAddress = (t) => /\b[A-Z]{2}(\s+\d{5}(-\d{4})?)?$/.test(t) && /,/.test(t);
  // All pane/viewjob fields from DOM components (old jobsearch-* testids and the new rnvj layout).
  function paneFields(root) {
    const tEl = root.querySelector(PANE_TITLE);
    const title = tEl ? txt(tEl).replace(/\s*-\s*job post\s*$/i, "") : null;
    const co = companyFromDom(root, false);
    let descEl = root.querySelector(PANE_DESC);
    if (descEl && descEl.closest("[data-indeed-harvest]")) descEl = null;
    const header = root.querySelector("[data-testid='desktop-job-header']");
    const summary = root.querySelector("[data-testid='structured-job-summary']");
    const cim = root.querySelector("[data-testid='company-info-metadata']");
    const mapsEl = root.querySelector("[aria-label^='Open '][aria-label$=' in maps']");
    const location = txt(mapsEl) || txt(root.querySelector(PANE_LOC)) || (leafTexts(cim).find(looksAddress) || null) || null;
    const metaTexts = [];
    for (const m of root.querySelectorAll(PANE_META)) { const spans = m.querySelectorAll("span"); const list = spans.length ? [...spans].map(txt) : [txt(m)]; for (const t of list) if (t && !metaTexts.includes(t)) metaTexts.push(t); }
    const hdrTexts = leafTexts(header), sumTexts = leafTexts(summary);
    const all = [...metaTexts, ...hdrTexts, ...sumTexts];
    const salaryText = all.find((t) => /[$£€₹]\s?\d/.test(t)) || null;
    const jobTypes = [];
    const det = root.querySelector("#jobDetailsSection, [aria-label='Job details'], [data-testid='jobDetailsSection']");
    const scan = all.concat(det ? [...det.querySelectorAll("li, [data-testid$='-tile'], button, span")].map(txt) : []);
    for (const t of scan) for (const part of t.split(/\s+-\s+|,\s*|\s*·\s*/)) { const p = part.trim(); if (JOB_TYPE_RE.test(p) && !jobTypes.includes(p)) jobTypes.push(p); }
    const attributes = [];
    for (const t of sumTexts) {
      if (/[$£€₹]\s?\d/.test(t) || looksAddress(t) || /commute|^from\b|^show \d+ more|^job details$/i.test(t) || t === location) continue;
      for (const part of t.split(/,\s*/)) { const p = part.trim(); if (p && !attributes.includes(p)) attributes.push(p); }
    }
    for (const t of jobTypes) if (!attributes.includes(t)) attributes.push(t);
    return { title, company: co.name, companyUrl: co.href, location, salaryText, jobTypes, attributes,
      descriptionHtml: descEl ? cleanHtml(descEl) : null, paneJk: paneJkOf(root) };
  }
  function readPane(doc, jk, store) {
    const root = doc.querySelector(PANE_ROOT) || doc;
    const f = paneFields(root);
    if (!f.descriptionHtml && !f.company) return { ok: false, why: "no pane description" };
    let target = jk;
    if (f.paneJk && f.paneJk !== jk) {
      if (store.jobs[f.paneJk]) target = f.paneJk;
      else return { ok: false, why: `pane shows job ${f.paneJk}, not ${jk}` };
    }
    if (!f.paneJk) {
      const want = cardTitle(store.jobs[target]);
      if (!titlesMatch(f.title, want)) return { ok: false, why: `pane title "${f.title || "?"}" ≠ card "${want || "?"}"` };
    }
    const prev = (store.jobs[target] && store.jobs[target].dom) || {};
    store.jobs[target].dom = mergeKeep(prev, {
      jk: target, descriptionHtml: f.descriptionHtml, paneTitle: f.title, paneCompany: f.company,
      paneCompanyUrl: f.companyUrl, paneLocation: f.location,
      salaryText: prev.salaryText || f.salaryText, attributes: [...new Set([...(prev.attributes || []), ...f.attributes])], paneAt: new Date().toISOString(),
    });
    return { ok: true, jk: target, company: f.company, desc: !!f.descriptionHtml, verifiedBy: f.paneJk ? "jk" : "title" };
  }

  function grabPage(store, win, doc) {
    win = win || W; doc = doc || D; store = store || loadStore();
    const now = new Date().toISOString();
    const src = win.location.href;
    const lang = (doc.documentElement && doc.documentElement.getAttribute("lang")) || null;
    const before = store.order.length;
    const fullBefore = fullSet(store);
    let seen = 0, how = [], sel = null, pane = null;
    if (pageKind(win.location) === "viewjob") {
      let init = null; try { init = win._initialData || null; } catch (e) {}
      if (!init) for (const sc of doc.querySelectorAll("script")) { const t = sc.textContent || ""; if (t.indexOf("_initialData") >= 0) { init = extractJsonAfter(t, RE_INITIAL); if (init) break; } }
      const vj = parseViewjobData(init, doc, src);
      if (vj && vj.jk) { upsert(store, vj.jk, { capturedAt: now, sourceUrl: src, lang, viewjob: mergeKeep(store.jobs[vj.jk] && store.jobs[vj.jk].viewjob, vj), enrichedAt: now, enrichError: null }); seen = 1; how.push("viewjob"); }
    } else {
      const cards = getMosaicCards(win, doc);
      const domCards = getDomCards(doc);
      const r = ingestCards(store, cards, domCards, { capturedAt: now, sourceUrl: src, lang });
      seen = r.seen;
      if (cards.length) how.push("mosaic " + cards.length);
      if (domCards.length) how.push("dom " + domCards.length + (r.domOnly ? " (" + r.domOnly + " not in mosaic)" : ""));
      sel = selectedJk(win, doc);
      if (!sel) { const pr = doc.querySelector(PANE_ROOT); if (pr) sel = paneJkOf(pr); }
      if (sel) {
        if (!store.jobs[sel]) upsert(store, sel, { capturedAt: now, sourceUrl: src, lang });
        pane = readPane(doc, sel, store);
        how.push(pane.ok ? "pane ok" + (pane.jk !== sel ? " (for " + pane.jk + ")" : "") + (pane.desc ? "" : " (no desc)") : "pane skipped: " + pane.why);
      }
    }
    const fullNew = [...fullSet(store)].filter((jk) => !fullBefore.has(jk)).length;
    return { store, added: store.order.length - before, seen, how: how.join(", ") || "nothing found", selected: sel, pane, fullNew, mosaic: pageKind(win.location) === "viewjob" ? null : how.some((h) => /^mosaic/.test(h)) };
  }

  // ---------- viewjob fetch (shared by Grab, Auto, Enrich) ----------
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  let lastFetchAt = 0, lastViewjob = null;
  async function gap() { const wait = config.minGap - (Date.now() - lastFetchAt); if (wait > 0) await sleep(wait); }
  async function fetchViewjob(jk, opts) {
    opts = opts || {};
    const fetchFn = opts.fetch || config.fetch;
    const url = (opts.origin || originOf()) + "/viewjob?jk=" + encodeURIComponent(jk);
    lastFetchAt = Date.now();
    const res = await fetchFn(url, { credentials: "include", headers: { Accept: "text/html" } });
    const html = await res.text();
    const blocked = looksBlocked(res.status, res.url, html);
    if (blocked) return { blocked, status: res.status };
    lastViewjob = { jk, url, status: res.status, html };
    const vj = res.ok ? parseViewjobHtml(html, url, jk) : null;
    if (vj) vj.jk = jk;
    const good = vj && (vj.descriptionHtml || vj.title) ? vj : null;
    if (!good) try { console.warn("[indeed-harvest] /viewjob no data", jk, "HTTP " + res.status, "tried:", (res.ok ? lastStrategies : ["not parsed (HTTP " + res.status + ")"]).join(" | "), "— hit Debug to save the HTML"); } catch (e) {}
    return { vj: good, status: res.status, ok: res.ok, strategies: res.ok ? lastStrategies : [] };
  }
  function applyViewjob(jk, vj) {
    const s = loadStore();
    const e = upsert(s, jk, { capturedAt: (s.jobs[jk] && s.jobs[jk].capturedAt) || new Date().toISOString(), sourceUrl: (s.jobs[jk] && s.jobs[jk].sourceUrl) || W.location.href });
    e.viewjob = mergeKeep(e.viewjob, vj); e.enrichedAt = new Date().toISOString(); e.enrichError = null; e.companyTried = true;
    saveStore(s); updateCount(s);
    return s;
  }

  // Grab page button: sync grab, then fetch the selected job's /viewjob.
  async function grabPageFull() {
    const fb = fullSet(loadStore());
    const r = grabPage(); saveStore(r.store); updateCount(r.store);
    const already = Math.max(0, r.seen - r.added);
    const main = `Added ${r.added} new job${r.added === 1 ? "" : "s"} (${already} already in list)`;
    let msg = r.how;
    setStatus(main + (r.selected ? " · getting the open job's full description…" : ""), msg);
    let fetched = null;
    if (r.selected && needsFetch(r.store.jobs[r.selected])) {
      try {
        await gap();
        const f = await fetchViewjob(r.selected);
        if (f.blocked) msg += " · viewjob BLOCKED: " + f.blocked;
        else if (f.vj) { applyViewjob(r.selected, f.vj); fetched = f.vj.title; msg += " · viewjob ok"; }
        else msg += " · viewjob HTTP " + f.status + " no data";
      } catch (e) { msg += " · viewjob fetch failed: " + e.message; }
    }
    const s = loadStore();
    const fullNew = [...fullSet(s)].filter((jk) => !fb.has(jk)).length;
    const fd = ` · ${fullNew} got full description${fullNew === 1 ? "" : "s"}`;
    setStatus(main + fd, msg); toast(main + fd); updateCount(s);
    return Object.assign(r, { fullNew, fetched });
  }

  // ---------- auto capture ----------
  let lastSel = null, autoTimer = null, autoChain = Promise.resolve(), pollTimer = null, hooked = false, autoPaused = null;
  function onMaybeChange(hintJk) {
    if (!settings.auto || autoPaused) return;
    if (pageKind(W.location) === "viewjob") return;
    const jk = selectedJk() || hintJk || null;
    if (!jk || jk === lastSel) return;
    lastSel = jk;
    clearTimeout(autoTimer);
    autoTimer = setTimeout(() => { autoCapture(jk); }, config.debounce);
  }
  function autoCapture(jk) {
    const r = grabPage(); saveStore(r.store); updateCount(r.store);
    const s = loadStore();
    if (!s.jobs[jk]) upsert(s, jk, { capturedAt: new Date().toISOString(), sourceUrl: W.location.href }), saveStore(s);
    if (!needsFetch(s.jobs[jk])) { setStatus("Auto: already have " + (cardTitle(s.jobs[jk]) || jk)); return autoChain; }
    autoChain = autoChain.then(async () => {
      if (autoPaused) return;
      const cur = loadStore();
      if (!needsFetch(cur.jobs[jk])) return;
      await gap();
      try {
        const f = await fetchViewjob(jk);
        if (f.blocked) { autoPaused = f.blocked; setStatus("Auto paused: Indeed blocked the request (" + f.blocked + "). Solve it in a tab, then turn Auto back on."); toast("Auto paused (blocked)"); return; }
        if (f.vj) { applyViewjob(jk, f.vj); setStatus("Auto: got " + (f.vj.title || cardTitle(cur.jobs[jk]) || jk) + " (full description)"); }
        else setStatus("Auto: added " + (cardTitle(cur.jobs[jk]) || jk) + (r.pane && r.pane.ok ? " (description from the open pane)" : " (no full description found)"), "viewjob HTTP " + f.status);
      } catch (e) { setStatus("Auto: couldn't load the job page (" + e.message + ")"); }
    });
    return autoChain;
  }
  function installAuto() {
    if (!hooked) {
      hooked = true;
      for (const m of ["pushState", "replaceState"]) {
        try {
          const h = W.history, orig = h[m];
          const wrapped = function () { const ret = orig.apply(h, arguments); setTimeout(onMaybeChange, 0); return ret; };
          if (typeof exportFunction === "function") exportFunction(wrapped, h, { defineAs: m }); else h[m] = wrapped;
        } catch (e) { /* poll covers it */ }
      }
      W.addEventListener("popstate", () => onMaybeChange());
      D.addEventListener("click", (ev) => {
        const t = ev.target && ev.target.closest && ev.target.closest("[data-jk], li, .job_seen_beacon");
        if (!t || t.closest("[data-indeed-harvest]")) return;
        const el = t.matches("[data-jk]") ? t : t.querySelector("[data-jk]");
        const jk = el && el.getAttribute("data-jk");
        setTimeout(() => onMaybeChange(jk), 300);
      }, true);
    }
    if (!pollTimer) pollTimer = setInterval(() => onMaybeChange(), config.poll);
    onMaybeChange();
  }
  function stopAuto() { if (pollTimer) clearInterval(pollTimer); pollTimer = null; clearTimeout(autoTimer); }
  function setAuto(on) { settings.auto = !!on; saveSettings(settings); autoPaused = null; lastSel = null; if (on) installAuto(); else stopAuto(); }

  // ---------- grab all result pages ----------
  let busy = null, stopFlag = false;
  function setBusy(v) { busy = v; try { renderBusy(); } catch (e) {} }
  function nextPageUrl(doc, baseUrl) {
    let a = doc.querySelector("[data-testid='pagination-page-next'], a[aria-label='Next Page'], a[aria-label='Next']");
    if (a && !a.matches("a")) a = a.closest("a") || a.querySelector("a");
    if (a && a.getAttribute("href")) { try { return new URL(a.getAttribute("href"), baseUrl).href; } catch (e) {} }
    if (doc.querySelector("nav[role='navigation'], [data-testid^='pagination'], nav[aria-label*='agination']")) return null;
    // no pagination markup at all: step start by 10 (stops on "no new jobs")
    try { const u = new URL(baseUrl); const st = parseInt(u.searchParams.get("start") || "0", 10) || 0; u.searchParams.set("start", String(st + 10)); u.searchParams.delete("vjk"); return u.href; } catch (e) { return null; }
  }
  function estimatePages(doc, perPage, cap) {
    const c = doc.querySelector("[data-testid='jobsearch-JobCountAndSortPane-jobCount'], .jobsearch-JobCountAndSortPane-jobCount");
    const m = c && /([\d,]+)\+?\s+jobs?/i.exec(txt(c));
    if (m && perPage) return Math.min(cap, Math.max(1, Math.ceil(parseInt(m[1].replace(/,/g, ""), 10) / perPage)));
    let mx = 0; for (const p of doc.querySelectorAll("[data-testid^='pagination-page-']")) { const n = parseInt(txt(p), 10); if (n > mx) mx = n; }
    return mx ? Math.min(cap, mx) : null;
  }
  async function grabAllPages(opts) {
    opts = opts || {};
    if (busy) return { stopped: busy + " already running" };
    if (pageKind(W.location) === "viewjob") { setStatus("Add all pages: open a search results page first"); toast("Open a search results page first"); return { stopped: "not a results page" }; }
    setBusy("grab-all"); stopFlag = false;
    const fetchFn = opts.fetch || config.fetch;
    const maxPages = opts.maxPages || config.maxPages;
    const pageDelay = opts.pageDelay || config.pageDelay;
    let stopped = null, page = 1, total = 0, blocked = false;
    try {
      const r = grabPage(); saveStore(r.store); updateCount(r.store);
      total = r.added;
      const perPage = getMosaicCards(W, D).length || getDomCards(D).length || 15;
      const est = estimatePages(D, perPage, maxPages);
      setStatus(`Adding pages: page 1 of ${est || "?"} · +${r.added} new`);
      let doc = D, url = W.location.href;
      while (true) {
        if (stopFlag) { stopped = "stopped by you"; break; }
        if (page >= maxPages) { stopped = `max ${maxPages} pages`; break; }
        const next = nextPageUrl(doc, url);
        if (!next) { stopped = "no next page"; break; }
        await sleep(pageDelay());
        if (stopFlag) { stopped = "stopped by you"; break; }
        const res = await fetchFn(next, { credentials: "include", headers: { Accept: "text/html" } });
        const html = await res.text();
        const b = looksBlocked(res.status, res.url, html, RE_MOSAIC);
        if (b) { stopped = "BLOCKED: " + b; blocked = true; break; }
        if (!res.ok) { stopped = "HTTP " + res.status; break; }
        const d2 = new DOMParser().parseFromString(html, "text/html");
        const cards = getMosaicCards({}, d2), domCards = getDomCards(d2);
        const s = loadStore();
        const lang = (d2.documentElement && d2.documentElement.getAttribute("lang")) || null;
        const ing = ingestCards(s, cards, domCards, { capturedAt: new Date().toISOString(), sourceUrl: next, lang });
        saveStore(s); updateCount(s);
        page++; total += ing.added;
        setStatus(`Adding pages: page ${page} of ${est || "?"} · +${ing.added} new`);
        if (!ing.added) { stopped = "page added no new jobs"; break; }
        doc = d2; url = next;
      }
    } catch (e) { stopped = "error: " + e.message; }
    finally { setBusy(null); }
    const msg = `Added ${total} new jobs from ${page} page${page === 1 ? "" : "s"} (stopped: ${stopped})`;
    setStatus(msg); toast(msg);
    let enrichResult = null;
    const thenEnrich = opts.thenEnrich !== undefined ? opts.thenEnrich : settings.thenEnrich;
    if (thenEnrich && !blocked && stopped !== "stopped by you") enrichResult = await enrich(opts.enrichOpts);
    return { pages: page, added: total, stopped, enrich: enrichResult };
  }

  // ---------- enrich ----------
  async function enrich(opts) {
    opts = opts || {};
    const delay = opts.delay || (() => 1500 + Math.floor(Math.random() * 1500));
    if (busy) return { stopped: busy + " already running" };
    setBusy("enrich"); stopFlag = false;
    const todo = (() => { const s = loadStore(); return s.order.filter((jk) => s.jobs[jk] && needsFetch(s.jobs[jk]) && !s.jobs[jk].enrichSkip); })();
    let done = 0, ok = 0, fails = 0, consecutive = 0, stopped = null;
    try {
      for (const jk of todo) {
        if (stopFlag) { stopped = "stopped by you"; break; }
        setStatus(`Getting full descriptions: ${done + 1} of ${todo.length}…`, jk);
        let f;
        try { f = await fetchViewjob(jk, opts); }
        catch (err) { fails++; consecutive++; const s = loadStore(); if (s.jobs[jk]) { s.jobs[jk].enrichError = "fetch: " + err.message; saveStore(s); } done++; if (consecutive >= 3) { stopped = "3 fetch errors in a row"; break; } continue; }
        if (f.blocked) { stopped = "BLOCKED: " + f.blocked + " — solve it in a tab, then click Get full descriptions again"; break; }
        const s = loadStore(); const e = s.jobs[jk];
        if (e) {
          e.companyTried = true;
          if (f.vj) { e.viewjob = mergeKeep(e.viewjob, f.vj); e.enrichedAt = new Date().toISOString(); e.enrichError = null; ok++; consecutive = 0; }
          else { e.enrichError = "HTTP " + f.status + (f.ok ? " no job data" : ""); if (f.status === 404 || f.status === 410) { e.enrichSkip = true; e.card && (e.card.expired = true); } fails++; consecutive++; }
          saveStore(s); updateCount(s);
        }
        done++;
        if (consecutive >= 3) { stopped = "3 failures in a row (layout change or soft block?)"; break; }
        if (done < todo.length && !stopFlag) await sleep(delay());
      }
    } finally { setBusy(null); }
    const msg = (todo.length ? `Got ${ok} full description${ok === 1 ? "" : "s"}` + (fails ? `, ${fails} failed` : "") + (todo.length - done ? `, ${todo.length - done} left` : "") : "Every job in your list already has a full description") + (stopped ? " — " + stopped : "");
    setStatus(msg); toast(msg); updateCount();
    return { ok, fails, left: todo.length - done, stopped, total: todo.length };
  }

  // ---------- export ----------
  function stamp(d) { d = d || new Date(); const p = (n) => String(n).padStart(2, "0"); return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}`; }
  // Ad / tracking junk dropped from raw exports unless "keep raw junk" is ticked. None of it is used by the normalizer.
  const JUNK_KEYS = new Set(["adBlob", "adId", "advn", "blobKey", "encryptedResultData", "rankingScoresModel", "organicBlob", "mobtk", "searchUID",
    "jobResultTrackingKey", "extractTrackingUrls", "bidPosition", "feedId", "encryptedFccompanyId", "companyIdEncrypted", "fccompanyId", "sourceId", "tier",
    "packageTier", "homepageJobFeedSectionId", "screenerQuestionsURL", "matchFactors", "preciseLocationModel", "recommendationReasonModel", "rankedBenefits",
    "link", "viewJobLink", "moreLocUrl", "hiringEventIframeUrl", "searchOrigin", "companyBrandingAttributes", "d2iEnabled", "smbD2iEnabled", "dradisJob",
    "jsiEnabled", "taxoLogAttributes", "jobSeekerMatchSummaryModel", "enhancedAttributesModel", "resultBeforeExpansion", "showCommutePromo", "vjFeaturedEmployerCandidate", "featuredEmployerCandidate", "gatedVjp"]);
  const isTrackingUrl = (v) => typeof v === "string" && /\/(pagead|rc)\/clk|[?&](ad|adid|advn|xkcb|camk|mtk|tk|bb)=/.test(v);
  const isBlob = (v) => typeof v === "string" && v.length >= 100 && /^[A-Za-z0-9_\-=%+/]+$/.test(v);
  function stripJunk(e) {
    const out = JSON.parse(JSON.stringify(e));
    if (out.card) for (const k of Object.keys(out.card)) { const v = out.card[k]; if (JUNK_KEYS.has(k) || isBlob(v)) delete out.card[k]; }
    if (out.dom && isTrackingUrl(out.dom.href)) delete out.dom.href;
    if (out.viewjob) { if (out.viewjob.companyPageUrl) out.viewjob.companyPageUrl = stripFromjk(out.viewjob.companyPageUrl); }
    if (out.dom && out.dom.paneCompanyUrl) out.dom.paneCompanyUrl = stripFromjk(out.dom.paneCompanyUrl);
    return out;
  }
  function rawExport(store, opts) {
    store = store || loadStore(); opts = opts || {};
    const keep = opts.keepJunk !== undefined ? opts.keepJunk : !!settings.keepJunk;
    const jobs = store.order.map((jk) => store.jobs[jk]).filter(Boolean).map((e) => (keep ? e : stripJunk(e)));
    return { tool: "indeed-harvest", version: VERSION, exportedAt: new Date().toISOString(), count: jobs.length, junkStripped: !keep, jobs };
  }
  function atsExport(store) { store = store || loadStore(); return store.order.map((jk) => store.jobs[jk]).filter(Boolean).map(normalizeRaw); }

  // ---------- markdown (mirrored in indeed_to_ats.py) ----------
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
    const a = D.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name; a.setAttribute("data-indeed-harvest", "dl");
    D.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 2000);
    return name;
  }
  function downloadJson(obj, name) { return downloadText(JSON.stringify(obj, null, 2), name, "application/json"); }
  async function copyText(text) {
    try { if (navigator.clipboard && navigator.clipboard.writeText) { await navigator.clipboard.writeText(text); return "clipboard"; } } catch (e) { /* no user activation after a fetch, etc. */ }
    if (typeof GM_setClipboard === "function") { GM_setClipboard(text, "text"); return "GM_setClipboard"; }
    throw new Error("no clipboard access");
  }
  // Saves the live page DOM (scripts included) and the last fetched /viewjob HTML for offline mapping.
  function saveDebug() {
    const st = stamp(); const files = [];
    downloadText("<!doctype html>\n" + D.documentElement.outerHTML, `indeed-page-${st}.html`); files.push("page");
    if (lastViewjob) { downloadText(lastViewjob.html, `indeed-viewjob-${lastViewjob.jk}-${st}.html`); files.push("viewjob " + lastViewjob.jk + " (HTTP " + lastViewjob.status + ")"); }
    try { console.log("[indeed-harvest] debug", { url: W.location.href, lastViewjob: lastViewjob && { jk: lastViewjob.jk, url: lastViewjob.url, status: lastViewjob.status, bytes: lastViewjob.html.length }, strategies: lastStrategies }); } catch (e) {}
    setStatus("Debug saved: " + files.join(" + ") + (lastViewjob ? "" : " (no job page fetched yet — click a job / Add this page first)")); toast("Debug files saved");
    return files;
  }

  // ---------- "this job" (open / selected job) ----------
  function currentJobJk() {
    if (pageKind(W.location) === "viewjob") {
      try { const j = new URL(W.location.href).searchParams.get("jk"); if (j) return j; } catch (e) {}
      try { if (W._initialData && W._initialData.jobKey) return W._initialData.jobKey; } catch (e) {}
      const pr = D.querySelector(PANE_ROOT); return pr ? paneJkOf(pr) : null;
    }
    const sel = selectedJk(); if (sel) return sel;
    const pr = D.querySelector(PANE_ROOT); return pr ? paneJkOf(pr) : null;
  }
  // Entry for the open job: page data (+ pane) merged with what the list already has; full description fetched if missing.
  async function thisJobEntry(addToList) {
    const jk = currentJobJk();
    if (!jk) return { error: "No job is open — click a job first." };
    const tmp = emptyStore();
    const s0 = loadStore();
    if (s0.jobs[jk]) { tmp.jobs[jk] = JSON.parse(JSON.stringify(s0.jobs[jk])); tmp.order.push(jk); }
    grabPage(tmp);
    if (!tmp.jobs[jk]) upsert(tmp, jk, { capturedAt: new Date().toISOString(), sourceUrl: W.location.href });
    let e = tmp.jobs[jk], note = "";
    if (!hasFull(e) || (!jobCompany(e) && !e.companyTried)) {
      setStatus("Getting the full description for this job…");
      try {
        await gap();
        const f = await fetchViewjob(jk);
        if (f.blocked) note = " (Indeed blocked the job page: " + f.blocked + ")";
        else if (f.vj) { e.viewjob = mergeKeep(e.viewjob, f.vj); e.enrichedAt = new Date().toISOString(); e.companyTried = true; }
        else note = hasFull(e) ? "" : " (full description not found — snippet only)";
      } catch (err) { note = " (couldn't load job page: " + err.message + ")"; }
    }
    const s = loadStore();
    if (addToList || s.jobs[jk]) {
      if (!s.jobs[jk]) s.order.push(jk);
      s.jobs[jk] = Object.assign({}, s.jobs[jk] || {}, e, {
        card: mergeKeep(s.jobs[jk] && s.jobs[jk].card, e.card), dom: mergeKeep(s.jobs[jk] && s.jobs[jk].dom, e.dom), viewjob: mergeKeep(s.jobs[jk] && s.jobs[jk].viewjob, e.viewjob) });
      for (const k of ["card", "dom", "viewjob"]) if (isEmptyVal(s.jobs[jk][k])) delete s.jobs[jk][k];
      saveStore(s); updateCount(s);
      e = s.jobs[jk];
    }
    return { jk, entry: e, rec: normalizeRaw(e), note };
  }
  async function thisJobAction(kind) {
    const r = await thisJobEntry(kind === "add");
    if (r.error) { setStatus(r.error); toast(r.error); return r; }
    const name = (r.rec.title || r.jk).replace(/[^\w\- ]+/g, "").trim().replace(/\s+/g, "-").slice(0, 50) || r.jk;
    let msg;
    if (kind === "add") msg = "Added to list: " + (r.rec.title || r.jk);
    else if (kind === "copy-json") msg = "Copied JSON (via " + (await copyText(JSON.stringify([r.rec], null, 2))) + "): " + r.rec.title;
    else if (kind === "copy-md") msg = "Copied Markdown (via " + (await copyText(toMarkdown(r.rec) + "\n")) + "): " + r.rec.title;
    else if (kind === "save-json") msg = "Saved " + downloadJson([r.rec], `indeed-job-${name}-${r.jk}.json`);
    else if (kind === "save-md") msg = "Saved " + downloadText(toMarkdown(r.rec) + "\n", `indeed-job-${name}-${r.jk}.md`, "text/markdown");
    msg += r.note; setStatus(msg); toast(msg); renderThisJob(true);
    return Object.assign(r, { msg });
  }

  // ---------- export all ----------
  async function exportAll(format, action) {
    format = format || "ats"; action = action || "save";
    const s = loadStore();
    if (!s.order.length) { const m = "Your list is empty — add some jobs first."; setStatus(m); toast(m); return { error: m }; }
    let text, name, type = "application/json", label;
    if (format === "md") { text = toMarkdownAll(atsExport(s)); name = `indeed-jobs-${stamp()}.md`; type = "text/markdown"; label = "Markdown"; }
    else if (format === "raw") { const rx = rawExport(s); text = JSON.stringify(rx, null, 2); name = `indeed-raw-${stamp()}.json`; label = "raw JSON" + (rx.junkStripped ? " (ad junk stripped)" : " (with ad junk)"); }
    else { text = JSON.stringify(atsExport(s), null, 2); name = `indeed-ats-${stamp()}.json`; label = "ATS JSON"; }
    let msg;
    if (action === "copy") msg = `Copied ${label} for ${s.order.length} jobs (via ${await copyText(text)})`;
    else { downloadText(text, name, type); msg = `Saved ${label} for ${s.order.length} jobs → ${name}`; }
    setStatus(msg); toast(msg);
    return { format, action, name, text, msg };
  }
  function removeJob(jk) {
    const s = loadStore(); if (!s.jobs[jk]) return false;
    const t = cardTitle(s.jobs[jk]) || jk;
    delete s.jobs[jk]; s.order = s.order.filter((x) => x !== jk); saveStore(s); updateCount(s);
    toast("Removed: " + t); return true;
  }
  function clearList(skipConfirm) {
    if (!skipConfirm && !W.confirm("Remove ALL jobs from your list? (Export first if you want to keep them.)")) return false;
    clearStore(); updateCount(emptyStore()); setStatus("List cleared"); toast("List cleared"); return true;
  }

  // ---------- UI ----------
  let ui = null, lastThisJk = undefined, toastTimer = null;
  function setStatus(m, detail) { if (!ui) return; ui.status.textContent = m; ui.detail.textContent = detail || ""; ui.detail.style.display = detail ? "" : "none"; }
  function toast(m) {
    if (!ui) return;
    ui.toast.textContent = m; ui.toast.style.opacity = "1"; ui.toast.style.display = "";
    clearTimeout(toastTimer); toastTimer = setTimeout(() => { ui.toast.style.opacity = "0"; setTimeout(() => { ui.toast.style.display = "none"; }, 300); }, 3500);
  }
  function stats(store) {
    store = store || loadStore();
    const jobs = store.order.filter((jk) => store.jobs[jk]);
    const noCo = jobs.filter((jk) => !jobCompany(store.jobs[jk]));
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
    for (const jk of store.order.slice().reverse()) {
      const e = store.jobs[jk]; if (!e) continue;
      const r = normalizeRaw(e);
      const row = el("div", `display:flex;align-items:center;gap:5px;padding:3px 2px;border-bottom:1px solid ${C.line}`, null, { "data-ih-row": jk });
      const full = hasFull(e);
      row.appendChild(el("span", `color:${full ? C.ok : C.dim};font-size:11px;flex:none`, full ? "●" : "○", { title: full ? "full description" : "snippet only — use Get full descriptions" }));
      const a = el("a", `color:${C.text};text-decoration:none;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap`, null, { href: r.url, target: "_blank", rel: "noopener", title: [r.title, r.employer.name, fmtPay(r.baseSalary)].filter(Boolean).join(" — ") });
      a.appendChild(el("span", "font-weight:600", r.title || jk));
      const extra = [r.employer.name, fmtPay(r.baseSalary)].filter(Boolean).join(" — ");
      if (extra) a.appendChild(el("span", `color:${C.dim}`, " — " + extra));
      row.appendChild(a);
      const x = el("button", `background:none;border:none;color:${C.dim};cursor:pointer;font-size:13px;flex:none;padding:0 3px`, "✕", { title: "Remove from list", "data-ih-remove": jk });
      x.addEventListener("click", (ev) => { ev.preventDefault(); ev.stopPropagation(); removeJob(jk); });
      row.appendChild(x);
      box.appendChild(row);
    }
  }
  function renderThisJob(force, store) {
    if (!ui) return;
    const jk = currentJobJk();
    if (!force && jk === lastThisJk) return;
    lastThisJk = jk;
    store = store || loadStore();
    if (!jk) { ui.thisTitle.textContent = "No job open — click a job on the page."; ui.thisMeta.textContent = ""; ui.thisBtns.style.display = "none"; return; }
    let title = null, co = null;
    const e = store.jobs[jk];
    if (e) { const r = normalizeRaw(e); title = r.title; co = r.employer.name; }
    if (!title) { const pr = D.querySelector(PANE_ROOT); if (pr) { const f = paneFields(pr); if (!f.paneJk || f.paneJk === jk) { title = f.title; co = co || f.company; } } }
    if (!title) { const c = getDomCards(D).find((x) => x.jk === jk); if (c) { title = c.title; co = co || c.company; } }
    ui.thisTitle.textContent = (title || jk) + (co ? " — " + co : "");
    ui.thisMeta.textContent = e ? (hasFull(e) ? "✓ in your list, full description" : "✓ in your list, snippet only") : "not in your list yet";
    ui.thisBtns.style.display = "flex";
  }
  function buildUI() {
    // A panel from another version (two versions enabled, or a saved page) is replaced, not reused.
    for (const old of D.querySelectorAll("[data-indeed-harvest='panel']")) { if (old.getAttribute("data-ih-version") === VERSION && ui) return; old.remove(); }
    const p = el("div", `position:fixed;right:12px;bottom:12px;z-index:2147483647;width:320px;max-height:calc(100vh - 24px);overflow:auto;background:${C.bg};color:${C.text};font:12.5px/1.35 system-ui,-apple-system,"Segoe UI",sans-serif;border:1px solid ${C.line};border-radius:10px;box-shadow:0 6px 24px rgba(0,0,0,.5)`, null, { "data-indeed-harvest": "panel", "data-ih-version": VERSION });
    // header (drag handle)
    const head = el("div", `display:flex;align-items:center;gap:6px;padding:8px 10px;background:${C.sec};border-bottom:1px solid ${C.line};cursor:move;border-radius:10px 10px 0 0`);
    head.appendChild(el("b", "letter-spacing:.5px;font-size:12px", "INDEED HARVEST"));
    head.appendChild(el("span", `color:${C.dim};font-size:11px`, "v" + VERSION));
    head.appendChild(el("span", "flex:1"));
    const min = el("button", `background:none;border:none;color:${C.text};cursor:pointer;font-size:14px;padding:0 2px`, "▾", { title: "Collapse / expand", "data-ih-btn": "collapse" });
    head.appendChild(min);
    const count = el("div", "font-size:15px;font-weight:700;padding:8px 10px 0", "My list: 0 jobs");
    const noco = el("div", `color:${C.warn};font-size:11.5px;padding:0 10px`, "");
    const statusWrap = el("div", "padding:4px 10px 6px");
    const status = el("div", `color:${C.acc};word-break:break-word`, "Ready. Start with Add this page.", { "data-ih-status": "1" });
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
    action(add, "add-page", "Add this page", "Adds every job on this page to your list (and the open job's full description).", () => grabPageFull(), true);
    const ap = action(add, "add-all", "Add all pages", "Goes through every results page, 2–4 s apart (max " + config.maxPages + ").", () => grabAllPages());
    check(ap, "thenEnrich", "also get full descriptions", (v) => { settings.thenEnrich = v; saveSettings(settings); });
    action(add, "enrich", "Get full descriptions", "Opens each job page in the background (about 2 s each) to grab the full text for jobs that only have a snippet.", () => enrich());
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
    check(advIn, "keepJunk", "keep raw junk (ad/tracking fields) in Raw JSON", (v) => { settings.keepJunk = v; saveSettings(settings); });
    action(advIn, "debug", "Debug", "Saves this page + the last job page as .html so they can be checked.", () => saveDebug());
    adv.appendChild(advIn); body.appendChild(adv);
    min.addEventListener("click", (ev) => { ev.stopPropagation(); const h = body.style.display === "none"; body.style.display = h ? "" : "none"; min.textContent = h ? "▾" : "▸"; settings.collapsed = !h; saveSettings(settings); });
    if (settings.collapsed) { body.style.display = "none"; min.textContent = "▸"; }
    // drag by header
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
  }


  const api = { version: VERSION, config, extractJsonAfter, deepFind, htmlToText, decodeEntities, parseSalaryText, parseLocationString, toIso, relativeToIso, normUnit,
    getMosaicCards, getDomCards, parseViewjobData, parseViewjobHtml, looksBlocked, normalizeRaw, grabPage, grabPageFull, readPane, titlesMatch, selectedJk,
    fetchViewjob, autoCapture, onMaybeChange, setAuto, getSettings: () => settings, stats, paneFields, paneJkOf, scanScripts, findJobObj, ldToFields, saveDebug, getLastViewjob: () => lastViewjob, getLastStrategies: () => lastStrategies, jobArrays, companyFromDom, stripFromjk, cmpSlugOf, deslug, mergeKeep, employerOf, grabAllPages, nextPageUrl, estimatePages, enrich,
    stop: () => { stopFlag = true; }, loadStore, saveStore, clearStore, rawExport, atsExport, stamp, buildUI,
    stripJunk, htmlToMd, fmtPay, toMarkdown, toMarkdownAll, copyText, currentJobJk, thisJobEntry, thisJobAction, exportAll, removeJob, clearList, renderThisJob, JUNK_KEYS };
  try { W.__indeedHarvestV1 = api; } catch (e) { window.__indeedHarvestV1 = api; }
  const start = () => { buildUI(); if (settings.auto) installAuto(); };
  if (D.readyState === "loading") D.addEventListener("DOMContentLoaded", start); else start();
})();

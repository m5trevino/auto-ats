// GHOST CLIENT v8: THE LABORATORY
let globalJobs = [];
let currentView = 'FEED';
let currentJobId = null;

// ── SOURCE CHIP + SOURCE FILTER ───────────────────────────────────────────
// A job's source = the scrapes/<source>/ folder it was imported from (honest, indeed, ...).
// selectedSource ('' = all) is shared by every stage/tab and persists in localStorage.
let selectedSource = localStorage.getItem('ats_source') || '';
let knownSources = [];   // [{source,name,color,total}] from /api/job_sources
let stageJobs = [];      // UNFILTERED jobs of the stage on screen (chip counts come from this)

function escHtml(v) { return String(v == null ? '' : v).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function srcFallbackColor(slug) { let h = 0; for (const ch of String(slug)) h = (h * 31 + ch.charCodeAt(0)) % 360; return `hsl(${h},55%,36%)`; }
function srcInfo(j) {
    const slug = (j && (j.source || j)) || 'unknown';
    const s = typeof slug === 'string' ? slug : 'unknown';
    const known = knownSources.find(k => k.source === s) || {};
    return {
        source: s,
        name: (j && j.source_name) || known.name || s.replace(/[-_]+/g, ' ').replace(/\b\w/g, c => c.toUpperCase()),
        color: (j && j.source_color) || known.color || srcFallbackColor(s)
    };
}
function srcChip(j, extraStyle) {
    const i = srcInfo(j);
    return `<span class="src-chip" title="Source: ${escHtml(i.name)}" style="--c:${escHtml(i.color)};${extraStyle || ''}">${escHtml(i.name)}</span>`;
}
function srcChipRaw(name, color) { return `<span class="src-chip" style="--c:${escHtml(color || '#868e96')};">${escHtml(name)}</span>`; }
function sourceFilterFn(j) { return !selectedSource || (j.source || 'unknown') === selectedSource; }
async function loadKnownSources() {
    try { const r = await fetch('/api/job_sources'); const d = await r.json(); if (Array.isArray(d)) knownSources = d; }
    catch (e) { console.error('Could not load sources.', e); }
}
function renderSourceBars() {
    const counts = {};
    stageJobs.forEach(j => { const s = j.source || 'unknown'; counts[s] = (counts[s] || 0) + 1; });
    const slugs = new Set([...knownSources.map(k => k.source), ...Object.keys(counts)]);
    if (selectedSource) slugs.add(selectedSource);
    const meta = s => srcInfo(stageJobs.find(j => (j.source || 'unknown') === s) || s);
    const opts = [...slugs].map(s => ({ s, m: meta(s), n: counts[s] || 0 }))
        .sort((a, b) => b.n - a.n || a.m.name.localeCompare(b.m.name));
    const html = `<span class="src-filter-label">SOURCE</span>` +
        `<button type="button" class="src-opt${selectedSource ? '' : ' active'}" style="--c:#2d2d2d;" onclick="setSourceFilter('')">All (${stageJobs.length})</button>` +
        opts.map(o => `<button type="button" class="src-opt${selectedSource === o.s ? ' active' : ''}${o.n ? '' : ' empty'}" style="--c:${escHtml(o.m.color)};" onclick="setSourceFilter('${escHtml(o.s)}')">${escHtml(o.m.name)} (${o.n})</button>`).join('');
    document.querySelectorAll('.src-filter-bar').forEach(el => { el.innerHTML = html; });
}
function setSourceFilter(s) {
    selectedSource = s || '';
    if (selectedSource) localStorage.setItem('ats_source', selectedSource); else localStorage.removeItem('ats_source');
    switchView(currentView);
}
function sourceFilterNote(total) {
    return selectedSource ? ` · source: ${srcInfo(selectedSource).name} (of ${total})` : '';
}

// PERSISTENCE LAYER — selections survive page reloads
let selectedModel = localStorage.getItem('ats_model') || "auto";
let selectedResume = localStorage.getItem('ats_resume') || null; // resolved in loadResumes()
let selectedPrompt = localStorage.getItem('ats_prompt') || "DEFAULT";
let selectedTemp = localStorage.getItem('ats_temp') || "0.3";

function setResume(name) {
    selectedResume = name;
    localStorage.setItem('ats_resume', name);
    // keep every resume dropdown in sync
    document.querySelectorAll('.set-resume-select').forEach(sel => { sel.value = name; });
}

// Pick a default resume when nothing has been chosen yet.
// Prefers a junior/secondary profile (e.g. master-jr-basic.txt) over master.txt
// so a family member's resume is not silently replaced by the primary one.
function defaultResume(list) {
    if (!list || list.length === 0) return "master.txt";
    return list.includes("master.txt") ? "master.txt" : list[0];
}


// Generated date/time + model-call counts (from generated_at / run_meta.json via /api/jobs)
function generatedInfoHtml(job) {
    if (!job || job.status !== 'DELIVERED') return '';
    let when = 'unknown';
    if (job.generated_at) {
        const d = new Date(job.generated_at);
        when = isNaN(d.getTime()) ? job.generated_at : d.toLocaleString();
    }
    const calls = (job.model_calls !== undefined && job.model_calls !== null) ? job.model_calls : 'n/a';
    const tokens = (job.total_tokens !== undefined && job.total_tokens !== null) ? job.total_tokens : 'n/a';
    return `<div class="generated-info" style="font-size:11px; color:#666; margin-top:4px;">Generated: ${when} &middot; calls: ${calls} &middot; tokens: ${tokens}</div>`;
}

// ── PROFILE SWITCHER (navbar avatar) ───────────────────────────────────────
let profileMap = {};   // path -> {label, short}

async function loadProfiles() {
    try {
        const res = await fetch('/api/profiles');
        const profiles = await res.json();
        profiles.forEach(p => { profileMap[p.path] = p; });

        const items = document.getElementById('profile-menu-items');
        if (items) {
            items.innerHTML = profiles.map(p => `
                <div onclick="selectProfile('${p.path}')" class="profile-item"
                     style="padding:9px 12px; font-size:13px; cursor:pointer; display:flex; justify-content:space-between; gap:10px;"
                     onmouseover="this.style.background='#f3f2f1'" onmouseout="this.style.background='#fff'">
                    <span>${p.label}</span>
                    <span style="color:#999; font-size:11px;">${p.path}</span>
                </div>
            `).join('');
        }
        updateProfileLabel();
    } catch (e) { console.error("Could not load profiles.", e); }
}

function updateProfileLabel() {
    const el = document.getElementById('profile-label');
    if (!el) return;
    const p = profileMap[selectedResume];
    el.textContent = p ? p.short : 'Profile';
}

function openProfileMenu(ev) {
    ev.stopPropagation();
    const menu = document.getElementById('profile-menu');
    if (menu) menu.style.display = (menu.style.display === 'block') ? 'none' : 'block';
}

function selectProfile(path) {
    setResume(path);
    updateProfileLabel();
    const menu = document.getElementById('profile-menu');
    if (menu) menu.style.display = 'none';
}

document.addEventListener('click', () => {
    const menu = document.getElementById('profile-menu');
    if (menu) menu.style.display = 'none';
});

// ── CITY ORGANIZER ────────────────────────────────────────────────────────
function activeCitySelect() {
    // Cities live on the Feed tab; Generation keeps its own filter too.
    if (currentView === 'FACTORY') return document.getElementById('factory-city-filter');
    return document.getElementById('feed-city-filter');
}

async function loadCities(status) {
    try {
        const sel = activeCitySelect();
        if (!sel) return;
        const res = await fetch(`/api/cities?status=${status}` + (selectedSource ? `&source=${encodeURIComponent(selectedSource)}` : ''));
        const cities = await res.json();
        const keep = sel.value;
        sel.innerHTML = '<option value="">All cities</option>' +
            cities.filter(c => c.city && c.city !== 'Unknown')
                  .map(c => `<option value="${c.city}">${c.city} (${c.count})</option>`).join('');
        if (keep) sel.value = keep;
    } catch (e) { console.error("Could not load cities.", e); }
}

// ── DENY ALL (Feed tab) ───────────────────────────────────────────────────
async function denyAllInFeed() {
    const count = (globalJobs || []).length;
    if (count === 0) { alert('Feed is already empty.'); return; }

    const citySel = activeCitySelect();
    const city = citySel ? citySel.value : '';
    const srcNote = selectedSource ? ` from ${srcInfo(selectedSource).name}` : '';
    const scope = (city ? `in ${city}` : 'in the feed') + srcNote;
    if (!confirm(`Deny all ${count} job(s) ${scope}?\n\nThey move to the Denied tab and can be restored from there.`)) return;

    const btn = document.getElementById('deny-all-btn');
    if (btn) { btn.disabled = true; btn.textContent = 'Denying…'; }
    try {
        const res = await fetch('/api/deny_batch', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(Object.assign({ all: true }, city ? { city } : {}, selectedSource ? { source: selectedSource } : {}))
        });
        const data = await res.json();
        if (data.status === 'denied') {
            alert(`Denied ${data.count} job(s)${city ? ` in ${city}` : ''}.`);
            fetchFeed('NEW');
        } else {
            alert(`Error: ${data.reason || 'unknown'}`);
        }
    } catch (e) {
        alert(`Network error: ${e.message}`);
    } finally {
        if (btn) { btn.disabled = false; btn.textContent = 'Deny All in Feed'; }
    }
}

// ── BATCH SELECTION (Generation tab) ──────────────────────────────────────
let selectedJobIds = new Set();
let selectedProcessOptions = { model: 'auto', temp: 0.3, force: false };

function toggleJobSelect(id, checked, ev) {
    if (ev) ev.stopPropagation();
    if (checked) selectedJobIds.add(id); else selectedJobIds.delete(id);
    const card = document.getElementById(`card-${id}`);
    if (card) card.classList.toggle('selected', checked);
    updateSelectedCount();
}

function toggleSelectAll(checked) {
    selectedJobIds.clear();
    (globalJobs || []).forEach(j => {
        const cb = document.getElementById(`sel-${j.id}`);
        const card = document.getElementById(`card-${j.id}`);
        if (checked) { selectedJobIds.add(j.id); if (cb) cb.checked = true; if (card) card.classList.add('selected'); }
        else { if (cb) cb.checked = false; if (card) card.classList.remove('selected'); }
    });
    updateSelectedCount();
}

function updateSelectedCount() {
    const el = document.getElementById('selected-count');
    if (el) el.textContent = `${selectedJobIds.size} selected`;
}
// ── BATCH PROCESSING + LIVE HUD ───────────────────────────────────────────
let batchPoller = null;

async function processSelected() {
    const ids = Array.from(selectedJobIds);
    if (ids.length === 0) { alert('Select at least one job in the list.'); return; }
    if (!confirm(`Run tailoring on ${ids.length} job(s) with profile "${document.getElementById('profile-label').textContent}"?`)) return;

    const header = document.getElementById('detail-header');
    const model = header?.querySelector('.set-model-select')?.value || 'auto';
    const temp = header?.querySelector('.set-temp-slider')?.value || 0.3;

    showBatchHud(ids.length, model);
    try {
        const res = await fetch('/api/process_batch', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
                ids: ids, model: model, temp: parseFloat(temp),
                resume_file: selectedResume, force: false
            })
        });
        const data = await res.json();
        if (data.status !== 'started') {
            alert(`Could not start: ${data.reason || 'unknown'}`);
            hideBatchHud();
            return;
        }
        startBatchPolling();
    } catch (e) {
        alert(`Network error: ${e.message}`);
        hideBatchHud();
    }
}

function showBatchHud(total, model) {
    const hud = document.getElementById('batch-hud');
    if (!hud) return;
    hud.style.display = 'block';
    document.getElementById('hud-title').textContent = 'PROCESSING';
    document.getElementById('hud-model').textContent = `model: ${model || 'auto'} • profile: ${document.getElementById('profile-label').textContent}`;
    document.getElementById('hud-current').textContent = 'starting...';
    document.getElementById('hud-bar').style.width = '0%';
    document.getElementById('hud-stats').innerHTML = `<span>done: 0</span><span>failed: 0</span><span>total: ${total}</span>`;
    document.getElementById('hud-log').style.display = 'none';
    document.getElementById('hud-log').innerHTML = '';
    document.getElementById('hud-cancel').style.display = 'block';
    document.getElementById('hud-spinner').style.display = 'flex';
}

function hideBatchHud() {
    const hud = document.getElementById('batch-hud');
    if (hud) hud.style.display = 'none';
}

function startBatchPolling() {
    if (batchPoller) clearInterval(batchPoller);
    batchPoller = setInterval(pollBatch, 1500);
}

async function pollBatch() {
    try {
        const res = await fetch('/api/batch_status');
        const s = await res.json();
        document.getElementById('hud-current').textContent = s.current || (s.running ? 'working...' : 'finished');
        const pct = s.total ? Math.round((s.done / s.total) * 100) : 0;
        document.getElementById('hud-bar').style.width = pct + '%';
        document.getElementById('hud-stats').innerHTML =
            `<span>done: ${s.done}</span><span>failed: ${s.failed}</span><span>total: ${s.total}</span>`;
        jpBatchUpdate(s.current_id);

        const log = document.getElementById('hud-log');
        if (s.results && s.results.length) {
            log.style.display = 'block';
            log.innerHTML = s.results.map(r =>
                `<div style="color:${r.status === 'ok' ? '#137333' : '#b71b1b'};">` +
                `${r.status === 'ok' ? '✓' : '✗'} ${r.label}${r.score != null ? ` (${r.score})` : ''}` +
                `${r.error ? ' — ' + r.error : ''}</div>`
            ).join('');
            log.scrollTop = log.scrollHeight;
        }

        if (!s.running) {
            clearInterval(batchPoller); batchPoller = null;
            document.getElementById('hud-title').textContent = s.failed > 0 ? 'FINISHED (with errors)' : 'FINISHED';
            document.getElementById('hud-spinner').style.display = 'none';
            document.getElementById('hud-cancel').style.display = 'none';
            fetchFeed(currentView === 'FACTORY' ? 'GENERATION&view_mode=pending' : 'NEW');
        }
    } catch (e) { console.error('batch poll failed', e); }
}

async function cancelBatch() {
    await fetch('/api/batch_cancel', {method: 'POST'});
    document.getElementById('hud-current').textContent = 'cancelling...';
}

document.addEventListener("DOMContentLoaded", () => {
    switchView('FEED');
    setupSearch();
});

function switchView(view) {
    currentView = view;
    ['nav-feed', 'nav-tagging', 'nav-factory', 'nav-archive', 'nav-denied'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.className = (id === 'nav-' + view.toLowerCase()) ? 'nav-link active' : 'nav-link';
    });

    ['view-feed', 'view-tagging', 'view-factory', 'view-archive', 'view-denied'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.className = (id === 'view-' + view.toLowerCase()) ? 'view-section active' : 'view-section';
    });

    if (view === 'FEED') fetchFeed('NEW');
    if (view === 'TAGGING') renderRefineryView();
    if (view === 'FACTORY') fetchFeed('GENERATION&view_mode=pending');
    if (view === 'ARCHIVE') fetchArchive();
    if (view === 'DENIED') fetchFeed('DENIED');
}

async function loadResumes() {
    try {
        const res = await fetch('/api/resumes');
        let resumes = await res.json();

        const selects = document.querySelectorAll('.set-resume-select');
        if (resumes.length > 0 && selects.length > 0) {
            resumes.sort((a, b) => {
                if (a === 'master.txt') return -1;
                if (b === 'master.txt') return 1;
                return a.localeCompare(b);
            });
            const options = resumes.map(r => `<option value="${r}">${r}</option>`).join('');
            selects.forEach(sel => {
                sel.innerHTML = options;
                // Restore persisted choice, else fall back to the preferred default
                if (!selectedResume || !resumes.includes(selectedResume)) {
                    selectedResume = defaultResume(resumes);
                    localStorage.setItem('ats_resume', selectedResume);
                }
                sel.value = selectedResume;
                sel.onchange = (e) => { setResume(e.target.value); };
            });
        }
    } catch (e) { console.error("Could not load resumes.", e); }
}

async function loadProvider() {
    try {
        const res = await fetch('/api/provider');
        const cfg = await res.json();
        const urlInputs = document.querySelectorAll('#provider-url');
        const keyInputs = document.querySelectorAll('#provider-key');
        const modelInputs = document.querySelectorAll('#provider-model');
        urlInputs.forEach(i => i.value = cfg.url || '');
        keyInputs.forEach(i => i.value = cfg.api_key || '');
        modelInputs.forEach(i => i.value = cfg.model || '');
    } catch (e) { console.error("Could not load provider config.", e); }
}

async function saveProvider() {
    const headerId = (currentView === 'FACTORY') ? 'factory-detail-header' : 'detail-header';
    const header = document.getElementById(headerId);
    const url = header.querySelector('#provider-url').value.trim();
    const key = header.querySelector('#provider-key').value.trim();
    const model = header.querySelector('#provider-model').value.trim();
    const statusEl = header.querySelector('#provider-save-status');

    try {
        const res = await fetch('/api/provider', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({url, api_key: key, model})
        });
        const data = await res.json();
        if (data.status === 'saved') {
            if (statusEl) { statusEl.textContent = 'Provider saved.'; statusEl.style.color = '#137333'; }
        } else {
            if (statusEl) { statusEl.textContent = `Error: ${data.reason}`; statusEl.style.color = '#b71b1b'; }
        }
    } catch (e) {
        if (statusEl) { statusEl.textContent = 'Network error.'; statusEl.style.color = '#b71b1b'; }
    }
}

async function loadModels() {
    try {
        const res = await fetch('/api/models');
        const models = await res.json();

        const selects = document.querySelectorAll('.set-model-select');
        if (models.length > 0 && selects.length > 0) {
            const options = models.map(m => `<option value="${m.id}">${m.note || m.id}</option>`).join('');

            selects.forEach(sel => {
                sel.innerHTML = options;
                if (models.find(m => m.id === selectedModel)) {
                    sel.value = selectedModel;
                } else if (models.find(m => m.id === "auto")) {
                    sel.value = "auto";
                    selectedModel = "auto";
                }
                sel.onchange = (e) => { selectedModel = e.target.value; };
            });
        }
    } catch (e) { console.error("Could not load models.", e); }
}

async function fetchFeed(status = 'NEW') {
    await loadModels();
    await loadProvider();
    await loadResumes();
    await loadProfiles();
    await loadCities(status);

    const citySel = activeCitySelect();
    const city = citySel ? citySel.value : '';
    let url = `/api/jobs?status=${status}`;
    if (city) url += `&city=${encodeURIComponent(city)}`;

    const res = await fetch(url);
    stageJobs = await res.json();
    await loadKnownSources();
    globalJobs = stageJobs.filter(sourceFilterFn);
    renderSourceBars();

    const fc = document.getElementById('feed-count');
    if (fc) fc.textContent = `${globalJobs.length} job(s) in feed` + sourceFilterNote(stageJobs.length);

    renderFeedList(globalJobs);
    if (globalJobs.length > 0) {
        loadDetail(globalJobs[0].id);
    } else {
        const headerId = (currentView === 'FACTORY') ? 'factory-detail-header' : 'detail-header';
        const bodyId = (currentView === 'FACTORY') ? 'factory-detail-body' : 'detail-body';
        const header = document.getElementById(headerId);
        if (header) header.innerHTML = '<div style="color:#666; padding:20px;">SECTOR CLEAR. NO TARGETS.</div>';
        const body = document.getElementById(bodyId);
        if (body) body.innerHTML = '';
    }
}

async function renderRefineryView() {
    const res = await fetch('/api/jobs?status=APPROVED');
    stageJobs = await res.json();
    await loadKnownSources();
    const jobs = stageJobs.filter(sourceFilterFn);
    globalJobs = jobs; // Sync for detail loading
    const container = document.getElementById('refinery-container');

    container.innerHTML = `
        <div style="display:flex; gap:20px; height:600px;">
            <div style="flex:1; border-right:1px solid #eee; padding-right:20px; overflow-y:auto;">
                <h4 style="margin-bottom:10px; color:#2557a7;">APPROVED TARGETS</h4>
                <div class="src-filter-bar" style="margin-bottom:10px;"></div>
                ${jobs.map(j => `<div class="job-card" style="padding:10px; margin-bottom:10px; cursor:pointer;" onclick="loadDetail('${j.id}')">${srcChip(j)} ${j.title}</div>`).join('')}
                ${jobs.length === 0 ? '<div style="color:#999;">No approved jobs to refine.</div>' : ''}
            </div>
            <div id="tag-refinery-pane" style="flex:2; overflow-y:auto;">
                <div style="padding:20px; text-align:center; color:#999;">Select a target to refine tags.</div>
            </div>
        </div>
    `;
    renderSourceBars();
}

function openManualImport() {
    const modal = document.getElementById('manual-import-modal');
    if (modal) {
        modal.style.display = 'flex';
        switchImportTab('form');
    }
}

function closeManualImport() {
    const modal = document.getElementById('manual-import-modal');
    if (modal) modal.style.display = 'none';
    clearMiStatus();
}

function switchImportTab(tab) {
    document.querySelectorAll('.import-tab').forEach(b => {
        b.classList.toggle('active', b.dataset.tab === tab);
    });
    document.querySelectorAll('.import-panel').forEach(p => {
        p.style.display = p.id === `import-tab-${tab}` ? 'block' : 'none';
    });
    clearMiStatus();
}

function showMiStatus(msg, isError = false) {
    const box = document.getElementById('mi-status');
    if (!box) return;
    box.style.display = 'block';
    box.style.background = isError ? '#ffe6e6' : '#e6f4ea';
    box.style.color = isError ? '#b71b1b' : '#137333';
    box.textContent = msg;
}

function clearMiStatus() {
    const box = document.getElementById('mi-status');
    if (box) box.style.display = 'none';
}

async function submitManualJob() {
    const title = document.getElementById('mi-title').value.trim();
    const company = document.getElementById('mi-company').value.trim();
    const city = document.getElementById('mi-city').value.trim();
    const salary = document.getElementById('mi-salary').value.trim();
    const url = document.getElementById('mi-url').value.trim();
    const description = document.getElementById('mi-description').value.trim();

    if (!title || !company || !description) {
        return showMiStatus('Title, company, and description are required.', true);
    }

    const payload = {
        title, company, city,
        description: { text: description, html: description },
        url: url || '#',
        datePublished: new Date().toISOString()
    };
    if (salary) {
        payload.baseSalary = { min: parseFloat(salary), unitOfWork: 'YEAR' };
    }

    const res = await fetch('/api/add_job', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
    });
    const data = await res.json();

    if (data.status === 'added') {
        showMiStatus(`Added: ${title} (score ${data.score})`);
        ['mi-title', 'mi-company', 'mi-city', 'mi-salary', 'mi-url', 'mi-description'].forEach(id => {
            const el = document.getElementById(id);
            if (el) el.value = '';
        });
        fetchFeed('NEW');
    } else if (data.status === 'skipped') {
        showMiStatus('Job already exists.', true);
    } else {
        showMiStatus(`Error: ${data.reason || 'unknown'}`, true);
    }
}

async function submitJsonJobs() {
    const raw = document.getElementById('mi-json').value.trim();
    if (!raw) return showMiStatus('Paste JSON first.', true);
    let records;
    try {
        records = JSON.parse(raw);
        if (!Array.isArray(records)) records = records.jobs || [];
    } catch (e) {
        return showMiStatus(`Invalid JSON: ${e.message}`, true);
    }

    const res = await fetch('/api/import_jobs', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(records)
    });
    const data = await res.json();

    if (data.status === 'success') {
        showMiStatus(`Imported ${data.stats.added} jobs (${data.stats.skipped} skipped, ${data.stats.blacklisted} blacklisted).`);
        document.getElementById('mi-json').value = '';
        fetchFeed('NEW');
    } else {
        showMiStatus(`Error: ${data.reason}`, true);
    }
}

async function submitFileJobs() {
    const input = document.getElementById('mi-file');
    if (!input.files.length) return showMiStatus('Choose a .json file.', true);

    const file = input.files[0];
    let records;
    try {
        const text = await file.text();
        const parsed = JSON.parse(text);
        records = Array.isArray(parsed) ? parsed : (parsed.jobs || []);
    } catch (e) {
        return showMiStatus(`Could not read file: ${e.message}`, true);
    }

    const res = await fetch('/api/import_jobs', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(records)
    });
    const data = await res.json();

    if (data.status === 'success') {
        showMiStatus(`Imported ${data.stats.added} jobs from ${file.name}.`);
        input.value = '';
        fetchFeed('NEW');
    } else {
        showMiStatus(`Error: ${data.reason}`, true);
    }
}

async function syncIntel() {
    const filesRes = await fetch('/api/scrapes');
    const files = await filesRes.json();
    if (files.length === 0) return alert("No new intel files found.");

    // Let the user pick which files to sync instead of importing everything.
    const picker = document.getElementById('intel-picker-modal');
    const list = document.getElementById('intel-picker-list');
    if (!picker || !list) return alert("Picker UI missing.");

    list.innerHTML = files.map((f, i) => `
        <label style="display:flex; align-items:center; gap:8px; padding:6px 0; font-size:13px;">
            <input type="checkbox" class="intel-file-cb" value="${f.path}" data-count="${f.count}" checked>
            <span style="flex:1;">
                <strong>${f.name}</strong>
                <span style="color:#666;"> — ${f.count} jobs, ${f.size_kb} KB</span>
            </span>
        </label>
    `).join('');

    document.getElementById('intel-picker-status').textContent = '';
    picker.style.display = 'flex';
}

function closeIntelPicker() {
    const picker = document.getElementById('intel-picker-modal');
    if (picker) picker.style.display = 'none';
}

function toggleAllIntelFiles(checked) {
    document.querySelectorAll('.intel-file-cb').forEach(cb => { cb.checked = checked; });
}

async function confirmIntelImport() {
    const cbs = Array.from(document.querySelectorAll('.intel-file-cb'));
    const chosen = cbs.filter(cb => cb.checked).map(cb => cb.value);
    const statusEl = document.getElementById('intel-picker-status');

    if (chosen.length === 0) {
        statusEl.style.display = 'block';
        statusEl.style.color = '#b71b1b';
        statusEl.textContent = 'Select at least one file.';
        return;
    }

    statusEl.style.display = 'block';
    statusEl.style.color = '#137333';
    statusEl.textContent = `Importing ${chosen.length} file(s)...`;

    const res = await fetch('/api/migrate', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({files: chosen})
    });
    const data = await res.json();

    if (data.status === 'success' || data.stats) {
        statusEl.textContent = `DONE: ${data.stats.new} new, ${data.stats.skipped} skipped, ${data.stats.blacklisted} blacklisted.`;
        fetchFeed('NEW');
    } else {
        statusEl.style.color = '#b71b1b';
        statusEl.textContent = `Error: ${data.error || 'unknown'}`;
    }
}

async function dismissJob(id) {
    if(!confirm("Deny this target?")) return;
    await fetch('/api/deny', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:id})});
    fetchFeed(currentView === 'FEED' ? 'NEW' : 'APPROVED');
}

async function approveJob(id) {
    await fetch('/api/approve', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:id})});
    fetchFeed('NEW');
}

async function restoreJob(id) {
    await fetch('/api/restore', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id:id})});
    fetchFeed('DENIED');
}

function renderFeedList(jobs) {
    const containerId = (currentView === 'FACTORY') ? 'factory-container' : (currentView === 'DENIED' ? 'denied-container' : 'feed-container');
    const container = document.getElementById(containerId);
    if (!container) return;
    container.innerHTML = '';
    if (!jobs || jobs.length === 0) {
        container.innerHTML = `<div style="padding:20px; color:#666;">No targets found in ${currentView}.</div>`;
        return;
    }

    // If we're in factory view, we might want a different layout,
    // but for now let's just make sure it renders the cards.
    if (currentView === 'FACTORY') {
        container.style.display = 'grid';
        container.style.gridTemplateColumns = 'repeat(auto-fill, minmax(300px, 1fr))';
        container.style.gap = '20px';
    } else {
        container.style.display = 'block';
    }

    jobs.forEach(job => {
        const card = document.createElement('div');
        card.className = 'job-card';
        card.id = `card-${job.id}`;
        const showSelect = (currentView === 'FACTORY');
        card.innerHTML = `
            <div style="display:flex; justify-content:space-between; align-items:flex-start;">
                <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;"><div class="badge-new">${job.status}</div>${srcChip(job)}</div>
                <div style="display:flex; align-items:center; gap:10px;">
                    <div style="font-weight:bold; color:#2557a7; font-size:12px;">SCORE: ${job.score}</div>
                    ${showSelect ? `<input type="checkbox" class="job-select" id="sel-${job.id}"
                           onclick="toggleJobSelect('${job.id}', this.checked, event)">` : ''}
                </div>
            </div>
            <div class="job-title">${job.title}</div>
            <div class="job-company">${job.company}</div>
            <div class="job-loc">${job.city}</div>
            <div style="font-size:11px; color:#767676; margin-top:4px; word-break:break-all;">src: ${job.source_file || 'legacy'}${job.imported_at ? ' · loaded ' + job.imported_at : ''}</div>
            ${generatedInfoHtml(job)}
            ${(currentView === 'FACTORY') ? `<div style="margin-top:6px;"><a href="/logs?id=${encodeURIComponent(job.id)}" target="_blank" onclick="event.stopPropagation()" style="font-size:12px; color:#2557a7;">Logs</a></div>` : ''}
            <div style="margin-top:10px;"><span class="pill-gray">${job.pay}</span></div>
            ${(currentView === 'DENIED') ? `<div style="margin-top:8px;"><button class="btn-sm-ghost" onclick="event.stopPropagation(); restoreJob('${job.id}')">Restore</button></div>` : ''}
            <div id="smuggler-${job.id}" style="margin-top:12px;"></div>
        `;
        card.addEventListener('click', () => loadDetail(job.id));
        if (showSelect && selectedJobIds.has(job.id)) {
            card.classList.add('selected');
            const cb = card.querySelector('.job-select');
            if (cb) cb.checked = true;
        }
        container.appendChild(card);
        smuggleTags(job.id);
    });
    updateSelectedCount();
}

async function loadDetail(id) {
    currentJobId = id;
    const job = globalJobs.find(j => j.id === id);
    if (!job) return;

    if (currentView === 'TAGGING') {
        const res = await fetch(`/api/get_job_details?id=${id}`);
        const details = await res.json();
        renderTagRefinery(details);
        return;
    }

    const headerId = (currentView === 'FACTORY') ? 'factory-detail-header' : 'detail-header';
    const bodyId = (currentView === 'FACTORY') ? 'factory-detail-body' : 'detail-body';

    // RENDER HEADER
    document.getElementById(headerId).innerHTML = `
        <div class="job-title" style="font-size:24px; margin-bottom:10px;">${job.title}</div>
        <div style="margin-bottom:12px; font-size:15px;">${job.company} • ${job.city} &nbsp;${srcChip(job)}</div>
        <div style="font-size:11px; color:#767676; margin-top:4px; word-break:break-all;">src: ${job.source_file || 'legacy'}${job.imported_at ? ' · loaded ' + job.imported_at : ''}</div>

        <div style="margin-top:20px; display:flex; gap:10px;">
            ${job.status === 'NEW' ? `
                <button id="btn-approve" class="btn-action" style="flex:1; background:#2a8547; color:#fff; border:none;" onclick="approveJob('${id}')">
                    <i class="bi bi-check-circle"></i> Approve
                </button>
            ` : `
                <button id="btn-tailor" class="btn-action btn-tailor" style="flex:1; margin-bottom:0;" onclick="createTailored('${id}')">
                    <i class="bi bi-magic"></i> Create Tailored
                </button>
                <button class="btn-sm-ghost" style="border-color:#b71b1b; color:#b71b1b;" onclick="if(confirm('Force generate despite low ATS match?')) processJob('${id}', true)">
                    Force
                </button>
            `}
            <button class="btn-gear" onclick="toggleSettings(this)">
                <i class="bi bi-gear-fill"></i>
            </button>
        </div>

        <div class="settings-panel">
            <div class="setting-row"><div class="setting-label">MODEL</div><select class="groq-select set-model-select"></select></div>
            <div class="setting-row"><div class="setting-label">RESUME</div><select class="groq-select set-resume-select"></select></div>
            <div class="setting-row">
                <div class="setting-label"><span>LLM PROVIDER</span></div>
                <input id="provider-url" type="text" style="width:100%; padding:6px; border:1px solid #ccc; border-radius:4px; font-size:12px; margin-bottom:6px;" placeholder="https://api.openai.com/v1" value="">
                <input id="provider-key" type="password" style="width:100%; padding:6px; border:1px solid #ccc; border-radius:4px; font-size:12px; margin-bottom:6px;" placeholder="API key" value="">
                <input id="provider-model" type="text" style="width:100%; padding:6px; border:1px solid #ccc; border-radius:4px; font-size:12px; margin-bottom:6px;" placeholder="Default model (e.g. gpt-4o, auto)" value="">
                <button class="btn-sm-ghost" style="border-color:#2557a7; color:#2557a7;" onclick="saveProvider()">Save Provider</button>
                <div id="provider-save-status" style="font-size:12px; margin-top:4px;"></div>
            </div>
            <div class="setting-row">
                <div class="setting-label"><span>UPLOAD / PASTE RESUME</span></div>
                <input type="file" id="resume-upload" accept=".txt,.md,.docx" style="margin-bottom:8px; font-size:12px;">
                <textarea id="resume-paste" style="width:100%; height:80px; padding:6px; border:1px solid #ccc; border-radius:4px; font-size:12px;" placeholder="Or paste resume text here..."></textarea>
                <button class="btn-sm-ghost" style="margin-top:6px; border-color:#2a8547; color:#2a8547;" onclick="saveResume()">Save Resume</button>
                <div id="resume-save-status" style="font-size:12px; margin-top:4px;"></div>
            </div>
            <div class="setting-row">
                <div class="setting-label"><span>PROTOCOL</span><a href="#" onclick="savePrompt()" style="color:#2557a7; text-decoration:none;">Save As...</a></div>
                <select class="groq-select prompt-select" onchange="loadPromptContent(this.value)"><option value="DEFAULT">PARKER LEWIS</option></select>
            </div>
            <div class="setting-row"><textarea class="groq-textarea set-prompt-area"></textarea></div>
            <div class="setting-row">
                <div class="setting-label"><span>TEMP</span> <span class="setting-val val-temp">0.3</span></div>
                <input type="range" class="set-temp-slider" min="0" max="2" step="0.1" value="0.3" oninput="this.parentElement.querySelector('.val-temp').innerText = this.value">
            </div>
            <hr style="border:0; border-top:1px solid #eee; margin:15px 0;">
            <button class="btn-action" style="background:#b71b1b; color:#fff; border:none;" onclick="resetJob('${id}')">DELETE ARTIFACTS</button>
        </div>

        <div style="margin-top:10px;">
             ${job.status === 'DELIVERED' ? `<button id="btn-pdf" class="btn-action btn-pdf" onclick="createPDF('${id}')">VIEW PDF</button>` : ''}
            <div style="display:flex; gap:10px; margin-top:10px;">
                <button class="btn-target" onclick="window.open('${job.job_url}', '_blank')">Target Link</button>
                <button class="btn-move" style="margin-left:auto;" onclick="dismissJob('${id}')">Dismiss</button>
            </div>
        </div>
    `;

    const res = await fetch(`/api/get_job_details?id=${id}`);
    const details = await res.json();
    renderDescription(details);
    loadModels();
    loadProvider();
    loadResumes();
    loadPromptList();
}

function renderDescription(details) {
    const bodyId = (currentView === 'FACTORY') ? 'factory-detail-body' : 'detail-body';
    const bodyBox = document.getElementById(bodyId);
    if (!bodyBox) return;
    const skillHTML = details.skills.map(s => `<span class="skill-tag">${s.name}</span>`).join('');
    bodyBox.innerHTML = `
        <div class="insight-box">
            <div class="insight-title">Profile insights</div>
            <div>${skillHTML || 'No tags.'}</div>
        </div>
        <div style="font-weight:700; font-size:18px; margin-bottom:12px;">Job details</div>
        <div style="font-size:15px; line-height:1.6; color:#1a1a1a;">${details.description}</div>
    `;
}

function renderTagRefinery(details) {
    const pane = document.getElementById('tag-refinery-pane');
    if (!pane) return;
    const unsorted = details.skills.filter(s => s.category === 'new');
    const sorted = details.skills.filter(s => s.category !== 'new');

    const curJob = (globalJobs || []).find(j => j.id === currentJobId);
    pane.innerHTML = `
        ${curJob ? `<div style="margin-bottom:12px; font-weight:700;">${curJob.title} ${srcChip(curJob)}</div>` : ''}
        <h4 style="color:#595959; font-size:14px;">UNSORTED SIGNALS</h4>
        <div style="padding:10px; border:1px solid #eee; border-radius:8px; margin-bottom:20px;">
            ${unsorted.map(s => `<span class="skill-tag" style="background:#fff3e0; border-color:#ffb74d; color:#e65100; cursor:pointer;" onclick="harvestTagUI('${s.name}', 'skills')">${s.name}</span>`).join('')}
        </div>
        <h4 style="color:#595959; font-size:14px;">SORTED ASSETS</h4>
        <div style="padding:10px; border:1px solid #eee; border-radius:8px;">
            ${sorted.map(s => `<span class="skill-tag">${s.name} (${s.category})</span>`).join('')}
        </div>
    `;
}

async function harvestTagUI(tag, category) {
    await fetch('/api/harvest_tag', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({tag:tag, category:category})});
    const res = await fetch(`/api/get_job_details?id=${currentJobId}`);
    renderTagRefinery(await res.json());
}

function toggleSettings(btn) {
    const header = btn.closest('.detail-header');
    const panel = header.querySelector('.settings-panel');
    if (panel) {
        const isOpen = panel.classList.toggle('open');
        btn.classList.toggle('active', isOpen);
    }
}

async function loadPromptList() {
    const res = await fetch('/api/prompts');
    const keys = await res.json();
    const selects = document.querySelectorAll('.prompt-select');
    if (selects.length > 0) {
        const options = `<option value="DEFAULT">PARKER LEWIS</option>` + keys.map(k => `<option value="${k}">${k.toUpperCase()}</option>`).join('');
        selects.forEach(sel => {
            sel.innerHTML = options;
            sel.value = selectedPrompt;
            sel.onchange = (e) => {
                selectedPrompt = e.target.value;
                loadPromptContent(e.target.value);
            };
        });

        // AUTO-LOAD CONTENT IF EMPTY
        const area = document.querySelector('.set-prompt-area');
        if (area && !area.value) loadPromptContent(selectedPrompt);
    }
}

async function loadPromptContent(name) {
    const res = await fetch('/api/get_prompt_content', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name:name})});
    const data = await res.json();
    document.querySelectorAll('.set-prompt-area').forEach(area => area.value = data.content);
}

async function saveResume() {
    const headerId = (currentView === 'FACTORY') ? 'factory-detail-header' : 'detail-header';
    const header = document.getElementById(headerId);
    const fileInput = header.querySelector('#resume-upload');
    const pasteArea = header.querySelector('#resume-paste');
    const statusEl = header.querySelector('#resume-save-status');

    let text = '';
    let filename = '';
    if (fileInput && fileInput.files.length > 0) {
        filename = fileInput.files[0].name.replace(/\.[^/.]+$/, '') + '.txt';
        text = await fileInput.files[0].text();
    }
    if (!text && pasteArea) {
        text = pasteArea.value.trim();
    }
    if (!text) {
        if (statusEl) { statusEl.textContent = 'Provide a file or paste text.'; statusEl.style.color = '#b71b1b'; }
        return;
    }

    const name = prompt('Save resume as:', filename || 'master.txt');
    if (!name) return;

    try {
        const form = new FormData();
        form.append('text', text);
        form.append('name', name);

        const res = await fetch('/api/upload_resume', {method: 'POST', body: form});
        const data = await res.json();
        if (data.status === 'saved') {
            if (statusEl) { statusEl.textContent = `Saved as ${data.path}`; statusEl.style.color = '#137333'; }
            await loadResumes();
            const sel = header.querySelector('.set-resume-select');
            if (sel) sel.value = data.path;
            setResume(data.path);
            if (pasteArea) pasteArea.value = '';
            if (fileInput) fileInput.value = '';
        } else {
            if (statusEl) { statusEl.textContent = `Error: ${data.reason}`; statusEl.style.color = '#b71b1b'; }
        }
    } catch (e) {
        if (statusEl) { statusEl.textContent = 'Network error.'; statusEl.style.color = '#b71b1b'; }
    }
}

async function savePrompt() {
    const headerId = (currentView === 'FACTORY') ? 'factory-detail-header' : 'detail-header';
    const header = document.getElementById(headerId);
    const content = header.querySelector('.set-prompt-area').value;

    if (!content) return alert("No content to save.");

    const name = prompt("Enter Protocol Name (e.g. PARKER_LEWIS_V2):");
    if (!name) return;

    try {
        const res = await fetch('/api/prompts', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({name: name, content: content})
        });
        const data = await res.json();
        if (data.status === 'saved') {
            alert("PROTOCOL ARCHIVED.");
            await loadPromptList();
            // Select the newly saved prompt in all dropdowns
            document.querySelectorAll('.prompt-select').forEach(sel => sel.value = name);
        }
    } catch (e) { alert("Save Error."); }
}

async function processJob(id, force = false) {
    const headerId = (currentView === 'FACTORY') ? 'factory-detail-header' : 'detail-header';
    const bodyId = (currentView === 'FACTORY') ? 'factory-detail-body' : 'detail-body';
    const header = document.getElementById(headerId);
    const body = document.getElementById(bodyId);

    const btn = header.querySelector('#btn-tailor');
    if (btn) btn.innerText = force ? "Forcing..." : "Processing...";
    jpStartSingle(id, body);

    const model = header.querySelector('.set-model-select').value || "auto";
    const temp = header.querySelector('.set-temp-slider').value;
    const resume = header.querySelector('.set-resume-select').value;
    const prompt = header.querySelector('.set-prompt-area').value;

    try {
        const res = await fetch('/api/process_job', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({id: id, model: model, temp: temp, prompt_override: prompt, resume_file: resume, force: force})
        });
        const data = await res.json();
        if (data.status === 'success') {
            const baseline = data.baseline_score !== undefined ? data.baseline_score : 'N/A';
            const final = data.final_score !== undefined ? data.final_score : 'N/A';
            const improvement = data.improvement !== undefined ? data.improvement : 'N/A';
            if (body) {
                body.innerHTML = `
                    <div class="insight-box" style="border-left:4px solid #2a8547;">
                        <div class="insight-title">ATS SCORE</div>
                        <div style="font-size:24px; font-weight:700; color:#2a8547;">
                            ${baseline} → ${final} <span style="font-size:14px; color:#666;">(${improvement >= 0 ? '+' : ''}${improvement})</span>
                        </div>
                        <div style="font-size:12px; color:#666; margin-top:5px;">
                            ${force ? 'Forced generation: ATS gate was bypassed.' : 'Baseline vs Final ATS match score.'}
                        </div>
                    </div>
                    <div style="padding:15px;">
                        <strong>Resume generated.</strong> View it in The Vault.
                    </div>
                `;
            }
            switchView('ARCHIVE');
            fetchFeed('GENERATION&view_mode=pending');
        } else if (data.status === 'rejected') {
            if (body) {
                body.innerHTML = `
                    <div class="insight-box" style="border-left:4px solid #b71b1b;">
                        <div class="insight-title">ATS GATE BLOCKED</div>
                        <div style="font-size:16px; font-weight:600; color:#b71b1b;">${data.reason}</div>
                        <div style="font-size:12px; color:#666; margin-top:8px;">
                            The baseline match is low. You can still force the system to tailor a resume.
                        </div>
                    </div>
                    <div style="padding:15px;">
                        <button class="btn-action" style="background:#b71b1b; color:#fff; border:none;" onclick="processJob('${id}', true)">
                            <i class="bi bi-exclamation-triangle"></i> Force Generate Anyway
                        </button>
                    </div>
                `;
            }
        } else {
            alert("Error: " + (data.error || JSON.stringify(data)));
        }
    } catch (e) { alert("Network Error"); }
    jpStopSingle();
    if (btn) btn.innerText = "Create Tailored";
}

async function createTailored(id) {
    await processJob(id, false);
}

async function createPDF(id) {
    const btn = document.getElementById('btn-pdf');
    btn.innerText = "Generating...";
    try {
        const res = await fetch("/api/generate_pdf", { method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({id: id}) });
        const data = await res.json();
        if (data.status === "success") {
            window.open(data.path, '_blank');
        } else { alert("PDF Error: " + data.message); }
    } catch(e) { alert("Error"); }
    btn.innerText = "VIEW PDF";
}

async function fetchArchive() {
    const res = await fetch('/api/jobs?status=DELIVERED');
    stageJobs = await res.json();
    await loadKnownSources();
    globalJobs = stageJobs.filter(sourceFilterFn);
    renderSourceBars();
    const container = document.getElementById('archive-container');

    const rows = await Promise.all(globalJobs.map(async job => {
        let scoreBadge = '';
        try {
            const scoreRes = await fetch(`/api/scores?id=${job.id}`);
            const scores = await scoreRes.json();
            const baseline = scores.baseline ? scores.baseline.score : 'N/A';
            const final = scores.final ? scores.final.score : 'N/A';
            const improvement = scores.final && scores.final.improvement !== null ? scores.final.improvement : 'N/A';
            scoreBadge = `<div style="font-size:12px; color:#2a8547; font-weight:600;">ATS ${baseline} → ${final} (${improvement >= 0 ? '+' : ''}${improvement})</div>`;
        } catch (e) { scoreBadge = '<div style="font-size:12px; color:#666;">No ATS data</div>'; }

        return `
        <div class="archive-row">
            <input type="checkbox" class="archive-check" value="${job.id}">
            <div class="archive-info">
                <div style="font-weight:700;">${job.title} ${srcChip(job)}</div>
                <div>${job.company}</div>
                <div style="font-size:11px; color:#767676; margin-top:4px; word-break:break-all;">src: ${job.source_file || 'legacy'}${job.imported_at ? ' · loaded ' + job.imported_at : ''}</div>
                ${scoreBadge}
                ${generatedInfoHtml(job)}
            </div>
            <div class="archive-actions">
                ${job.has_pdf ? `<button class="btn-sm-ghost" onclick="window.open('${job.pdf_link}', '_blank')">PDF</button>` : ''}
                <button class="btn-sm-ghost" onclick="window.open('${job.job_url}', '_blank')">Link</button>
                <a href="/logs?id=${encodeURIComponent(job.id)}" target="_blank" class="btn-sm-ghost" style="text-decoration:none;">Logs</a>
            </div>
        </div>
    `;
    }));

    container.innerHTML = rows.length ? rows.join('') : `<div style="padding:20px; color:#666;">No delivered jobs${selectedSource ? ' from ' + escHtml(srcInfo(selectedSource).name) : ''}.</div>`;
}

async function smuggleTags(id) {
    try {
        const res = await fetch(`/api/get_job_details?id=${id}`);
        const data = await res.json();
        const target = document.getElementById(`smuggler-${id}`);
        if (target && data.skills) target.innerHTML = `<ul style="margin:0; padding-left:18px; font-size:12px; color:#666;">${data.skills.slice(0,2).map(s => `<li>${s.name}</li>`).join('')}</ul>`;
    } catch(e){}
}

function setupSearch() {
    const btn = document.querySelector('.btn-find');
    const input = document.querySelector('.search-input');
    if (btn) btn.addEventListener('click', (e) => {
        e.preventDefault();
        const term = input.value.toLowerCase();
        const filtered = globalJobs.filter(j => j.title.toLowerCase().includes(term) || j.company.toLowerCase().includes(term));
        renderFeedList(filtered);
    });
}

// KEYBOARD PROTOCOL
document.addEventListener('keydown', e => {
    if(e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return;

    // GLOBAL HOTKEYS: SUPER + ALT + A (Approve), SUPER + ALT + D (Deny)
    if (e.metaKey && e.altKey) {
        if (e.key.toLowerCase() === 'a') {
            e.preventDefault();
            if (currentJobId) approveJob(currentJobId);
            return;
        }
        if (e.key.toLowerCase() === 'd') {
            e.preventDefault();
            if (currentJobId) dismissJob(currentJobId);
            return;
        }
    }

    if(e.key==='ArrowDown' || e.key==='ArrowRight') {
        e.preventDefault();
        const idx = globalJobs.findIndex(j=>j.id===currentJobId);
        if(globalJobs[idx+1]) loadDetail(globalJobs[idx+1].id);
        return;
    }

    if(e.key==='ArrowUp' || e.key==='ArrowLeft') {
        e.preventDefault();
        const idx = globalJobs.findIndex(j=>j.id===currentJobId);
        if(globalJobs[idx-1]) loadDetail(globalJobs[idx-1].id);
        return;
    }
});


// ── LIVE GENERATE PROGRESS ─────────────────────────────────────────────
const jpState = { singleId: null, singleTimer: null, batchId: null, last: {}, clock: null };

function jpEsc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function jpFmt(sec) {
    if (sec == null || isNaN(sec)) return '';
    sec = Math.max(0, Math.round(sec));
    const m = Math.floor(sec / 60), s = sec % 60;
    return m ? `${m}m ${String(s).padStart(2, '0')}s` : `${s}s`;
}
function jpPanelHtml(p, jobId) {
    const now = Date.now() / 1000;
    const skew = p.server_time ? (now - p.server_time) : 0;
    const rows = (p.stages || []).map(st => {
        let icon = '○', color = '#999', right = '';
        if (st.status === 'done') { icon = '✓'; color = '#2a8547'; right = jpFmt(st.seconds); }
        else if (st.status === 'running') {
            icon = '▶'; color = '#2557a7';
            const live = st.started ? (now - skew - st.started) : st.seconds;
            right = `<span class="jp-clock" data-start="${st.started || ''}" data-skew="${skew}">${jpFmt(live)}</span>`;
        } else if (st.status === 'failed') { icon = '✗'; color = '#b71b1b'; right = jpFmt(st.seconds); }
        else if (st.status === 'skipped') { icon = '–'; color = '#999'; right = 'skipped'; }
        const err = (st.status === 'failed' && (st.error || p.last_error)) ?
            `<div style="color:#b71b1b; font-size:11px; margin-left:18px;">${jpEsc(st.error || p.last_error)}</div>` : '';
        return `<div style="display:flex; justify-content:space-between; font-size:12px; padding:2px 0; color:${color};">` +
               `<span>${icon} ${jpEsc(st.name)}</span><span style="font-variant-numeric:tabular-nums;">${right}</span></div>${err}`;
    }).join('');
    const finishedTxt = p.finished ? (p.finished_status && p.finished_status !== 'ok' ? ` · ${jpEsc(p.finished_status)}` : ' · finished') : '';
    const topErr = (p.last_error && !(p.stages || []).some(st => st.status === 'failed')) ?
        `<div style="color:#b71b1b; font-size:11px; margin-top:4px;">${jpEsc(p.last_error)}</div>` : '';
    return `
      <div style="border:1px solid #d4d2d0; border-radius:8px; background:#fafafa; padding:10px 12px;">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
          <strong style="font-size:12px; color:#2557a7;">${p.finished ? 'GENERATE' : 'GENERATING'}${finishedTxt}</strong>
          <a href="/logs?id=${encodeURIComponent(jobId)}" target="_blank" style="font-size:12px; color:#2557a7;">Logs</a>
        </div>
        ${rows}
        <div style="border-top:1px solid #e4e2e0; margin-top:6px; padding-top:6px; font-size:12px; color:#444; display:flex; flex-wrap:wrap; gap:10px;">
          <span>calls: ${p.calls_returned || 0}/${p.calls_sent || 0}</span>
          <span>tokens: ${(p.total_tokens || 0).toLocaleString()}</span>
          <span>model: ${jpEsc(p.current_model || '—')}</span>
          <span>elapsed: <span class="jp-elapsed" data-start="${p.started_at || ''}" data-skew="${skew}" data-fixed="${p.finished ? (p.elapsed_seconds ?? '') : ''}">${jpFmt(p.elapsed_seconds)}</span></span>
        </div>
        ${topErr}
      </div>`;
}
function jpTickClocks() {
    const now = Date.now() / 1000;
    document.querySelectorAll('.jp-clock').forEach(el => {
        const st = parseFloat(el.dataset.start), skew = parseFloat(el.dataset.skew) || 0;
        if (st) el.textContent = jpFmt(now - skew - st);
    });
    document.querySelectorAll('.jp-elapsed').forEach(el => {
        if (el.dataset.fixed !== '') return;
        const st = parseFloat(el.dataset.start), skew = parseFloat(el.dataset.skew) || 0;
        if (st) el.textContent = jpFmt(now - skew - st);
    });
}
async function jpFetch(jobId) {
    const res = await fetch(`/api/job_progress?id=${encodeURIComponent(jobId)}`);
    return await res.json();
}
function jpStartSingle(jobId, body) {
    jpStopSingle();
    jpState.singleId = jobId;
    if (body) body.innerHTML = `<div id="jp-single"></div>`;
    const tick = async () => {
        if (jpState.singleId !== jobId) return;
        try {
            const p = await jpFetch(jobId);
            const el = document.getElementById('jp-single');
            if (el && jpState.singleId === jobId) el.innerHTML = jpPanelHtml(p, jobId);
        } catch (e) { /* keep last panel */ }
    };
    tick();
    jpState.singleTimer = setInterval(tick, 1500);
    if (!jpState.clock) jpState.clock = setInterval(jpTickClocks, 1000);
}
function jpStopSingle() {
    jpState.singleId = null;
    if (jpState.singleTimer) clearInterval(jpState.singleTimer);
    jpState.singleTimer = null;
}
async function jpBatchUpdate(jobId) {
    const hud = document.getElementById('batch-hud');
    if (!hud) return;
    let box = document.getElementById('hud-progress');
    if (!box) {
        box = document.createElement('div');
        box.id = 'hud-progress';
        box.style.marginTop = '10px';
        const stats = document.getElementById('hud-stats');
        stats.parentNode.insertBefore(box, stats.nextSibling);
    }
    if (!jobId) { return; }
    try {
        const p = await jpFetch(jobId);
        box.innerHTML = jpPanelHtml(p, jobId);
        if (!jpState.clock) jpState.clock = setInterval(jpTickClocks, 1000);
    } catch (e) { /* ignore */ }
}

// ── Sources: load scrape files, remove by source, UI saves, change tracking ──
function srcEsc(v) { return String(v == null ? '' : v).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function srcCounts(by) {
    if (!by) return '';
    return Object.entries(by).map(([k, v]) => `<span class="pill-gray" style="margin-right:4px;">${srcEsc(k)} ${v}</span>`).join('');
}
function srcStatus(msg, err) {
    const el = document.getElementById('sources-status');
    el.style.display = msg ? 'block' : 'none';
    el.style.color = err ? '#b71b1b' : '#137333';
    el.textContent = msg || '';
}
async function openSources() {
    document.getElementById('sources-modal').style.display = 'flex';
    document.getElementById('sources-changes').style.display = 'none';
    await refreshSources();
}
function closeSources() {
    document.getElementById('sources-modal').style.display = 'none';
    if (typeof currentView !== 'undefined') switchView(currentView);
}
async function refreshSources() {
    const res = await fetch('/api/sources');
    const d = await res.json();
    window._srcData = d;
    const rows = d.sources.map((s, i) => `
        <tr style="border-top:1px solid #e4e2e0; vertical-align:top;">
            <td style="padding:8px 6px;">
                <strong style="word-break:break-all;">${srcEsc(s.name)}</strong> ${s.source_info ? srcChipRaw(s.source_info.name, s.source_info.color) : ''}
                <div style="font-size:12px; color:#666;">${s.kind === 'scrape' ? `${s.file_count} jobs in file · file saved ${srcEsc(s.file_modified)}` : (s.kind === 'legacy' ? 'imported before source tracking' : 'no file on disk')}</div>
            </td>
            <td style="padding:8px 6px; font-size:12px;">
                ${s.loaded ? `<div style="color:#137333; font-weight:600;">LOADED · ${s.total} jobs</div>
                    <div style="color:#666;">${s.last_import ? 'loaded ' + srcEsc(s.last_import) : ''}</div>
                    <div style="margin-top:4px;">${srcCounts(s.by_status)}</div>`
                  : `<span style="color:#666;">not loaded</span>`}
            </td>
            <td style="padding:8px 6px; white-space:nowrap; text-align:right;">
                ${s.kind === 'scrape' ? `<button class="btn-sm-ghost" style="border-color:#2557a7; color:#2557a7;" onclick="srcLoad(${i})">${s.loaded ? 'Load again' : 'Load'}</button>` : ''}
                ${s.loaded && s.kind !== 'legacy' ? `<button class="btn-sm-ghost" style="border-color:#b71b1b; color:#b71b1b;" onclick="srcRemove(${i})">Remove jobs</button>` : ''}
                <button class="btn-sm-ghost" onclick="srcChanges('${srcEsc(s.name)}')">Changes</button>
            </td>
        </tr>`).join('');
    document.getElementById('sources-list').innerHTML = `<table style="width:100%; border-collapse:collapse; font-size:13px;">
        <tr style="text-align:left; color:#595959; font-size:12px;"><th style="padding:4px 6px;">Source file</th><th style="padding:4px 6px;">In the app</th><th></th></tr>${rows}</table>`;
    const saves = d.saves.map((s, i) => `
        <tr style="border-top:1px solid #e4e2e0; vertical-align:top;">
            <td style="padding:8px 6px;"><strong>${srcEsc(s.name)}</strong>
                <div style="font-size:12px; color:#666;">saved from UI ${srcEsc(s.created_at)} · ${s.total} jobs</div></td>
            <td style="padding:8px 6px; font-size:12px;">${srcCounts(s.counts)}</td>
            <td style="padding:8px 6px; white-space:nowrap; text-align:right;">
                <button class="btn-sm-ghost" style="border-color:#2557a7; color:#2557a7;" onclick="srcLoadSave(${i})">Load</button>
                <button class="btn-sm-ghost" onclick="srcChanges('${srcEsc(s.name)}')">Changes</button>
            </td>
        </tr>`).join('');
    document.getElementById('saves-list').innerHTML = d.saves.length
        ? `<table style="width:100%; border-collapse:collapse; font-size:13px;">${saves}</table>`
        : '<div style="font-size:13px; color:#666; padding:6px;">No UI saves yet.</div>';
}
async function srcLoad(i) {
    const s = window._srcData.sources[i];
    srcStatus(`Loading ${s.name}...`);
    const res = await fetch('/api/sources/load', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({name: s.name})});
    const d = await res.json();
    if (d.status !== 'success') return srcStatus(`Error: ${d.reason || d.error || 'unknown'}`, true);
    srcStatus(`${s.name}: ${d.stats.new} new, ${d.stats.skipped} already in the app (not duplicated), ${d.stats.blacklisted} blacklisted.`);
    refreshSources();
}
async function srcRemove(i) {
    const s = window._srcData.sources[i];
    if (!confirm(`Remove all ${s.total} jobs that came from\n${s.name}?\n\n${Object.entries(s.by_status).map(([k,v]) => k + ': ' + v).join('\n')}\n\nAll other jobs stay. The removal is logged.`)) return;
    const res = await fetch('/api/sources/remove', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({name: s.name})});
    const d = await res.json();
    if (d.status !== 'removed') return srcStatus(`Error: ${d.reason || 'unknown'}`, true);
    srcStatus(`Removed ${d.count} jobs from ${s.name}.`);
    refreshSources();
}
async function srcSave() {
    srcStatus('Saving...');
    const res = await fetch('/api/sources/save', {method:'POST', headers:{'Content-Type':'application/json'}, body: '{}'});
    const d = await res.json();
    if (d.status !== 'saved') return srcStatus(`Error: ${d.reason || 'unknown'}`, true);
    srcStatus(`Saved ${d.total} jobs to ui-saves/${d.name}`);
    refreshSources();
}
async function srcLoadSave(i) {
    const s = window._srcData.saves[i];
    if (!confirm(`Load ${s.name}?\n\nJobs missing from the app are added back and statuses are set back to what they were in this save. Jobs not in the save are left alone.`)) return;
    const res = await fetch('/api/sources/load_save', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({name: s.name})});
    const d = await res.json();
    if (d.status !== 'loaded') return srcStatus(`Error: ${d.reason || 'unknown'}`, true);
    srcStatus(`${s.name}: ${d.added} jobs added back, ${d.status_restored} statuses restored, ${d.unchanged} already matched.`);
    refreshSources();
}
async function srcChanges(name) {
    const box = document.getElementById('sources-changes');
    box.style.display = 'block';
    box.innerHTML = 'Loading changes...';
    const res = await fetch('/api/sources/changes?name=' + encodeURIComponent(name));
    const d = await res.json();
    const sm = d.summary || {};
    const summary = Object.entries(sm).filter(([k]) => k !== 'kind').map(([k, v]) => `<span class="pill-gray" style="margin-right:4px;">${srcEsc(k.replace(/_/g,' '))}: ${srcEsc(v)}</span>`).join('');
    const rows = (d.rows || []).map(r => `
        <tr style="border-top:1px solid #eee; vertical-align:top;">
            <td style="padding:6px;">${srcEsc(r.title || r.id)}<div style="color:#666;">${srcEsc(r.company || '')}${r.source_file && sm.kind === 'ui-save' ? ' · ' + srcEsc(r.source_file) : ''}</div></td>
            <td style="padding:6px;">${srcEsc(r.change)}</td>
            <td style="padding:6px; white-space:nowrap;">${srcEsc(r.was || '—')} → ${srcEsc(r.now || '—')}</td>
            <td style="padding:6px; color:#444;">${(r.events || []).map(e => `<div style="white-space:nowrap;">${srcEsc(e.ts)} · ${e.event === 'status' ? srcEsc(e.from || 'NEW') + ' → ' + srcEsc(e.to) : srcEsc(e.event)}${e.source && e.source !== 'ui' ? ' <span style="color:#888;">(' + srcEsc(e.source) + ')</span>' : ''}</div>`).join('')}</td>
        </tr>`).join('');
    box.innerHTML = `
        <div style="display:flex; justify-content:space-between; align-items:center;">
            <h3 style="font-size:16px; margin:0;">Changes: ${srcEsc(name)}</h3>
            <button class="btn-sm-ghost" onclick="document.getElementById('sources-changes').style.display='none'">&times;</button>
        </div>
        <div style="margin:8px 0;">${summary}</div>
        <div style="max-height:40vh; overflow-y:auto; border:1px solid #e4e2e0; border-radius:6px;">
        <table style="width:100%; border-collapse:collapse; font-size:12px;">
            <tr style="text-align:left; color:#595959; background:#f3f2f1;"><th style="padding:6px;">Job</th><th style="padding:6px;">What</th><th style="padding:6px;">Status</th><th style="padding:6px;">History (when)</th></tr>
            ${rows || '<tr><td colspan="4" style="padding:8px; color:#666;">No jobs.</td></tr>'}
        </table></div>`;
}

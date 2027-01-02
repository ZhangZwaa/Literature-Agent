/* 04_Projects Research Workbench UI (PR 5A core). */
let _projState = {
  collectionKey: '',
  projectRootKey: '',
  projects: [],
  project: null,
  brief: null,
  roster: [],
  artifactsSummary: {},
  activeTab: 'brief',
  artifacts: {
    related_work: { found: false, artifact: null, latex: '', versions: [], version_count: 0 },
    citation_check: { found: false, artifact: null, versions: [], version_count: 0 },
    peer_review: { found: false, artifact: null, versions: [], version_count: 0 },
  },
};

function _projEscAttr(s) {
  return esc(String(s || '')).replaceAll("'", '&#39;');
}

function _projDownload(filename, content, mime) {
  const blob = new Blob([String(content || '')], { type: mime || 'text/plain;charset=utf-8' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

function _projSlug(name) {
  return String(name || 'project').replace(/[^A-Za-z0-9_-]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 60) || 'project';
}

function _projRosterByBibKey() {
  const map = new Map();
  for (const r of (_projState.roster || [])) {
    if (r && r.bibtex_key) map.set(String(r.bibtex_key), r);
  }
  return map;
}

function _projRenderCitedText(text) {
  const byBib = _projRosterByBibKey();
  const cites = [];
  const stash = (html) => {
    const idx = cites.length;
    cites.push(html);
    return `\x00PCITE${idx}\x00`;
  };
  let src = String(text || '');
  src = src.replace(/\\cite[tp]?\{([^}]*)\}/g, (_, inner) => {
    const parts = inner.split(',').map(k => k.trim()).filter(Boolean);
    if (!parts.length) return '';
    return stash(parts.map(k => {
      const p = byBib.get(k);
      if (p && p.key) {
        return `<a class="roadmapCite" title="${esc(p.title || k)}" onclick="selectItem('${_projEscAttr(p.key)}');document.getElementById('workspace').scrollIntoView({behavior:'smooth'})">[${esc(k)}]</a>`;
      }
      return `[${esc(k)}]`;
    }).join(' '));
  });
  let rendered = formatCardBody(src);
  for (let i = 0; i < 2; i++) {
    rendered = rendered.replace(/\x00PCITE(\d+)\x00/g, (_, idx) => cites[Number(idx)] || '');
  }
  return rendered;
}

function _projRenderBibKeyBadge(bibKey) {
  const byBib = _projRosterByBibKey();
  const k = String(bibKey || '').trim();
  if (!k) return '';
  const p = byBib.get(k);
  if (p && p.key) {
    return `<a class="roadmapCite" title="${esc(p.title || k)}" onclick="selectItem('${_projEscAttr(p.key)}');document.getElementById('workspace').scrollIntoView({behavior:'smooth'})">[${esc(k)}]</a>`;
  }
  return `<code>[${esc(k)}]</code>`;
}

function _projSetMsg(id, text, cls) {
  const el = document.getElementById(id);
  if (!el) return;
  el.className = cls || 'muted';
  el.textContent = text || '';
}

async function openProjectWorkbench(collectionKey) {
  const panel = document.getElementById('projectWorkbenchPanel');
  if (!panel) return;
  panel.style.display = 'block';
  panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
  try {
    const listRes = await api('/projects');
    _projState.projects = listRes.projects || [];
    _projState.projectRootKey = listRes.project_root_key || '';
    _renderProjectSwitcher();

    let targetKey = String(collectionKey || '').trim();
    if (!targetKey && _projState.projects.length) {
      targetKey = (_projState.collectionKey && _projState.projects.some(p => p.key === _projState.collectionKey))
        ? _projState.collectionKey
        : _projState.projects[0].key;
    }

    const emptyGuide = document.getElementById('projectEmptyGuide');
    const body = document.getElementById('projectWorkbenchBody');
    if (!targetKey || !_projState.projects.some(p => p.key === targetKey)) {
      _projState.collectionKey = '';
      _projState.project = null;
      document.getElementById('projectWorkbenchTitle').textContent = 'Project Workbench';
      document.getElementById('projectWorkbenchMeta').textContent = 'No project subfolder found under 04_Projects yet.';
      if (emptyGuide) emptyGuide.style.display = 'block';
      if (body) body.style.display = 'none';
      return;
    }

    if (emptyGuide) emptyGuide.style.display = 'none';
    if (body) body.style.display = 'block';
    await _loadProjectDetail(targetKey);
    setProjectTab(_projState.activeTab || 'brief');
  } catch (e) {
    showToast('Could not open Project Workbench: ' + e.message, 'err');
  }
}

function closeProjectWorkbench() {
  const panel = document.getElementById('projectWorkbenchPanel');
  if (panel) panel.style.display = 'none';
}

function _renderProjectSwitcher() {
  const sel = document.getElementById('projectSwitcher');
  if (!sel) return;
  const rows = _projState.projects || [];
  if (!rows.length) {
    sel.innerHTML = '<option value="">No projects yet</option>';
    sel.disabled = true;
    return;
  }
  sel.disabled = false;
  sel.innerHTML = rows.map(p =>
    `<option value="${_projEscAttr(p.key)}" ${p.key === _projState.collectionKey ? 'selected' : ''}>${esc(p.path || p.name)} (${Number(p.paper_count || 0)})</option>`
  ).join('');
}

async function switchProjectWorkbench(collectionKey) {
  const ck = String(collectionKey || '').trim();
  if (!ck) return;
  try {
    await _loadProjectDetail(ck);
  } catch (e) {
    showToast('Failed to switch project: ' + e.message, 'err');
  }
}

async function refreshActiveProjectWorkbench(collectionKey) {
  const panel = document.getElementById('projectWorkbenchPanel');
  if (!panel || panel.style.display === 'none') return;
  const ck = String(collectionKey || _projState.collectionKey || '').trim();
  if (!ck) return;
  try {
    const listRes = await api('/projects');
    _projState.projects = listRes.projects || [];
    _projState.projectRootKey = listRes.project_root_key || '';
    _renderProjectSwitcher();
    await _loadProjectDetail(ck);
  } catch (e) {
    // Non-fatal background refresh after upload.
  }
}

async function createProjectSubfolderFromWorkbench() {
  const inp = document.getElementById('projectNewNameInput');
  const name = inp ? inp.value.trim() : '';
  if (!name) {
    showToast('Enter a project folder name.', 'warn');
    return;
  }
  if (!_projState.projectRootKey) {
    showToast('Could not locate 04_Projects root folder.', 'err');
    return;
  }
  try {
    const res = await api('/collections/create', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, parent_key: _projState.projectRootKey }),
    });
    if (inp) inp.value = '';
    if (typeof refreshTrees === 'function') await refreshTrees();
    showToast(res.message || ('Created project: ' + name), 'ok');
    const newKey = res.key || (res.collection && res.collection.key) || '';
    await openProjectWorkbench(newKey);
  } catch (e) {
    showToast('Could not create project folder: ' + e.message, 'err');
  }
}

async function _loadProjectDetail(collectionKey) {
  const data = await api('/projects/' + encodeURIComponent(collectionKey));
  _projState.collectionKey = collectionKey;
  _projState.project = data.project || {};
  _projState.brief = data.brief || {};
  _projState.roster = data.roster || [];
  _projState.artifactsSummary = data.artifacts_summary || {};

  _renderProjectSwitcher();
  document.getElementById('projectWorkbenchTitle').textContent = _projState.project.name || 'Project Workbench';
  const msCount = _projState.roster.filter(r => r.role === 'my_manuscript').length;
  const cardCount = _projState.roster.filter(r => r.has_card).length;
  document.getElementById('projectWorkbenchMeta').textContent =
    `${_projState.project.path || ''} · ${_projState.roster.length} papers · ${msCount} manuscript(s) · ${cardCount} Research Card(s)`;

  _populateBriefForm(_projState.brief);
  _renderProjectRoster();
  _populateManuscriptSelectors();

  await Promise.allSettled([
    _loadProjectArtifact('related_work'),
    _loadProjectArtifact('citation_check'),
    _loadProjectArtifact('peer_review'),
  ]);
}

function setProjectTab(tab) {
  const valid = ['brief', 'related_work', 'peer_review'];
  const active = valid.includes(tab) ? tab : 'brief';
  _projState.activeTab = active;
  const tabMap = {
    brief: ['projTabBrief', 'projPaneBrief'],
    related_work: ['projTabRw', 'projPaneRw'],
    peer_review: ['projTabReview', 'projPaneReview'],
  };
  for (const [k, [bid, pid]] of Object.entries(tabMap)) {
    const b = document.getElementById(bid);
    const p = document.getElementById(pid);
    if (b) b.className = (k === active ? 'smallbtn' : 'secondary smallbtn');
    if (p) p.style.display = (k === active ? 'block' : 'none');
  }
}

function _populateBriefForm(brief) {
  const b = brief || {};
  const set = (id, val) => { const el = document.getElementById(id); if (el) el.value = val || ''; };
  set('projBriefQuestion', b.research_question);
  set('projBriefHypothesis', b.core_hypothesis);
  set('projBriefVenue', b.target_venue);
  set('projBriefDeadline', b.deadline);
  set('projBriefNotes', b.notes);
  _projSetMsg('projBriefMsg', b.updated_at ? ('Saved ' + formatLocalTimestamp(b.updated_at)) : '', 'muted');
}

async function saveProjectBrief() {
  if (!_projState.collectionKey) return;
  const payload = {
    research_question: (document.getElementById('projBriefQuestion') || {}).value || '',
    core_hypothesis: (document.getElementById('projBriefHypothesis') || {}).value || '',
    target_venue: (document.getElementById('projBriefVenue') || {}).value || '',
    deadline: (document.getElementById('projBriefDeadline') || {}).value || '',
    notes: (document.getElementById('projBriefNotes') || {}).value || '',
  };
  try {
    const x = await api('/projects/' + encodeURIComponent(_projState.collectionKey) + '/brief', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    _projState.brief = x.brief || payload;
    _projSetMsg('projBriefMsg', 'Saved ' + formatLocalTimestamp((_projState.brief || {}).updated_at || ''), 'ok');
    showToast(x.message || 'Project brief saved', 'ok');
  } catch (e) {
    _projSetMsg('projBriefMsg', 'Save failed: ' + e.message, 'err');
    showToast('Could not save brief: ' + e.message, 'err');
  }
}

function openProjectUploadManuscript() {
  if (!_projState.collectionKey) return;
  openAddPaperModal({
    folderKey: _projState.collectionKey,
    manuscript: true,
    projectKey: _projState.collectionKey,
  });
}

function _renderProjectRoster() {
  const wrap = document.getElementById('projRosterWrap');
  if (!wrap) return;
  const rows = _projState.roster || [];
  if (!rows.length) {
    wrap.innerHTML = '<div class="muted" style="padding:10px 0">No papers filed in this project folder yet. Add papers in the Library or click <b>+ Upload Manuscript</b>.</div>';
    return;
  }
  const roleOptions = [
    ['my_manuscript', 'My Manuscript'],
    ['baseline', 'Baseline'],
    ['core_citation', 'Core Citation'],
    ['dataset_tool', 'Dataset / Tool'],
    ['background', 'Background'],
  ];
  const bodyRows = rows.map(r => {
    const sk = _projEscAttr(r.key);
    const opts = roleOptions.map(([val, lbl]) =>
      `<option value="${val}" ${r.role === val ? 'selected' : ''}>${lbl}</option>`
    ).join('');
    const flags = [];
    if (r.doc_type === 'manuscript') flags.push('<span class="paperBadge manuscriptBadge">Manuscript</span>');
    else if (r.doc_type === 'local_doc') flags.push('<span class="paperBadge localDocBadge">Local Doc</span>');
    flags.push(r.has_pdf ? '<span class="ok">PDF</span>' : '<span class="err">No PDF</span>');
    flags.push(r.has_card ? '<span class="ok">Card</span>' : '<span class="muted">No Card</span>');
    return `<tr>
      <td><a class="roadmapCite" onclick="selectItem('${sk}');document.getElementById('workspace').scrollIntoView({behavior:'smooth'})">${esc(r.title || 'Untitled')}</a></td>
      <td>${esc(r.year || '—')}</td>
      <td><code>${esc(r.bibtex_key || '')}</code></td>
      <td><div style="display:flex;gap:5px;flex-wrap:wrap;align-items:center">${flags.join(' · ')}</div></td>
      <td><select class="projectRoleSelect" onchange="updateProjectPaperRole('${sk}',this.value)">${opts}</select></td>
    </tr>`;
  }).join('');
  wrap.innerHTML = `<div class="projectRosterTableWrap"><table class="cmpTable projectRosterTable"><thead><tr><th>Paper</th><th>Year</th><th>BibTeX Key</th><th>Status</th><th>Project Role</th></tr></thead><tbody>${bodyRows}</tbody></table></div>`;
}

async function updateProjectPaperRole(itemKey, role) {
  if (!_projState.collectionKey || !itemKey) return;
  try {
    await api('/projects/' + encodeURIComponent(_projState.collectionKey) + '/role', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ item_key: itemKey, role }),
    });
    const hit = (_projState.roster || []).find(r => r.key === itemKey);
    if (hit) {
      hit.role = role;
      hit.role_explicit = true;
    }
    _populateManuscriptSelectors();
    const msCount = (_projState.roster || []).filter(r => r.role === 'my_manuscript').length;
    const cardCount = (_projState.roster || []).filter(r => r.has_card).length;
    document.getElementById('projectWorkbenchMeta').textContent =
      `${(_projState.project || {}).path || ''} · ${_projState.roster.length} papers · ${msCount} manuscript(s) · ${cardCount} Research Card(s)`;
    showToast('Paper role updated', 'ok');
  } catch (e) {
    showToast('Could not update role: ' + e.message, 'err');
    _renderProjectRoster();
  }
}

function _populateManuscriptSelectors() {
  const rows = _projState.roster || [];
  const manuscripts = rows.filter(r => r.role === 'my_manuscript');
  const pool = manuscripts.length ? manuscripts : rows;
  const labelFor = (r) => `${r.title || 'Untitled'}${r.year ? ' (' + r.year + ')' : ''}${r.role === 'my_manuscript' ? ' [Manuscript]' : ''}`;
  for (const id of ['projCcManuscript', 'projPrManuscript']) {
    const sel = document.getElementById(id);
    if (!sel) continue;
    const prev = sel.value;
    if (!pool.length) {
      sel.innerHTML = '<option value="">No papers in project</option>';
      continue;
    }
    sel.innerHTML = pool.map(r => `<option value="${_projEscAttr(r.key)}">${esc(labelFor(r))}</option>`).join('');
    if ([...sel.options].some(o => o.value === prev)) sel.value = prev;
  }
}

async function exportCurrentProjectBibtex() {
  if (!_projState.collectionKey) return;
  const name = (_projState.project && _projState.project.name) || 'project';
  try {
    const fname = await _downloadLibraryExport(
      { collection_key: _projState.collectionKey, include_subcollections: true, format: 'bibtex' },
      _projSlug(name) + '.bib'
    );
    showToast(`Exported "${name}" to ${fname}`, 'ok');
  } catch (e) {
    showToast('Project BibTeX export failed: ' + e.message, 'err');
  }
}

function _projUiIdsFor(artifactType) {
  if (artifactType === 'related_work') {
    return { verSel: 'projRwVersionSelect', delBtn: 'projRwDeleteBtn', out: 'projRwOutput', msg: 'projRwMsg' };
  }
  if (artifactType === 'citation_check') {
    return { verSel: 'projCcVersionSelect', delBtn: 'projCcDeleteBtn', out: 'projCcOutput', msg: 'projCcMsg' };
  }
  return { verSel: 'projPrVersionSelect', delBtn: 'projPrDeleteBtn', out: 'projPrOutput', msg: 'projPrMsg' };
}

function _applyArtifactVersionControls(artifactType, state) {
  const ids = _projUiIdsFor(artifactType);
  const sel = document.getElementById(ids.verSel);
  const del = document.getElementById(ids.delBtn);
  const versions = (state && state.versions) || [];
  const activeVer = state && state.artifact ? Number(state.artifact.version) : 0;
  if (sel) {
    if (versions.length) {
      sel.style.display = 'inline-block';
      sel.innerHTML = versions.map(v =>
        `<option value="${v.version}" ${Number(v.version) === activeVer ? 'selected' : ''}>v${v.version}${v.created_at ? ' · ' + esc(formatLocalTimestamp(v.created_at)) : ''}</option>`
      ).join('');
    } else {
      sel.style.display = 'none';
      sel.innerHTML = '';
    }
  }
  if (del) {
    del.style.display = versions.length ? 'inline-block' : 'none';
    del.textContent = activeVer ? `Delete v${activeVer}` : 'Delete';
  }
}

async function _loadProjectArtifact(artifactType, version = null) {
  if (!_projState.collectionKey) return;
  let url = '/projects/' + encodeURIComponent(_projState.collectionKey) + '/artifacts/' + encodeURIComponent(artifactType);
  if (version !== null && version !== undefined && String(version) !== '') {
    url += '?version=' + encodeURIComponent(version);
  }
  const x = await api(url);
  _projState.artifacts[artifactType] = {
    found: !!x.found,
    artifact: x.artifact || null,
    latex: x.latex || '',
    versions: x.versions || [],
    version_count: Number(x.version_count || 0),
  };
  _applyArtifactVersionControls(artifactType, _projState.artifacts[artifactType]);
  _renderProjectArtifact(artifactType);
}

async function switchProjectArtifactVersion(artifactType, version) {
  if (!version) return;
  try {
    await _loadProjectArtifact(artifactType, Number(version));
  } catch (e) {
    showToast('Could not load artifact version: ' + e.message, 'err');
  }
}

async function deleteCurrentProjectArtifactVersion(artifactType) {
  const st = _projState.artifacts[artifactType];
  if (!_projState.collectionKey || !st || !st.artifact) return;
  const ver = Number(st.artifact.version);
  if (!confirm(`Delete version v${ver}?`)) return;
  try {
    const x = await api(
      `/projects/${encodeURIComponent(_projState.collectionKey)}/artifacts/${encodeURIComponent(artifactType)}/${encodeURIComponent(ver)}`,
      { method: 'DELETE' }
    );
    _projState.artifacts[artifactType] = {
      found: !!x.artifact,
      artifact: x.artifact || null,
      latex: x.latex || '',
      versions: x.versions || [],
      version_count: Number(x.remaining_count || 0),
    };
    _applyArtifactVersionControls(artifactType, _projState.artifacts[artifactType]);
    _renderProjectArtifact(artifactType);
    showToast(x.message || `Deleted v${ver}`, 'ok');
  } catch (e) {
    showToast('Could not delete version: ' + e.message, 'err');
  }
}

function _renderProjectArtifact(artifactType) {
  const ids = _projUiIdsFor(artifactType);
  const el = document.getElementById(ids.out);
  if (!el) return;
  const st = _projState.artifacts[artifactType];
  if (!st || !st.found || !st.artifact) {
    if (artifactType === 'related_work') {
      el.innerHTML = '<div class="muted">No Related Work skeleton generated yet. Click <b>Generate / Regenerate</b> to synthesize one from project Research Cards.</div>';
    } else if (artifactType === 'citation_check') {
      el.innerHTML = '<div class="muted">No Claim &amp; Citation Check run yet. Select a manuscript and click <b>Run Citation Check</b>.</div>';
    } else {
      el.innerHTML = '<div class="muted">No Mock Peer Review generated yet. Select a manuscript and click <b>Run Mock Peer Review</b>.</div>';
    }
    return;
  }
  const art = st.artifact;
  const c = art.content || {};
  const metaLine = `<div class="muted" style="margin-bottom:8px">v${art.version}/${st.version_count || 1}${art.model ? ' · ' + esc(art.model) : ''}${art.created_at ? ' · ' + esc(formatLocalTimestamp(art.created_at)) : ''}</div>`;

  if (artifactType === 'related_work') {
    const strippedNote = (c.stripped_citations && c.stripped_citations.length)
      ? `<div class="warn" style="font-size:12px;margin-bottom:8px">Filtered ${c.stripped_citations.length} unverified citation key(s): ${esc(c.stripped_citations.join(', '))}</div>`
      : '';
    const themes = (c.themes || []).map(t => `<div class="projectThemeCard">
      <h4>${esc(t.heading || 'Theme')}</h4>
      ${t.summary ? `<div class="muted" style="margin-bottom:5px">${_projRenderCitedText(t.summary)}</div>` : ''}
      ${t.narrative ? `<div>${_projRenderCitedText(t.narrative)}</div>` : ''}
      ${t.contrast_with_project ? `<div class="projectContrast"><b>Contrast with project:</b> ${_projRenderCitedText(t.contrast_with_project)}</div>` : ''}
    </div>`).join('');
    const pos = c.positioning_paragraph
      ? `<div class="projectThemeCard"><h4>Positioning</h4><div>${_projRenderCitedText(c.positioning_paragraph)}</div></div>`
      : '';
    const refs = (c.used_keys || []).map(k => `<li>${_projRenderBibKeyBadge(k)} ${esc((_projRosterByBibKey().get(k) || {}).title || k)}</li>`).join('');
    el.innerHTML = metaLine + strippedNote
      + (c.overview ? `<div class="cmpOverview">${_projRenderCitedText(c.overview)}</div>` : '')
      + themes + pos
      + (refs ? `<div style="margin-top:8px"><b>Cited Project References (${(c.used_keys || []).length})</b><ul class="rcBulletList">${refs}</ul></div>` : '');
    return;
  }

  if (artifactType === 'citation_check') {
    const unsup = (c.unsupported_claims || []).map(r => `<div class="projectFindingCard">
      <div><b>Claim:</b> "${esc(r.claim_excerpt || '')}"</div>
      ${r.issue ? `<div class="muted" style="margin-top:3px"><b>Issue:</b> ${_projRenderCitedText(r.issue)}</div>` : ''}
      ${(r.suggested_keys || []).length ? `<div style="margin-top:3px"><b>Suggested refs:</b> ${r.suggested_keys.map(_projRenderBibKeyBadge).join(' ')}</div>` : ''}
      ${r.recommendation ? `<div style="margin-top:3px"><b>Fix:</b> ${_projRenderCitedText(r.recommendation)}</div>` : ''}
    </div>`).join('') || '<div class="muted">None flagged.</div>';

    const miss = (c.missing_project_citations || []).map(r => `<div class="projectFindingCard">
      <div>${_projRenderBibKeyBadge(r.bibtex_key)} <b>${esc(r.title || r.bibtex_key)}</b> ${r.role ? `<span class="roadmapBadge subtle">${esc(r.role)}</span>` : ''}</div>
      ${r.reason ? `<div class="muted" style="margin-top:3px">${_projRenderCitedText(r.reason)}</div>` : ''}
      ${r.where_to_cite ? `<div style="margin-top:3px"><b>Where to cite:</b> ${esc(r.where_to_cite)}</div>` : ''}
    </div>`).join('') || '<div class="muted">None flagged.</div>';

    const disc = (c.potential_discrepancies || []).map(r => {
      const sev = ['high', 'medium', 'low'].includes(String(r.severity || '').toLowerCase()) ? String(r.severity).toLowerCase() : 'medium';
      return `<div class="projectFindingCard sev-${sev}">
        <div><span class="roadmapBadge">${esc(sev.toUpperCase())}</span> vs ${_projRenderBibKeyBadge(r.project_key)}</div>
        <div style="margin-top:3px"><b>Manuscript:</b> ${esc(r.manuscript_claim || '')}</div>
        ${r.source_evidence ? `<div class="muted" style="margin-top:3px"><b>Reference evidence:</b> ${_projRenderCitedText(r.source_evidence)}</div>` : ''}
        ${r.explanation ? `<div style="margin-top:3px">${_projRenderCitedText(r.explanation)}</div>` : ''}
      </div>`;
    }).join('') || '<div class="muted">None flagged.</div>';

    el.innerHTML = metaLine
      + (c.summary ? `<div class="cmpOverview">${_projRenderCitedText(c.summary)}</div>` : '')
      + `<h4 class="projectSectionHead">Unsupported / Under-cited Claims (${(c.unsupported_claims || []).length})</h4>${unsup}`
      + `<h4 class="projectSectionHead">Missing Relevant Project Citations (${(c.missing_project_citations || []).length})</h4>${miss}`
      + `<h4 class="projectSectionHead">Potential Discrepancies / Conflicts (${(c.potential_discrepancies || []).length})</h4>${disc}`;
    return;
  }

  // peer_review
  const verdict = c.readiness_verdict || {};
  const modeLbl = c.mode === 'strict' ? 'Strict Top-Venue' : 'Constructive Pre-Submission';
  const mw = c.major_weaknesses || {};
  const mwBlock = [
    ['Novelty & Positioning', mw.novelty_positioning || []],
    ['Methodology & Rigor', mw.methodology_rigor || []],
    ['Experiments, Ablations & Missing Baselines', mw.experiments_baselines || []],
    ['Limitations & Reproducibility', mw.limitations_reproducibility || []],
  ].map(([label, items]) => `<div class="projectFindingCard"><b>${esc(label)}</b>${items.length ? `<ul class="rcBulletList">${items.map(it => `<li>${_projRenderCitedText(it)}</li>`).join('')}</ul>` : '<div class="muted" style="margin-top:3px">No major issues noted.</div>'}</div>`).join('');

  const strengthsHtml = (c.strengths || []).length
    ? `<ul class="rcBulletList">${c.strengths.map(s => `<li>${_projRenderCitedText(s)}</li>`).join('')}</ul>`
    : '<div class="muted">None listed.</div>';
  const minorHtml = (c.minor_issues || []).length
    ? `<ul class="rcBulletList">${c.minor_issues.map(m => `<li>${_projRenderCitedText(m)}</li>`).join('')}</ul>`
    : '<div class="muted">None listed.</div>';
  const chkHtml = (c.revision_checklist || []).length
    ? (c.revision_checklist || []).map(ch => `<div class="projectChecklistRow"><span class="roadmapBadge">${esc(String(ch.priority || 'medium').toUpperCase())}</span>${ch.target_section ? ` <span class="muted">(${esc(ch.target_section)})</span>` : ''} ${_projRenderCitedText(ch.item || '')}</div>`).join('')
    : '<div class="muted">None listed.</div>';
  const pc = c.prior_review_comparison;
  const priorHtml = pc
    ? `<h4 class="projectSectionHead">Comparison Against Prior Review</h4><div class="projectFindingCard">${pc.summary ? `<div>${_projRenderCitedText(pc.summary)}</div>` : ''}${(pc.addressed || []).length ? `<div style="margin-top:6px"><b class="ok">Addressed</b><ul class="rcBulletList">${pc.addressed.map(a => `<li>${_projRenderCitedText(a)}</li>`).join('')}</ul></div>` : ''}${(pc.still_open || []).length ? `<div style="margin-top:6px"><b class="warn">Still Open</b><ul class="rcBulletList">${pc.still_open.map(o => `<li>${_projRenderCitedText(o)}</li>`).join('')}</ul></div>` : ''}</div>`
    : '';

  el.innerHTML = metaLine
    + `<div class="projectVerdictBox"><div><b>${esc(modeLbl)}</b> · Readiness Verdict: <span class="roadmapBadge">${esc(verdict.rating || 'Needs Revision')}</span></div>${verdict.rationale ? `<div style="margin-top:4px">${_projRenderCitedText(verdict.rationale)}</div>` : ''}</div>`
    + (c.summary ? `<div class="cmpOverview">${_projRenderCitedText(c.summary)}</div>` : '')
    + `<h4 class="projectSectionHead">Strengths</h4>${strengthsHtml}`
    + `<h4 class="projectSectionHead">Major Weaknesses</h4>${mwBlock}`
    + `<h4 class="projectSectionHead">Minor Issues &amp; Clarity</h4>${minorHtml}`
    + `<h4 class="projectSectionHead">Actionable Revision Checklist</h4>${chkHtml}`
    + priorHtml;
}

async function generateProjectRelatedWork() {
  if (!_projState.collectionKey) return;
  const btn = document.getElementById('projRwBtn');
  const old = btn ? btn.textContent : 'Generate / Regenerate';
  const focus = ((document.getElementById('projRwFocus') || {}).value || '').trim();
  if (btn) { btn.disabled = true; btn.textContent = 'Generating…'; }
  _projSetMsg('projRwMsg', 'Synthesizing Related Work from project Research Cards…', 'muted');
  try {
    const x = await api('/projects/' + encodeURIComponent(_projState.collectionKey) + '/related-work', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ focus }),
    });
    _projState.artifacts.related_work = {
      found: true,
      artifact: x.artifact,
      latex: x.latex || '',
      versions: x.versions || [],
      version_count: Number(x.version_count || 1),
    };
    _applyArtifactVersionControls('related_work', _projState.artifacts.related_work);
    _renderProjectArtifact('related_work');
    _projSetMsg('projRwMsg', '', 'muted');
    showToast(`Generated Related Work v${x.artifact.version}`, 'ok');
    if (typeof refreshStatus === 'function') refreshStatus();
  } catch (e) {
    _projSetMsg('projRwMsg', 'Error: ' + e.message, 'err');
    showToast('Related Work failed: ' + e.message, 'err');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = old; }
  }
}

async function runProjectCitationCheck() {
  if (!_projState.collectionKey) return;
  const msKey = (document.getElementById('projCcManuscript') || {}).value || '';
  if (!msKey) { showToast('Select a manuscript first.', 'warn'); return; }
  const btn = document.getElementById('projCcBtn');
  const old = btn ? btn.textContent : 'Run Citation Check';
  if (btn) { btn.disabled = true; btn.textContent = 'Checking…'; }
  _projSetMsg('projCcMsg', 'Cross-checking manuscript against project references…', 'muted');
  try {
    const x = await api('/projects/' + encodeURIComponent(_projState.collectionKey) + '/citation-check', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ manuscript_key: msKey }),
    });
    _projState.artifacts.citation_check = {
      found: true,
      artifact: x.artifact,
      versions: x.versions || [],
      version_count: Number(x.version_count || 1),
    };
    _applyArtifactVersionControls('citation_check', _projState.artifacts.citation_check);
    _renderProjectArtifact('citation_check');
    _projSetMsg('projCcMsg', x.text_source === 'abstract_fallback' ? 'Used abstract/card fallback (no PDF text).' : '', 'muted');
    showToast(`Citation Check v${x.artifact.version} complete`, 'ok');
    if (typeof refreshStatus === 'function') refreshStatus();
  } catch (e) {
    _projSetMsg('projCcMsg', 'Error: ' + e.message, 'err');
    showToast('Citation Check failed: ' + e.message, 'err');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = old; }
  }
}

async function runProjectPeerReview() {
  if (!_projState.collectionKey) return;
  const msKey = (document.getElementById('projPrManuscript') || {}).value || '';
  if (!msKey) { showToast('Select a manuscript first.', 'warn'); return; }
  const mode = (document.getElementById('projPrMode') || {}).value || 'constructive';
  const comparePrior = !!(document.getElementById('projPrComparePrior') || {}).checked;
  const btn = document.getElementById('projPrBtn');
  const old = btn ? btn.textContent : 'Run Mock Peer Review';
  if (btn) { btn.disabled = true; btn.textContent = 'Reviewing…'; }
  _projSetMsg('projPrMsg', 'Generating domain-aware mock peer review…', 'muted');
  try {
    const x = await api('/projects/' + encodeURIComponent(_projState.collectionKey) + '/peer-review', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ manuscript_key: msKey, mode, compare_prior: comparePrior }),
    });
    _projState.artifacts.peer_review = {
      found: true,
      artifact: x.artifact,
      versions: x.versions || [],
      version_count: Number(x.version_count || 1),
    };
    _applyArtifactVersionControls('peer_review', _projState.artifacts.peer_review);
    _renderProjectArtifact('peer_review');
    _projSetMsg('projPrMsg', x.text_source === 'abstract_fallback' ? 'Used abstract/card fallback (no PDF text).' : '', 'muted');
    showToast(`Mock Peer Review v${x.artifact.version} complete`, 'ok');
    if (typeof refreshStatus === 'function') refreshStatus();
  } catch (e) {
    _projSetMsg('projPrMsg', 'Error: ' + e.message, 'err');
    showToast('Mock Peer Review failed: ' + e.message, 'err');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = old; }
  }
}

async function copyProjectRelatedWork(fmt) {
  const st = _projState.artifacts.related_work;
  if (!st || !st.artifact) { showToast('Generate Related Work first.', 'warn'); return; }
  const text = fmt === 'tex' ? (st.latex || '') : (st.artifact.markdown || '');
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    showToast(fmt === 'tex' ? 'LaTeX copied to clipboard' : 'Markdown copied to clipboard', 'ok');
  } catch (_) {
    window.prompt(fmt === 'tex' ? 'Copy LaTeX:' : 'Copy Markdown:', text);
    showToast('Ready to copy', 'info');
  }
}

function exportProjectRelatedWork(fmt) {
  const st = _projState.artifacts.related_work;
  if (!st || !st.artifact) { showToast('Generate Related Work first.', 'warn'); return; }
  const slug = _projSlug((_projState.project && _projState.project.name) || 'project');
  if (fmt === 'tex') {
    _projDownload(`${slug}_related_work_v${st.artifact.version}.tex`, st.latex || '', 'application/x-tex;charset=utf-8');
    showToast('Exported Related Work .tex', 'ok');
  } else {
    _projDownload(`${slug}_related_work_v${st.artifact.version}.md`, st.artifact.markdown || '', 'text/markdown;charset=utf-8');
    showToast('Exported Related Work .md', 'ok');
  }
}

function exportProjectArtifactMarkdown(artifactType) {
  const st = _projState.artifacts[artifactType];
  if (!st || !st.artifact || !st.artifact.markdown) { showToast('No saved output to export yet.', 'warn'); return; }
  const slug = _projSlug((_projState.project && _projState.project.name) || 'project');
  _projDownload(`${slug}_${artifactType}_v${st.artifact.version}.md`, st.artifact.markdown, 'text/markdown;charset=utf-8');
  showToast(`Exported ${artifactType} .md`, 'ok');
}

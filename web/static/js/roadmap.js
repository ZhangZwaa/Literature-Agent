/* Research Synthesis Workspace: Tech Evolution Roadmap, Research Gaps, and Missing Milestones. */
let currentRoadmapId = null;
let currentRoadmapData = null;
let currentRoadmapView = 'graph';
let roadmapHistoryCache = [];
let roadmapRequestSeq = 0;
let showAllMilestones = false;
let _roadmapRenameCancelTimer = null;

function _roadmapEscAttr(s) {
  return esc(String(s || '')).replaceAll("'", '&#39;');
}

function _roadmapEvidenceLabel(ev) {
  if (ev === 'research_card') return 'Research Card';
  if (ev === 'abstract') return 'Abstract';
  return 'Metadata only';
}

function _roadmapDownload(filename, content, mime) {
  const blob = new Blob([content], { type: mime });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 500);
}

function _roadmapSlug(title) {
  return String(title || 'research_roadmap').replace(/[^a-z0-9_-]+/gi, '_').replace(/^_+|_+$/g, '') || 'research_roadmap';
}

function _roadmapRenderFolderPicker() {
  const rows = (typeof collectionRows !== 'undefined' ? collectionRows : [])
    .filter(r => r && r.key && r.key !== '__unfiled__' && !/^00_/.test(String(r.path || '')));
  if (!rows.length) return '';
  const opts = rows.map(r => `<option value="${esc(r.key)}">${esc(r.path)}</option>`).join('');
  return `<div class="roadmapPickerRow"><span class="muted">Generate from folder:</span><select id="roadmapFolderPicker">${opts}</select><button type="button" class="smallbtn" onclick="generateRoadmapFromPicker()">Generate Roadmap</button></div>`;
}

function _roadmapRoleLabel(role) {
  const r = String(role || 'method').toLowerCase();
  const labels = {
    foundational: 'Foundational',
    method: 'Method',
    benchmark: 'Benchmark',
    application: 'Application',
    survey: 'Survey',
  };
  return labels[r] || 'Method';
}

async function refreshRoadmapHistoryCount() {
  try {
    const x = await api('/library/roadmaps');
    roadmapHistoryCache = x.roadmaps || [];
    const el = document.getElementById('roadmapHistoryCount');
    if (el) el.textContent = '(' + roadmapHistoryCache.length + ')';
    if (typeof updateAnalysesCount === 'function') updateAnalysesCount();
  } catch (e) {}
}

function _renderRoadmapHistoryPanel() {
  const el = document.getElementById('roadmapHistory');
  if (!el) return;
  if (!currentRoadmapData || !Array.isArray(currentRoadmapData.versions) || !currentRoadmapData.versions.length) {
    el.innerHTML = '<span class="muted">No saved versions for this roadmap.</span>';
    return;
  }
  const activeVer = Number(currentRoadmapData.version || 1);
  const rowsHtml = currentRoadmapData.versions.slice().reverse().map(v => {
    const vn = Number(v.version || 1);
    const cls = vn === activeVer ? 'analysisVersionRow active' : 'analysisVersionRow';
    const meta = [v.created_at ? formatLocalTimestamp(v.created_at) : '', v.model || '', v.provider || ''].filter(Boolean).join(' · ');
    return `<div class="${cls}">
      <div class="analysisVersionMain" onclick="switchRoadmapVersion(${vn})">
        <b>v${vn}</b>${vn === activeVer ? ' <span class="roadmapBadge">Viewing</span>' : ''}<br>
        <span class="muted">${esc(meta || 'Saved version')}</span>
      </div>
      <button type="button" class="dangerbtn smallbtn" onclick="deleteRoadmapVersion(${vn},event)">Delete</button>
    </div>`;
  }).join('');
  el.innerHTML = `<div class="muted" style="padding:4px 6px">Versions of this roadmap (saved analyses are in Library → Analyses):</div>` + rowsHtml;
}

async function openRoadmapHistoryFromLibrary() {
  if (typeof openAnalysesModal === 'function') {
    await openAnalysesModal('roadmaps');
  }
}

async function toggleRoadmapHistory() {
  if (!currentRoadmapId) return;
  const hist = document.getElementById('roadmapHistory');
  if (!hist) return;
  const open = hist.style.display === 'none';
  hist.style.display = open ? 'block' : 'none';
  if (open) _renderRoadmapHistoryPanel();
}

function startRoadmapRename() {
  if (!currentRoadmapId) return;
  if (_roadmapRenameCancelTimer) { clearTimeout(_roadmapRenameCancelTimer); _roadmapRenameCancelTimer = null; }
  const titleEl = document.getElementById('roadmapTitle');
  const btn = document.getElementById('roadmapRenameBtn');
  const form = document.getElementById('roadmapRenameForm');
  const inp = document.getElementById('roadmapRenameInput');
  if (!form || !inp || !titleEl) return;
  titleEl.style.display = 'none';
  if (btn) btn.style.display = 'none';
  form.style.display = 'flex';
  inp.value = (currentRoadmapData && currentRoadmapData.title) || titleEl.textContent || '';
  setTimeout(() => { inp.focus(); inp.select(); }, 0);
}

function cancelRoadmapRename() {
  if (_roadmapRenameCancelTimer) { clearTimeout(_roadmapRenameCancelTimer); _roadmapRenameCancelTimer = null; }
  const titleEl = document.getElementById('roadmapTitle');
  const btn = document.getElementById('roadmapRenameBtn');
  const form = document.getElementById('roadmapRenameForm');
  if (form) form.style.display = 'none';
  if (titleEl) titleEl.style.display = '';
  if (btn) btn.style.display = '';
}

function cancelRoadmapRenameLater() {
  if (_roadmapRenameCancelTimer) clearTimeout(_roadmapRenameCancelTimer);
  _roadmapRenameCancelTimer = setTimeout(() => cancelRoadmapRename(), 180);
}

function roadmapRenameKey(e) {
  if (e.key === 'Enter') { e.preventDefault(); commitRoadmapRename(); }
  else if (e.key === 'Escape') { e.stopPropagation(); cancelRoadmapRename(); }
}

async function commitRoadmapRename() {
  if (!currentRoadmapId) return;
  const inp = document.getElementById('roadmapRenameInput');
  const next = (inp ? inp.value : '').trim();
  if (!next) { showToast('Enter a roadmap title', 'warn'); return; }
  try {
    await api('/library/roadmap/' + encodeURIComponent(currentRoadmapId), {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: next }),
    });
    if (currentRoadmapData) {
      currentRoadmapData.title = next;
      if (currentRoadmapData.result) currentRoadmapData.result.title = next;
    }
    document.getElementById('roadmapTitle').textContent = next;
    cancelRoadmapRename();
    await refreshRoadmapHistoryCount();
    if (typeof _renderAnalysesModalBody === 'function') _renderAnalysesModalBody();
    showToast('Roadmap renamed', 'ok');
  } catch (e) {
    showToast('Rename failed: ' + e.message, 'err');
  }
}

function closeRoadmap() {
  roadmapRequestSeq++;
  cancelRoadmapRename();
  const panel = document.getElementById('roadmapPanel');
  if (panel) panel.style.display = 'none';
}

function setRoadmapView(view) {
  currentRoadmapView = (view === 'timeline') ? 'timeline' : 'graph';
  const gw = document.getElementById('roadmapGraphWrap');
  const tw = document.getElementById('roadmapTimelineWrap');
  const gb = document.getElementById('roadmapViewGraphBtn');
  const tb = document.getElementById('roadmapViewTimelineBtn');
  if (gw) gw.style.display = currentRoadmapView === 'graph' ? 'block' : 'none';
  if (tw) tw.style.display = currentRoadmapView === 'timeline' ? 'block' : 'none';
  if (gb) gb.className = currentRoadmapView === 'graph' ? 'smallbtn' : 'secondary smallbtn';
  if (tb) tb.className = currentRoadmapView === 'timeline' ? 'smallbtn' : 'secondary smallbtn';
}

function _roadmapCitationLinks(indices, byIdx) {
  const arr = Array.isArray(indices) ? indices : [];
  if (!arr.length) return '';
  return arr.map(n => {
    const src = byIdx.get(Number(n));
    if (!src || !src.key) return `<span class="roadmapCite">[${esc(n)}]</span>`;
    return `<a class="roadmapCite" onclick="selectItem('${_roadmapEscAttr(src.key)}');document.getElementById('workspace').scrollIntoView({behavior:'smooth'})" title="${_roadmapEscAttr(src.title)}">[${esc(n)}]</a>`;
  }).join(' ');
}

function _buildGapSearchQuery(gap) {
  const title = String((gap && gap.title) || '').trim();
  const dir = String((gap && (gap.suggested_direction || gap.future_direction)) || '').trim();
  const shortDir = dir.split(/[.!?;]/)[0].trim();
  let q = shortDir ? `${title} ${shortDir}`.trim() : title;
  if (q.length > 140) q = q.slice(0, 140).replace(/\s+\S*$/, '').trim();
  return q;
}

function gapFindInLibrary(idx) {
  const gaps = (currentRoadmapData && currentRoadmapData.result && currentRoadmapData.result.research_gaps) || [];
  const g = gaps[idx];
  if (!g) return;
  const q = _buildGapSearchQuery(g);
  if (!q) return;
  const modeEl = document.getElementById('knowledgeMode');
  const qEl = document.getElementById('knowledgeQuestion');
  if (modeEl) modeEl.value = 'find';
  if (qEl) {
    qEl.value = q;
    qEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }
  if (typeof askKnowledge === 'function') askKnowledge();
}

function gapSearchPapers(idx) {
  const gaps = (currentRoadmapData && currentRoadmapData.result && currentRoadmapData.result.research_gaps) || [];
  const g = gaps[idx];
  if (!g) return;
  const q = _buildGapSearchQuery(g);
  if (!q) return;
  const wEl = document.getElementById('watchText');
  const wp = document.getElementById('watchAgentPanel');
  if (wEl) wEl.value = q;
  if (wp) wp.scrollIntoView({ behavior: 'smooth', block: 'start' });
  if (typeof previewQuickSearch === 'function') previewQuickSearch();
}

function _renderRoadmapOutliers(outliers) {
  const wrap = document.getElementById('roadmapOutliersWrap');
  if (!wrap) return;
  const rows = Array.isArray(outliers) ? outliers : [];
  if (!rows.length) {
    wrap.style.display = 'none';
    wrap.innerHTML = '';
    return;
  }
  wrap.style.display = 'block';
  wrap.innerHTML = `<div class="roadmapOutliersBox">
    <div class="roadmapOutlierHead">
      <b>Outliers / Weakly Related (${rows.length})</b>
      <button type="button" class="secondary smallbtn" onclick="excludeOutliersAndRegenerate()">Exclude &amp; Regenerate</button>
    </div>`
    + rows.map(o => {
      const pk = o.key || '';
      const tHtml = pk
        ? `<a onclick="selectItem('${_roadmapEscAttr(pk)}');document.getElementById('workspace').scrollIntoView({behavior:'smooth'})">[${esc(o.paper_index || '')}] ${esc(o.title || pk)}</a>`
        : `[${esc(o.paper_index || '')}] ${esc(o.title || '')}`;
      return `<div class="roadmapOutlierRow">${tHtml}${o.year ? ` <span class="muted">(${esc(o.year)})</span>` : ''} — <span class="muted">${esc(o.reason || 'Weak overlap')}</span></div>`;
    }).join('')
    + `</div>`;
}

async function excludeOutliersAndRegenerate() {
  if (!currentRoadmapData) return;
  const outliers = (currentRoadmapData.result && currentRoadmapData.result.outliers) || [];
  const dropSet = new Set(outliers.map(o => String(o.key || '')).filter(Boolean));
  if (!dropSet.size) return;
  const kept = (currentRoadmapData.paper_keys || []).filter(k => !dropSet.has(String(k)));
  if (kept.length < 3) {
    showToast('At least 3 papers are required after excluding outliers.', 'warn');
    return;
  }
  await _runRoadmapCreate({
    item_keys: kept,
    title: currentRoadmapData.title || '',
    force: true,
  });
}

function _normMilestoneTitle(t) {
  return String(t || '')
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[\(\[]\s*(?:reprint|reprinted|revised|extended|second edition|2nd ed\.?|communications of the acm|cacm|(?:19|20)\d{2})\s*[\)\]]\s*$/ig, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
}

function _dedupeMilestonesClient(rows) {
  const byTitle = new Map();
  for (const r of (rows || [])) {
    if (!r) continue;
    const nt = _normMilestoneTitle(r.title) || String(r.doi || r.external_id || '');
    if (!nt) continue;
    if (!byTitle.has(nt)) {
      byTitle.set(nt, Object.assign({}, r));
    } else {
      const prev = byTitle.get(nt);
      const pC = Number(prev.cited_by_count || 0), rC = Number(r.cited_by_count || 0);
      const winner = rC > pC ? Object.assign({}, r) : prev;
      winner.cited_by_count = Math.max(pC, rC);
      winner.overlap_count = Math.max(Number(prev.overlap_count || 0), Number(r.overlap_count || 0));
      winner.co_citation_ratio = Math.max(Number(prev.co_citation_ratio || 0), Number(r.co_citation_ratio || 0));
      byTitle.set(nt, winner);
    }
  }
  return [...byTitle.values()].sort((a, b) =>
    (Number(b.co_citation_ratio || 0) - Number(a.co_citation_ratio || 0)) ||
    (Number(b.overlap_count || 0) - Number(a.overlap_count || 0)) ||
    (Number(b.cited_by_count || 0) - Number(a.cited_by_count || 0))
  );
}

function toggleShowAllMilestones() {
  showAllMilestones = !showAllMilestones;
  _renderRoadmapMilestones((currentRoadmapData && currentRoadmapData.milestones) || []);
}

function _renderRoadmapPayload(data) {
  currentRoadmapId = data.id || null;
  currentRoadmapData = data;
  cancelRoadmapRename();
  const res = data.result || {};
  const sources = data.sources || [];
  const milestones = _dedupeMilestonesClient(data.milestones || []);
  currentRoadmapData.milestones = milestones;
  const byIdx = new Map(sources.map(s => [Number(s.index), s]));
  const byTrack = new Map((res.tracks || []).map(t => [String(t.id), t.name || t.label || String(t.id)]));

  document.getElementById('roadmapTitle').textContent = data.title || res.title || 'Research Roadmap';
  const metaParts = [
    `${sources.length} papers`,
    data.cached ? 'saved result' : 'newly generated',
    `v${data.version || 1}/${data.version_count || 1}`,
  ];
  if (data.model) metaParts.push(data.model);
  document.getElementById('roadmapMeta').textContent = metaParts.join(' · ');

  const verSel = document.getElementById('roadmapVersionSelect');
  const versions = data.versions || [];
  if (verSel) {
    if (versions.length > 1) {
      verSel.style.display = 'inline-block';
      verSel.innerHTML = versions.map(v => `<option value="${v.version}" ${Number(v.version) === Number(data.version) ? 'selected' : ''}>v${v.version}${v.created_at ? ' · ' + esc(formatLocalTimestamp(v.created_at)) : ''}</option>`).join('');
    } else {
      verSel.style.display = 'none';
      verSel.innerHTML = '';
    }
  }

  const cohEl = document.getElementById('roadmapCohesionBanner');
  if (cohEl) {
    const coh = String(res.cohesion || 'high').toLowerCase();
    const note = String(res.cohesion_note || '').trim();
    if ((coh === 'mixed' || coh === 'low') || note) {
      cohEl.style.display = 'block';
      cohEl.innerHTML = `<b>Cohesion (${esc(coh)}):</b> ${esc(note || 'Some papers show weak methodological overlap; unverified links were omitted.')}`;
    } else {
      cohEl.style.display = 'none';
      cohEl.innerHTML = '';
    }
  }

  // Graph view (SVG comes XML-escaped from server; sticky left rail keeps track names visible while scrolling).
  const gw = document.getElementById('roadmapGraphWrap');
  if (gw) {
    const summaryText = res.summary || res.overview || '';
    const overviewHtml = summaryText ? `<div class="roadmapOverview">${renderRoadmapText(summaryText)}</div>` : '';
    const linksNote = (res.links || []).length ? '' : ' No direct lineage edges met the strict evidence threshold (disconnected nodes are valid).';
    gw.innerHTML = overviewHtml
      + `<div class="roadmapSvgViewport"><div id="roadmapStickyRail" class="roadmapStickyRail"></div><div class="roadmapSvgBox">${data.svg || '<div class="muted" style="padding:12px">No SVG diagram available.</div>'}</div></div>`
      + `<div class="muted" style="margin-top:6px">Hover any node to highlight its lineage chain. Click a node to open it in Paper View. Scroll horizontally for wide timelines.${linksNote}</div>`;
    _buildRoadmapStickyRail();
  }

  // Timeline view (chronological cards).
  const tw = document.getElementById('roadmapTimelineWrap');
  if (tw) {
    const nodes = (res.nodes || []).slice().sort((a, b) => (Number(a.year) || 9999) - (Number(b.year) || 9999));
    tw.innerHTML = nodes.length
      ? nodes.map(n => {
          const src = byIdx.get(Number(n.paper_index)) || {};
          const pk = n.key || n.paper_key || src.key || '';
          const trackLabel = byTrack.get(String(n.track_id || '')) || '';
          const role = String(n.role || 'method').toLowerCase();
          const roleLabel = _roadmapRoleLabel(role);
          const titleHtml = pk
            ? `<a onclick="selectItem('${_roadmapEscAttr(pk)}');document.getElementById('workspace').scrollIntoView({behavior:'smooth'})">${esc(n.short_label || src.title || 'Paper')}</a>`
            : esc(n.short_label || src.title || 'Paper');
          return `<div class="roadmapTimelineCard">
            <div class="roadmapTimelineHead">
              <span class="roadmapYearBadge">${esc(n.year || src.year || '?')}</span>
              ${trackLabel ? `<span class="roadmapBadge">${esc(trackLabel)}</span>` : ''}
              <span class="roadmapRoleTag role-${esc(role)}">${esc(roleLabel)}</span>
              <b>${titleHtml}</b>
            </div>
            <div class="roadmapTimelineGrid">
              ${n.bottleneck_addressed ? `<div><span class="muted">Bottleneck addressed:</span> ${renderRoadmapText(n.bottleneck_addressed)}</div>` : ''}
              ${n.methodological_leap ? `<div><span class="muted">Methodological leap:</span> ${renderRoadmapText(n.methodological_leap)}</div>` : ''}
              ${n.key_result ? `<div><span class="muted">Key result:</span> ${renderRoadmapText(n.key_result)}</div>` : ''}
              ${n.remaining_limitation ? `<div><span class="muted">Remaining limitation:</span> ${renderRoadmapText(n.remaining_limitation)}</div>` : ''}
            </div>
          </div>`;
        }).join('')
      : '<div class="muted">No evolution nodes available.</div>';
  }
  setRoadmapView(currentRoadmapView);

  // Outliers strip.
  _renderRoadmapOutliers(res.outliers || []);

  // Guided Reading Path.
  _renderRoadmapReadingPath(res.reading_path || [], byIdx);

  // Clustered Research Gaps with "Fill the Gap" actions reusing Knowledge Agent & Watch Agent.
  const gapsWrap = document.getElementById('roadmapGapsWrap');
  if (gapsWrap) {
    const gaps = res.research_gaps || [];
    gapsWrap.innerHTML = `<h3>Clustered Research Gaps (${gaps.length})</h3>` + (
      gaps.length
        ? gaps.map((g, idx) => {
            const nextDir = g.suggested_direction || g.future_direction || '';
            return `<div class="roadmapGapCard">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
              <b>${esc(g.title || 'Research gap')}</b>
              <span class="roadmapBadge">${esc(g.severity || 'medium')}</span>
              <span>${_roadmapCitationLinks(g.paper_indices, byIdx)}</span>
            </div>
            ${g.description ? `<div style="margin-top:4px">${renderRoadmapText(g.description)}</div>` : ''}
            ${nextDir ? `<div class="muted" style="margin-top:4px"><b>Next direction:</b> ${renderRoadmapText(nextDir)}</div>` : ''}
            <div class="roadmapGapActions">
              <button type="button" class="secondary smallbtn" onclick="gapFindInLibrary(${idx})">Find in Library</button>
              <button type="button" class="secondary smallbtn" onclick="gapSearchPapers(${idx})">Search Papers</button>
            </div>
          </div>`;
          }).join('')
        : '<div class="muted">No major recurring unsolved gaps identified across this paper set.</div>'
    );
  }

  // Missing Milestones.
  _renderRoadmapMilestones(milestones);

  // Sources footer.
  const srcWrap = document.getElementById('roadmapSourcesWrap');
  if (srcWrap) {
    srcWrap.innerHTML = '<b>Source Papers</b>' + sources.map(s =>
      `<div class="knowledgeSource">[${s.index}] <a onclick="selectItem('${_roadmapEscAttr(s.key)}');document.getElementById('workspace').scrollIntoView({behavior:'smooth'})">${esc(s.title)}</a> <span class="muted">${esc(s.year || '')} · ${_roadmapEvidenceLabel(s.evidence_level)}${s.has_pdf ? ' · PDF available' : ''}</span></div>`
    ).join('');
  }

  const hist = document.getElementById('roadmapHistory');
  if (hist && hist.style.display === 'block') _renderRoadmapHistoryPanel();
}

function _buildRoadmapStickyRail() {
  const rail = document.getElementById('roadmapStickyRail');
  const svg = document.querySelector('#roadmapGraphWrap .roadmapSvgBox svg');
  if (!rail || !svg) return;
  const lanes = [...svg.querySelectorAll('.rmLane')];
  if (!lanes.length) {
    rail.innerHTML = '';
    return;
  }
  const items = lanes.map((g, idx) => {
    const name = g.getAttribute('data-track-name') || '';
    const y = Number(g.getAttribute('data-track-y') || 0);
    const h = Number(g.getAttribute('data-track-h') || 100);
    const bg = (idx % 2 === 0) ? '#f1f5f9' : '#f8fafc';
    return `<div class="roadmapStickyTrack" style="top:${y}px;height:${h}px;background:${bg}">${esc(name)}</div>`;
  }).join('');
  rail.innerHTML = `<div class="roadmapStickyRailInner">${items}</div>`;
}

function _renderRoadmapReadingPath(tiers, byIdx) {
  const wrap = document.getElementById('roadmapReadingPathWrap');
  if (!wrap) return;
  const list = Array.isArray(tiers) ? tiers.filter(t => t && (t.items || []).length) : [];
  if (!list.length) {
    wrap.innerHTML = '';
    return;
  }
  wrap.innerHTML = `<h3>Guided Reading Path</h3>` + list.map(tier => {
    const rows = (tier.items || []).map(item => {
      const src = byIdx.get(Number(item.paper_index)) || {};
      const pk = item.key || src.key || '';
      const role = String(item.role || 'method').toLowerCase();
      const label = item.title || item.short_label || src.title || 'Paper';
      const titleHtml = pk
        ? `<a onclick="selectItem('${_roadmapEscAttr(pk)}');document.getElementById('workspace').scrollIntoView({behavior:'smooth'})">[${esc(item.paper_index || '')}] ${esc(label)}</a>`
        : `[${esc(item.paper_index || '')}] ${esc(label)}`;
      return `<div class="roadmapReadingRow">
        <div>${titleHtml} ${item.year ? `<span class="muted">(${esc(item.year)})</span>` : ''}<span class="roadmapRoleTag role-${esc(role)}">${esc(_roadmapRoleLabel(role))}</span></div>
        ${item.focus ? `<div class="muted"><b>What to focus on:</b> ${renderRoadmapText(item.focus)}</div>` : ''}
      </div>`;
    }).join('');
    return `<div class="roadmapReadingTier"><div class="roadmapReadingTierTitle">${esc(tier.label || 'Stage')}</div>${rows}</div>`;
  }).join('');
}

function renderRoadmapText(text) {
  let s = mathEsc(String(text || ''));
  return applyInlineEmphasis(s);
}

function _splitMilestonesHighSignal(rows) {
  const list = Array.isArray(rows) ? rows : [];
  if (!list.length) return { core: [], extra: [] };
  const core = [];
  const extra = [];
  for (const r of list) {
    const ov = Number(r.overlap_count || r.co_citation_count || 0);
    const ratio = Number(r.co_citation_ratio || 0);
    if (core.length < 6 && (ratio >= 0.30 || ov >= 3)) core.push(r);
    else extra.push(r);
  }
  if (!core.length) {
    return { core: list.slice(0, 3), extra: list.slice(3) };
  }
  return { core, extra };
}

function _renderRoadmapMilestones(milestones) {
  const wrap = document.getElementById('roadmapMilestonesWrap');
  if (!wrap) return;
  const rows = _dedupeMilestonesClient(milestones);
  if (!rows.length) {
    wrap.innerHTML = `<h3>Missing Milestones</h3><div class="muted">Click "Scan Missing Milestones" to find highly co-cited foundational papers missing from your library.</div>`;
    return;
  }
  const { core, extra } = _splitMilestonesHighSignal(rows);
  const ordered = core.concat(extra);
  if (currentRoadmapData) currentRoadmapData.milestones = ordered;
  const visible = showAllMilestones ? ordered : core;
  const rowHtml = (m, idx) => {
    const ov = Number(m.overlap_count || m.co_citation_count || 0);
    const ratio = Number(m.co_citation_ratio || 0);
    const meta = [
      m.year || '',
      (m.authors || []).slice(0, 3).join(', '),
      m.cited_by_count ? `${m.cited_by_count} citations` : '',
      ov ? `cited by ${ov} roadmap paper(s)${ratio > 0 ? ' (' + Math.round(ratio * 100) + '%)' : ''}` : '',
    ].filter(Boolean).join(' · ');
    const doiLink = m.doi ? ` · <a href="https://doi.org/${encodeURIComponent(m.doi)}" target="_blank" rel="noopener noreferrer">DOI</a>` : '';
    return `<div class="roadmapMilestoneRow">
      <div style="flex:1;min-width:0">
        <div><b>${esc(m.title || 'Untitled')}</b></div>
        <div class="muted">${esc(meta)}${doiLink}</div>
      </div>
      <button type="button" class="secondary smallbtn" id="milestoneAddBtn_${idx}" onclick="addMilestoneToInbox(${idx})">+ Add to Inbox</button>
    </div>`;
  };
  const toggleHtml = extra.length
    ? `<div class="roadmapMoreToggle"><button type="button" class="secondary smallbtn" onclick="toggleShowAllMilestones()">${showAllMilestones ? 'Show fewer' : `Show more (${extra.length})`}</button></div>`
    : '';
  wrap.innerHTML = `<h3>Missing Milestones (${core.length}${extra.length ? ` core · ${rows.length} total` : ''})</h3>` + visible.map((m, i) => rowHtml(m, i)).join('') + toggleHtml;
}

async function _runRoadmapCreate(payload) {
  const panel = document.getElementById('roadmapPanel');
  if (!panel) return;
  const req = ++roadmapRequestSeq;
  showAllMilestones = false;
  cancelRoadmapRename();
  panel.style.display = 'block';
  const hist = document.getElementById('roadmapHistory');
  if (hist) hist.style.display = 'none';
  document.getElementById('roadmapTitle').textContent = 'Generating Research Roadmap…';
  document.getElementById('roadmapMeta').textContent = 'Synthesizing technical evolution and recurring research gaps (tracked in Task Queue)…';
  document.getElementById('roadmapGraphWrap').innerHTML = '<div class="muted" style="padding:14px">Working…</div>';
  document.getElementById('roadmapTimelineWrap').innerHTML = '';
  const cohEl = document.getElementById('roadmapCohesionBanner');
  if (cohEl) { cohEl.style.display = 'none'; cohEl.innerHTML = ''; }
  const outEl = document.getElementById('roadmapOutliersWrap');
  if (outEl) { outEl.style.display = 'none'; outEl.innerHTML = ''; }
  const rpEl = document.getElementById('roadmapReadingPathWrap');
  if (rpEl) rpEl.innerHTML = '';
  document.getElementById('roadmapGapsWrap').innerHTML = '';
  document.getElementById('roadmapMilestonesWrap').innerHTML = '';
  document.getElementById('roadmapSourcesWrap').innerHTML = '';
  panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
  try {
    const x = await api('/library/roadmap', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (req !== roadmapRequestSeq) return;
    _renderRoadmapPayload(x);
    await refreshRoadmapHistoryCount();
    showToast(x.cached ? 'Loaded saved roadmap' : 'Research roadmap generated', 'ok');
  } catch (e) {
    if (req !== roadmapRequestSeq) return;
    document.getElementById('roadmapTitle').textContent = 'Roadmap failed';
    document.getElementById('roadmapMeta').textContent = '';
    document.getElementById('roadmapGraphWrap').innerHTML = '<div class="err" style="padding:10px">' + esc(e.message) + '</div>';
    showToast('Roadmap failed: ' + e.message, 'err');
  }
}

async function generateRoadmapFromSelected() {
  const keys = [...librarySelected];
  if (keys.length < 3 || keys.length > 25) {
    showToast('Select 3 to 25 papers to generate a roadmap', 'warn');
    return;
  }
  await _runRoadmapCreate({ item_keys: keys, force: false });
}

async function generateRoadmapFromFolder(collectionKey, label = '') {
  if (!collectionKey) return;
  await _runRoadmapCreate({
    collection_key: collectionKey,
    include_subcollections: true,
    title: label || '',
    force: false,
  });
}

async function generateRoadmapFromPicker() {
  const sel = document.getElementById('roadmapFolderPicker');
  if (!sel || !sel.value) return;
  const label = sel.options[sel.selectedIndex] ? sel.options[sel.selectedIndex].textContent : '';
  await generateRoadmapFromFolder(sel.value, label);
}

async function openSavedRoadmap(rid) {
  const panel = document.getElementById('roadmapPanel');
  if (!panel || !rid) return;
  const req = ++roadmapRequestSeq;
  showAllMilestones = false;
  panel.style.display = 'block';
  const hist = document.getElementById('roadmapHistory');
  if (hist) hist.style.display = 'none';
  document.getElementById('roadmapTitle').textContent = 'Loading roadmap…';
  document.getElementById('roadmapMeta').textContent = '';
  document.getElementById('roadmapGraphWrap').innerHTML = '<div class="muted" style="padding:10px">Loading…</div>';
  panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
  try {
    const x = await api('/library/roadmap/' + encodeURIComponent(rid));
    if (req !== roadmapRequestSeq) return;
    _renderRoadmapPayload(x);
  } catch (e) {
    if (req !== roadmapRequestSeq) return;
    document.getElementById('roadmapTitle').textContent = 'Could not load roadmap';
    document.getElementById('roadmapGraphWrap').innerHTML = '<div class="err">' + esc(e.message) + '</div>';
    showToast('Could not load roadmap: ' + e.message, 'err');
  }
}

async function switchRoadmapVersion(ver) {
  if (!currentRoadmapId || !ver) return;
  try {
    const x = await api('/library/roadmap/' + encodeURIComponent(currentRoadmapId) + '?version=' + encodeURIComponent(ver));
    _renderRoadmapPayload(x);
  } catch (e) {
    showToast('Failed to switch version: ' + e.message, 'err');
  }
}

async function deleteRoadmapVersion(ver, ev) {
  if (ev && ev.stopPropagation) ev.stopPropagation();
  if (!currentRoadmapId || !ver) return;
  const total = (currentRoadmapData && currentRoadmapData.version_count) || 1;
  const msg = total <= 1 ? 'Delete the last version and remove this saved roadmap?' : `Delete version v${ver} of this roadmap?`;
  if (!confirm(msg)) return;
  const rid = currentRoadmapId;
  const activeVer = Number((currentRoadmapData && currentRoadmapData.version) || 1);
  try {
    const x = await api('/library/roadmap/' + encodeURIComponent(rid) + '/version/' + encodeURIComponent(ver), { method: 'DELETE' });
    if (x.deleted_roadmap) {
      currentRoadmapId = null;
      currentRoadmapData = null;
      closeRoadmap();
      await refreshRoadmapHistoryCount();
      if (typeof _renderAnalysesModalBody === 'function') _renderAnalysesModalBody();
      showToast('Roadmap deleted', 'ok');
      return;
    }
    const targetVer = (ver === activeVer) ? x.remaining_versions : Math.min(activeVer, x.remaining_versions);
    const next = await api('/library/roadmap/' + encodeURIComponent(rid) + '?version=' + encodeURIComponent(targetVer));
    _renderRoadmapPayload(next);
    await refreshRoadmapHistoryCount();
    if (typeof _renderAnalysesModalBody === 'function') _renderAnalysesModalBody();
    showToast(x.message || `Deleted v${ver}`, 'ok');
  } catch (e) {
    showToast('Delete version failed: ' + e.message, 'err');
  }
}

async function regenerateRoadmap() {
  if (!currentRoadmapData) return;
  const scopeKey = String(currentRoadmapData.scope_key || '');
  const payload = { force: true, title: currentRoadmapData.title || '' };
  if (scopeKey.startsWith('col:')) {
    payload.collection_key = scopeKey.slice(4);
    payload.include_subcollections = true;
  } else {
    payload.item_keys = (currentRoadmapData.paper_keys || []).slice();
  }
  await _runRoadmapCreate(payload);
}

async function deleteSavedRoadmap(rid, ev) {
  if (ev && ev.stopPropagation) ev.stopPropagation();
  if (!rid || !confirm('Delete this saved roadmap and all its versions?')) return;
  try {
    await api('/library/roadmap/' + encodeURIComponent(rid), { method: 'DELETE' });
    if (currentRoadmapId === rid) {
      currentRoadmapId = null;
      currentRoadmapData = null;
      closeRoadmap();
    }
    await refreshRoadmapHistoryCount();
    if (typeof _renderAnalysesModalBody === 'function') _renderAnalysesModalBody();
    showToast('Roadmap deleted', 'ok');
  } catch (e) {
    showToast('Delete failed: ' + e.message, 'err');
  }
}

async function scanRoadmapMilestones() {
  if (!currentRoadmapId) return;
  const btn = document.getElementById('roadmapScanMilestonesBtn');
  const old = btn ? btn.textContent : 'Scan Missing Milestones';
  if (btn) { btn.disabled = true; btn.textContent = 'Scanning…'; }
  showAllMilestones = false;
  try {
    const x = await api('/library/roadmap/' + encodeURIComponent(currentRoadmapId) + '/milestones', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ min_overlap: 2, limit: 12 }),
    });
    const deduped = _dedupeMilestonesClient(x.milestones || []);
    if (currentRoadmapData) {
      currentRoadmapData.milestones = deduped;
      if (x.markdown) currentRoadmapData.markdown = x.markdown;
    }
    _renderRoadmapMilestones(deduped);
    showToast(x.message || 'Milestone scan complete', 'ok');
  } catch (e) {
    showToast('Milestone scan failed: ' + e.message, 'err');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = old; }
  }
}

async function addMilestoneToInbox(idx) {
  const rows = (currentRoadmapData && currentRoadmapData.milestones) || [];
  const m = rows[idx];
  if (!m) return;
  const btn = document.getElementById('milestoneAddBtn_' + idx);
  if (btn) { btn.disabled = true; btn.textContent = 'Adding…'; }
  try {
    await api('/library/add', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title: m.title || 'Untitled',
        year: String(m.year || ''),
        doi: m.doi || '',
        authors: m.authors || [],
        url: m.url || (m.doi ? 'https://doi.org/' + m.doi : ''),
        source_origin: 'roadmap_milestone',
        fetch_pdf: false,
      }),
    });
    if (btn) btn.textContent = 'Added';
    showToast('Added milestone to Inbox', 'ok');
    if (typeof refreshCounts === 'function') await refreshCounts();
    if (typeof refreshTrees === 'function') await refreshTrees();
  } catch (e) {
    if (btn) { btn.disabled = false; btn.textContent = '+ Add to Inbox'; }
    showToast('Could not add milestone: ' + e.message, 'err');
  }
}

function exportRoadmapSvg() {
  if (!currentRoadmapData || !currentRoadmapData.svg) return;
  _roadmapDownload(_roadmapSlug(currentRoadmapData.title) + '.svg', currentRoadmapData.svg, 'image/svg+xml;charset=utf-8');
  showToast('Exported SVG roadmap', 'ok');
}

function exportRoadmapPng() {
  if (!currentRoadmapData || !currentRoadmapData.svg) return;
  const rawSvg = currentRoadmapData.svg;
  const wMatch = rawSvg.match(/\bwidth="(\d+(?:\.\d+)?)"/);
  const hMatch = rawSvg.match(/\bheight="(\d+(?:\.\d+)?)"/);
  const vbMatch = rawSvg.match(/\bviewBox="[^"]*?\s(\d+(?:\.\d+)?)\s(\d+(?:\.\d+)?)"/);
  const svgW = Math.max(1, Number((wMatch && wMatch[1]) || (vbMatch && vbMatch[1]) || 1200));
  const svgH = Math.max(1, Number((hMatch && hMatch[1]) || (vbMatch && vbMatch[2]) || 600));
  const scale = Math.max(1, Math.min(3, 14000 / Math.max(svgW, svgH)));
  const blob = new Blob([rawSvg], { type: 'image/svg+xml;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const img = new Image();
  img.onload = () => {
    try {
      const canvas = document.createElement('canvas');
      canvas.width = Math.round(svgW * scale);
      canvas.height = Math.round(svgH * scale);
      const ctx = canvas.getContext('2d');
      ctx.fillStyle = '#ffffff';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
      URL.revokeObjectURL(url);
      canvas.toBlob(pngBlob => {
        if (!pngBlob) { showToast('PNG export failed', 'err'); return; }
        const a = document.createElement('a');
        a.href = URL.createObjectURL(pngBlob);
        a.download = _roadmapSlug(currentRoadmapData.title) + '.png';
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
        showToast('Exported HD PNG roadmap', 'ok');
      }, 'image/png');
    } catch (err) {
      URL.revokeObjectURL(url);
      showToast('PNG export failed: ' + err.message, 'err');
    }
  };
  img.onerror = () => {
    URL.revokeObjectURL(url);
    showToast('PNG export failed: could not render SVG', 'err');
  };
  img.src = url;
}

function exportRoadmapMarkdown() {
  if (!currentRoadmapData || !currentRoadmapData.markdown) return;
  _roadmapDownload(_roadmapSlug(currentRoadmapData.title) + '.md', currentRoadmapData.markdown, 'text/markdown;charset=utf-8');
  showToast('Exported Markdown roadmap', 'ok');
}

function _clearRoadmapHighlight() {
  const wrap = document.getElementById('roadmapGraphWrap');
  if (!wrap) return;
  wrap.querySelectorAll('.rmNode, .rmEdge, .rmEdgePill').forEach(el => {
    el.classList.remove('rm-focus', 'rm-dim');
    if (el.classList.contains('rmEdge')) {
      el.setAttribute('marker-end', el.classList.contains('rmEdgeCross') ? 'url(#rm-arrow-cross)' : 'url(#rm-arrow)');
    }
  });
}

function _applyRoadmapHighlight(focusKey) {
  const wrap = document.getElementById('roadmapGraphWrap');
  if (!wrap || !focusKey) return;
  const links = (currentRoadmapData && currentRoadmapData.result && currentRoadmapData.result.links) || [];
  const up = new Map();
  const down = new Map();
  for (const ln of links) {
    const fk = String(ln.from_key || '');
    const tk = String(ln.to_key || '');
    if (!fk || !tk) continue;
    if (!down.has(fk)) down.set(fk, []);
    down.get(fk).push(tk);
    if (!up.has(tk)) up.set(tk, []);
    up.get(tk).push(fk);
  }
  const activeNodes = new Set([focusKey]);
  const bfs = (start, adj) => {
    const q = [start];
    while (q.length) {
      const cur = q.shift();
      for (const nxt of (adj.get(cur) || [])) {
        if (!activeNodes.has(nxt)) {
          activeNodes.add(nxt);
          q.push(nxt);
        }
      }
    }
  };
  bfs(focusKey, up);
  bfs(focusKey, down);

  wrap.querySelectorAll('.rmNode').forEach(el => {
    const pk = el.getAttribute('data-paper-key') || '';
    if (activeNodes.has(pk)) { el.classList.add('rm-focus'); el.classList.remove('rm-dim'); }
    else { el.classList.add('rm-dim'); el.classList.remove('rm-focus'); }
  });
  wrap.querySelectorAll('.rmEdge, .rmEdgePill').forEach(el => {
    const fk = el.getAttribute('data-from-key') || '';
    const tk = el.getAttribute('data-to-key') || '';
    if (activeNodes.has(fk) && activeNodes.has(tk)) {
      el.classList.add('rm-focus');
      el.classList.remove('rm-dim');
      if (el.classList.contains('rmEdge')) el.setAttribute('marker-end', 'url(#rm-arrow-focus)');
    } else {
      el.classList.add('rm-dim');
      el.classList.remove('rm-focus');
      if (el.classList.contains('rmEdge')) el.setAttribute('marker-end', el.classList.contains('rmEdgeCross') ? 'url(#rm-arrow-cross)' : 'url(#rm-arrow)');
    }
  });
}

document.addEventListener('mouseover', e => {
  const node = e.target.closest('#roadmapGraphWrap .rmNode[data-paper-key]');
  if (!node) return;
  const rel = e.relatedTarget;
  if (rel && node.contains(rel)) return;
  _applyRoadmapHighlight(node.getAttribute('data-paper-key'));
});

document.addEventListener('mouseout', e => {
  const node = e.target.closest('#roadmapGraphWrap .rmNode[data-paper-key]');
  if (!node) return;
  const rel = e.relatedTarget;
  if (rel && node.contains(rel)) return;
  _clearRoadmapHighlight();
});

document.addEventListener('click', e => {
  const node = e.target.closest('#roadmapGraphWrap [data-paper-key]');
  if (!node) return;
  const pk = node.getAttribute('data-paper-key');
  if (pk && typeof selectItem === 'function') {
    selectItem(pk);
    const ws = document.getElementById('workspace');
    if (ws) ws.scrollIntoView({ behavior: 'smooth' });
  }
});

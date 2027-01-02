/* Shared state, API helpers, formatting, status and usage. Keep feature logic out of this file. */

let selectedKey=null,selectedTitleText='',collectionRows=[],treeData=[],locationSet=new Set(),proposedWatch=null;
let librarySelected=new Set();
let libOpen=new Set(),locOpen=new Set(),newFolderParent=null,candidateSelected=new Set(),lastWatchSettings=null,watchTab='candidates',watchData={candidates:[],maybe:[],history:[]};
async function api(p,o){
  let r;
  try{r=await fetch(p,o)}catch(e){throw Error(`${(o&&o.method)||'GET'} ${p} · network error: ${e.message}`)}
  const ct=(r.headers.get('content-type')||'').toLowerCase();
  let body;
  if(ct.includes('application/json')){
    try{body=await r.json()}catch(e){throw Error(`${(o&&o.method)||'GET'} ${p} · HTTP ${r.status} · invalid JSON response`)}
  }else{
    const text=await r.text();
    const clean=text.replace(/<[^>]+>/g,' ').replace(/\s+/g,' ').trim().slice(0,260);
    if(!r.ok)throw Error(`${(o&&o.method)||'GET'} ${p} · HTTP ${r.status}${clean?' · '+clean:''}`);
    throw Error(`${(o&&o.method)||'GET'} ${p} · expected JSON, received ${ct||'unknown content type'}${clean?' · '+clean:''}`);
  }
  if(!r.ok||body&&body.ok===false)throw Error((body&&(body.message||body.error))||`${(o&&o.method)||'GET'} ${p} · HTTP ${r.status}`);
  return body;
}
function esc(s){return String(s||'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')}
function highlightText(s){ return esc(s); }

const _GREEK_MAP={
  alpha:'α',beta:'β',gamma:'γ',delta:'δ',epsilon:'ε',varepsilon:'ε',zeta:'ζ',eta:'η',
  theta:'θ',vartheta:'ϑ',iota:'ι',kappa:'κ',varkappa:'ϰ',lambda:'λ',mu:'μ',nu:'ν',
  xi:'ξ',omicron:'ο',pi:'π',varpi:'ϖ',rho:'ρ',varrho:'ϱ',sigma:'σ',varsigma:'ς',
  tau:'τ',upsilon:'υ',phi:'φ',varphi:'ϕ',chi:'χ',psi:'ψ',omega:'ω',
  Alpha:'Α',Beta:'Β',Gamma:'Γ',Delta:'Δ',Epsilon:'Ε',Zeta:'Ζ',Eta:'Η',Theta:'Θ',
  Iota:'Ι',Kappa:'Κ',Lambda:'Λ',Mu:'Μ',Nu:'Ν',Xi:'Ξ',Omicron:'Ο',Pi:'Π',
  Rho:'Ρ',Sigma:'Σ',Tau:'Τ',Upsilon:'Υ',Phi:'Φ',Chi:'Χ',Psi:'Ψ',Omega:'Ω'
};
const _MATH_OP_MAP={
  times:'×',cdot:'·',pm:'±',mp:'∓',leq:'≤',le:'≤',geq:'≥',ge:'≥',neq:'≠',ne:'≠',
  approx:'≈',sim:'∼',equiv:'≡',propto:'∝',infty:'∞',to:'→',rightarrow:'→',leftarrow:'←',
  Rightarrow:'⇒',Leftrightarrow:'⇔',in:'∈',notin:'∉',subset:'⊂',subseteq:'⊆',
  cup:'∪',cap:'∩',forall:'∀',exists:'∃',nabla:'∇',partial:'∂',sum:'∑',prod:'∏',
  int:'∫',sqrt:'√',top:'⊤',bot:'⊥',ell:'ℓ',degree:'°',circ:'∘',
  ldots:'…',cdots:'…',dots:'…'
};
function _applyLatexSymbols(str){
  let s=String(str||'');
  for(let i=0;i<2;i++){
    s=s.replace(/\\(?:mathrm|text|mathbf|mathit|mathcal|mathbb|operatorname|textbf|textit)\{([^{}]+)\}/g,'$1');
  }
  s=s.replace(/\\([A-Za-z]+)(?![A-Za-z])/g,(m,k)=>_GREEK_MAP[k]||_MATH_OP_MAP[k]||m);
  s=s.replace(/\\%/g,'%').replace(/\\,/g,' ').replace(/\\;/g,' ').replace(/\\!/g,'');
  return s;
}
function _unwrapMathDelimiters(str){
  let s=String(str||'');
  s=s.replace(/\$\$([\s\S]*?)\$\$/g,'$1');
  s=s.replace(/\\\((.*?)\\\)/g,'$1').replace(/\\\[(.*?)\\\]/g,'$1');
  s=s.replace(/\$(?!\s)(?!\d+(?:\.\d+)?\s)([^$\n]+?)(?<!\s)\$/g,'$1');
  return s;
}
function normalizeMathText(value){
  let s=String(value||'');
  // Convert common LaTeX to readable Unicode/plain text for non-HTML consumers.
  const sup={'0':'⁰','1':'¹','2':'²','3':'³','4':'⁴','5':'⁵','6':'⁶','7':'⁷','8':'⁸','9':'⁹','+':'⁺','-':'⁻','n':'ⁿ'};
  const sub={'0':'₀','1':'₁','2':'₂','3':'₃','4':'₄','5':'₅','6':'₆','7':'₇','8':'₈','9':'₉','+':'₊','-':'₋','a':'ₐ','e':'ₑ','h':'ₕ','i':'ᵢ','j':'ⱼ','k':'ₖ','l':'ₗ','m':'ₘ','n':'ₙ','o':'ₒ','p':'ₚ','r':'ᵣ','s':'ₛ','t':'ₜ','u':'ᵤ','v':'ᵥ','x':'ₓ'};
  s=_applyLatexSymbols(s);
  s=_unwrapMathDelimiters(s);
  s=s.replace(/\^\{([0-9+\-n]+)\}/g,(m,x)=>[...x].map(c=>sup[c]||c).join(''));
  s=s.replace(/\^([0-9])/g,(m,x)=>sup[x]||x);
  s=s.replace(/_\{([0-9A-Za-z+\-]+)\}/g,(m,x)=>[...x].map(c=>sub[c]||c).join(''));
  s=s.replace(/_([0-9A-Za-z])/g,(m,x)=>sub[x]||x);
  return s;
}
function mathEsc(value){
  let s=esc(String(value||''));
  // Protect URLs so underscores inside links are never interpreted as subscripts.
  const urls=[];
  s=s.replace(/https?:\/\/[^\s<>"'()]+(?:\([^\s<>"']*\)[^\s<>"'()]*)*/g,(u)=>{
    const idx=urls.length;urls.push(u);return `\x00URL${idx}\x00`;
  });
  for(let i=0;i<2;i++){
    s=s.replace(/\\frac\{([^{}]+)\}\{([^{}]+)\}/g,(_,a,b)=>{
      const sa=a.trim(),sb=b.trim();
      const fa=/^[A-Za-z0-9α-ωΑ-Ω._-]+$/.test(sa)?sa:`(${sa})`;
      const fb=/^[A-Za-z0-9α-ωΑ-Ω._-]+$/.test(sb)?sb:`(${sb})`;
      return `${fa}/${fb}`;
    });
  }
  s=_applyLatexSymbols(s);
  s=_unwrapMathDelimiters(s);
  // Safe HTML subscripts/superscripts without breaking snake_case identifiers like Data_Curation or Cortex_5.
  s=s.replace(/([A-Za-z0-9α-ωΑ-Ω\)\]]|<\/sup>)_\{([^{}\n]+)\}/g,'$1<sub>$2</sub>');
  s=s.replace(/([A-Za-z0-9α-ωΑ-Ω\)\]]|<\/sub>)\^\{([^{}\n]+)\}/g,'$1<sup>$2</sup>');
  s=s.replace(/(?<![A-Za-z0-9_])([A-Za-zα-ωΑ-Ω]|<\/sup>)_([α-ωΑ-Ω])(?![A-Za-z0-9_])/g,'$1<sub>$2</sub>');
  s=s.replace(/(?<![A-Za-z0-9_])([A-Za-zα-ωΑ-Ω]|<\/sup>)_([A-Za-z0-9]{1,2})(?![A-Za-z0-9_])/g,'$1<sub>$2</sub>');
  s=s.replace(/([A-Za-z0-9α-ωΑ-Ω\)\]]|<\/sub>)\^([A-Za-z0-9α-ωΑ-Ω⊤⊥+\-]{1,3})(?![A-Za-z0-9_])/g,'$1<sup>$2</sup>');
  for(let i=0;i<2;i++){
    s=s.replace(/√\[([^\[\]\n]+)\]\{([^{}\n]+)\}/g,'<span class="math-sqrt"><sup class="math-root-idx">$1</sup>√<span class="math-radicand">$2</span></span>');
    s=s.replace(/√\{([^{}\n]+)\}/g,'<span class="math-sqrt">√<span class="math-radicand">$1</span></span>');
  }
  s=s.replace(/\x00URL(\d+)\x00/g,(_,i)=>urls[Number(i)]||'');
  return s;
}
function applyInlineEmphasis(htmlStr){
  let s=String(htmlStr||'');
  const tags=[];
  const stash=(m)=>{const idx=tags.length;tags.push(m);return `\x00TAG${idx}\x00`;};
  // Stash anchor elements and existing HTML tags so math/link markup is never corrupted.
  s=s.replace(/<a\b[^>]*>[\s\S]*?<\/a>/gi,stash);
  s=s.replace(/<[^>]+>/g,stash);
  s=s.replace(/\*\*([^*\n]+?)\*\*/g,'<strong>$1</strong>');
  // Single-asterisk italic only with non-space inner edges; never treat _..._ as italic.
  s=s.replace(/(^|[^\w*])\*([^\s*\n](?:[^*\n]*?[^\s*\n])?)\*(?![\w*])/g,'$1<em>$2</em>');
  for(let i=0;i<2;i++){
    s=s.replace(/\x00TAG(\d+)\x00/g,(_,idx)=>tags[Number(idx)]||'');
  }
  return s;
}
function _splitTrailingUrlPunct(url){
  let u=String(url||''),trail='';
  while(u.length){
    const ch=u[u.length-1];
    if(/[.,;:!?\]]/.test(ch)){trail=ch+trail;u=u.slice(0,-1);continue}
    if(ch===')'){
      const opens=(u.match(/\(/g)||[]).length,closes=(u.match(/\)/g)||[]).length;
      if(closes>opens){trail=ch+trail;u=u.slice(0,-1);continue}
    }
    break;
  }
  return [u,trail];
}
function formatCardBody(text){
  let s=mathEsc(text||'');
  const links=[];
  const stashLink=(html)=>{const idx=links.length;links.push(html);return `\x00LINK${idx}\x00`;};
  // Markdown links [label](https://...)
  s=s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s<>"')]+)\)/g,(_,label,url)=>{
    return stashLink(`<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`);
  });
  // Bare http(s) URLs
  s=s.replace(/https?:\/\/[^\s<>"'()]+(?:\([^\s<>"']*\)[^\s<>"'()]*)*/g,(rawUrl)=>{
    const [u,trail]=_splitTrailingUrlPunct(rawUrl);
    if(!u)return rawUrl;
    return stashLink(`<a href="${u}" target="_blank" rel="noopener noreferrer">${u}</a>`)+trail;
  });
  // Group consecutive bullet lines into <ul><li>...</li></ul> and apply inline emphasis after bullets.
  const lines=s.split(/\r?\n/);
  const out=[];
  let bullets=[],para=[];
  const flushBullets=()=>{
    if(!bullets.length)return;
    out.push('<ul class="rcBulletList">'+bullets.map(b=>`<li>${applyInlineEmphasis(b)}</li>`).join('')+'</ul>');
    bullets=[];
  };
  const flushPara=()=>{
    if(!para.length)return;
    out.push('<p class="rcPara">'+para.map(ln=>applyInlineEmphasis(ln)).join('<br>')+'</p>');
    para=[];
  };
  for(const rawLine of lines){
    const line=rawLine.trim();
    if(!line){flushBullets();flushPara();continue}
    const bm=line.match(/^(?:[-*•])\s+(.+)$/);
    if(bm){flushPara();bullets.push(bm[1]);continue}
    flushBullets();
    para.push(line);
  }
  flushBullets();flushPara();
  return out.join('').replace(/\x00LINK(\d+)\x00/g,(_,i)=>links[Number(i)]||'');
}
function formatLocalTimestamp(v){
  const raw=String(v||'').trim();
  if(!raw)return '';
  if(/^\d{4}-\d{2}-\d{2}$/.test(raw))return raw;
  const norm=raw.replace(/^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})/,'$1T$2');
  const d=new Date(norm);
  if(!Number.isNaN(d.getTime())){
    const pad=n=>String(n).padStart(2,'0');
    return `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }
  const m=raw.match(/^(\d{4}-\d{2}-\d{2})[T\s](\d{2}:\d{2})/);
  return m?`${m[1]} ${m[2]}`:raw;
}
function dateOnly(v){let s=String(v||'');let m=s.match(/^(\d{4}-\d{2}-\d{2})/);return m?m[1]:s}
function stripPriority(v){return String(v||'').replace(/\s*\|\s*Priority\s*:\s*[^|\n]+(?=\s*\||$)/ig,'').replace(/(^|\n)\s*Priority\s*:\s*[^\n]+/ig,'$1').replace(/\s*\|\s*\|\s*/g,' | ').trim()}

function closeModal(id){document.getElementById(id).style.display='none'}
function openModal(id){document.getElementById(id).style.display='flex'}
let _toastTimer=null,_jobSeenInit=false,_jobWasRunning=false,_lastNotifiedFinishedAt='',_acceptBgSeenInit=false,_acceptBgWasActive=false,_lastAcceptNotifiedAt='';
function showToast(message,type='info'){
  const el=document.getElementById('toastBanner'),tx=document.getElementById('toastText');
  if(!el||!tx)return;
  const text=String(message||'').trim();if(!text)return;
  if(_toastTimer){clearTimeout(_toastTimer);_toastTimer=null}
  tx.textContent=text;
  el.className='toastBanner toast-'+(type==='ok'||type==='err'||type==='warn'?type:'info');
  el.style.display='flex';
  _toastTimer=setTimeout(()=>dismissToast(),5000);
}
function dismissToast(){
  const el=document.getElementById('toastBanner');
  if(_toastTimer){clearTimeout(_toastTimer);_toastTimer=null}
  if(el)el.style.display='none';
}
function markJobToastHandled(finishedAt){if(finishedAt)_lastNotifiedFinishedAt=String(finishedAt)}
async function refreshStatus(){try{let s=await api('/status');online.textContent='Service Online';const rm=s.routing_mode?` · ${s.routing_mode.replaceAll('_',' ')}`:'';model.textContent='Model: '+(s.model||'Not configured')+rm;let ve=document.getElementById('appVersion');if(ve){ve.textContent='v'+(s.version||'')}else{let h=document.querySelector('.top h1, h1');if(h&&s.version){let spans=[...h.querySelectorAll('span')],vs=spans.find(x=>/^v\d+\.\d+\.\d+$/i.test((x.textContent||'').trim()));if(vs)vs.textContent='v'+s.version}}const ae=s.accept_enrichment||null;task.textContent=(s.running?'Running: '+s.mode:'Idle')+(ae&&ae.active&&ae.message?' · '+ae.message:'')+(s.last_result?' · Last: '+s.last_result:'')+(s.last_error?' · Error: '+s.last_error:'');if(!_jobSeenInit){_jobSeenInit=true;_jobWasRunning=!!s.running;_lastNotifiedFinishedAt=String(s.finished_at||'')}else{if(_jobWasRunning&&!s.running){const fin=String(s.finished_at||'');if(!fin||fin!==_lastNotifiedFinishedAt){_lastNotifiedFinishedAt=fin;showToast(s.last_error?('Job failed: '+s.last_error):(s.last_result||'Background job finished'),s.last_error?'err':'ok')}}_jobWasRunning=!!s.running}if(!_acceptBgSeenInit){_acceptBgSeenInit=true;_acceptBgWasActive=!!(ae&&ae.active);_lastAcceptNotifiedAt=String((ae&&ae.finished_at)||'')}else{const nowActive=!!(ae&&ae.active);if(_acceptBgWasActive&&!nowActive){const aFin=String((ae&&ae.finished_at)||'');if(!aFin||aFin!==_lastAcceptNotifiedAt){_lastAcceptNotifiedAt=aFin;showToast((ae&&ae.message)||'Accepted papers enriched','ok');if(typeof refreshCounts==='function')refreshCounts();if(typeof refreshTrees==='function')refreshTrees();if(typeof refreshNeedsAttention==='function')refreshNeedsAttention();if(typeof loadCandidates==='function')loadCandidates()}}_acceptBgWasActive=nowActive}}catch(e){online.textContent='Offline'}}
async function refreshSettings(){}
async function saveSettings(){}
async function refreshUsage(){const el=document.getElementById('usage');if(!el)return;try{let u=await api('/usage'),M=n=>(Number(n||0)/1e6).toFixed(3);el.textContent=`Today: ${u.today.calls} calls | in ${M(u.today.input_tokens)} M | out ${M(u.today.output_tokens)} M | total ${M(u.today.total_tokens)} M\nThis month: ${u.month.calls} calls | in ${M(u.month.input_tokens)} M | out ${M(u.month.output_tokens)} M | total ${M(u.month.total_tokens)} M\nLocal records: ${u.indexed_papers}`}catch(e){el.textContent=e.message}}
async function buildIndex(){indexMsg.textContent='Building...';try{let x=await api('/local/index',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});indexMsg.textContent=`Indexed ${x.indexed}; skipped ${x.skipped}`;refreshUsage()}catch(e){indexMsg.textContent=e.message}}

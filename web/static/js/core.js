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

function normalizeMathText(value){
  let s=String(value||'');
  // Research Cards mostly contain compact scientific quantities, not display equations.
  // Convert common LaTeX to readable Unicode/plain text; unknown LaTeX remains readable text.
  const greek={alpha:'α',beta:'β',gamma:'γ',delta:'δ',epsilon:'ε',theta:'θ',lambda:'λ',mu:'μ',pi:'π',rho:'ρ',sigma:'σ',tau:'τ',phi:'φ',chi:'χ',psi:'ψ',omega:'ω',Delta:'Δ',Gamma:'Γ',Lambda:'Λ',Sigma:'Σ',Phi:'Φ',Psi:'Ψ',Omega:'Ω'};
  const sup={'0':'⁰','1':'¹','2':'²','3':'³','4':'⁴','5':'⁵','6':'⁶','7':'⁷','8':'⁸','9':'⁹','+':'⁺','-':'⁻','n':'ⁿ'};
  const sub={'0':'₀','1':'₁','2':'₂','3':'₃','4':'₄','5':'₅','6':'₆','7':'₇','8':'₈','9':'₉','+':'₊','-':'₋','a':'ₐ','e':'ₑ','h':'ₕ','i':'ᵢ','j':'ⱼ','k':'ₖ','l':'ₗ','m':'ₘ','n':'ₙ','o':'ₒ','p':'ₚ','r':'ᵣ','s':'ₛ','t':'ₜ','u':'ᵤ','v':'ᵥ','x':'ₓ'};
  s=s.replace(/\\times/g,'×').replace(/\\cdot/g,'·').replace(/\\pm/g,'±').replace(/\\leq?/g,'≤').replace(/\\geq?/g,'≥').replace(/\\neq/g,'≠').replace(/\\approx/g,'≈').replace(/\\infty/g,'∞');
  s=s.replace(/\\([A-Za-z]+)/g,(m,k)=>greek[k]||m);
  s=s.replace(/\^\{([0-9+\-n]+)\}/g,(m,x)=>[...x].map(c=>sup[c]||c).join(''));
  s=s.replace(/\^([0-9])/g,(m,x)=>sup[x]||x);
  s=s.replace(/_\{([0-9A-Za-z+\-]+)\}/g,(m,x)=>[...x].map(c=>sub[c]||c).join(''));
  s=s.replace(/_([0-9A-Za-z])/g,(m,x)=>sub[x]||x);
  s=s.replace(/\\mathrm\{([^{}]+)\}/g,'$1').replace(/\\text\{([^{}]+)\}/g,'$1');
  s=s.replace(/\$\$([\s\S]*?)\$\$/g,'$1').replace(/\$([^$\n]+)\$/g,'$1').replace(/\\\((.*?)\\\)/g,'$1').replace(/\\\[(.*?)\\\]/g,'$1');
  s=s.replace(/\\,/g,' ').replace(/\\;/g,' ').replace(/\\!/g,'');
  return s;
}
function mathEsc(s){return esc(normalizeMathText(s));}
function dateOnly(v){let s=String(v||'');let m=s.match(/^(\d{4}-\d{2}-\d{2})/);return m?m[1]:s}
function stripPriority(v){return String(v||'').replace(/\s*\|\s*Priority\s*:\s*[^|\n]+(?=\s*\||$)/ig,'').replace(/(^|\n)\s*Priority\s*:\s*[^\n]+/ig,'$1').replace(/\s*\|\s*\|\s*/g,' | ').trim()}

function closeModal(id){document.getElementById(id).style.display='none'}
function openModal(id){document.getElementById(id).style.display='flex'}
let _toastTimer=null,_jobSeenInit=false,_jobWasRunning=false,_lastNotifiedFinishedAt='';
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
async function refreshStatus(){try{let s=await api('/status');online.textContent='Service Online';const rm=s.routing_mode?` · ${s.routing_mode.replaceAll('_',' ')}`:'';model.textContent='Model: '+(s.model||'Not configured')+rm;let ve=document.getElementById('appVersion');if(ve){ve.textContent='v'+(s.version||'')}else{let h=document.querySelector('.top h1, h1');if(h&&s.version){let spans=[...h.querySelectorAll('span')],vs=spans.find(x=>/^v\d+\.\d+\.\d+$/i.test((x.textContent||'').trim()));if(vs)vs.textContent='v'+s.version}}task.textContent=(s.running?'Running: '+s.mode:'Idle')+(s.last_result?' · Last: '+s.last_result:'')+(s.last_error?' · Error: '+s.last_error:'');if(!_jobSeenInit){_jobSeenInit=true;_jobWasRunning=!!s.running;_lastNotifiedFinishedAt=String(s.finished_at||'')}else{if(_jobWasRunning&&!s.running){const fin=String(s.finished_at||'');if(!fin||fin!==_lastNotifiedFinishedAt){_lastNotifiedFinishedAt=fin;showToast(s.last_error?('Job failed: '+s.last_error):(s.last_result||'Background job finished'),s.last_error?'err':'ok')}}_jobWasRunning=!!s.running}}catch(e){online.textContent='Offline'}}
async function refreshSettings(){}
async function saveSettings(){}
async function refreshUsage(){const el=document.getElementById('usage');if(!el)return;try{let u=await api('/usage'),M=n=>(Number(n||0)/1e6).toFixed(3);el.textContent=`Today: ${u.today.calls} calls | in ${M(u.today.input_tokens)} M | out ${M(u.today.output_tokens)} M | total ${M(u.today.total_tokens)} M\nThis month: ${u.month.calls} calls | in ${M(u.month.input_tokens)} M | out ${M(u.month.output_tokens)} M | total ${M(u.month.total_tokens)} M\nLocal records: ${u.indexed_papers}`}catch(e){el.textContent=e.message}}
async function buildIndex(){indexMsg.textContent='Building...';try{let x=await api('/local/index',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});indexMsg.textContent=`Indexed ${x.indexed}; skipped ${x.skipped}`;refreshUsage()}catch(e){indexMsg.textContent=e.message}}

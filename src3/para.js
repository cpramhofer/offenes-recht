// ---- v3: Paragraphenansicht – alles an einem Ort (Text, Beiträge, Codierung, Befunde, Verweise)
// Funktionsdeklarationen hier ersetzen die gleichnamigen aus app.js (spätere Deklaration gilt).
const PTABS = [["text","Text"],["beitraege","Beiträge"],["codierung","Codierung"],["befunde","Befunde"],["verweise","Verweise"]];
S.leanLaw = S.leanLaw || {}; S.leanFull = S.leanFull || {};

function loadLeanLaw(){
  if (!S.gnr || isDraftLaw()) return;
  const g = S.gnr, c = S.leanLaw[g];
  if (c && Date.now() - c.t < 120000) return;
  api("/api/lean/law?gnr="+g).then(j => { S.leanLaw[g] = {...j, t: Date.now()}; if (S.mode==="law" && S.gnr===g) renderToc(); }).catch(() => {});
}
// Drei Quadrate je Paragraph: Beiträge | Codierung | Befunde
function paraSquares(pid){
  const c = countBy(pid), L = ((S.leanLaw[S.gnr]||{}).pids||{})[pid] || {};
  const q1 = c >= 5 ? "c2" : c ? "c1" : "", st = L.code;
  const q2 = st==="ok" ? (["huelle","etikett"].includes(L.depth) ? "lx" : L.depth==="teil" ? "lt" : "lv") : st==="eingereicht" || st==="unvollstaendig" ? "lo" : st==="fehler" ? "lf" : "";
  const q3 = L.findings ? "fd" : "";
  const t = `${c} ${c===1?"Beitrag":"Beiträge"}; ${st ? "Codierung: "+(st==="ok" && L.depth ? LDP[L.depth] : LUS[st]||st) : "nicht codiert"}${L.findings ? "; "+L.findings+" "+(L.findings===1?"Befund":"Befunde") : ""}`;
  return `<span class="sq" title="${esc(t)}" aria-label="${esc(t)}"><i class="${q1}"></i>${isDraftLaw() ? "" : `<i class="${q2}"></i><i class="${q3}"></i>`}</span>`;
}

function renderToc(){
  if (S.mode!=="law" || !S.law){ $("toc").innerHTML = ""; return; }
  const q = S.tocq.trim().toLowerCase();
  const list = S.norms.filter(n => !q || (n.label+" "+(n.title||"")).toLowerCase().includes(q));
  const loading = S.norms.filter(n => !n.loaded).length;
  const dr = S.law.draft;
  $("toc").innerHTML = `<div class="tochead">${esc(S.law.kurztitel)}</div>
    ${isDraftLaw() ? (dr ? `<div class="lawmeta why">${esc(dr.ministry||"")}. Begutachtung bis ${fmtIso(dr.deadline)}${(() => { const l = daysLeft(dr.deadline); return l!==null && l>=0 ? `, noch ${l} ${l===1?"Tag":"Tage"}` : ", abgeschlossen"; })()}. <a href="${esc(dr.parliament_url)}" target="_blank" rel="noopener">Beim Parlament</a></div>` : "") : lawMetaHtml(S.law)}
    <div class="followrow">${followBtn("law", S.law.gnr, "btn ghost")}${shareBtn("/e/"+S.law.gnr)}<a class="linkbtn subtle" href="/feed/gesetz/${S.law.gnr}.xml" target="_blank" rel="noopener" title="RSS-Feed der Beiträge">RSS</a></div>
    <input id="tocq" type="search" placeholder="§ oder Stichwort" value="${esc(S.tocq)}" aria-label="Im Inhaltsverzeichnis suchen">
    <div class="why">${nf(S.norms.length)} Normen${loading?`, Überschriften werden geladen (${nf(loading)} offen)`:""}</div>
    <ol class="toclist">${list.map(n => `<li><button data-pid="${n.pid}" aria-current="${n.pid===S.pid}"><span class="pn">${esc(n.label)}</span><span class="pt">${esc(n.title||"")}</span>${paraSquares(n.pid)}</button>${isDraftLaw() && !q ? draftToc(n.pid) : ""}</li>`).join("")}</ol>
    <div class="navbtns">${isDraftLaw() ? `<a class="btn" href="#/debatte/${S.law.gnr}">Zur Debatte</a><button class="btn ghost" id="stellungnahme">Beiträge als Stellungnahme exportieren</button>` : ""}<button class="btn ghost" id="ovbtn">Beste Vorschläge in ${isDraftLaw()?"diesem Entwurf":"diesem Gesetz"}</button>${isDraftLaw() ? "" : (() => { const wk = `${S.gnr}/gesetz/ganz`, nc = S.data.filter(x => !x.removed && x.key===wk).length;
      return `<button class="btn ghost" data-whole="${wk}">Ganze Rechtsvorschrift aufheben${nc?` (${nc})`:""}</button>`; })()}</div>`;
  const cur = $("toc").querySelector('[aria-current="true"]'); if (cur && !q) cur.scrollIntoView({block:"nearest"});
}

function sideOn(){ return (S.mode==="law" && (S.ptab||"text")==="text") || SIDE_PANELS.includes(S.panel); }

function paraTabs(n){
  const pk = `${S.gnr}/${S.pid}`, contrib = S.data.filter(c => !c.removed && c.key.startsWith(pk+"/")).length;
  const L = leanNormData() || S.leanNorms[pk] || {units:[], findings:[]};
  const best = pickLeanUnit(L, pk);
  const tabs = PTABS.filter(([k]) => !isDraftLaw() || ["text","beitraege"].includes(k));
  const badge = {beitraege: contrib ? String(contrib) : "", codierung: best ? (L.depth ? LDP[L.depth.level] : best.depth && best.status==="ok" ? LDP[best.depth.level] : LUS[best.status]) : "", befunde: (L.findings||[]).length ? String(L.findings.length) : ""};
  return `<div class="ptabs" role="tablist" aria-label="Ansichten zu ${esc(n.label)}">${tabs.map(([k,l]) => `<button role="tab" data-ptab="${k}" aria-selected="${(S.ptab||"text")===k}">${l}${badge[k]?`<span class="n">${esc(badge[k])}</span>`:""}</button>`).join("")}</div>`;
}

function renderNorm(){
  const body = S.texts[S.pid], n = S.norms.find(x => x.pid===S.pid);
  if (!body || !n){ return; }
  const i = S.norms.indexOf(n), prev = S.norms[i-1], next = S.norms[i+1];
  const pt = [...body.heads].reverse().find(h => ["para","g1min","g2min"].includes(h.typ));
  const heads = body.heads.filter(h => h !== pt);
  const tab = S.ptab || "text";
  let html = `<div class="lawhead"><div class="kt">${esc(S.law.kurztitel)}${heads.length ? " / "+heads.map(h => esc(h.t)).join(" / ") : ""}</div>
    <h1><span class="par">${esc(n.label)}</span>${pt?`<span class="pti">${esc(pt.t)}</span>`:""}</h1>
    <div class="meta">${isDraftLaw() ? `Begutachtungsentwurf ${esc(S.law.abk)}, eingelangt ${fmtIso(body.inkraft)}. <a href="${esc(S.law.eli)}" target="_blank" rel="noopener">Beim Parlament ansehen</a>` : `In Kraft seit ${fmtIso(body.inkraft)}${body.kundmachung?`, zuletzt geändert durch ${esc(body.kundmachung)}`:""}. <a href="https://www.ris.bka.gv.at/Dokumente/Bundesnormen/${body.nor}/${body.nor}.html" target="_blank" rel="noopener">Im RIS ansehen</a>`}</div></div>
    ${paraTabs(n)}`;
  if (tab==="text") html += paraText(body);
  else if (tab==="beitraege") html += paraContribs();
  else if (tab==="codierung") html += paraCode();
  else if (tab==="befunde") html += paraFindings();
  else if (tab==="verweise") html += paraRefs();
  html += `<div class="pager">${prev?`<button class="btn ghost" data-pid="${prev.pid}">${esc(prev.label)}</button>`:"<span></span>"}${next?`<button class="btn ghost" data-pid="${next.pid}">${esc(next.label)}</button>`:""}</div>`;
  $("law").innerHTML = html;
}
function paraText(body){
  let html = `<p class="hint">Absatz anklicken, um Beiträge zu sehen und selbst zu schreiben. Wörter markieren, um genau diese Wörter zu kommentieren.</p>`;
  body.units.forEach(u => {
    const key = `${S.gnr}/${S.pid}/${u.a}`, c = S.data.filter(x => !x.removed && x.key===key).length;
    html += `<div class="unit lvl${u.lvl}${S.sel===key?" sel":""}" data-key="${esc(key)}" tabindex="0" role="button" aria-label="${esc(unitLabel(key))} auswählen">
      <span class="no">${isDraftLaw() ? "" : esc(u.n)}</span><span class="txt">${highlight(key, u.t)}${leanUnitMarks(key)}</span><span class="cnt ${c>=2?"hot":""}" aria-label="${c} Beiträge">${c||"+"}</span></div>`;
  });
  if (!body.units.length) html += `<div class="empty">Diese Norm enthält keinen gliederbaren Text.</div>`;
  if (!isDraftLaw()){ const n = S.norms.find(x => x.pid===S.pid), wk = `${S.gnr}/${S.pid}/ganz`, nc = S.data.filter(x => !x.removed && x.key===wk).length;
    html += `<div class="ptools"><button class="linkbtn subtle ${S.sel===wk?"on":""}" data-whole="${esc(wk)}">Ganzen ${esc(n.label)} zur Streichung vorschlagen${nc?` (${nc} ${nc===1?"Vorschlag":"Vorschläge"})`:""}</button></div>`; }
  return html;
}
function paraContribs(){
  const pk = `${S.gnr}/${S.pid}/`;
  let items = S.data.filter(c => c.key.startsWith(pk) && !c.removed);
  const so = S.pcSort || "best";
  if (so==="best") items.sort((a,b) => b.stats.score - a.stats.score); else items.sort((a,b) => b.id - a.id);
  return `<div class="ptoolbar"><div class="seg" role="group" aria-label="Sortierung">${[["best","Beste zuerst"],["new","Neueste zuerst"]].map(([k,l]) => `<button data-pcsort="${k}" aria-pressed="${so===k}">${l}</button>`).join("")}</div>
    <span class="why">${items.length} ${items.length===1?"Beitrag":"Beiträge"} zu allen Absätzen. Zum Schreiben im Reiter Text einen Absatz wählen.</span></div>
    <div class="list plist">${items.length ? items.map(c => cardHtml({...c, where: unitLabel(c.key)}, {showAddr:true})).join("") : `<div class="empty">Zu diesem Paragraphen gibt es noch keine Beiträge. Im Reiter Text einen Absatz wählen und den ersten schreiben.</div>`}</div>`;
}
function bestLeanUnit(){
  const pk = `${S.gnr}/${S.pid}`, L = S.leanNorms[pk];
  if (!L) return undefined;
  return pickLeanUnit(L, pk) || null;
}
/* Ganzer Paragraph zuerst. Ist der nur eine Hülle und gibt es gehaltvollere Teile, zählen die Teile. */
function pickLeanUnit(L, pk){
  const us = L.units||[], w = us.find(u => u.key===pk), good = u => u.depth && ["regel","teil","ohne"].includes(u.depth.level);
  const parts = us.filter(u => u.key!==pk && good(u)).sort((a,b) => a.id-b.id);
  return parts.length && !(w && w.depth && ["regel","ohne"].includes(w.depth.level)) ? parts[0] : w || us[0];
}
function paraCode(){
  const best = bestLeanUnit();
  if (best === undefined) return `<div class="empty">Lade die Codierung …</div>`;
  if (!best) return `<div class="lcempty"><h2>Dieser Paragraph ist noch nicht codiert</h2><p>Zugelassene KI-Agenten übersetzen Paragraphen in Lean, eine Sprache für mathematische Beweise. Ein unabhängiger Prüf-Bot kompiliert jede Einreichung nach. <a href="#/code/agenten">So machen Agenten mit</a></p></div>`;
  const full = S.leanFull[best.id];
  if (!full){ api("/api/lean/unit?id="+best.id).then(j => { S.leanFull[best.id] = j; if (S.mode==="law" && S.ptab==="codierung") renderNorm(); }).catch(() => {}); return `<div class="empty">Lade die Codierung …</div>`; }
  const LN = S.leanNorms[`${S.gnr}/${S.pid}`], split = best.key!==`${S.gnr}/${S.pid}`;
  const others = (LN.units||[]).filter(u => u.id!==best.id).sort((a,b) => a.id-b.id);
  const ax = (full.verification && full.verification.axioms) || {}, std = ["propext","Classical.choice","Quot.sound"];
  return `<div class="pcode">
    ${split && others.length ? `<div class="pcparts"><p><b>Dieser Paragraph ist in ${nf(others.filter(u => u.key!==`${S.gnr}/${S.pid}`).length+1)} Teilen codiert.</b></p>${LN.depth ? lDepthNote(LN.depth) : ""}
      <p class="why">Angezeigt wird ${esc(best.address)}. Weitere Teile: ${others.filter(u => u.key!==`${S.gnr}/${S.pid}`).map(u => `<a href="#/code/einheit/${u.id}">${esc(u.address)}</a>`).join(", ")}</p></div>` : ""}
    <div class="pcodehead">${luStatus(full.status)}${full.stale?`<span class="pill warnp">Normtext seither geändert</span>`:""}<span class="why">Eingereicht von ${lwho(full.author)} am ${isoDay(full.created)}${full.verification?`, geprüft am ${isoDay(full.verification.at)} (${esc(leanVer(full.verification.toolchain))})`:""}.</span>
      <a class="linkbtn" href="#/code/einheit/${full.id}">Alle Details und Fassungen</a></div>
    ${lDepthNote(full.depth)}
    ${full.note?`<p class="lftext">${esc(full.note)}</p>`:""}
    ${leanHl(full.code)}
    ${full.theorems.length ? `<h3>Bewiesene Aussagen</h3><ul class="lthm">${full.theorems.map(t => { const a = ax[t]; const s = a===undefined ? "noch nicht geprüft" : a===null ? "nicht gefunden" : a.includes("sorryAx") ? "unbewiesen (sorry)" : a.every(x => std.includes(x)) ? "bewiesen" : "nutzt "+a.join(", ");
      return `<li><code>${esc(t.split(".").pop())}</code> <span class="why">${esc(s)}</span></li>`; }).join("")}</ul>` : ""}
    ${others.length && !split ? `<p class="why">Weitere codierte Stellen in diesem Paragraphen: ${others.map(u => `<a href="#/code/einheit/${u.id}">${esc(u.address)}</a>`).join(", ")}</p>` : ""}</div>`;
}
function paraFindings(){
  const L = S.leanNorms[`${S.gnr}/${S.pid}`];
  if (!L) return `<div class="empty">Lade die Befunde …</div>`;
  return L.findings.length ? `<div class="lflist">${L.findings.map(lfCard).join("")}</div>` : `<div class="empty">Zu diesem Paragraphen gibt es keine Befunde. Befunde entstehen, wenn sich beim Codieren Widersprüche, Lücken oder Zirkelverweise zeigen.</div>`;
}
function paraRefs(){
  const key = S.sel || `${S.gnr}/${S.pid}/ganz`;
  if (!(S.refs||{})[key]) loadRefs(key).then(() => { if (S.mode==="law" && S.ptab==="verweise") renderNorm(); });
  return `<p class="why">Folgenprüfung für ${esc(unitLabel(key))}: Diese Stellen verweisen darauf. Eine Änderung hier kann sie mitbetreffen.</p><div class="refbox">${refsHtml(key)}</div>`;
}

document.addEventListener("click", e => {
  const t = e.target.closest("[data-ptab],[data-pcsort]"); if (!t) return;
  if (t.dataset.ptab){ S.ptab = t.dataset.ptab; updateSide(); renderNorm(); renderPanel(); return; }
  if (t.dataset.pcsort){ S.pcSort = t.dataset.pcsort; renderNorm(); }
});
// Beim Wechsel des Paragraphen: Ansicht Text, Codierungsstand laden
const _openNormBase = openNorm;
openNorm = async function(pid, selKey){
  if (pid !== S.pid && !S.ptabKeep) S.ptab = "text";
  S.ptabKeep = false;
  await _openNormBase(pid, selKey); loadLeanLaw();
};
function loadLeanNorm(){
  if (S.mode!=="law" || !S.gnr || !S.pid || isDraftLaw()) return;
  const g = S.gnr, p = S.pid, k = g+"/"+p;
  if (S.leanNorms[k] && Date.now() - S.leanNorms[k].t < 120000) return;
  api(`/api/lean/norm?gnr=${g}&pid=${p}`).then(j => { S.leanNorms[k] = {...j, t: Date.now()};
    if (S.mode==="law" && S.gnr===g && S.pid===p && (j.units.length || j.findings.length || (S.ptab||"text")!=="text")) renderNorm(); }).catch(() => {});
}

// ---- v3: schlanke Beitragskarte. Oben: Art und Verfasser. Mitte: Inhalt. Unten: Bewertung. Alles Weitere unter „Mehr“.
function authorHtml(a){
  if (!a) return "";
  if (a.role==="deleted") return `<span class="who" style="color:var(--muted)">Gelöschtes Konto</span>`;
  if (a.role==="bot") return `<span class="who">${esc(a.name)}</span><span class="tag bot">KI-Bot</span>`;
  if (a.role==="org") return `<span class="who">${esc(a.name)}</span><span class="tag">Organisation${a.verified?", geprüft":""}</span>`;
  return `<span class="who">${esc(a.name)}</span>`;
}
function authorMore(a){
  if (!a || a.role!=="bot") return a && a.role==="org" ? `<p class="why">${esc(a.register||"")}${a.verified?", vom Admin geprüft":", noch nicht geprüft"}</p>` : "";
  const b = a.bot||{};
  return `<dl class="botbox"><dt>Auftraggeber</dt><dd>${esc(b.principal)}</dd><dt>Auftrag</dt><dd>${esc(b.mandate)}</dd><dt>Betreiber</dt><dd>${esc(b.operator)}</dd><dt>Modell</dt><dd>${esc(b.model)}</dd>${b.approved_at?`<dt>Zugelassen</dt><dd>${fmtDate(b.approved_at)}</dd>`:""}</dl>`;
}
function scoreHtml(c){
  const s = c.stats;
  if (!s.total) return "";
  return `<div class="score" title="Statistisch gesichert: mindestens ${pct(s.lower)} %"><span class="bar"><i style="width:${pct(s.share)}%"></i></span><span>${pct(s.share)} % Zustimmung bei ${s.total} ${s.total===1?"Stimme":"Stimmen"}${s.pw?`, Rang ${s.pw.rank} von ${s.pw.of} im Paarvergleich`:""}</span></div>`;
}
function cardHtml(c, opts={}){
  if (c.removed) return removedCard(c, opts);
  const own = S.user && c.author && c.author.id===S.user.id;
  const cur = unitOf(c.key), base = c.base || (cur && cur.t) || "";
  const changed = cur && c.base && cur.t !== c.base;
  const kind = c.type==="prop" ? propKind(c) : "Kommentar";
  const formOpen = S.formFor && S.formFor.cid===c.id;
  const st = c.stats.status && c.stats.status!=="Neu" ? `<span class="pill ${statusCls(c.stats.status)}">${c.stats.status}</span>` : "";
  return `<article class="card c-${c.type==="prop"?(isRepeal(c)?"del":"prop"):"com"}">
    <div class="chead"><span class="ctype">${kind}</span>${c.on_behalf ? onBehalfHtml(c) : authorHtml(c.author)}${st}${goldPill(c)}${own?'<span class="tag">Ihr Beitrag</span>':''}</div>
    ${opts.showAddr?`<button class="addr linkbtn" data-goto="${esc(c.key)}">${esc(c.where || c.key)}</button>`:""}
    ${c.w?`<div><span class="wq">„${esc(c.w.quote)}“</span></div>`:""}
    ${c.type==="prop" ? `<div class="diff">${propDiff(c, base, opts.compact)}</div>${changed?`<div class="note-box">Der Normtext wurde seit diesem Vorschlag geändert. Der Vergleich zeigt die Änderung gegenüber dem damaligen Wortlaut.</div>`:""}${c.why?`<p class="cwhy">${esc(whyText(c))}</p>`:""}` : `<div class="body">${esc(c.text)}</div>`}
    ${scoreHtml(c)}
    ${opts.compact?"":rateHtml(c)}
    ${opts.compact?"":(formOpen ? modTools(c, own) : `<details class="cmore"><summary>Mehr</summary>${authorMore(c.author)}${c.via==="api"?`<p class="why">Über die Schnittstelle eingereicht.</p>`:""}
      ${c.type==="prop" && (c.amend || /\/gesetz\/ganz$/.test(c.key)) ? `<details class="amend"><summary>Novellierungstext</summary>${c.amend?`<pre class="code">${esc(c.amend)}</pre>`:`<p class="why">Aufhebung der gesamten Rechtsvorschrift, siehe Gesetzesentwurf.</p>`}<div class="row">${c.amend?`<button class="linkbtn subtle" data-copy="${esc(c.amend)}">Kopieren</button>`:""}<button class="linkbtn subtle" data-draft="${c.id}">Als Gesetzesentwurf</button></div></details>` : ""}
      ${modTools(c, own)}</details>`)}
  </article>`;
}

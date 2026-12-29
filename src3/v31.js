// ---- v3.1: Ergebnisse der Oberflächen-Durchsicht (16.12.2026), siehe Projektdokument „v3-sitemap-workflow“.
// Grundsätze: eine Funktion an genau einer Stelle; der Seitentitel sagt, wo man ist; Farbe trägt Bedeutung
// (schwarz Beiträge, blau codiert, rot Befund oder Frist); leere Zustände zeigen den nächsten Schritt.

// 1. Paragraph: „Text“ und „Beiträge“ sind ein Ort. Die Seitenleiste zeigt wahlweise den gewählten Absatz oder den ganzen Paragraphen.
PTABS.splice(0, PTABS.length, ["text","Text und Beiträge"], ["codierung","Codierung"], ["befunde","Befunde"], ["verweise","Verweise"]);
function paraTabs(n){
  if (isDraftLaw()) return "";
  const pk = `${S.gnr}/${S.pid}`, contrib = S.data.filter(c => !c.removed && c.key.startsWith(pk+"/")).length;
  const L = leanNormData() || S.leanNorms[pk] || {units:[], findings:[]};
  const best = pickLeanUnit(L, pk);
  const badge = {text: contrib ? String(contrib) : "", codierung: best ? (L.depth ? LDP[L.depth.level] : best.depth && best.status==="ok" ? LDP[best.depth.level] : LUS[best.status]) : "", befunde: (L.findings||[]).length ? String(L.findings.length) : ""};
  return `<div class="ptabs" role="tablist" aria-label="Ansichten zu ${esc(n.label)}">${PTABS.map(([k,l]) => `<button role="tab" data-ptab="${k}" aria-selected="${(S.ptab||"text")===k}">${l}${badge[k]?`<span class="n">${esc(badge[k])}</span>`:""}</button>`).join("")}</div>`;
}
const _selectUnit31 = selectUnit;
selectUnit = function(key, w){ S.pscope = "abs"; return _selectUnit31(key, w); };
document.addEventListener("click", e => {
  const t = e.target.closest("[data-pscope]"); if (t){ S.pscope = t.dataset.pscope; renderPanel(); return; }
  // Handy: nach dem Antippen eines Absatzes zur Seitenleiste mit Beiträgen und Schreibfeld springen
  if (window.innerWidth < 900 && e.target.closest(".unit") && !window.getSelection().toString())
    setTimeout(() => { const p = $("panel"); if (p) p.scrollIntoView({behavior: "smooth", block: "start"}); }, 80);
});

function renderPanel(){
  const panel = $("panel");
  if (S.panel==="overview") return renderOverview(panel);
  if (S.panel==="bots") return renderBots(panel);
  if (S.panel==="gremium") return renderGremium(panel);
  if (S.panel==="account") return renderAccount(panel);
  if (S.panel==="how") return renderHow(panel);
  if (S.mode==="home" || !S.sel) return renderWelcome(panel);
  const u = unitOf(S.sel); if (!u) return renderWelcome(panel);
  const pk = `${S.gnr}/${S.pid}/`, whole = /\/ganz$/.test(S.sel);
  const absItems = S.data.filter(c => c.key===S.sel), paraItems = S.data.filter(c => c.key.startsWith(pk));
  const scope = S.pscope==="para" && !whole ? "para" : "abs";
  const here = scope==="para" ? paraItems : absItems;
  const nBots = here.filter(c => c.author && c.author.role==="bot").length;
  let items = S.showBots ? here : here.filter(c => !c.author || c.author.role!=="bot");
  const nAll = items.length, nProp = items.filter(c => c.type==="prop").length, nCom = items.filter(c => c.type==="com").length;
  if (S.filter!=="all") items = items.filter(c => c.type===S.filter);
  items.sort((a,b) => (b.stats.pw && a.stats.pw ? a.stats.pw.rank-b.stats.pw.rank : 0) || b.stats.score - a.stats.score);
  const props = absItems.filter(c => c.type==="prop" && !c.removed);
  const parLabel = (S.norms.find(x => x.pid===S.pid) || {}).label || "Paragraph";
  let html = `<div class="ph2"><h2>${esc(unitLabel(S.sel))}</h2>
    ${S.w ? `<p class="why">zu den markierten Wörtern <span class="wq">„${esc(S.w.quote)}“</span> <button type="button" class="linkbtn subtle" id="clearw">Markierung aufheben</button></p>`
      : ""}</div>
    ${composeHtml(u)}`;
  if (props.length >= 2 && S.user && S.user.can_rate){
    const pair = nextPair(props);
    if (S.compare && pair){
      const [a,b] = pair, ta = a.base || u.t, tb = b.base || u.t;
      html += `<div class="compare"><div class="lbl">Paarvergleich</div><div class="body">Welche Formulierung dient Wachstum und Wohlstand für alle besser? Tippen Sie auf eine.</div>
        <div class="pairs"><button data-pa="${a.id}" data-pb="${b.id}" data-win="${a.id}">${propDiff(a, ta)}</button><button data-pa="${a.id}" data-pb="${b.id}" data-win="${b.id}">${propDiff(b, tb)}</button></div>
        <div class="row" style="display:flex;gap:8px"><button class="btn ghost" data-pa="${a.id}" data-pb="${b.id}" data-win="0">Gleichwertig</button><button class="btn ghost" id="cmpclose">Abbrechen</button></div></div>`;
    } else html += `<div class="compare cmp2"><span>${props.length} Formulierungen konkurrieren${pair?"":", alle Paare verglichen"}</span>${pair?`<button class="btn ghost" id="cmpopen">Vergleichen</button>`:""}</div>`;
  }
  html += `<div class="bhead"><h3>Beiträge</h3>
      ${whole ? "" : `<div class="scope" role="group" aria-label="Umfang"><button data-pscope="abs" aria-pressed="${scope==="abs"}">Dieser Absatz <span>${absItems.length}</span></button><button data-pscope="para" aria-pressed="${scope==="para"}">Ganzer ${esc(parLabel)} <span>${paraItems.length}</span></button></div>`}</div>
    ${here.length ? `<div class="ftabs" role="group" aria-label="Art">${[["all","Alle",nAll],["prop","Vorschläge",nProp],["com","Kommentare",nCom]].map(([k,l,n]) =>
      `<button data-filter="${k}" aria-pressed="${S.filter===k}">${l} <span>${n}</span></button>`).join("")}${nBots ? `<label class="botchk"><input type="checkbox" id="showbots" ${S.showBots?"checked":""}> KI-Bots (${nBots})</label>` : ""}</div>` : ""}
    <div class="list">${items.length ? items.map(c => scope==="para" ? cardHtml({...c, where: unitLabel(c.key)}, {showAddr:true}) : cardHtml(c)).join("")
      : `<div class="empty">${here.length ? "Keine Beiträge für diese Auswahl." : scope==="para" ? `Zu ${esc(parLabel)} gibt es noch keine Beiträge.` : `Noch keine Beiträge zu diesem Absatz${S.w?" für die markierten Wörter":""}. Der erste Beitrag setzt oft den Ton: konkret, mit Begründung.`}</div>`}</div>`;
  panel.innerHTML = html;
}

// 2. Inhaltsverzeichnis: Legende für die drei Quadrate; am Handy standardmäßig eingeklappt
const _renderToc31 = renderToc;
renderToc = function(){
  _renderToc31();
  if (S.mode!=="law" || !S.law) return;
  const list = $("toc").querySelector(".toclist");
  if (list) list.insertAdjacentHTML("beforebegin", isDraftLaw()
    ? `<div class="toclegend"><span><span class="sq"><i class="c1"></i></span>mit Beiträgen</span></div>`
    : `<div class="toclegend"><span><span class="sq"><i class="c1"></i></span>Beiträge</span><span><span class="sq"><i class="lv"></i></span>codiert</span><span><span class="sq"><i class="fd"></i></span>Befund</span></div>`);
};
function tocCollapsed(){ try { const v = localStorage.getItem("or.toccol"); return v===null ? window.innerWidth < 900 : v==="1"; } catch(e){ return false; } }
function applySide(){
  const col = tocCollapsed();
  document.body.dataset.sidecol = col ? "1" : "0";
  $("sidetoggle").setAttribute("aria-expanded", String(!col));
  $("sidetoggle").textContent = col ? (window.innerWidth < 900 ? `Inhaltsverzeichnis${S.norms && S.norms.length ? ` (${nf(S.norms.length)} Normen)` : ""}` : "Inhalt zeigen") : "Inhaltsverzeichnis ausblenden";
  $("menubtn").setAttribute("aria-expanded", String(document.body.dataset.navopen==="1"));
}
applySide();

// 3. Seitentitel = aktuelle Unterseite (nicht der Bereich noch einmal)
const SUBLEAD = {
  "#/begutachtung/debatten": "Entwürfe, zu denen es Beiträge gibt: wo Stellungnehmer zurücknehmen, präzisieren oder ausweiten wollen.",
  "#/begutachtung/stellungnehmer": "",
  "#/code/register": "",
  "#/code/karte": "Welche Rechtsvorschriften durch Befunde miteinander verbunden sind.",
  "#/code/einheiten": "Alle codierten Stellen mit ihrem Prüfstand.",
  "#/code/agenten": "Wie KI-Agenten mitarbeiten: Zulassung, Schnittstelle, Regeln für die Codierung.",
};
function areaHead(area, title, lead){
  const grp = navGroups().find(g => g[0]===area), cur = currentHref();
  const act = grp && grp[3].find(x => x[1]===cur);
  if (act && act !== grp[3][0] && area !== "werkstatt"){ title = act[0]; lead = SUBLEAD[cur] !== undefined ? SUBLEAD[cur] : ""; }
  return `<div class="areahead"><h1>${title}</h1>${lead?`<p class="why">${lead}</p>`:""}</div>`;
}

// 4. Startseite: Suche oben ausblenden, solange die große Suche sichtbar ist (eine Suche je Bildschirm)
const _renderSide31 = renderSide;
renderSide = function(){ _renderSide31(); document.body.dataset.home = S.mode==="home" && !S.page && S.area==="home" ? "1" : "0"; };

// 5. Vorschläge im Katalog: dieselbe Karte wie überall, Ort als Link
function propCard(c){
  return cardHtml(c, {showAddr:true, compact:true})
    .replace(/<button class="addr linkbtn" data-goto="([^"]+)">/, (m, k) => `<a class="addr" href="#/g/${k}">`).replace(/(<a class="addr"[^>]*>[^<]*)<\/button>/, "$1</a>");
}

// 6. Debatte ohne Beiträge: nicht drei Nullen und eine leere Karte, sondern der nächste Schritt
const _renderDebatte31 = renderDebatte;
renderDebatte = function(){
  const d = S.deb;
  if (!d || d.error || (d.summary && d.summary.contributions) || S.debTab==="stellungnahmen") return _renderDebatte31();
  const left = daysLeft(d.deadline), open = d.draft && left!==null && left >= 0;
  return `<article class="legal doc debatte">
    <h1>${esc(d.title)}</h1>
    <div class="kmeta">${d.draft && left!==null ? `<span class="pill ${left<=3?"s-umstritten":"s-diskutiert"}">${left<0?"Begutachtung abgeschlossen":left===0?"Begutachtungsfrist endet heute":`Begutachtung noch ${left} ${left===1?"Tag":"Tage"}`}</span>` : ""}${followBtn("law", d.gnr, "linkbtn subtle")}${shareBtn("/e/"+d.gnr)}</div>
    <div class="debempty">
      <h2>Zu diesem ${d.draft?"Entwurf":"Gesetz"} gibt es hier noch keine Beiträge</h2>
      <p>Die Debatte entsteht aus Beiträgen am Text: Wer eine Stelle zurücknehmen, präzisieren oder ausweiten will, schreibt es direkt zum Absatz. ${open ? "Bis zum Ende der Begutachtungsfrist zählt jeder Beitrag." : "Kommentare und Vorschläge sind weiter möglich."}</p>
      <div class="row"><a class="btn" href="#/g/${d.gnr}">${d.draft?"Entwurf lesen und Stellung nehmen":"Text lesen und kommentieren"}</a>
        ${d.statements ? `<a class="btn ghost" href="#/debatte/${d.gnr}/stellungnahmen">${d.statements} Stellungnahmen beim Parlament</a>` : ""}</div>
    </div></article>`;
};

// 7. Bereich auch dann richtig markieren, wenn ein Entwurf (Geschäftszahl 9…) nicht geladen werden konnte
const _currentArea31 = currentArea;
currentArea = function(){
  if (S.mode==="law" && !S.law){ const g = (location.hash.split("/")[2] || ""); return /^9/.test(g) ? "begutachtung" : "recht"; }
  return _currentArea31();
};

// ---- v3.2 ----
// 8. Bereichsfarben: body trägt den aktuellen Bereich, damit Markierungen die Bereichsfarbe annehmen.
//    Handy: Suche im aufgeklappten Menü.
const _renderSide32 = renderSide;
renderSide = function(){
  _renderSide32();
  document.body.dataset.area = currentArea() || "";
  const nav = $("mainnav");
  if (nav && !nav.querySelector(".navsearch")) nav.insertAdjacentHTML("afterbegin",
    `<form class="navsearch" role="search"><input type="search" placeholder="Gesetz, Paragraph oder BGBl-Nummer" aria-label="Rechtsvorschrift suchen" value="${esc(S.cat.q||"")}"><button class="btn" type="submit">Suchen</button></form>`);
};
document.addEventListener("submit", async e => {
  const f = e.target.closest(".navsearch"); if (!f) return;
  e.preventDefault(); const q = f.querySelector("input").value.trim();
  S.cat.q = q; S.cat.browse = true; document.body.dataset.navopen = "0"; applySide();
  if (location.hash !== "#/recht") location.hash = "#/recht"; else { await loadCatalog(true); render(); }
});

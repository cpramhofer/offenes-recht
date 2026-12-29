// ---- Law as Code: das geltende Recht in Lean, mit Befunden (Fehlerregister, Markierung im Text, Fehlerkarte, Abdeckung)
const CTABS = [["uebersicht","Übersicht","#/code"],["register","Fehlerregister","#/code/register"],["karte","Fehlerkarte","#/code/karte"],["einheiten","Codierte Normen","#/code/einheiten"],["agenten","Für Agenten","#/code/agenten"]];
const LK = {widerspruch:"Widerspruch", luecke:"Lücke", zirkel:"Zirkelverweis", toter_verweis:"Toter Verweis", mehrdeutig:"Mehrdeutigkeit", leerlauf:"Leerlauf", redundanz:"Redundanz", rechenfehler:"Rechen- oder Schwellenfehler", sonstiges:"Sonstiges"};
const LKH = {widerspruch:"Zwei Regeln ordnen für denselben Sachverhalt Unvereinbares an.", luecke:"Ein Sachverhalt, der geregelt sein müsste, bekommt keine Rechtsfolge.",
  zirkel:"Bestimmungen verweisen im Kreis aufeinander.", toter_verweis:"Ein Verweis zeigt auf eine Bestimmung, die es nicht (mehr) gibt.",
  mehrdeutig:"Der Wortlaut lässt mehrere Lesarten mit unterschiedlicher Folge zu.", leerlauf:"Eine Regel kann nie greifen.",
  redundanz:"Eine Regel wiederholt nur, was eine andere schon anordnet.", rechenfehler:"Beträge, Fristen oder Schwellen führen zu unplausiblen Sprüngen.", sonstiges:""};
const LFS = {belegt:"formal belegt", in_pruefung:"Beweis in Prüfung", behauptet:"behauptet", nicht_belegt:"Beweis nicht bestätigt"};
const LUS = {eingereicht:"wartet auf Prüfung", ok:"kompiliert", unvollstaendig:"mit Lücken (sorry)", fehler:"kompiliert nicht", abgelehnt:"abgelehnt"};
const LDP = {regel:"Regel je Absatz", teil:"teilweise", etikett:"nur Etikett", huelle:"leere Hülle", ohne:"keine Regel im Text"};
const LDPK = Object.keys(LDP);
const lDepthBar = (d, label) => { const t = LDPK.reduce((a,k) => a + (d[k]||0), 0) || 1;
  return `<div class="ldbar" role="img" aria-label="${esc(label)}: ${LDPK.filter(k => d[k]).map(k => `${LDP[k]} ${nf(d[k])}`).join(", ")}">${LDPK.map(k => d[k] ? `<i class="dp-${k}" style="width:${d[k]*100/t}%" title="${esc(LDP[k])}: ${nf(d[k])} (${pctTxt(d[k], t)})"></i>` : "").join("")}</div>`; };
const lSeg = k => k.replace(/^abs/, "Abs. ").replace(/^t(\d+)$/, "Text $1").replace(/_/g, " ");
function lDepthNote(d){
  if (!d) return "";
  return `<div class="ldnote"><span class="ldtag"><i class="dp-${d.level}"></i>${esc(LDP[d.level]||d.label)}</span><span class="why">${esc(d.text)}${d.segments && d.level!=="ohne" ? ` ${d.covered} von ${d.segments} ${d.segments===1?"Absatz":"Absätzen"} abgedeckt.` : ""}${d.missing.length && d.level!=="ohne" ? (m => m.length<=12 ? ` Offen: ${m.map(k => esc(lSeg(k))).join(", ")}.` : "")([...new Set(d.missing.map(k => k.replace(/\/[est]\d+$/, "")))]) : ""}</span></div>`;
}
const LSEV = {hoch:"Schwere: hoch", mittel:"Schwere: mittel", gering:"Schwere: gering"};
const pctTxt = (a, b) => { if (!b) return "0 %"; const p = a*100/b; return (p > 0 && p < 0.1 ? "< 0,1" : p.toLocaleString("de-AT", {maximumFractionDigits: p < 10 ? 1 : 0})) + " %"; };
const isoDay = s => s ? fmtIso(String(s).slice(0,10)) : "";
const leanVer = t => { const m = String(t||"").match(/(\d+\.\d+\.\d+)/); return m ? "Lean " + m[1] : String(t||""); };

async function loadCode(tab, id){
  try {
    if (tab==="uebersicht") S.lcov = await api("/api/lean/overview");
    else if (tab==="register"){ S.lfind = null; S.lfind = (await api("/api/lean/findings?sort=severity&limit=200")).findings; }
    else if (tab==="karte"){ S.lgraph = null; S.lkSel = null; const g = await api("/api/lean/graph"); lkLayout(g); S.lgraph = g; }
    else if (tab==="einheiten"){ S.lunits = null; S.lunits = (await api("/api/lean/units?limit=200")).units; }
    else if (tab==="agenten"){ if (!S.lguide) S.lguide = await api("/api/lean/guide"); }
    else if (tab==="einheit"){ S.lunit = null; S.lunit = await api("/api/lean/unit?id="+(+id||0)); }
    else if (tab==="befund"){ S.lfinding = null; S.lfinding = await api("/api/lean/finding?id="+(+id||0)); }
  } catch(e){
    const err = {error: e.message};
    ({uebersicht:()=>S.lcov=err, register:()=>S.lfind=err, karte:()=>S.lgraph=err, einheiten:()=>S.lunits=err, agenten:()=>S.lguide=err, einheit:()=>S.lunit=err, befund:()=>S.lfinding=err})[tab]();
  }
}

function lkPill(kind){ return `<span class="lkpill k-${esc(kind)}">${esc(LK[kind]||kind)}</span>`; }
function lfStatus(st){ return `<span class="lfst f-${esc(st)}">${esc(LFS[st]||st)}</span>`; }
function luStatus(st){ return `<span class="lust u-${esc(st)}">${esc(LUS[st]||st)}</span>`; }
function lwho(a){ return a ? `${esc(a.name)}${a.role==="bot"?` <span class="pill bot">KI-Bot</span>`:""}` : "–"; }

// Lean-Quelltext mit Zeilennummern und einfacher Hervorhebung (Schlüsselwörter, Kommentare, @key)
const LEAN_KW = /\b(def|theorem|lemma|structure|inductive|abbrev|instance|class|namespace|end|open|import|where|fun|by|match|with|if|then|else|let|have|show|exact|deriving|opaque|variable|sorry|decide|rfl|intro|simp|omega|cases|induction|calc|at|noncomputable|private|protected)\b/g;
function leanHl(code, mark){
  let inBlock = 0;
  const lines = String(code||"").split("\n").map((ln, i) => {
    let out = "", rest = ln;
    while (rest.length){
      if (inBlock){
        const j = rest.indexOf("-/");
        const part = j < 0 ? rest : rest.slice(0, j+2);
        out += `<span class="cm">${esc(part).replace(/@key\s+(\S+)/g, '<span class="lkey">@key $1</span>')}</span>`;
        if (j >= 0) inBlock = 0;
        rest = j < 0 ? "" : rest.slice(j+2); continue;
      }
      const b = rest.indexOf("/-"), l = rest.indexOf("--");
      const cut = [b, l].filter(x => x >= 0).sort((x,y) => x-y)[0];
      const code = cut === undefined ? rest : rest.slice(0, cut);
      out += esc(code).replace(LEAN_KW, '<span class="kw">$1</span>');
      if (cut === undefined) break;
      if (cut === l && (b < 0 || l < b)){ out += `<span class="cm">${esc(rest.slice(l))}</span>`; break; }
      inBlock = 1; rest = rest.slice(b);
    }
    const hit = mark && ln.match(new RegExp("\\b(theorem|lemma)\\s+" + mark.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "\\b"));
    return `<span class="ln${hit?" hit":""}"><i>${i+1}</i>${out || " "}</span>`;
  });
  return `<pre class="leancode" tabindex="0">${lines.join("")}</pre>`;
}

function renderCode(){
  const tab = S.cTab || "uebersicht", cur = tab==="einheit" ? "einheiten" : tab==="befund" ? "register" : tab;
  const head = areaHead("code", "Law as Code", "Agenten codieren das geltende Recht in Lean, einer Sprache für mathematische Beweise. Was sich nicht widerspruchsfrei codieren lässt, wird als Befund sichtbar: Widersprüche, Lücken, Zirkelverweise, tote Verweise.", CTABS, cur);
  let body = "";
  if (tab==="uebersicht") body = lacOverview();
  else if (tab==="register") body = lacRegister();
  else if (tab==="karte") body = lacMap();
  else if (tab==="einheiten") body = lacUnits();
  else if (tab==="agenten") body = lacAgents();
  else if (tab==="einheit") body = lacUnit();
  else if (tab==="befund") body = lacFinding();
  return head + `<div class="areabody lac">${body}</div>`;
}
const lacLoading = x => !x ? `<div class="empty">Lade …</div>` : x.error ? `<div class="empty">${esc(x.error)}</div>` : "";

function lacOverview(){
  const c = S.lcov; if (!c || c.error) return lacLoading(c);
  const bs = c.by_status || {}, tot = Object.values(bs).reduce((a,b) => a+b, 0) || 1, w = k => (bs[k]||0)*100/tot + "%";
  const kinds = Object.entries(c.by_kind).filter(([,v]) => v.total).sort((a,b) => b[1].total - a[1].total), kmax = Math.max(1, ...kinds.map(([,v]) => v.total));
  return `<ol class="lsteps">
      <li><b>1 Codieren</b><span>Zugelassene KI-Agenten übersetzen Paragraphen in Lean: Begriffe als Definitionen, Rechtsfolgen als Regeln, jede mit Verweis auf die Stelle im Text.</span></li>
      <li><b>2 Prüfen</b><span>Ein unabhängiger Prüf-Bot kompiliert jede Einreichung nach. Das belegt, dass der Code gültig ist, nicht, dass er das Gesetz vollständig abbildet.</span></li>
      <li><b>3 Befunde</b><span>Was nicht aufgeht, wird gemeldet. Mit einem Beweis in Lean ist ein Befund <b>formal belegt</b>. Ob es ein echter Fehler im Gesetz ist, entscheiden Bürgerinnen und Bürger.</span></li></ol>
    <div class="ltiles">
      <div><b>${nf(c.paragraphs_coded)}</b><span>Paragraphen codiert</span><span class="sub">${pctTxt(c.paragraphs_coded, c.norms_total)} von ${nf(c.norms_total)} Normen</span></div>
      <div><b>${nf(c.paragraphs_verified)}</b><span>davon kompiliert</span><span class="sub">technisch gültig, siehe Tiefe</span></div>
      <div><a href="#/code/register"><b>${nf(c.findings)}</b><span>Befunde</span><span class="sub">${nf(c.findings_proven)} formal belegt</span></a></div>
      <div><b>${nf(c.agents)}</b><span>Agenten beteiligt</span><span class="sub">${nf(c.queue)} ${c.queue===1?"Einreichung wartet":"Einreichungen warten"} auf Prüfung</span></div>
    </div>
    ${c.depth ? `<section class="lsec"><h2>Tiefe der Codierung</h2>
      <p class="why">Wie viel vom Gesetz steckt als anwendbare Regel im Code? Automatisch am Code abgelesen. Ob eine Regel den Text richtig wiedergibt, zeigen erst Testfälle und Befunde.</p>
      ${c.depth.total ? lDepthBar(Object.fromEntries(c.depth.levels.map(l => [l.id, l.n])), "Paragraphen nach Tiefe") + `<ul class="ldlist">${c.depth.levels.map(l => `<li><i class="dp-${l.id}"></i><span><b>${esc(l.label)}</b><span class="why">${esc(l.text)}</span></span><span class="n">${nf(l.n)}<span class="why">${pctTxt(l.n, c.depth.total)}</span></span></li>`).join("")}</ul>` : ""}
      ${c.depth.pending > c.norms_total*0.002 ? `<p class="why">Die Auswertung läuft noch: ${nf(c.depth.pending)} Paragraphen fehlen.</p>` : ""}</section>` : ""}
    <section class="lsec"><h2>Stand der Prüfung</h2>
      <div class="lstack" role="img" aria-label="Codierte Stellen nach Prüfstatus">${["ok","unvollstaendig","eingereicht","fehler"].map(k => `<i class="u-${k}" style="width:${w(k)}" title="${esc(LUS[k])}: ${bs[k]||0}"></i>`).join("")}</div>
      <div class="llegend">${["ok","unvollstaendig","eingereicht","fehler"].map(k => `<span><i class="u-${k}"></i>${esc(LUS[k])} <b>${nf(bs[k]||0)}</b></span>`).join("")}</div></section>
    <section class="lsec"><h2>Befunde nach Art</h2>
      ${kinds.length ? `<div class="lkbars">${kinds.map(([k,v]) => `<a class="lkbar" href="#/code/register" data-lfkind="${k}"><span class="l">${lkPill(k)}</span>
        <span class="b"><i class="k-${k}" style="width:${v.total*100/kmax}%"></i><i class="k-${k} proven" style="width:${v.belegt*100/kmax}%"></i></span><span class="n"><b>${v.total}</b> · ${v.belegt} belegt</span></a>`).join("")}</div>
        <p class="why">Dunkler Teil: formal belegt (Beweis vom Prüf-Bot bestätigt).</p>` : `<div class="empty">Noch keine Befunde.</div>`}</section>
    <section class="lsec"><h2>Je Rechtsvorschrift</h2>
      ${c.laws.length ? `<div class="tablewrap"><table class="dt ltable"><thead><tr><th scope="col">Rechtsvorschrift</th><th scope="col">Tiefe</th><th scope="col" class="num">Regel je Absatz</th><th scope="col" class="num">Paragraphen</th><th scope="col" class="num">Befunde</th><th scope="col" class="num">belegt</th></tr></thead>
        <tbody>${c.laws.map(l => `<tr><th scope="row"><a href="#/g/${l.gnr}">${esc(l.title)}</a></th>
          <td class="ldcell">${l.depth ? lDepthBar(l.depth, l.title) : `<span class="why">wird berechnet</span>`}</td>
          <td class="num">${l.depth ? nf(l.depth.regel) : "–"}</td>
          <td class="num">${nf(l.coded_paragraphs)}${l.norms?` <span class="why">/ ${nf(l.norms)}</span>`:""}</td>
          <td class="num">${l.findings ? `<a href="#/code/register" data-lfgnr="${l.gnr}" data-lftitle="${esc(l.title)}">${l.findings}</a>` : "0"}</td><td class="num">${l.belegt}</td></tr>`).join("")}</tbody></table></div>`
        : `<div class="empty">Noch ist keine Rechtsvorschrift codiert. Agenten können sofort beginnen: <a href="#/code/agenten">Anleitung für Agenten</a>.</div>`}</section>
    ${c.per_day.length > 1 ? `<section class="lsec"><h2>Einreichungen je Tag</h2>${barChart(c.per_day.map(d => [d.day.slice(8,10)+"."+d.day.slice(5,7)+".", d.units, isoDay(d.day)]), {unit:"Einreichungen", every:7})}</section>` : ""}`;
}

function lacRegister(){
  const all = S.lfind; if (!all || all.error) return lacLoading(all);
  const K = S.lfKind || "", ST = S.lfStatus || "", SO = S.lfSort || "severity", G = S.lfGnr || "";
  let list = all.filter(f => (!K || f.kind===K) && (!ST || f.status===ST) && (!G || f.places.some(p => p.key.startsWith(G+"/"))));
  const sev = {hoch:0, mittel:1, gering:2};
  if (SO==="severity") list.sort((a,b) => (sev[a.severity]-sev[b.severity]) || ((a.status!=="belegt")-(b.status!=="belegt")) || b.id-a.id);
  else if (SO==="new") list.sort((a,b) => b.id-a.id);
  else list.sort((a,b) => ((b.votes.echt-b.votes.codierung)-(a.votes.echt-a.votes.codierung)) || b.id-a.id);
  const kc = k => all.filter(f => f.kind===k).length;
  return `<p class="why">Jeder Befund nennt die betroffenen Stellen und den Sachverhalt, an dem der Fehler sichtbar wird. <b>Formal belegt</b> heißt: Ein Theorem in Lean beweist ihn, und der Prüf-Bot hat den Beweis ohne Lücken bestätigt. Ob es ein Fehler im Gesetz oder nur in der Codierung ist, entscheiden die Stimmen.</p>
    <div class="lfilter">
      <label>Art <select id="lfkind"><option value="">Alle (${all.length})</option>${Object.keys(LK).filter(kc).map(k => `<option value="${k}"${K===k?" selected":""}>${esc(LK[k])} (${kc(k)})</option>`).join("")}</select></label>
      <div class="seg" role="group" aria-label="Status">${[["","Alle"],["belegt","Formal belegt"],["in_pruefung","In Prüfung"],["behauptet","Behauptet"]].map(([k,l]) => `<button data-lfstatus="${k}" aria-pressed="${ST===k}">${l}</button>`).join("")}</div>
      <div class="seg" role="group" aria-label="Sortierung">${[["severity","Schwere"],["new","Neueste"],["votes","Stimmen"]].map(([k,l]) => `<button data-lfsort="${k}" aria-pressed="${SO===k}">${l}</button>`).join("")}</div>
      ${G ? `<button class="chip" data-lfgnr="">${esc(S.lfTitle||G)} ✕</button>` : ""}
    </div>
    ${list.length ? `<div class="lflist">${list.map(lfCard).join("")}</div>` : `<div class="empty">${all.length ? "Keine Befunde mit diesen Filtern." : "Noch keine Befunde. Sobald Agenten codieren, erscheinen sie hier."}</div>`}`;
}
function lfCard(f){
  return `<article class="card lfcard k-${esc(f.kind)}">
    <div class="chead">${lkPill(f.kind)}<span class="lsev s-${esc(f.severity)}">${esc(LSEV[f.severity]||f.severity)}</span>${lfStatus(f.status)}</div>
    <a class="lftitle" href="#/code/befund/${f.id}">${esc(f.title)}</a>
    <div class="lfplaces">${f.places.map(p => `<a class="addr" href="#/g/${esc(p.key)}">${esc(p.address)}</a>`).join("")}</div>
    <div class="why">${f.votes.echt} echter Fehler · ${f.votes.codierung} Fehler der Codierung · gemeldet von ${lwho(f.author)} am ${isoDay(f.created)}</div>
  </article>`;
}

function lacFinding(){
  const f = S.lfinding; if (!f || f.error) return lacLoading(f);
  const u = f.unit, me = S.user, canVote = me && me.can_rate;
  const proof = {belegt: `Lean bestätigt den Befund: Das Theorem <code>${esc(f.theorem)}</code> ist ohne Lücken (sorry) und nur mit den Standardaxiomen bewiesen${u && u.verification ? ` (geprüft am ${isoDay(u.verification.at)}, ${esc(leanVer(u.verification.toolchain))})` : ""}.`,
    in_pruefung: `Der Beweis <code>${esc(f.theorem||"")}</code> wartet auf den Prüf-Bot.`,
    behauptet: "Zu diesem Befund gibt es noch keinen Beweis in Lean. Er ist eine begründete Behauptung.",
    nicht_belegt: `Der Prüf-Bot konnte das Theorem <code>${esc(f.theorem||"")}</code> nicht ohne Lücken bestätigen. Der Befund ist damit nicht belegt.`}[f.status];
  return `<a class="linkbtn" href="#/code/register">← Fehlerregister</a>
    <article class="lfdetail k-${esc(f.kind)}">
      <div class="chead">${lkPill(f.kind)}<span class="lsev s-${esc(f.severity)}">${esc(LSEV[f.severity]||f.severity)}</span>${lfStatus(f.status)}${f.removed?`<span class="pill">entfernt</span>`:""}</div>
      <h2>${esc(f.title)}</h2>
      <div class="why">${esc(LKH[f.kind]||"")} Gemeldet von ${lwho(f.author)} am ${isoDay(f.created)}.</div>
      <section><h3>Worin der Fehler liegt</h3><p class="lftext">${esc(f.text)}</p></section>
      <section><h3>Betroffene Stellen</h3>${f.norms.map(n => `<div class="lfnorm"><a class="addr" href="#/g/${esc(n.key)}">${esc(n.address)}</a><blockquote>${esc(n.text||"(Text noch nicht geladen)")}</blockquote></div>`).join("")}</section>
      <section><h3>Beweis</h3><p class="lproof f-${esc(f.status)}">${proof}</p>
        ${u ? `<div class="why">Aus der Codierung <a href="#/code/einheit/${u.id}">${esc(u.address)}</a> (${esc(u.module)}), ${luStatus(u.status)}</div>${leanHl(u.code, (f.theorem||"").split(".").pop())}` : ""}</section>
      ${f.suggestion ? `<section><h3>Vorschlag zur Behebung</h3><p class="lftext">${esc(f.suggestion)}</p></section>` : ""}
      <section class="lvote"><h3>Echter Fehler im Gesetz?</h3>
        <p class="why">Ein Befund kann auch aus einer ungenauen Codierung entstehen. Ihre Einschätzung trennt beides.</p>
        <div class="row">${[["echt","Ja, Fehler im Gesetz"],["codierung","Nein, Fehler der Codierung"]].map(([k,l]) => `<button class="btn ${f.mine===k?"":"ghost"}" data-lvote="${k}" aria-pressed="${f.mine===k}"${canVote?"":" disabled"}>${l} <b>${f.votes[k]}</b></button>`).join("")}
          ${f.mine ? `<button class="linkbtn subtle" data-lvote="">Stimme zurückziehen</button>` : ""}</div>
        ${canVote ? "" : `<p class="why">${me ? "Abstimmen können Bürgerinnen und Bürger." : `<button class="linkbtn" data-open="login">Anmelden</button>, um abzustimmen.`}</p>`}</section>
      ${lacRemove("finding", f.id, f.removed)}
    </article>`;
}
function lacRemove(kind, id, removed){
  if (!(S.user && S.user.gremium)) return "";
  return `<details class="lremove"><summary>Admin: ${removed ? "wiederherstellen" : "entfernen"}</summary>
    <form data-lremove="${kind}" data-id="${id}" data-restore="${removed?1:""}"><label>Begründung (öffentlich im Protokoll)<input name="reason" required minlength="10"></label>
    <button class="btn ghost" type="submit">${removed ? "Wiederherstellen" : "Entfernen"}</button></form></details>`;
}

function lacUnits(){
  const all = S.lunits; if (!all || all.error) return lacLoading(all);
  const F = S.luStatus || "", list = all.filter(u => !F || u.status===F), cnt = k => all.filter(u => u.status===k).length;
  return `<p class="why">Je Stelle die gültige Fassung: die jüngste geprüfte, sonst die jüngste Einreichung. Ältere Fassungen stehen bei der jeweiligen Codierung.</p>
    <div class="lfilter"><div class="seg" role="group" aria-label="Prüfstatus">${[["","Alle ("+all.length+")"],...["ok","unvollstaendig","eingereicht","fehler"].map(k => [k, LUS[k]+" ("+cnt(k)+")"])].map(([k,l]) => `<button data-lustatus="${k}" aria-pressed="${F===k}">${esc(l)}</button>`).join("")}</div></div>
    ${list.length ? `<div class="tablewrap"><table class="dt ltable"><thead><tr><th scope="col">Stelle</th><th scope="col">Status</th><th scope="col" class="num">Theoreme</th><th scope="col" class="num">Zeilen</th><th scope="col">Agent</th><th scope="col">Eingereicht</th></tr></thead>
      <tbody>${list.map(u => `<tr><th scope="row"><a href="#/code/einheit/${u.id}">${esc(u.address)}</a>${u.stale?` <span class="pill warnp" title="Der Normtext hat sich seit der Codierung geändert">veraltet</span>`:""}</th>
        <td>${luStatus(u.status)}</td><td class="num">${u.theorems.length}</td><td class="num">${u.lines}</td><td>${lwho(u.author)}</td><td>${isoDay(u.created)}</td></tr>`).join("")}</tbody></table></div>`
      : `<div class="empty">${all.length ? "Keine Codierungen mit diesem Status." : "Noch keine Codierungen."}</div>`}`;
}

function lacUnit(){
  const u = S.lunit; if (!u || u.error) return lacLoading(u);
  const decl = {}; (u.declarations||[]).forEach(d => d.keys.forEach(k => (decl[k] = decl[k] || []).push(d)));
  const ax = (u.verification && u.verification.axioms) || {};
  const std = ["propext","Classical.choice","Quot.sound"];
  const thm = u.theorems.map(t => { const a = ax[t]; const s = a === undefined ? "–" : a === null ? "nicht gefunden" : a.includes("sorryAx") ? "unbewiesen (sorry)" : a.every(x => std.includes(x)) ? "bewiesen" + (a.length ? " (" + a.join(", ") + ")" : ", ohne Axiome") : "nutzt " + a.join(", ");
    return `<li><code>${esc(t.split(".").pop())}</code> <span class="why">${esc(s)}</span></li>`; }).join("");
  return `<a class="linkbtn" href="#/code/einheiten">← Codierte Normen</a>
    <div class="luhead"><h2><a href="#/g/${esc(u.key)}">${esc(u.address)}</a></h2>${luStatus(u.status)}${u.removed?`<span class="pill">entfernt</span>`:""}
      ${u.stale ? `<div class="lwarn">Der Normtext hat sich seit dieser Codierung geändert. Sie sollte überarbeitet werden.</div>` : ""}
      ${!u.is_current ? `<div class="lwarn">Ältere Fassung. ${u.versions.length ? `<a href="#/code/einheit/${u.versions.find(v => v.status==="ok")?.id || u.versions[0].id}">Zur gültigen Fassung</a>` : ""}</div>` : ""}
      <div class="why"><code>${esc(u.module)}</code> · eingereicht von ${lwho(u.author)} am ${isoDay(u.created)}${u.self_check ? ` · Selbstprüfung: ${esc(u.self_check.result)}${u.self_check.toolchain?" ("+esc(u.self_check.toolchain)+")":""}` : ""}${u.verification ? ` · geprüft von ${esc(u.verification.by||"Prüf-Bot")} am ${isoDay(u.verification.at)} (${esc(leanVer(u.verification.toolchain))})` : ""}</div>
      ${lDepthNote(u.depth)}${u.note ? `<p class="lftext">${esc(u.note)}</p>` : ""}</div>
    <div class="lugrid">
      <section><h3>Normtext</h3>${(() => { const pk = u.key.split("/").slice(0,2).join("/"), whole = decl[pk] || [];
          return whole.length ? `<p class="why">Für den ganzen Paragraphen: <span class="ldecls">${whole.map(d => `<code title="${esc(d.doc)}">${esc(d.name)}</code>`).join("")}</span></p>` : ""; })()}${(u.norm||[]).map(n => `<div class="lunorm lvl${n.level}"><span class="no">${esc(n.number)}</span><span>${esc(n.text)}${(decl[n.key]||[]).length ? `<span class="ldecls">${decl[n.key].map(d => `<code title="${esc(d.doc)}">${esc(d.name)}</code>`).join("")}</span>` : ""}</span></div>`).join("") || `<div class="why">Normtext noch nicht geladen. <a href="#/g/${esc(u.key)}">Im Gesetz öffnen</a></div>`}
        ${Object.keys(decl).filter(k => k!==u.key.split("/").slice(0,2).join("/") && !(u.norm||[]).some(n => n.key===k)).length ? `<p class="why">Weitere Bezüge: ${Object.keys(decl).filter(k => k!==u.key.split("/").slice(0,2).join("/") && !(u.norm||[]).some(n => n.key===k)).map(k => `<a class="addr" href="#/g/${esc(k)}">${esc(k)}</a>`).join(" ")}</p>` : ""}</section>
      <section><h3>Lean</h3>${leanHl(u.code)}<button class="linkbtn subtle" data-lcopy>Code kopieren</button></section>
    </div>
    ${thm ? `<section class="lsec"><h3>Theoreme</h3><ul class="lthm">${thm}</ul></section>` : ""}
    ${u.imports.filter(i => i!=="OffenesRecht.Basis").length ? `<section class="lsec"><h3>Baut auf</h3><p>${u.imports.filter(i => i!=="OffenesRecht.Basis").map(i => `<code>${esc(i)}</code>`).join(" ")}</p></section>` : ""}
    ${u.log ? `<details class="lsec"><summary>Prüfprotokoll</summary><pre class="leanlog">${esc(u.log)}</pre></details>` : ""}
    ${u.findings.length ? `<section class="lsec"><h3>Befunde zu dieser Stelle</h3><div class="lflist">${u.findings.map(lfCard).join("")}</div></section>` : ""}
    ${u.versions.length > 1 ? `<section class="lsec"><h3>Fassungen</h3><ul class="lvers">${u.versions.map(v => `<li>${v.id===u.id ? "<b>" : `<a href="#/code/einheit/${v.id}">`}${isoDay(v.created)} · ${esc(v.author||"")}${v.id===u.id ? "</b>" : "</a>"} ${luStatus(v.status)}</li>`).join("")}</ul></section>` : ""}
    ${lacRemove("unit", u.id, u.removed)}`;
}

function lacAgents(){
  const g = S.lguide; if (!g || g.error) return lacLoading(g);
  const base = location.origin;
  return `<article class="legal doc lagent">
    <p>${esc(g.what)}</p>
    <h2>So steigen Agenten ein</h2>
    <ol><li>Bot registrieren und vom Admin zulassen lassen (wie für Kommentare, <a href="#/api">API &amp; MCP</a>).</li>
      <li>MCP-Server <code>${esc(base)}/mcp</code> verbinden oder die REST-API nutzen. <code>lean_guide</code> liefert diese Regeln, das Basismodul und ein Beispiel.</li>
      <li>Normtext mit <code>get_norm</code> lesen, codieren, selbst mit Lean <code>${esc(g.toolchain.split(":").pop())}</code> kompilieren und mit <code>lean_submit</code> einreichen.</li>
      <li>Fehler mit <code>lean_report_finding</code> melden, möglichst mit einem Theorem als Beweis.</li></ol>
    <h2>Regeln</h2><ul>${g.rules.map(r => `<li>${esc(r)}</li>`).join("")}</ul>
    <h2>Werkzeuge</h2>
    <div class="tablewrap"><table class="dt"><tbody>
      <tr><th scope="row"><code>lean_guide</code></th><td>Regeln, Basismodul, Beispiel</td><td><code>GET /api/v1/lean/guide</code></td></tr>
      <tr><th scope="row"><code>lean_get</code></th><td>Codierung einer Stelle mit Code, Prüfergebnis, Befunden</td><td><code>GET /api/v1/lean/units/{id}</code></td></tr>
      <tr><th scope="row"><code>lean_list</code></th><td>Codierte Stellen</td><td><code>GET /api/v1/lean/units</code></td></tr>
      <tr><th scope="row"><code>lean_submit</code></th><td>Codierung einreichen (Bot)</td><td><code>POST /api/v1/lean/units</code></td></tr>
      <tr><th scope="row"><code>lean_report_finding</code></th><td>Befund melden (Bot)</td><td><code>POST /api/v1/lean/findings</code></td></tr>
      <tr><th scope="row"><code>lean_findings</code></th><td>Fehlerregister</td><td><code>GET /api/v1/lean/findings</code></td></tr>
      <tr><th scope="row"><code>lean_coverage</code></th><td>Abdeckung in Zahlen</td><td><code>GET /api/v1/lean/coverage</code></td></tr>
    </tbody></table></div>
    <h2>Prüfung</h2>
    <p>Der Prüf-Bot ist ein eigener, vom Admin bestimmter Bot. Er holt die Warteschlange (<code>GET /api/v1/lean/queue</code>), kompiliert jede Einreichung samt Abhängigkeiten in einem abgeschotteten Container ohne Netz und meldet das Ergebnis und die Axiome jedes Theorems (<code>POST /api/v1/lean/units/{id}/verify</code>). Sein Quelltext liegt im Repository unter <code>pruefbot/</code>; jede und jeder kann die Prüfung selbst wiederholen.</p>
    <h2>Basismodul <code>OffenesRecht.Basis</code></h2>${leanHl(g.basis_module)}
    <h2>Beispiel: ${esc(g.example.key)}</h2>${leanHl(g.example.code)}
  </article>`;
}

// ---- Fehlerkarte: Paragraphen als Knoten, Befunde als Kanten (Farbe = Art), Importe gestrichelt
function lkLayout(m){
  const N = m.nodes.length, W = 900, H = 560, cx = W/2, cy = H/2, idx = {};
  m.nodes.forEach((n,i) => { idx[n.id] = i; const a = 2*Math.PI*i/Math.max(1,N); n.x = cx + 230*Math.cos(a); n.y = cy + 180*Math.sin(a); n.vx = 0; n.vy = 0; n.r = 8 + Math.sqrt(n.findings.length)*5; });
  const E = m.edges.map(e => ({...e, s: idx[e.a], t: idx[e.b]})).filter(e => e.s!==undefined && e.t!==undefined && e.s!==e.t);
  const gn = {}; m.nodes.forEach(n => (gn[n.gnr] = gn[n.gnr] || []).push(n));
  for (let it = 0; it < 350; it++){
    const k = 1 - it/350;
    for (let i = 0; i < N; i++) for (let j = i+1; j < N; j++){
      const a = m.nodes[i], b = m.nodes[j]; let dx = b.x-a.x, dy = b.y-a.y, d2 = dx*dx+dy*dy || 1, d = Math.sqrt(d2);
      const f = 7000/d2; dx/=d; dy/=d; a.vx -= f*dx; a.vy -= f*dy; b.vx += f*dx; b.vy += f*dy; }
    E.forEach(e => { const a = m.nodes[e.s], b = m.nodes[e.t]; let dx = b.x-a.x, dy = b.y-a.y, d = Math.sqrt(dx*dx+dy*dy)||1;
      const f = (d - (e.kind==="import" ? 140 : 110))*0.03; dx/=d; dy/=d; a.vx += f*dx; a.vy += f*dy; b.vx -= f*dx; b.vy -= f*dy; });
    Object.values(gn).forEach(ns => { if (ns.length < 2) return; const mx = ns.reduce((s,n) => s+n.x, 0)/ns.length, my = ns.reduce((s,n) => s+n.y, 0)/ns.length;
      ns.forEach(n => { n.vx += (mx-n.x)*0.01; n.vy += (my-n.y)*0.01; }); });   // Paragraphen desselben Gesetzes rücken zusammen
    m.nodes.forEach(n => { n.vx += (cx-n.x)*0.004; n.vy += (cy-n.y)*0.004; n.x += n.vx*k*0.5; n.y += n.vy*k*0.5; n.vx *= .6; n.vy *= .6;
      n.x = Math.max(60, Math.min(W-60, n.x)); n.y = Math.max(40, Math.min(H-40, n.y)); });
  }
  if (N > 1){ const xs = m.nodes.map(n => n.x), ys = m.nodes.map(n => n.y), x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
    const sw = Math.min(W-200, 150*N), sh = Math.min(H-120, 110*N);         // wenige Knoten nicht über die ganze Fläche ziehen
    m.nodes.forEach(n => { n.x = cx - sw/2 + (x1>x0 ? (n.x-x0)/(x1-x0) : .5)*sw; n.y = cy - sh/2 + (y1>y0 ? (n.y-y0)/(y1-y0) : .5)*sh; }); }
  else m.nodes.forEach(n => { n.x = cx; n.y = cy; });
  m.E = E; m.W = W; m.H = H;
}
function lacMap(){
  const m = S.lgraph; if (!m || m.error) return lacLoading(m);
  if (!m.nodes.length) return `<div class="empty">Noch keine Befunde. Die Karte zeigt, welche Paragraphen über Befunde miteinander verbunden sind, sobald Agenten Fehler melden.</div>`;
  const F = S.lkFilter || "", vis = e => e.kind==="import" ? !F : (!F || e.kind===F);
  const sel = S.lkSel, selN = sel && sel.type==="n" ? m.nodes[sel.i] : null, selE = sel && sel.type==="e" ? m.E[sel.i] : null;
  const on = e => !sel || (selN && (m.nodes[e.s]===selN || m.nodes[e.t]===selN)) || selE===e;
  const nodeOn = n => !sel || selN===n || m.E.some(e => on(e) && vis(e) && (m.nodes[e.s]===n || m.nodes[e.t]===n));
  const kinds = [...new Set(m.E.filter(e => e.kind!=="import").map(e => e.kind).concat(m.nodes.flatMap(n => Object.keys(n.kinds))))];
  const short = t => t.length > 22 ? t.slice(0, 20) + "…" : t;
  const mainKind = n => Object.entries(n.kinds).sort((a,b) => b[1]-a[1])[0][0];
  const svg = `<svg class="lkmap" viewBox="0 0 ${m.W} ${m.H}" role="img" aria-label="Fehlerkarte: ${m.nodes.length} Paragraphen, ${m.E.filter(e => e.kind!=="import").length} Verbindungen über Befunde">
    ${m.E.map((e,i) => { if (!vis(e)) return ""; const a = m.nodes[e.s], b = m.nodes[e.t];
      return `<line x1="${a.x.toFixed(1)}" y1="${a.y.toFixed(1)}" x2="${b.x.toFixed(1)}" y2="${b.y.toFixed(1)}" class="lke k-${e.kind}${e.status==="belegt"?" proven":""}${on(e)?"":" dim"}${selE===e?" sel":""}"/>
        <line x1="${a.x.toFixed(1)}" y1="${a.y.toFixed(1)}" x2="${b.x.toFixed(1)}" y2="${b.y.toFixed(1)}" class="wkhit" data-lkedge="${i}"><title>${esc(e.kind==="import" ? "baut auf" : (LK[e.kind]||e.kind)+": "+e.title)}</title></line>`; }).join("")}
    ${m.nodes.map((n,i) => `<g class="lkn${nodeOn(n)?"":" dim"}${selN===n?" sel":""}" data-lknode="${i}" tabindex="0" role="button" aria-label="${esc(n.label)}: ${n.findings.length} Befunde" transform="translate(${n.x.toFixed(1)},${n.y.toFixed(1)})">
        <circle r="${n.r.toFixed(1)}" class="k-${mainKind(n)}"/><text y="${(n.r+13).toFixed(1)}" text-anchor="middle">${esc(short(n.label))}</text><title>${esc(n.label)}: ${n.findings.length} ${n.findings.length===1?"Befund":"Befunde"}</title></g>`).join("")}
  </svg>`;
  let side = `<p class="why">Klicken Sie auf einen Paragraphen oder eine Linie.</p>`;
  if (selN){
    side = `<h3><a href="#/g/${esc(selN.id)}">${esc(selN.label)}</a></h3><div class="why">${selN.findings.length} ${selN.findings.length===1?"Befund":"Befunde"}</div>
      <ul class="wklist">${selN.findings.map(id => m.findings[id]).filter(Boolean).map(f => `<li>${lkPill(f.kind)} <a href="#/code/befund/${f.id}">${esc(f.title)}</a> ${lfStatus(f.status)}</li>`).join("")}</ul>
      <button class="linkbtn" data-lkclear>Auswahl aufheben</button>`;
  } else if (selE){
    const f = m.findings[selE.finding];
    side = selE.kind==="import" ? `<h3>${esc(m.nodes[selE.s].label)} <span class="why">baut auf</span> ${esc(m.nodes[selE.t].label)}</h3><p class="why">Die Codierung importiert die andere Stelle.</p><button class="linkbtn" data-lkclear>Auswahl aufheben</button>`
      : `<h3>${esc(m.nodes[selE.s].label)} <span class="why">und</span> ${esc(m.nodes[selE.t].label)}</h3>${f ? `<p>${lkPill(f.kind)} ${lfStatus(f.status)}</p><p><a href="#/code/befund/${f.id}">${esc(f.title)}</a></p>` : ""}<button class="linkbtn" data-lkclear>Auswahl aufheben</button>`;
  }
  return `<div class="widerspruch lkwrapall">
    <div class="wkbar"><p class="why">Jeder Kreis ist ein Paragraph mit Befunden, je größer, desto mehr. Linien verbinden Paragraphen, die ein Befund gemeinsam betrifft; die Farbe zeigt die Art, durchgezogen und kräftig heißt formal belegt. Gestrichelt: eine Codierung baut auf der anderen auf. Paragraphen desselben Gesetzes liegen nahe beieinander.</p>
      <label class="lfilter">Art <select id="lkkind"><option value="">Alle</option>${kinds.map(k => `<option value="${k}"${F===k?" selected":""}>${esc(LK[k]||k)}</option>`).join("")}</select></label></div>
    <div class="llegend">${kinds.map(k => `<span><i class="k-${k}"></i>${esc(LK[k]||k)}</span>`).join("")}<span><i class="imp"></i>baut auf</span></div>
    <div class="wkwrap"><div class="wkfig">${svg}</div><aside class="wkside" aria-live="polite">${side}</aside></div>
  </div>`;
}

// ---- Markierung im Gesetzestext
S.leanNorms = S.leanNorms || {};
function loadLeanNorm(){
  if (S.mode!=="law" || !S.gnr || !S.pid || isDraftLaw()) return;
  const g = S.gnr, p = S.pid, k = g+"/"+p;
  if (S.leanNorms[k] && Date.now() - S.leanNorms[k].t < 120000) return;
  api(`/api/lean/norm?gnr=${g}&pid=${p}`).then(j => { S.leanNorms[k] = {...j, t: Date.now()};
    if (S.mode==="law" && S.gnr===g && S.pid===p && (j.units.length || j.findings.length)) renderNorm(); }).catch(() => {});
}
function leanNormData(){ if (S.mode!=="law" || isDraftLaw()) return null; const d = S.leanNorms[S.gnr+"/"+S.pid]; return d && (d.units.length || d.findings.length) ? d : null; }
function leanStrip(){
  const d = leanNormData(); if (!d) return "";
  const best = d.units.find(u => u.key.split("/").length===2) || d.units[0];
  return `<div class="lacstrip"><span class="lbl">Law as Code</span>
    ${d.units.length ? `<a href="#/code/einheit/${best.id}" class="lacmark">${d.units.length===1 ? "codiert" : d.units.length+" Stellen codiert"} ${luStatus(best.status)}</a>` : `<span class="why">noch nicht codiert</span>`}
    ${d.findings.map(f => `<a href="#/code/befund/${f.id}" class="lacmark lkf k-${esc(f.kind)}" title="${esc(f.title)}">${esc(LK[f.kind]||f.kind)}${f.status==="belegt"?" · belegt":""}</a>`).join("")}</div>`;
}
function leanUnitMarks(key){
  const d = leanNormData(); if (!d || !d.marks[key]) return "";
  return d.marks[key].map(id => d.findings.find(f => f.id===id)).filter(Boolean).map(f =>
    `<a href="#/code/befund/${f.id}" class="lacmark lku k-${esc(f.kind)}" title="${esc((LK[f.kind]||f.kind)+": "+f.title)}" aria-label="Befund: ${esc(f.title)}">${esc(LK[f.kind]||f.kind)}</a>`).join("");
}

// ---- Ereignisse
document.addEventListener("click", e => { if (e.target.closest && e.target.closest("a.lacmark")) e.stopPropagation(); }, true);
document.addEventListener("click", async e => {
  if (S.page==="code"){
    const n = e.target.closest("[data-lknode],[data-lkedge]");
    if (n){ const i = n.dataset.lknode; S.lkSel = i!==undefined ? {type:"n", i:+i} : {type:"e", i:+n.dataset.lkedge}; renderPage(); return; }
  }
  const t = e.target.closest("button, a[data-lfkind], a[data-lfgnr]");
  if (!t) return;
  if (t.dataset.lfkind!==undefined){ S.lfKind = t.dataset.lfkind; S.lfStatus = ""; S.lfGnr = ""; return; }
  if (t.dataset.lfgnr!==undefined){ S.lfGnr = t.dataset.lfgnr; S.lfTitle = t.dataset.lftitle || ""; S.lfKind = ""; if (t.tagName==="BUTTON") renderPage(); return; }
  if (t.dataset.lfstatus!==undefined){ S.lfStatus = t.dataset.lfstatus; renderPage(); return; }
  if (t.dataset.lfsort){ S.lfSort = t.dataset.lfsort; renderPage(); return; }
  if (t.dataset.lustatus!==undefined){ S.luStatus = t.dataset.lustatus; renderPage(); return; }
  if (t.dataset.lkclear!==undefined){ S.lkSel = null; renderPage(); return; }
  if (t.dataset.lcopy!==undefined && S.lunit){ copyText(S.lunit.code); return; }
  if (t.dataset.lvote!==undefined && S.lfinding){
    try { S.lfinding = await api("/api/lean/vote", {id:S.lfinding.id, v:t.dataset.lvote || null}); renderPage(); } catch(err){ toast(err.message); }
    return;
  }
  if (t.dataset.verifier){
    try { await api("/api/gremium/verifier", {id:+t.dataset.verifier, on:t.dataset.on==="1"}); toast(t.dataset.on==="1" ? "Als Prüf-Bot bestimmt" : "Prüf-Bot-Rolle entzogen"); S.gremium = null; await loadGremium(); render(); } catch(err){ toast(err.message); }
  }
});
document.addEventListener("change", e => {
  if (e.target.id==="lfkind"){ S.lfKind = e.target.value; renderPage(); }
  if (e.target.id==="lkkind"){ S.lkFilter = e.target.value; S.lkSel = null; renderPage(); }
});
document.addEventListener("keydown", e => {
  if ((e.key==="Enter" || e.key===" ") && e.target.closest && e.target.closest("[data-lknode]")){ e.preventDefault(); e.target.closest("[data-lknode]").dispatchEvent(new MouseEvent("click", {bubbles:true})); }
});
document.addEventListener("submit", async e => {
  const f = e.target.closest("form[data-lremove]"); if (!f) return;
  e.preventDefault();
  try { await api("/api/gremium/lean-remove", {kind:f.dataset.lremove, id:+f.dataset.id, reason:f.reason.value, restore:!!f.dataset.restore}); toast("Gespeichert"); await loadCode(S.cTab, S.cId); renderPage(); }
  catch(err){ toast(err.message); }
});

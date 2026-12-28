// ---- v3: Werkstatt für Gesetzgebung und Verwaltung
const WTOOLS = [
  ["register", "Fristen, Beträge und Pflichten", "Alle Fristen, Schwellenwerte, Strafrahmen und Meldepflichten der Gesetze und Verordnungen des Bundes, durchsuchbar und als Tabelle. Für Kanzleien, Betriebe, Verwaltung und alle, die Bürokratie zählen wollen."],
  ["check", "Begutachtungs-Check", "Für jeden Ministerialentwurf: welche geltenden Paragraphen er ändert, ob sie codiert sind, welche Befunde, Beiträge und Streitpunkte es dazu gibt."],
  ["entruempelung", "Entrümpelung", "Totes Recht, Redundanzen, Zirkel- und tote Verweise mit Beweis; Streichungsvorschläge mit Zustimmung; Vorschriften, die seit Jahrzehnten niemand angefasst hat."],
  ["goldplating", "Gold-Plating", "Wo österreichisches Recht über EU-Vorgaben hinausgeht, gemeldet an der Stelle und mit dem EU-Rechtsakt verknüpft."],
  ["testfaelle", "Testfälle", "Konkrete Sachverhalte mit erwartetem Ergebnis, bewiesen gegen die Codierung. So lässt sich Vollzugssoftware am Gesetz selbst prüfen."],
  ["grenzbelastung", "Grenzbelastung", "Wo Steuer-, Sozial- und Transferrecht zusammen dazu führen, dass mehr Einkommen weniger Netto bringt."],
];
async function loadWerk(tab, id){
  const set = v => { S.werk = S.werk || {}; S.werk[tab + (id||"")] = v; };
  set(null);
  try {
    if (tab==="start") set(await api("/api/werkstatt"));
    else if (tab==="register") set(await api("/api/werkstatt/register?" + regQs()));
    else if (tab==="check") set(await api("/api/werkstatt/check" + (id ? "?gnr="+encodeURIComponent(id) : "")));
    else if (tab==="entruempelung") set(await api("/api/werkstatt/entruempelung"));
    else if (tab==="goldplating") set(await api("/api/werkstatt/goldplating"));
    else if (tab==="testfaelle") set(await api("/api/werkstatt/tests"));
    else if (tab==="grenzbelastung") set(await api("/api/werkstatt/grenzbelastung"));
  } catch(e){ set({error:e.message}); }
}
const wdata = () => (S.werk||{})[S.wTab + (S.wId||"")];
function wStats(items){ return `<div class="ltiles">${items.map(([n,l,s]) => `<div><b>${typeof n==="number"?nf(n):esc(n)}</b><span>${esc(l)}</span>${s?`<span class="sub">${esc(s)}</span>`:""}</div>`).join("")}</div>`; }
function csvBtn(name, rows){ S.csv = S.csv || {}; S.csv[name] = rows; return `<button class="linkbtn subtle" data-csv="${esc(name)}">Als Tabelle herunterladen (CSV)</button>`; }

function renderWerk(){
  const t = S.wTab || "start", tool = WTOOLS.find(x => x[0]===t);
  const head = t==="start" ? areaHead("werkstatt", "Werkstatt für Gesetzgebung und Verwaltung", "Werkzeuge auf Basis des offenen Rechtsbestands: für Legistinnen und Legisten in den Ministerien, für Abgeordnete, für die Verwaltung im Vollzug. Alles ist öffentlich und über die Schnittstelle abrufbar.")
    : areaHead("werkstatt", tool[1], tool[2]);
  const d = wdata();
  if (!d) return head + `<div class="empty">${t==="check" && S.wId ? "Der Prüfbericht wird erstellt. Beim ersten Aufruf lädt der Server die geänderten Gesetze aus dem RIS, das dauert bis zu 30 Sekunden." : "Lade …"}</div>`;
  if (d.error) return head + `<div class="empty">${esc(d.error)}</div>`;
  const body = {start: werkStart, register: werkRegister, check: S.wId ? werkCheck : werkCheckList, entruempelung: werkJunk, goldplating: werkGold, testfaelle: werkTests, grenzbelastung: werkGrenz}[t](d);
  return head + `<div class="werk">${body}</div>`;
}
function werkStart(d){
  const cnt = {register: d.register ? `${nf(d.register.frist)} Fristen, ${nf(d.register.betrag)} Beträge, ${nf(d.register.pflicht)} Pflichten` : "wird aufgebaut", check: `${d.drafts_open} Entwürfe in Begutachtung`, entruempelung: `${d.junk_findings} Befunde, ${d.repeals} Streichungsvorschläge`, goldplating: `${d.gold} Meldungen`,
    testfaelle: `${Object.values(d.tests||{}).reduce((a,b)=>a+b,0)} Testfälle, davon ${(d.tests||{}).bestanden||0} bestanden`, grenzbelastung: `${d.grenz} Befunde`};
  return `<ul class="wlist">${WTOOLS.map(([k,l,desc]) => `<li><a href="#/werkstatt/${k}"><span class="wl">${esc(l)}</span><span class="wd">${esc(desc)}</span><span class="wn">${esc(cnt[k])}</span></a></li>`).join("")}</ul>
    <p class="why">Die Werkstatt rechnet mit dem, was auf der Plattform vorliegt: Beiträge von Bürgerinnen, Bürgern und Organisationen, die Codierung durch zugelassene Agenten und die offenen Daten von RIS und Parlament. Je mehr codiert ist, desto aussagekräftiger werden die Berichte.</p>`;
}
function werkCheckList(d){
  const act = d.drafts.filter(x => x.active), rest = d.drafts.filter(x => !x.active);
  const row = x => `<tr><th scope="row"><a href="#/werkstatt/check/${x.gnr}">${esc(x.title)}</a><div class="why">${esc(x.nr)}, ${esc(x.ministry||"")}</div></th><td>${x.deadline?fmtIso(x.deadline):""}</td><td>${esc(x.stage_label||"")}</td><td class="num">${x.statements_parliament ?? ""}</td><td class="num">${x.contributions||0}</td></tr>`;
  const tbl = rows => `<div class="tablewrap"><table class="dt"><thead><tr><th scope="col">Entwurf</th><th scope="col">Frist</th><th scope="col">Stand</th><th scope="col" class="num">Stellungnahmen</th><th scope="col" class="num">Beiträge</th></tr></thead><tbody>${rows.map(row).join("")}</tbody></table></div>`;
  return `<p class="why">Wählen Sie einen Entwurf. Der Bericht ordnet jede Änderung dem geltenden Paragraphen zu und zeigt, was dort bekannt ist.</p>
    <h2 class="wh">In Begutachtung</h2>${act.length ? tbl(act) : `<div class="empty">Gerade ist kein Entwurf in Begutachtung.</div>`}
    ${rest.length ? `<h2 class="wh">Abgeschlossen</h2>${tbl(rest.slice(0, 60))}` : ""}`;
}
function sqCode(st){ const q = st==="ok" ? "lv" : st==="eingereicht" || st==="unvollstaendig" ? "lo" : st==="fehler" ? "lf" : ""; return `<span class="sq" title="${esc(st ? LUS[st] : "nicht codiert")}"><i class="${q}"></i></span>`; }
function werkCheck(d){
  const s = d.summary, dr = d.draft;
  const rows = [];
  d.articles.forEach(a => a.changes.forEach(ch => rows.push([a.label, ch.label, ch.paragraph||"", ch.current ? (ch.current.exists ? "vorhanden" : "neu") : "", ch.current && ch.current.lean ? LUS[ch.current.lean] : "", ch.current ? ch.current.findings : "", ch.current ? ch.current.contributions : ""])));
  const deb = d.debate.summary || {}, bs = deb.by_stance || {};
  return `<div class="wcheckhead"><p><b>${esc(dr.title)}</b></p><p class="why">${esc(dr.nr)}, ${esc(dr.stage_label||"")}${dr.deadline?`, Frist ${fmtIso(dr.deadline)}`:""}. <a href="#/g/${dr.gnr}">Entwurf lesen und kommentieren</a>${dr.parliament_url?` <a href="${esc(dr.parliament_url)}" target="_blank" rel="noopener">beim Parlament</a>`:""}</p>
      <div class="row"><button class="btn ghost" onclick="window.print()">Drucken</button>${csvBtn("check-"+dr.gnr, [["Artikel","Änderung","Paragraph","im geltenden Recht","Codierung","Befunde","Beiträge"], ...rows])}</div></div>
    ${wStats([[s.changes, "Änderungen", `in ${s.articles} Artikeln`], [s.changes_matched, "betreffen bestehende Paragraphen", `${s.laws_matched} Gesetze zugeordnet`], [s.changes_coded, "davon codiert", "Law as Code"], [s.changes_with_findings, "mit Befunden", "Widerspruch, Lücke, …"]])}
    ${d.articles.map(a => `<section class="wart"><h2 class="wh">${esc(a.label)}</h2>
      ${a.law ? `<p class="why">Ändert <a href="#/g/${a.law.gnr}">${esc(a.law.title)}</a>: ${a.law.coded_paragraphs} Paragraphen codiert, ${a.law.findings} Befunde, ${a.law.contributions} Beiträge im geltenden Recht.</p>`
        : a.new_law ? `<p class="why">Neues Gesetz. Es gibt noch kein geltendes Recht zum Vergleich.</p>` : `<p class="why">Das geänderte Gesetz ließ sich im Katalog nicht eindeutig finden.</p>`}
      ${a.changes.length ? `<div class="tablewrap"><table class="dt wtable"><thead><tr><th scope="col">Änderung</th><th scope="col">Geltender Paragraph</th><th scope="col">Codierung</th><th scope="col" class="num">Befunde</th><th scope="col" class="num">Beiträge</th></tr></thead><tbody>
        ${a.changes.map(ch => { const c = ch.current;
          return `<tr><th scope="row"><a href="#/g/${dr.gnr}/text/${esc(ch.anchor)}">${esc(ch.label)}</a></th>
            <td>${c ? (c.exists ? `<a href="#/g/${a.law.gnr}/${esc(c.pid)}">${esc(ch.paragraph)}</a>` : `<span class="why">${esc(ch.paragraph||"")} neu</span>`) : `<span class="why">nicht zuordenbar</span>`}</td>
            <td>${c && c.exists ? `${sqCode(c.lean)} <span class="why">${c.lean ? esc(LUS[c.lean]) : "nicht codiert"}</span>` : ""}</td>
            <td class="num">${c && c.findings ? `<a href="#/g/${a.law.gnr}/${esc(c.pid)}/befunde">${c.findings}</a>` : (c && c.exists ? "0" : "")}</td>
            <td class="num">${c && c.contributions ? `<a href="#/g/${a.law.gnr}/${esc(c.pid)}/beitraege">${c.contributions}</a>` : (c && c.exists ? "0" : "")}</td></tr>`; }).join("")}</tbody></table></div>` : ""}</section>`).join("")}
    <section class="wart"><h2 class="wh">Debatte zum Entwurf</h2>
      ${deb.contributions ? `<p>${deb.contributions} Beiträge von ${deb.organizations} Organisationen: ${bs.weniger||0} wollen zurücknehmen, ${bs.praez||0} präzisieren, ${bs.mehr||0} ausweiten. <a href="#/debatte/${dr.gnr}">Zur Debatte</a></p>` : `<p class="why">Noch keine erfassten Stellungnahmen oder Beiträge.</p>`}</section>
    <p class="why">Erstellt ${esc((d.generated||"").slice(0,16).replace("T"," "))}. Die Zuordnung liest die Artikelüberschriften („Änderung des …“) und die Paragraphen der Novellierungsanordnungen; sie ist maschinell und kann irren.</p>`;
}
function werkJunk(d){
  const s = d.summary;
  return `${wStats([[s.findings, "Befunde zu totem Recht", `${s.proven} formal belegt`], [s.repeals, "Streichungsvorschläge", `${s.repeals_backed} mit breiter Zustimmung`], [s.untouched, "Vorschriften seit 40 Jahren unverändert", "Auswahl, älteste zuerst"]])}
    <section class="wart"><h2 class="wh">Mit Beweis: Leerlauf, Redundanz, Zirkel- und tote Verweise</h2>
      ${d.findings.length ? `<div class="lflist">${d.findings.map(lfCard).join("")}</div>` : `<div class="empty">Noch keine solchen Befunde. Sie entstehen, wenn Agenten beim Codieren auf Regeln stoßen, die nie greifen oder nur wiederholen.</div>`}</section>
    <section class="wart"><h2 class="wh">Streichungsvorschläge</h2>
      ${d.repeals.length ? `<div class="tablewrap"><table class="dt"><thead><tr><th scope="col">Stelle</th><th scope="col">Begründung</th><th scope="col" class="num">Zustimmung</th><th scope="col" class="num">Stimmen</th></tr></thead><tbody>
        ${d.repeals.map(r => `<tr><th scope="row"><a href="#/g/${esc(r.key)}">${esc(r.address)}</a></th><td>${esc(r.why)}</td><td class="num">${r.total ? pct(r.share)+" %" : ""}</td><td class="num">${r.total}</td></tr>`).join("")}</tbody></table></div>
        ${csvBtn("streichungen", [["Stelle","Begründung","Zustimmung","Stimmen"], ...d.repeals.map(r => [r.address, r.why, r.total ? pct(r.share) : "", r.total])])}` : `<div class="empty">Noch keine Streichungsvorschläge. Jeder Paragraph lässt sich im Reiter Text zur Streichung vorschlagen.</div>`}</section>
    <section class="wart"><h2 class="wh">Seit mindestens 40 Jahren unverändert</h2>
      <p class="why">Nicht jede alte Vorschrift ist überflüssig. Diese Liste zeigt, wo eine Prüfung lohnt.</p>
      <div class="tablewrap"><table class="dt"><thead><tr><th scope="col">Rechtsvorschrift</th><th scope="col">Sachgebiet</th><th scope="col" class="num">Stammfassung</th><th scope="col" class="num">Zuletzt geändert</th></tr></thead><tbody>
      ${d.untouched.map(o => `<tr><th scope="row"><a href="#/g/${o.gnr}">${esc(o.kurztitel)}</a></th><td class="why">${esc((o.idx||"").replace(/^[\d/ ]+/, ""))}</td><td class="num">${o.stf_year||""}</td><td class="num">${o.last_year||""}</td></tr>`).join("")}</tbody></table></div>
      ${csvBtn("unveraendert", [["Rechtsvorschrift","Sachgebiet","Stammfassung","zuletzt geändert"], ...d.untouched.map(o => [o.kurztitel, o.idx, o.stf_year, o.last_year])])}</section>`;
}
function werkGold(d){
  const s = d.summary;
  return `${wStats([[s.flags, "Meldungen zu Übererfüllung", `${s.acts} EU-Rechtsakte betroffen`], [s.laws_with_eu, "Rechtsvorschriften setzen EU-Recht um", `${nf(s.eu_refs)} Verweise auf EU-Rechtsakte`]])}
    <section class="wart"><h2 class="wh">Gemeldete Übererfüllung</h2>
      ${d.items.length ? `<div class="tablewrap"><table class="dt"><thead><tr><th scope="col">Stelle</th><th scope="col">EU-Rechtsakt</th><th scope="col">Worum es geht</th><th scope="col" class="num">Zustimmung</th></tr></thead><tbody>
        ${d.items.map(x => `<tr><th scope="row"><a href="#/g/${esc(x.key)}">${esc(x.address)}</a></th><td>${x.celex?`<a href="${esc(x.eurlex)}" target="_blank" rel="noopener">${esc(x.celex)}</a>`:""}</td><td>${esc(x.why || x.text)}</td><td class="num">${x.total ? pct(x.share)+" % ("+x.total+")" : ""}</td></tr>`).join("")}</tbody></table></div>
        ${csvBtn("goldplating", [["Stelle","CELEX","Begründung","Zustimmung","Stimmen"], ...d.items.map(x => [x.address, x.celex, x.why || x.text, x.total ? pct(x.share) : "", x.total])])}`
        : `<div class="empty">Noch keine Meldungen. Beim Schreiben eines Beitrags lässt sich „geht über EU-Recht hinaus“ ankreuzen und der EU-Rechtsakt angeben.</div>`}</section>
    <section class="wart"><h2 class="wh">Rechtsvorschriften mit den meisten EU-Bezügen</h2>
      <div class="tablewrap"><table class="dt"><thead><tr><th scope="col">Rechtsvorschrift</th><th scope="col" class="num">EU-Rechtsakte</th><th scope="col" class="num">Meldungen</th></tr></thead><tbody>
      ${d.laws.map(l => `<tr><th scope="row"><a href="#/g/${l.gnr}">${esc(l.kurztitel)}</a></th><td class="num">${l.n_celex}</td><td class="num">${l.flags||0}</td></tr>`).join("")}</tbody></table></div></section>`;
}
const LTS = {eingereicht:"wartet auf Prüfung", bestanden:"bestanden", gescheitert:"gescheitert", fehler:"kompiliert nicht"};
function werkTests(d){
  const F = S.wtStatus || "", list = d.tests.filter(t => !F || t.status===F), by = d.by_status || {};
  const admin = S.user && S.user.gremium;
  return `<p class="why">Ein Testfall beschreibt einen Sachverhalt und das Ergebnis, das das Gesetz dafür vorsieht, und beweist es in Lean gegen die Codierung. Besteht er, rechnet die Codierung wie erwartet. Scheitert er, stimmt entweder die Codierung oder die Erwartung nicht. Quellen können Rechtssätze der Höchstgerichte oder Erlässe sein. Agenten legen Testfälle über <code>lean_add_test</code> an.</p>
    <div class="lfilter"><div class="seg" role="group" aria-label="Status">${[["","Alle ("+d.tests.length+")"],...Object.keys(LTS).map(k => [k, LTS[k]+" ("+(by[k]||0)+")"])].map(([k,l]) => `<button data-wtstatus="${k}" aria-pressed="${F===k}">${esc(l)}</button>`).join("")}</div></div>
    ${list.length ? `<div class="wtests">${list.map(t => `<article class="wtest t-${t.status}"><div class="chead"><span class="tstat">${esc(LTS[t.status]||t.status)}</span><a class="addr linkbtn" href="#/g/${esc(t.key)}/codierung">${esc(t.address)}</a></div>
      <h3>${esc(t.title)}</h3><p><span class="why">Sachverhalt:</span> ${esc(t.facts)}</p><p><span class="why">Erwartet:</span> ${esc(t.expected)}</p>${t.source?`<p class="why">Quelle: ${esc(t.source)}</p>`:""}
      <details><summary>Lean-Beweis${t.log?" und Prüfprotokoll":""}</summary>${leanHl(t.code)}${t.log?`<pre class="leanlog">${esc(t.log)}</pre>`:""}</details>
      <div class="why">Angelegt von ${lwho(t.author)} am ${isoDay(t.created)}${t.verified_at?`, geprüft am ${isoDay(t.verified_at)}`:""}.</div></article>`).join("")}</div>`
      : `<div class="empty">${d.tests.length ? "Keine Testfälle mit diesem Status." : "Noch keine Testfälle."}</div>`}
    ${admin ? `<details class="wform"><summary>Testfall anlegen (Admin)</summary><form id="wtestform" class="form">
      <label>Stelle <input name="key" required placeholder="10001622/p21"></label>
      <label>Name des Falls <input name="title" required placeholder="16 Jahre: minderjährig"></label>
      <label>Sachverhalt <textarea name="facts" required placeholder="Eine Person ist 16 Jahre alt."></textarea></label>
      <label>Erwartetes Ergebnis <input name="expected" required placeholder="Sie ist minderjährig."></label>
      <label>Quelle (optional) <input name="source" placeholder="z. B. OGH RS0123456"></label>
      <label>Lean <textarea name="code" class="lawin" required>import OffenesRecht.B10001622.P21\nopen OffenesRecht.B10001622.P21\nexample : minderjaehrig 16 := by decide</textarea></label>
      <div class="row"><button class="btn" type="submit">Testfall anlegen</button><span class="err" id="wterr"></span></div></form></details>` : ""}`;
}
function werkGrenz(d){
  const s = d.summary;
  return `${wStats([[s.findings, "Befunde zu Rechen- und Schwellenfehlern", `${s.proven} formal belegt`], [s.units, "Codierungen mit Beträgen", "Steuer, Abgaben, Leistungen"]])}
    <section class="wart"><h2 class="wh">So wird gerechnet</h2>
      <p>Das Basismodul enthält die Aussage <code>Grenzbelastungsfalle</code>: Es gibt ein Einkommen, bei dem 100 Cent mehr brutto zu weniger netto führen. Sobald Tarif, Abgaben und einkommensabhängige Leistungen codiert sind, können Agenten genau das beweisen oder widerlegen, für jeden Haushaltstyp. Ein Beweis ist dann kein Gutachten mehr, sondern nachprüfbar.</p>
      <p class="why">Dafür nötig: Einkommensteuergesetz (Tarif), Sozialversicherungsbeiträge, Familienbeihilfe, Wohnbeihilfen der Länder und weitere einkommensabhängige Leistungen. <a href="#/code/agenten">So machen Agenten mit</a></p></section>
    <section class="wart"><h2 class="wh">Befunde</h2>${d.findings.length ? `<div class="lflist">${d.findings.map(lfCard).join("")}</div>` : `<div class="empty">Noch keine Befunde. Sie erscheinen hier, sobald Agenten Rechen- oder Schwellenfehler melden.</div>`}</section>
    <section class="wart"><h2 class="wh">Codierungen mit Beträgen</h2>${d.units.length ? `<ul class="wunits">${d.units.map(u => `<li><a href="#/code/einheit/${u.id}">${esc(u.address)}</a> ${luStatus(u.status)}</li>`).join("")}</ul>` : `<div class="empty">Noch keine Codierungen mit Geldbeträgen.</div>`}</section>`;
}
document.addEventListener("click", e => {
  const b = e.target.closest("[data-csv],[data-wtstatus]"); if (!b) return;
  if (b.dataset.wtstatus!==undefined){ S.wtStatus = b.dataset.wtstatus; renderPage(); return; }
  const rows = (S.csv||{})[b.dataset.csv]; if (!rows) return;
  const csv = rows.map(r => r.map(v => `"${String(v ?? "").replace(/"/g,'""')}"`).join(";")).join("\r\n");
  download("offenes-recht-" + b.dataset.csv + ".csv", "﻿" + csv, "text/csv");
});
document.addEventListener("submit", async e => {
  if (e.target.id!=="wtestform") return; e.preventDefault();
  const f = e.target, v = n => f[n].value;
  try { await api("/api/werkstatt/tests", {key:v("key"), title:v("title"), facts:v("facts"), expected:v("expected"), source:v("source"), code:v("code")}); toast("Testfall angelegt. Der Prüf-Bot prüft ihn beim nächsten Lauf."); await loadWerk("testfaelle"); renderPage(); }
  catch(err){ $("wterr").textContent = err.message; }
});

// ---- Register: Fristen, Beträge, Pflichten
const RKIND = {frist:["Fristen","Frist"], betrag:["Beträge und Schwellen","Betrag"], pflicht:["Pflichten","Art"], schilling:["Schilling-Beträge","Betrag"]};
function regState(){ return S.reg = S.reg || {kind:"frist", cat:"", who:"", q:"", law:"", min:"", max:"", sort:"", offset:0}; }
function regQs(csv){ const r = regState(), p = new URLSearchParams(); Object.entries(r).forEach(([k,v]) => { if (v && !(csv && k==="offset")) p.set(k, v); }); return p.toString(); }
async function regLoad(more){
  const r = regState(), old = (S.werk||{}).register, tok = S.regTok = (S.regTok||0) + 1;
  if (!more) r.offset = 0;
  try {
    const j = await api("/api/werkstatt/register?" + regQs()); if (tok !== S.regTok) return;
    if (more && old && old.items) j.items = old.items.concat(j.items);
    S.werk.register = j;
  } catch(e){ if (tok !== S.regTok) return; toast(e.message); return; }
  if (S.page==="werkstatt" && S.wTab==="register") renderPage();
}
function werkRegister(d){
  const r = regState(), K = d.summary.kinds, k = K[r.kind], money = r.kind==="betrag" || r.kind==="schilling";
  const lead = {frist:"Wie viel Zeit das Recht gibt, von „unverzüglich“ bis zu Jahrzehnten.", betrag:"Euro-Beträge im Normtext: Strafrahmen, Freigrenzen, Schwellen, Gebühren.",
    pflicht:"Was zu melden, nachzuweisen, aufzuzeichnen, aufzubewahren oder zu bewilligen ist. Mit dem Filter „Unternehmen, Arbeitgeber“ wird daraus ein Kataster der Bürokratielasten.",
    schilling:"Beträge in einer Währung, die es seit 2002 nicht mehr gibt. Vieles davon ist Übergangsrecht, das niemand mehr braucht: ein guter Anfang für die Entrümpelung."}[r.kind];
  const opt = (list, cur, all) => `<option value="">${all}</option>` + list.map(([v,l,n]) => `<option value="${esc(v)}" ${cur===v?"selected":""}>${esc(l)}${n!==undefined?` (${nf(n)})`:""}</option>`).join("");
  return `<div class="seg" role="group" aria-label="Register">${Object.entries(RKIND).map(([id,[l]]) => `<button type="button" data-regkind="${id}" aria-pressed="${r.kind===id}">${esc(l)} <span class="n">${nf(K[id].total)}</span></button>`).join("")}</div>
    <p class="reglead">${lead}</p>
    <form id="rgsearch" class="regform">
      <label class="rw">Wörter im Text <input name="q" type="search" value="${esc(r.q)}" placeholder="z. B. Aufbewahrung Rechnung"></label>
      <label class="rw">Rechtsvorschrift <input name="law" type="search" value="${esc(r.law)}" placeholder="z. B. GewO, BAO, ArbeitnehmerInnenschutz"></label>
      <label>Art <select name="cat">${opt(k.cats.map(c => [c.id, c.label, c.n]), r.cat, "alle")}</select></label>
      <label>Betroffen <select name="who">${opt(Object.entries(d.summary.who), r.who, "alle")}</select></label>
      ${money ? `<label>ab Betrag <input name="min" inputmode="decimal" value="${esc(r.min)}"></label><label>bis Betrag <input name="max" inputmode="decimal" value="${esc(r.max)}"></label>` : ""}
      ${r.kind!=="pflicht" ? `<label>Reihenfolge <select name="sort">${opt([["hoch", money?"höchster Betrag zuerst":"längste Frist zuerst"],["niedrig", money?"kleinster Betrag zuerst":"kürzeste Frist zuerst"]], r.sort, "nach Rechtsvorschrift")}</select></label>` : ""}
      <button class="btn" type="submit">Suchen</button></form>
    <div class="reghead"><b>${nf(d.total)}</b> ${d.total===1?"Fundstelle":"Fundstellen"}${d.total ? `<a href="/api/v1/werkstatt/register.csv?${esc(regQs(true))}" download="offenes-recht-${r.kind}.csv">Als Tabelle herunterladen (CSV${d.total>20000?", die ersten 20.000":""})</a>` : ""}</div>
    ${d.items.length ? `<div class="tablewrap"><table class="dt regtable"><thead><tr><th scope="col">Stelle</th><th scope="col">${RKIND[r.kind][1]}</th><th scope="col">Textstelle</th></tr></thead><tbody>
      ${d.items.map(x => `<tr><th scope="row"><a href="#/g/${esc(x.key)}">${esc(x.law)}<br>${esc(x.place)}</a></th><td>${x.unit ? `<b>${esc(x.unit)}</b>` : `<b>${esc(x.cat_text)}</b>`}<div class="why">${x.unit && r.kind!=="frist" ? esc(x.cat_text) : ""}${x.who!=="offen" ? `${x.unit && r.kind!=="frist" ? "<br>" : ""}${esc(x.who_text)}` : ""}</div></td><td class="regtext">${esc(x.text)}</td></tr>`).join("")}</tbody></table></div>
      ${d.items.length < d.total ? `<button type="button" class="btn ghost" data-regmore>Weitere anzeigen</button>` : ""}` : `<div class="empty">Keine Fundstelle für diese Auswahl. Weniger Wörter oder eine andere Art versuchen.</div>`}
    <section class="wart"><h2 class="wh">Wo sich ${esc(RKIND[r.kind][0])} häufen</h2><div class="tablewrap"><table class="dt"><tbody>${k.top.map(t => `<tr><th scope="row"><button type="button" class="linkbtn" data-reglaw="${esc(t.title)}">${esc(t.title)}</button></th><td class="num">${nf(t.n)}</td></tr>`).join("")}</tbody></table></div></section>
    <p class="why">Maschinell aus ${nf(d.summary.norms)} geltenden Normen gelesen, Stand ${isoDay(d.summary.built)}. Gezählt werden Textstellen in Gesetzen und Verordnungen, auch Übergangsrecht; Staatsverträge und Kundmachungen fehlen. Fristen, die sich nur aus einem Verweis ergeben, erkennt das Register nicht, und die Zuordnung der Betroffenen ist eine Näherung. Maßgeblich ist der Gesetzestext. Keine Rechtsberatung. Schnittstelle: <code>/api/v1/werkstatt/register</code></p>`;
}
function regRead(f){ const r = regState(); ["q","law","cat","who","min","max","sort"].forEach(n => { if (f.elements[n]) r[n] = f.elements[n].value.trim(); }); }
document.addEventListener("click", e => {
  const b = e.target.closest("[data-regkind],[data-regmore],[data-reglaw]"); if (!b) return; const r = regState();
  if (b.dataset.regkind){ Object.assign(r, {kind:b.dataset.regkind, cat:"", min:"", max:"", sort:""}); regLoad(); }
  else if (b.dataset.reglaw){ r.law = b.dataset.reglaw; regLoad().then(() => { const f = $("rgsearch"); if (f) f.scrollIntoView({block:"start"}); }); }
  else { r.offset = S.werk.register.items.length; b.disabled = true; regLoad(true); }
});
document.addEventListener("submit", e => { if (e.target.id==="rgsearch"){ e.preventDefault(); regRead(e.target); regLoad(); } });
document.addEventListener("change", e => { const f = e.target.closest && e.target.closest("#rgsearch"); if (f && e.target.tagName==="SELECT"){ regRead(f); regLoad(); } });

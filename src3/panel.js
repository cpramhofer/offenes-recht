// ---- v3: Seitenleiste zum Absatz neu geordnet.
// Oben: worum es geht und was man tun kann (Vorschlag, Kommentar, Streichung). Darunter die Beiträge, ruhig und gleichförmig.
// Entfallen: der wiederholte Normtext (steht markiert in der Mitte), die URN, die Folgenprüfung (Reiter „Verweise“).
function rateHtml(c){
  const u = S.user, R = RATE[c.type], mine = S.myRatings[c.id];
  const own = u && c.author && c.author.id===u.id, can = u && u.can_rate && !own;
  const note = !u ? "" : u.role==="bot" ? "Bots bewerten nicht." : u.role==="org" ? "Organisationen bewerten nicht." : own ? "Ihr eigener Beitrag." : mine ? "Erneut tippen nimmt die Stimme zurück." : "";
  return `<div class="rate2" role="group" aria-label="${esc(R.q)}" title="${esc(R.q)}"><span class="rq">${c.type==="prop" ? "Fördert das Wohlstand für alle?" : "Hilft der Hinweis?"}</span>${R.opts.map(([k,l]) =>
    !u ? `<button type="button" data-open="login" title="Zum Bewerten anmelden">${l}</button>`
       : `<button type="button" data-rate="${c.id}" data-v="${k}" aria-pressed="${mine===k}" ${can?"":"disabled"}>${l}</button>`).join("")}${note?`<span class="note">${note}</span>`:""}</div>`;
}
function composeHtml(u){
  const me = S.user;
  if (!me) return `<div class="compose">
    <p>Besseren Wortlaut vorschlagen, kommentieren oder Streichung beantragen.</p>
    <div class="row"><button class="btn" data-open="register">Registrieren</button><button class="btn ghost" data-open="login">Anmelden</button></div></div>`;
  if (!me.can_post || u.whole || S.composeKey===S.sel) return `<div class="compose open">${formHtml(u)}${u.whole || !me.can_post ? "" : `<button type="button" class="linkbtn subtle" data-composeclose>Abbrechen</button>`}</div>`;
  return `<div class="compose"><div class="acts">
    <button class="btn" data-compose="prop">Wortlaut ändern</button>
    <button class="btn ghost" data-compose="com">Kommentieren</button>
    <button class="btn ghost" data-compose="del">Streichen</button></div></div>`;
}
function renderPanel(){
  const panel = $("panel");
  if (S.panel==="overview") return renderOverview(panel);
  if (S.panel==="bots") return renderBots(panel);
  if (S.panel==="gremium") return renderGremium(panel);
  if (S.panel==="account") return renderAccount(panel);
  if (S.panel==="how") return renderHow(panel);
  if (S.mode==="home" || !S.sel) return renderWelcome(panel);
  const u = unitOf(S.sel); if (!u) return renderWelcome(panel);
  const here = S.data.filter(c => c.key===S.sel);
  const nBots = here.filter(c => c.author && c.author.role==="bot").length;
  let items = S.showBots ? here : here.filter(c => !c.author || c.author.role!=="bot");
  const nAll = items.length, nProp = items.filter(c => c.type==="prop").length, nCom = items.filter(c => c.type==="com").length;
  if (S.filter!=="all") items = items.filter(c => c.type===S.filter);
  items.sort((a,b) => (b.stats.pw && a.stats.pw ? a.stats.pw.rank-b.stats.pw.rank : 0) || b.stats.score - a.stats.score);
  const props = here.filter(c => c.type==="prop" && !c.removed);
  let html = `<div class="ph2"><h2>${esc(unitLabel(S.sel))}</h2>
    ${S.w ? `<p class="why">zu den markierten Wörtern <span class="wq">„${esc(S.w.quote)}“</span> <button type="button" class="linkbtn subtle" id="clearw">Markierung aufheben</button></p>` : `<p class="why">Markieren Sie Wörter im Text, um genau diese zu kommentieren.</p>`}</div>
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
  html += `<div class="bhead"><h3>Beiträge</h3>${here.length ? `<div class="ftabs" role="group" aria-label="Filter">${[["all","Alle",nAll],["prop","Vorschläge",nProp],["com","Kommentare",nCom]].map(([k,l,n]) =>
      `<button data-filter="${k}" aria-pressed="${S.filter===k}">${l} <span>${n}</span></button>`).join("")}</div>` : ""}</div>
    ${nBots ? `<label class="botchk"><input type="checkbox" id="showbots" ${S.showBots?"checked":""}> Beiträge von KI-Bots zeigen (${nBots})</label>` : ""}
    <div class="list">${items.length ? items.map(c => cardHtml(c)).join("") : `<div class="empty">${here.length ? "Keine Beiträge für diesen Filter." : `Noch keine Beiträge zu ${esc(unitLabel(S.sel))}${S.w?" für die markierten Wörter":""}.`}</div>`}</div>`;
  panel.innerHTML = html;
}
document.addEventListener("click", e => {
  const t = e.target.closest("[data-compose],[data-composeclose]"); if (!t) return;
  if (t.dataset.compose){ S.composeKey = S.sel; S.formType = t.dataset.compose; }
  else S.composeKey = null;
  renderPanel();
  if (S.composeKey){ const f = document.querySelector("#form textarea"); if (f) f.focus(); }
});

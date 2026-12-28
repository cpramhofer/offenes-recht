// ---- v3: Startseite. Das Quadrat-Mosaik: jede Rechtsvorschrift ein Quadrat. Darunter: was gerade los ist.
function renderHub(){
  const st = S.cat.stats || {}, dr = (S.drafts || []).filter(d => d.active).sort((a,b) => (a.deadline||"").localeCompare(b.deadline||""));
  const lc = S.lcov || {};
  if (!S.mosaic) api("/api/mosaic").then(j => { S.mosaic = j; if (S.mode==="home" && !S.page && S.area==="home") renderHub(); }).catch(() => {});
  if (!S.homeFind) api("/api/lean/findings?sort=new&limit=4").then(j => { S.homeFind = j.findings; if (S.mode==="home" && !S.page && S.area==="home") renderHub(); }).catch(() => { S.homeFind = []; });
  const m = (S.mosaic||{}).counts || {};
  $("law").innerHTML = `<div class="home">
    <section class="hhero">
      <h1>${nf(st.laws || m.laws || 10700)} Rechtsvorschriften.<br>Jede davon offen für Ihre Verbesserung.</h1>
      <p class="lead">Bürgerinnen, Bürger und Organisationen kommentieren das Bundesrecht Absatz für Absatz, schlagen besseren Wortlaut vor und bewerten. Zugelassene KI-Agenten übersetzen es in überprüfbaren Code und machen Widersprüche sichtbar.</p>
      <form class="hubsearch" id="hubsearch" role="search"><label class="sr" for="hubq">Rechtsvorschrift suchen</label>
        <input id="hubq" type="search" placeholder="Titel, Abkürzung oder BGBl-Nummer, etwa ABGB oder Gewerbeordnung"><button class="btn" type="submit">Suchen</button></form>
    </section>
    <section class="hhow"><h2 class="sr">So machen Sie mit</h2>
      <ol class="steps">
        <li><b>Lesen</b><span>Rechtsvorschrift oder Entwurf wählen, Absatz anklicken oder Wörter markieren.</span></li>
        <li><b>Vorschlagen</b><span>Kommentar schreiben oder besseren Wortlaut vorschlagen, mit Begründung.</span></li>
        <li><b>Bewerten</b><span>Eine Frage für alle: Fördert es Wachstum und Wohlstand für alle?</span></li>
      </ol></section>
    <section class="mosaic" aria-labelledby="mosh"><h2 id="mosh" class="sr">Das Bundesrecht in Quadraten</h2>
      <div class="mosbands" id="mosbands"></div>
      <div class="moslegend"><span><i class="m0"></i>jede Rechtsvorschrift ein Quadrat</span><span><i class="m1"></i>mit Beiträgen <b>${nf(m.with_contributions||0)}</b></span><span><i class="m2"></i>codiert <b>${nf(m.coded||0)}</b></span><span><i class="m3"></i>mit Befund <b>${nf(m.with_findings||0)}</b></span></div>
      <div class="mostip" id="mostip" hidden></div>
    </section>
    <div class="hcols">
      <section><h2 class="ah a-begut"><a href="#/begutachtung">Jetzt in Begutachtung</a></h2>
        ${dr.length ? `<ul class="hlist">${dr.slice(0,6).map(d => { const l = daysLeft(d.deadline);
          return `<li><a href="#/g/${d.gnr}">${esc(d.title)}</a><span class="why">${esc(d.ministry||"")}${l!==null && l>=0 ? `, noch ${l} ${l===1?"Tag":"Tage"}` : ""}${d.contributions?`, ${d.contributions} Beiträge`:""}</span></li>`; }).join("")}</ul>` : `<p class="why">${S.drafts ? "Gerade ist kein Entwurf in Begutachtung." : "Lade die Entwürfe …"}</p>`}
        <a class="linkbtn" href="#/begutachtung">Alle Entwürfe</a></section>
      <section><h2 class="ah a-code"><a href="#/code/register">Neue Befunde aus Law as Code</a></h2>
        ${(S.homeFind||[]).length ? `<ul class="hlist">${S.homeFind.map(f => `<li><a href="#/code/befund/${f.id}">${esc(f.title)}</a><span class="why">${esc(f.kind_text)}${f.status==="belegt"?", formal belegt":""}, ${f.places.map(p => esc(p.address)).slice(0,2).join(", ")}</span></li>`).join("")}</ul>` : `<p class="why">${S.homeFind ? "Noch keine Befunde." : "Lade …"}</p>`}
        <a class="linkbtn" href="#/code">${nf(lc.paragraphs_coded||0)} Paragraphen codiert${lc.depth && lc.depth.total ? `, ${nf(lc.depth.levels[0].n)} davon mit Regel je Absatz` : ""}</a></section>
      <section><h2 class="ah a-werk"><a href="#/werkstatt">Werkstatt für Gesetzgebung</a></h2>
        <p>Begutachtungs-Check für jeden Entwurf, Entrümpelung mit Beweis, Gold-Plating, Testfälle für den Vollzug.</p>
        <a class="linkbtn" href="#/werkstatt">Zur Werkstatt</a></section>
    </div>

  </div>`;
  drawMosaic();
}
// Mosaik in neun Bändern nach den Hauptgruppen der RIS-Systematik (erste Ziffer des Sachgebiets)
const MBANDS = {"1":"Verfassung und Staat","2":"Justiz, Zivil- und Strafrecht","3":"Finanzen und Steuern","4":"Sicherheit und Verwaltung","5":"Wirtschaft und Energie",
  "6":"Arbeit, Soziales, öffentlicher Dienst","7":"Bildung, Wissenschaft, Kultur","8":"Gesundheit, Umwelt, Landwirtschaft","9":"Verkehr, Technik, Bauen"};
function mosaicBands(){
  const M = S.mosaic, n = M.gnr.length, out = [];
  M.areas.forEach(([start, code], i) => {
    const d = /^\d/.test(code||"") ? code[0] : "9", end = i+1 < M.areas.length ? M.areas[i+1][0] : n, last = out[out.length-1];
    if (last && last.d===d) last.end = end; else out.push({d, start, end});
  });
  return out;
}
function drawMosaic(){
  const box = $("mosbands"); if (!box || !S.mosaic) return;
  const M = S.mosaic, bands = mosaicBands();
  box.innerHTML = bands.map(b => { const f = M.flags.slice(b.start, b.end), act = f.length - (f.match(/0/g)||[]).length;
    return `<div class="mband"><div class="mbl"><b>${esc(MBANDS[b.d]||"Sonstiges")}</b><span>${nf(b.end-b.start)}${act?`, davon ${nf(act)} mit Aktivität`:""}</span></div><canvas class="mcv" data-s="${b.start}" data-e="${b.end}"></canvas></div>`; }).join("");
  const css = getComputedStyle(document.documentElement), col = k => css.getPropertyValue(k).trim();
  const C = {"0": col("--rule"), "1": col("--ink"), "2": col("--link"), "3": col("--accent")};
  const dpr = window.devicePixelRatio || 1;
  box.querySelectorAll("canvas.mcv").forEach(cv => {
    const s = +cv.dataset.s, e = +cv.dataset.e, W = cv.parentElement.clientWidth - (window.innerWidth < 700 ? 0 : 236);
    const sq = window.innerWidth < 700 ? 3 : 4, step = sq + 1, cols = Math.max(20, Math.floor(W / step)), rows = Math.ceil((e - s) / cols);
    cv.width = cols*step*dpr; cv.height = rows*step*dpr; cv.style.width = cols*step+"px"; cv.style.height = rows*step+"px";
    const x = cv.getContext("2d"); x.scale(dpr, dpr);
    for (let i = s; i < e; i++){ const k = i - s; x.fillStyle = C[M.flags[i]]; x.fillRect((k%cols)*step, Math.floor(k/cols)*step, sq, sq); }
    cv.dataset.cols = cols; cv.dataset.step = step;
  });
}
function mosaicHit(e){
  const cv = e.target.closest && e.target.closest("canvas.mcv"); if (!cv || !S.mosaic) return null;
  const r = cv.getBoundingClientRect(), step = +cv.dataset.step, cols = +cv.dataset.cols;
  const c = Math.floor((e.clientX - r.left)/step), i = +cv.dataset.s + Math.floor((e.clientY - r.top)/step)*cols + c;
  return c < cols && i < +cv.dataset.e ? {cv, g: S.mosaic.gnr[i], r} : null;
}
document.addEventListener("mousemove", e => {
  const tip = $("mostip"); if (!tip) return;
  const h = mosaicHit(e); if (!h){ tip.hidden = true; return; }
  const row = (S.cat.rows||[]).find(x => x.gnr===h.g), box = tip.parentElement.getBoundingClientRect();
  tip.hidden = false; tip.textContent = row ? (row.abk || row.kurztitel) : "Rechtsvorschrift öffnen";
  tip.style.left = (e.clientX - box.left + 12) + "px"; tip.style.top = (e.clientY - box.top + 14) + "px";
});
document.addEventListener("click", e => { const h = mosaicHit(e); if (h && h.g) go("#/g/" + h.g); });
let _mosT; window.addEventListener("resize", () => { clearTimeout(_mosT); _mosT = setTimeout(() => { if (S.mode==="home" && !S.page && S.area==="home") drawMosaic(); }, 150); });

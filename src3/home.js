// ---- v3: Startseite. Das Quadrat-Mosaik: jede Rechtsvorschrift ein Quadrat. Darunter: was gerade los ist.
function renderHub(){
  const st = S.cat.stats || {}, dr = (S.drafts || []).filter(d => d.active).sort((a,b) => (a.deadline||"").localeCompare(b.deadline||""));
  const lc = S.lcov || {};
  if (!S.mosaic) api("/api/mosaic").then(j => { S.mosaic = j; if (S.mode==="home" && !S.page && S.area==="home") drawMosaic(); }).catch(() => {});
  if (!S.homeFind) api("/api/lean/findings?sort=new&limit=4").then(j => { S.homeFind = j.findings; if (S.mode==="home" && !S.page && S.area==="home") renderHub(); }).catch(() => { S.homeFind = []; });
  const m = (S.mosaic||{}).counts || {};
  $("law").innerHTML = `<div class="home">
    <section class="hhero">
      <h1>${nf(st.laws || m.laws || 10700)} Rechtsvorschriften.<br>Jede davon offen für Ihre Verbesserung.</h1>
      <p class="lead">Bürgerinnen, Bürger und Organisationen kommentieren das Bundesrecht Absatz für Absatz, schlagen besseren Wortlaut vor und bewerten. Zugelassene KI-Agenten übersetzen es in überprüfbaren Code und machen Widersprüche sichtbar.</p>
      <form class="hubsearch" id="hubsearch" role="search"><label class="sr" for="hubq">Rechtsvorschrift suchen</label>
        <input id="hubq" type="search" placeholder="Titel, Abkürzung oder BGBl-Nummer, etwa ABGB oder Gewerbeordnung"><button class="btn" type="submit">Suchen</button></form>
    </section>
    <section class="mosaic" aria-labelledby="mosh"><h2 id="mosh" class="sr">Das Bundesrecht in Quadraten</h2>
      <canvas id="mosaic" role="img" aria-label="Jedes Quadrat ist eine Rechtsvorschrift, nach Sachgebiet geordnet. Eingefärbt sind Vorschriften mit Beiträgen, mit Codierung und mit Befunden."></canvas>
      <div class="moslegend"><span><i class="m0"></i>jede Rechtsvorschrift ein Quadrat, nach Sachgebiet geordnet</span><span><i class="m1"></i>mit Beiträgen <b>${nf(m.with_contributions||0)}</b></span><span><i class="m2"></i>codiert <b>${nf(m.coded||0)}</b></span><span><i class="m3"></i>mit Befund <b>${nf(m.with_findings||0)}</b></span></div>
      <div class="mostip" id="mostip" hidden></div>
    </section>
    <div class="hcols">
      <section><h2><a href="#/begutachtung">Jetzt in Begutachtung</a></h2>
        ${dr.length ? `<ul class="hlist">${dr.slice(0,6).map(d => { const l = daysLeft(d.deadline);
          return `<li><a href="#/g/${d.gnr}">${esc(d.title)}</a><span class="why">${esc(d.ministry||"")}${l!==null && l>=0 ? `, noch ${l} ${l===1?"Tag":"Tage"}` : ""}${d.contributions?`, ${d.contributions} Beiträge`:""}</span></li>`; }).join("")}</ul>` : `<p class="why">Gerade ist kein Entwurf in Begutachtung.</p>`}
        <a class="linkbtn" href="#/begutachtung">Alle Entwürfe</a></section>
      <section><h2><a href="#/code/register">Neue Befunde aus Law as Code</a></h2>
        ${(S.homeFind||[]).length ? `<ul class="hlist">${S.homeFind.map(f => `<li><a href="#/code/befund/${f.id}">${esc(f.title)}</a><span class="why">${esc(f.kind_text)}${f.status==="belegt"?", formal belegt":""}, ${f.places.map(p => esc(p.address)).slice(0,2).join(", ")}</span></li>`).join("")}</ul>` : `<p class="why">Noch keine Befunde.</p>`}
        <a class="linkbtn" href="#/code">${nf(lc.paragraphs_coded||0)} Paragraphen codiert, ${nf(lc.paragraphs_verified||0)} geprüft</a></section>
      <section><h2><a href="#/werkstatt">Werkstatt für Gesetzgebung</a></h2>
        <p>Begutachtungs-Check für jeden Entwurf, Entrümpelung mit Beweis, Gold-Plating, Testfälle für den Vollzug.</p>
        <a class="linkbtn" href="#/werkstatt">Zur Werkstatt</a></section>
    </div>
    <section class="hhow"><h2>So machen Sie mit</h2>
      <ol class="steps">
        <li><b>Lesen</b><span>Rechtsvorschrift oder Entwurf wählen, Absatz anklicken oder Wörter markieren.</span></li>
        <li><b>Vorschlagen</b><span>Kommentar schreiben oder besseren Wortlaut vorschlagen, mit Begründung.</span></li>
        <li><b>Bewerten</b><span>Eine Frage für alle: Fördert es Wachstum und Wohlstand für alle?</span></li>
      </ol>
      <p class="why"><a href="#/projekt">Mehr über das Projekt</a></p></section>
  </div>`;
  drawMosaic();
}
function drawMosaic(){
  const cv = $("mosaic"); if (!cv || !S.mosaic) return;
  const M = S.mosaic, n = M.gnr.length, W = cv.parentElement.clientWidth;
  const sq = W < 600 ? 2 : 4, gap = 1, step = sq + gap, cols = Math.floor(W / step), rows = Math.ceil(n / cols);
  const dpr = window.devicePixelRatio || 1;
  cv.width = cols*step*dpr; cv.height = rows*step*dpr; cv.style.width = cols*step+"px"; cv.style.height = rows*step+"px";
  const x = cv.getContext("2d"); x.scale(dpr, dpr);
  const css = getComputedStyle(document.documentElement), col = k => css.getPropertyValue(k).trim();
  const C = {"0": col("--rule"), "1": col("--ink"), "2": col("--link"), "3": col("--accent")};
  for (let i = 0; i < n; i++){ x.fillStyle = C[M.flags[i]]; x.fillRect((i%cols)*step, Math.floor(i/cols)*step, sq, sq); }
  cv.dataset.cols = cols; cv.dataset.step = step;
}
document.addEventListener("mousemove", e => {
  const cv = e.target.id==="mosaic" ? e.target : null, tip = $("mostip"); if (!tip) return;
  if (!cv || !S.mosaic){ tip.hidden = true; return; }
  const r = cv.getBoundingClientRect(), step = +cv.dataset.step, cols = +cv.dataset.cols;
  const i = Math.floor((e.clientY - r.top)/step)*cols + Math.floor((e.clientX - r.left)/step);
  const g = S.mosaic.gnr[i]; if (!g){ tip.hidden = true; return; }
  const row = (S.cat.rows||[]).find(x => x.gnr===g);
  tip.hidden = false; tip.textContent = row ? (row.abk || row.kurztitel) : "Rechtsvorschrift " + g + " öffnen";
  tip.style.left = (e.clientX - r.left + 12) + "px"; tip.style.top = (e.clientY - r.top + 12) + "px";
});
document.addEventListener("click", e => {
  if (e.target.id!=="mosaic" || !S.mosaic) return;
  const cv = e.target, r = cv.getBoundingClientRect(), step = +cv.dataset.step, cols = +cv.dataset.cols;
  const g = S.mosaic.gnr[Math.floor((e.clientY - r.top)/step)*cols + Math.floor((e.clientX - r.left)/step)];
  if (g) go("#/g/" + g);
});
window.addEventListener("resize", () => { if (S.mode==="home" && !S.page && S.area==="home") drawMosaic(); });

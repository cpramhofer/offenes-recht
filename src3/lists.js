// ---- v3: Entwürfe als ruhige Liste statt Kartenraster. Ganze Zeile klickbar, Status als Quadrat.
function draftCard(d){
  const left = daysLeft(d.deadline), open = d.active, href = d.url ? "#/g/"+d.gnr : d.parliament_url;
  const when = open ? (left===null ? "" : left<0 ? "Frist abgelaufen" : left===0 ? "endet heute" : `noch ${left} ${left===1?"Tag":"Tage"}`) : "";
  return `<article class="drrow${open && left!==null && left<=3 ? " urgent" : ""}">
    <span class="drnr">${esc(d.nr)}</span>
    <div class="drmain"><a class="drt" href="${esc(href)}"${d.url?"":` target="_blank" rel="noopener"`}>${esc(d.title)}</a>
      <div class="why">${open ? `${esc(d.ministry||"")}, Frist ${fmtIso(d.deadline)}` : stageLine(d)}</div></div>
    <div class="drstate">${open ? `<b>${when}</b>` : stagePill(d)}</div>
    <div class="drnums"><span title="Stellungnahmen beim Parlament"><b>${nf(d.statements_parliament||0)}</b> Stellungnahmen</span><span><b>${nf(d.contributions||0)}</b> Beiträge</span>${d.contributions ? `<a href="#/debatte/${d.gnr}">Debatte</a>` : ""}</div>
  </article>`;
}

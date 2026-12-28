// ---- v3: Navigation oben in zwei Zeilen – Hauptbereiche, darunter die Unterbereiche des aktuellen Bereichs.
// Links nur im Gesetz: das einklappbare Inhaltsverzeichnis.
const NAV = [
  ["recht", "Geltendes Recht", "#/recht", [["Rechtsvorschriften","#/recht"],["Das Recht in Zahlen","#/zahlen"]]],
  ["begutachtung", "Begutachtung", "#/begutachtung", [["Entwürfe","#/begutachtung"],["Debatten","#/begutachtung/debatten"],["Stellungnehmer","#/begutachtung/stellungnehmer"]]],
  ["code", "Law as Code", "#/code", [["Stand der Codierung","#/code"],["Befunde","#/code/register"],["Fehlerkarte","#/code/karte"],["Codierte Normen","#/code/einheiten"],["Für Agenten","#/code/agenten"]]],
  ["werkstatt", "Werkstatt", "#/werkstatt", [["Überblick","#/werkstatt"],["Fristen und Pflichten","#/werkstatt/register"],["Begutachtungs-Check","#/werkstatt/check"],["Entrümpelung","#/werkstatt/entruempelung"],["Gold-Plating","#/werkstatt/goldplating"],["Testfälle","#/werkstatt/testfaelle"],["Grenzbelastung","#/werkstatt/grenzbelastung"]]],
  ["info", "Über", "#/projekt", [["Das Projekt","#/projekt"],["API und MCP","#/api"],["Moderation","#/moderation"],["Impressum","#/impressum"],["Datenschutz","#/datenschutz"]]],
];
const KONTONAV = ["konto", "Ihr Konto", "#/konto", [["Aktivitäten","#/konto"],["Einstellungen","#/konto/einstellungen"]]];
const ADMINNAV = ["admin", "Admin", "#/admin", [["Anträge","#/admin"],["Meldungen","#/admin/meldungen"],["Bewertungsmuster","#/admin/muster"],["Bots und Limits","#/admin/bots"],["Protokoll","#/admin/protokoll"],["Statistik","#/admin/statistik"]]];

function navGroups(){ const g = [...NAV]; if (S.user && S.user.gremium) g.push(ADMINNAV); if (S.user) g.push(KONTONAV); return g; }
function currentArea(){
  if (S.mode==="law") return isDraftLaw() ? "begutachtung" : "recht";
  const p = (location.hash || "#/").replace(/^#\/?/, "").split("/")[0];
  return ({recht:"recht", zahlen:"recht", paket:"recht", begutachtung:"begutachtung", debatte:"begutachtung", stellungnehmer:"begutachtung", code:"code",
           werkstatt:"werkstatt", projekt:"info", api:"info", moderation:"info", impressum:"info", datenschutz:"info", admin:"admin", gremium:"admin", konto:"konto"})[p] || "";
}
function currentHref(){
  const h = location.hash || "#/";
  if (S.mode==="law") return isDraftLaw() ? "#/begutachtung" : "#/recht";
  if (S.page==="debatte") return "#/begutachtung/debatten";
  if (S.page==="stellungnehmer") return "#/begutachtung/stellungnehmer";
  if (S.page==="code" && S.cTab==="einheit") return "#/code/einheiten";
  if (S.page==="code" && S.cTab==="befund") return "#/code/register";
  if (h==="#/admin/antraege") return "#/admin";
  const all = navGroups().flatMap(g => g[3].map(x => x[1]));
  if (all.includes(h)) return h;
  return all.filter(x => h.startsWith(x + "/")).sort((a,b) => b.length - a.length)[0] || h;
}
function renderSide(){                                   // Name bleibt: wird aus renderShell aufgerufen
  const area = currentArea(), cur = currentHref();
  const main = NAV.concat(S.user && S.user.gremium ? [ADMINNAV] : []);
  $("mainnav").innerHTML = main.map(([k, l, href]) => `<a href="${href}" data-area="${k}" aria-current="${k===area?"page":"false"}">${esc(l)}</a>`).join("");
  const grp = navGroups().find(g => g[0]===area);
  const sub = $("subnav");
  sub.hidden = !grp;
  sub.innerHTML = grp ? `<div class="subrow">${grp[3].map(([l, href]) => `<a href="${href}" aria-current="${href===cur?"page":"false"}">${esc(l)}</a>`).join("")}
    ${S.mode==="law" && S.law ? `<span class="where">${esc(lawKurz())}</span>` : ""}</div>` : "";
  document.body.dataset.law = S.mode==="law" && S.law ? "1" : "0";
}
function tocCollapsed(){ try { return localStorage.getItem("or.toccol")==="1"; } catch(e){ return false; } }
function applySide(){
  document.body.dataset.sidecol = tocCollapsed() ? "1" : "0";
  $("sidetoggle").setAttribute("aria-expanded", String(!tocCollapsed()));
  $("sidetoggle").textContent = tocCollapsed() ? "Inhalt zeigen" : "Inhaltsverzeichnis ausblenden";
  $("menubtn").setAttribute("aria-expanded", String(document.body.dataset.navopen==="1"));
}
$("sidetoggle").addEventListener("click", () => { try { localStorage.setItem("or.toccol", tocCollapsed() ? "0" : "1"); } catch(e){} applySide(); });
$("menubtn").addEventListener("click", () => { document.body.dataset.navopen = document.body.dataset.navopen==="1" ? "0" : "1"; applySide(); });
window.addEventListener("hashchange", () => { document.body.dataset.navopen = "0"; applySide(); });
$("topsearch").addEventListener("submit", async e => {
  e.preventDefault(); const q = $("topq").value.trim();
  S.cat.q = q; S.cat.browse = true;
  if (location.hash !== "#/recht") location.hash = "#/recht"; else { await loadCatalog(true); render(); }
});
applySide();

// Kopfzeile: Name führt zum Konto; Abmelden
function renderAcct(){
  const el = $("acct"); const u = S.user;
  if (!u){ el.innerHTML = `<button class="btn ghost" id="loginbtn">Anmelden</button><button class="btn" id="regbtn">Registrieren</button>`; return; }
  const pend = u.role==="bot" && u.status==="pending" ? `<span class="pill pend">wartet auf Zulassung</span>` : "";
  el.innerHTML = `<a class="nm" href="#/konto" title="Ihr Konto">${esc(u.name)}</a>${pend}<button class="linkbtn" id="logoutbtn">Abmelden</button>`;
}
// Bereichskopf ohne eigene Reiter: die Unterbereiche stehen in der zweiten Navigationszeile
function areaHead(area, title, lead){
  return `<div class="areahead"><h1>${title}</h1>${lead?`<p class="why">${lead}</p>`:""}</div>`;
}
// ---- Gestaltung umschalten (Secession / Lachs), gemerkt im Browser
function markDesign(){ const d = document.documentElement.dataset.design || ""; document.querySelectorAll(".dswitch button").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.design===d))); }
document.addEventListener("click", e => {
  const b = e.target.closest(".dswitch button"); if (!b) return;
  const d = b.dataset.design; if (d) document.documentElement.dataset.design = d; else delete document.documentElement.dataset.design;
  try { localStorage.setItem("or.design", d); } catch(_){}
  markDesign(); if (typeof drawMosaic==="function") drawMosaic();
});
markDesign();

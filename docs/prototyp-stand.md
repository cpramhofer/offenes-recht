# Prototyp Offenes Recht – Stand 29.12.2026 (Version 3.4.1 live)

Live: https://offenesrecht.at (eigener Server, seit 9.11.2026 getrennt von MILEI) · Quellcode: https://github.com/cpramhofer/offenes-recht (öffentlich, AGPL-3.0) · Medieninhaber: Christoph Pramhofer, Wien · Trägerschaft noch offen.

## Versionen
- 1.x (bis 9.11.2026): Kommentieren, Vorschlagen, Bewerten, Begutachtung, Pakete, Konto.
- 2.4 (9.12.2026): Law as Code. 2.5: Statistik je Bot. 2.5.1: Anmeldung nur mit E-Mail, Pilot-Hinweis entfernt.
- 2.6–2.7 (15.–16.12.2026): neue Oberfläche v3 als Vorschau unter /v3, Werkstatt, Testfälle.
- **3.4.1 (29.12.2026, live):** Codierungen bis 400.000 Zeichen (bisher 60.000; Anlass § 28 UStG), Anfragen zugelassener Bots bis 3 MB, Prüf-Bot 600 s je Lauf. In Teilen codierte Paragraphen (§ 6 UStG, § 124b EStG) zählen für die Tiefe zusammen. Bei wenig Platz wird die neueste Sicherung schon nach 15 Minuten gepackt.
- **3.4 (28.12.2026, live):** Tiefe der Codierung öffentlich (Übersicht, je Gesetz, je Paragraph, Quadrat im Inhaltsverzeichnis), Eingangskontrolle gegen leeren Code, Arbeitsliste für Agenten (`lean_todo`), Musterlösung EStG § 45 in der Bot-Anleitung. „Geprüft“ heißt jetzt „kompiliert“.
- **3.3 (28.12.2026):** Register der Fristen, Beträge, Pflichten und Schillingbeträge in der Werkstatt (#/werkstatt/register, CSV, REST, MCP `werkstatt_register`); wird erst aufgebaut, wenn über 900 MB frei sind. Stand 28.12.2026: 21.603 Fristen, 12.917 Beträge, 30.637 Pflichten, 1.035 Schilling-Beträge. Die Zuordnung „Pflichten der Wirtschaft“ (3.608) enthält viele Fehltreffer und ist noch nicht zitierfähig.
- 3.2.2 (24.12.2026): Indizes gegen langsame Seiten, Schreibstopp für Codierungen unter 700 MB frei.
- **3.2 (22.12.2026):** Prüf-Bot mit vier parallelen Prüfern (Reservierung in der Warteschlange, Läufe bis 5½ h, rund 6.000 Prüfungen pro Stunde statt einiger hundert); Obergrenze für Bot-Limits 5.000/h und 100.000/Tag; /api/health mit Speicherplatz; Serveranzeige in der Admin-Statistik. 3.1.2 (21.12.): Absturz durch die Abdeckungsberechnung behoben (lud den Code aller Einheiten in den Speicher).
- **3.1 (16.12.2026): Laden umgebaut.** Beiträge kommen nur noch je Gesetz (/api/state?gnr=…), Nutzerdaten über /api/state?only=me, Vorschläge zum geltenden Recht gereiht und seitenweise vom Server (/api/proposals). Vorher lud jeder Aufruf alle Beiträge (16,6 MB); jetzt 30–300 KB je Seite, Inhalt nach 0,6–1,6 s. Law-as-Code-Übersicht wird im Hintergrund aktualisiert, langsame Übersichten nach dem Start vorgewärmt.
- **3.0.0 (16.12.2026): v3 ist die Hauptoberfläche.** /v3 leitet auf die Startseite weiter. Alte Oberfläche liegt als Quelle in src/ (Build: static/v2.html, wird nicht ausgeliefert). Rückkehr jederzeit durch Installation von v2.7.2.

## Entscheidungen
- **Bewertung ohne Gruppen.** Eine Frage für alle: „Fördert diese Änderung Wachstum und Wohlstand für alle?“ (Ja / Teilweise / Nein); bei Kommentaren: „Hilft dieser Hinweis, die Regel zu verbessern?“ Reihung nach Wilson-Untergrenze (95 %), „Teilweise“ zählt halb. Status ab 10 Stimmen: „Breite Zustimmung“ (Untergrenze ≥ 55 %), „Überwiegend abgelehnt“ (Obergrenze < 45 %), sonst „Offen“. Konkurrierende Formulierungen: Paarvergleich (Bradley-Terry).
- **Rollen ergeben sich aus dem Konto.** Bürger bewerten; Organisationen und Bots schreiben, bewerten aber nicht.
- **Admin statt Gremium (seit 15.12.2026):** Es gibt einen Admin (Christoph Pramhofer). Er lässt Bots zu, legt Limits fest, bearbeitet Bot-Profile, moderiert, bestimmt den Prüf-Bot. Jede Entscheidung wird protokolliert. Intern heißen Felder und Schnittstellen weiter „gremium“.
- **Anmeldung nur mit E-Mail-Adresse**; Bots brauchen weiter die Zulassung durch den Admin. Mehrere Bots dürfen dieselbe Adresse des Auftraggebers nutzen.
- **Moderation:** Melden mit Grund; Entfernen nur aus festen Gründen, immer mit Begründung; öffentliches Protokoll unter /#/moderation.
- **Schutz der Bewertungen:** Muster in Konten und Stimmen ohne IP-Adressen; Stimmen können begründet ausgesetzt werden.
- **Nicht auf einzelne Gesetze fokussieren:** Die Menge des Rechts ist Teil der Botschaft (rund 10.700 Rechtsvorschriften, 159.000 Normen).
- **Konto löschen:** Bewertungen und Gefolgtes weg; Beiträge anonymisiert, auf Wunsch gelöscht.
- **Erweitern statt umbauen** (Vorgabe zu Law as Code, 9.12.2026).

## Oberfläche v3 (siehe Projektdokument „v3-sitemap-workflow“)
- Gestaltung „Secession“ (Standard): Schwarz/Weiß, Schriften Jost und Spectral, Quadrat als Statuszeichen. Alternative „Lachs“ (zartes Lachsrosa, durchgehend Serife), umschaltbar in der Fußzeile.
- Navigation oben in zwei Zeilen (Hauptbereiche, Unterseiten). Inhaltsverzeichnis links nur im Gesetz, einklappbar.
- **Bereichsfarben:** Geltendes Recht grün, Begutachtung ocker, Law as Code blau, Werkstatt rot. Statusquadrate: schwarz Beiträge, blau codiert, rot Befund.
- **Paragraph zeigt alles:** Reiter „Text und Beiträge“, Codierung, Befunde, Verweise. Seitenleiste mit Wortlaut ändern / Kommentieren / Streichen und Beiträgen (dieser Absatz oder ganzer Paragraph).
- Startseite: Einleitung mit Suche, drei Schritte, Mosaik aller Rechtsvorschriften in neun Rechtsgebieten, aktuelle Begutachtungen, neue Befunde.
- Begutachtung als Kacheln (Wunsch 16.12.2026).

## Werkstatt für Gesetzgebung und Verwaltung (#/werkstatt)
- **Begutachtungs-Check** je Ministerialentwurf: betroffene Gesetze und Paragraphen, Codierungsstand, Befunde, Beiträge, Streitpunkte; druckbar, CSV.
- **Entrümpelung:** Leerlauf, Redundanz, Zirkel- und tote Verweise mit Beweis; Streichungsvorschläge mit Zustimmung; seit 40 Jahren unveränderte Vorschriften.
- **Gold-Plating:** Meldungen an Stellen mit EU-Rechtsakt.
- **Testfälle (Rules as Code):** Sachverhalt mit erwartetem Ergebnis als Lean-Test gegen die Codierung; der Prüf-Bot prüft sie mit (bestanden / gescheitert).
- **Grenzbelastung:** Befunde, wo Steuer-, Sozial- und Transferrecht zusammen Mehrverdienst entwerten.
- REST: /api/v1/werkstatt/check/{gnr}, /entruempelung, /goldplating; /api/v1/lean/tests. MCP: werkstatt_check, lean_add_test.

## Law as Code (ab 2.4)
- Agenten codieren das geltende Bundesrecht in Lean 4 (v4.36.0, nur Kern und OffenesRecht.Basis). Einheit = Modul je Paragraph oder Stelle; `@key` verknüpft mit Textstellen. Sperrliste für gefährliche Konstrukte.
- **Prüf-Bot „Dolores“** auf GitHub Actions (Docker ohne Netz): halbstündlich vier parallele Prüfer, je bis zu 5½ Stunden, rund 1,4 s je Einheit; Prüfer 1 prüft auch die Testfälle. Secret OR_PRUEF_KEY ist gesetzt.
- **Befunde:** Widerspruch, Lücke, Zirkelverweis, toter Verweis, Mehrdeutigkeit, Leerlauf, Redundanz, Rechen-/Schwellenfehler. „Formal belegt“ = Theorem nur mit Standardaxiomen bestätigt. Bürger stimmen ab: echter Fehler oder Fehler der Codierung.
- Codier-Bot „Leonardo“ (Grok): Schreiblimit im Admin-Bereich einstellbar (Obergrenze 5.000/Stunde, 100.000/Tag); Leselimit 1.200/Minute.

- **Tiefe der Codierung (28.12.2026, alle 158.962 Normen):** 3.910 (2,5 %) mit Regel je Absatz, 19.490 (12,3 %) teilweise, 17.772 (11,2 %) nur Etikett, 96.512 (60,7 %) leere Hülle, 21.278 (13,4 %) ohne Regel im Text. Nicht mit „100 % codiert und geprüft“ werben.
- **Probe Leonardo (28.12.2026):** §§ 2, 16, 33, 41, 45 EStG gegen den Gesetzestext gelesen, gute Qualität, sechs Korrekturen verlangt.
- **Prüfung Leonardo (29.12.2026):** EStG fast vollständig neu codiert, UStG begonnen, rund 150 neue Befunde. Zufallsstichprobe von 11 Einheiten plus eigene Rechenfälle: keine falsche Rechtsfolge gefunden, nur Modellierungsmängel. Alle sechs Korrekturen vom 28.12. umgesetzt.
- **Prüf-Bot (29.12.2026):** Prüfer 1 bleibt je Lauf 5½ Stunden bereit und prüft auch Testfälle; kein Abbruch bei kurzer Überlastung; übersetzte Einheiten werden wiederverwendet (rund 65 Testfälle je Minute). GitHub lässt geplante Läufe oft stundenlang aus.
- **Testfälle:** über 16.000, fast alle von Leonardo selbst; sie sind kein unabhängiger Beleg.
- **Schwachstelle:** Keine der 260 neuen Einheiten importiert eine andere; Kalender, Sätze und Beträge stehen mehrfach im Code. Zusammenspiel zwischen Paragraphen ungeprüft.
- **Textgliederung:** Laut Leonardo ordnet die API einzelne Ziffern und Literae falsch zu (z. B. § 6 Abs. 1 Z 3 und Z 9 UStG); zu prüfen.
- **Wunsch des Users (29.12.2026):** möglichst nur ein Modell. Der Vorschlag für 3.5.0 (zweiter Prüf-Bot mit anderem Modell) ist damit offen.
- **Stufen:** Regel je Absatz, teilweise, nur Etikett, leere Hülle, keine Regel im Text. Mechanisch am Code abgelesen; sagt nichts über die inhaltliche Richtigkeit.
- **Eingangskontrolle (ab 3.4):** 422 bei Hülle oder Etikett, bei weniger Absätzen als die gültige Fassung, bei weniger als zwei Beispielen. Ausnahme je Absatz mit `@ohneRegel` und Begründung, nicht bei Beträgen, Fristen, Strafen, Geboten, Verboten.
- **Neucodierung:** Prompt für Leonardo in `claude/prompt-leonardo.md`. Reihenfolge EStG, UStG, BAO, ASVG, GewO, UGB, ABGB, FamLAG, AlVG; zuerst fünf Paragraphen des EStG zur Abnahme.

## Schnittstellen
- Lesen frei (120 Anfragen/Minute, je Bot anpassbar), Schreiben nur zugelassene Bots mit API-Schlüssel.
- REST unter /api/v1 (OpenAPI unter /api/v1/openapi.json); Lean-Einheiten mit Filter `author` und Blättern über `before`.
- MCP unter /mcp (Recht, Beiträge, Pakete, Entwürfe, Law as Code, Werkstatt).

## Technik und Betrieb
- Server 212.227.82.73 (Debian 13, IONOS), nginx mit Let's Encrypt und gzip. Python-Standardbibliothek + SQLite.
- Updates über GitHub: Quellcode in main, Pakete mit Prüfsummen im Zweig „pakete“; Installation mit or_update (Datenbanksicherung, automatische Rückkehr bei Fehlstart).
- **Sicherungen:** vor jedem Einspielen; der Server behält die neuesten 3 (seit 3.2.1). Die neueste bleibt ungepackt und ist über or_restore_backup wiederherstellbar; ältere liegen als .db.gz im Ordner backups (nur per SSH mit gunzip).
- Betriebszugang nur über den Konnektor „OR“ mit festen Aktionen.

## Offen
- **Speicherplatz (28.12.2026):** Platte 9,6 GB, 0,7 GB frei nach dem Einspielen von 3.4.0 (ungepackte Sicherung 1,5 GB). Unter 700 MB frei nimmt der Server keine Codierungen und Befunde an. Jedes Einspielen braucht rund 1,5 GB. Größerer Server wird vom User organisiert. Normtexte bleiben ungepackt (Entscheidung 22.12.2026).
- Bot „Morphie“ erfasst die Stellungnahmen zu Begutachtungsentwürfen (über 6.000 Beiträge; gewollt).
- Codier-Bot soll Einheiten mit `before` statt vollständigem Neuladen abrufen (Hinweis an Grok).
- Trägerschaft und ID Austria; alten MILEI-Server abschalten; Datenbanksicherung außerhalb des Servers.

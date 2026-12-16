# Offenes Recht v3 – Sitemap, Workflows, Durchsicht und v3.1

Stand: 16.12.2026 · Vorschau unter offenesrecht.at/v3 · Gestaltungen „Secession“ (Standard) und „Lachs“

Durchsicht aus zwei Blickwinkeln: Oberflächenentwicklung mit Wahrnehmungs- und Entscheidungspsychologie (Orientierung, kognitive Last, Wiedererkennen statt Erinnern, leere Zustände, Vertrauen) und Art Direction (Hierarchie, Typografie, Farbe als Bedeutung, Konsistenz). Geprüft wurden alle Seiten abgemeldet und angemeldet, am Rechner (1440 px) und am Handy (390 px).

## 1. Sitemap

Navigation oben in zwei Zeilen: Hauptbereiche, darunter die Unterseiten des aktuellen Bereichs. Links nur innerhalb einer Rechtsvorschrift: das einklappbare Inhaltsverzeichnis.

- **Start** `#/` – Einleitung mit Suche, drei Schritte, Mosaik des Bundesrechts, „Jetzt in Begutachtung“, neue Befunde, Werkstatt
- **Geltendes Recht**
  - Rechtsvorschriften `#/recht` – Katalog mit Suche und Filtern, Vorschläge, Reformpakete
  - Das Recht in Zahlen `#/zahlen`
  - Rechtsvorschrift `#/g/{gnr}` → Paragraph `#/g/{gnr}/{pid}`
    - Reiter: Text und Beiträge · Codierung · Befunde · Verweise
    - Seitenleiste zum gewählten Absatz: Mitmachen, Beiträge (dieser Absatz oder ganzer Paragraph), Bewertung, Paarvergleich
  - Reformpaket `#/paket/{id}`
- **Begutachtung**
  - Entwürfe `#/begutachtung` – laufend und abgeschlossen (Kacheln)
  - Debatten `#/begutachtung/debatten` → Debatte `#/debatte/{gnr}` mit Stellen, Wer steht wo, Widerspruchskarte, Stellungnahmen
  - Stellungnehmer `#/begutachtung/stellungnehmer` → Stellungnehmer `#/stellungnehmer/{id}`
  - Entwurf `#/g/{9…}` (gleiche Ansicht wie ein Gesetz, ohne Codierung)
- **Law as Code**
  - Stand der Codierung `#/code`, Befunde `#/code/register` → Befund `#/code/befund/{id}`
  - Fehlerkarte `#/code/karte`, Codierte Normen `#/code/einheiten` → Einheit `#/code/einheit/{id}`
  - Für Agenten `#/code/agenten`
- **Werkstatt** `#/werkstatt` – Begutachtungs-Check (Liste → Bericht `/check/{gnr}`), Entrümpelung, Gold-Plating, Testfälle, Grenzbelastung
- **Über** – Das Projekt, API und MCP, Moderation, Impressum, Datenschutz
- **Ihr Konto** (angemeldet, über den Namen oben rechts) – Aktivitäten, Einstellungen
- **Admin** (nur Admin) – Anträge, Meldungen, Bewertungsmuster, Bots und Limits, Protokoll, Statistik
- System: Anmelden und Registrieren (Dialoge), E-Mail bestätigen `#/bestaetigen/{token}`, Passwort neu `#/reset/{token}`

Bewertung: Die Struktur ist tragfähig. Fünf Hauptbereiche liegen an der Grenze dessen, was man auf einen Blick erfasst, sind aber klar getrennt (Recht lesen, Entwürfe, Codierung, Werkzeuge, Info). Nicht ändern.

## 2. Workflows

| # | Wer | Weg | Bewertung vor v3.1 |
|---|---|---|---|
| W1 | Erstbesuch | Start → verstehen → Gesetz suchen → lesen | Erklärung („So machen Sie mit“) stand ganz unten; zwei Suchfelder gleichzeitig sichtbar |
| W2 | Bürgerin | Paragraph → Absatz antippen → Wortlaut ändern / Kommentieren / Streichen → Veröffentlichen | Seit v2.6.6 Aktionen oben. Im Reiter „Beiträge“ konnte man aber nicht schreiben: Umweg über den Reiter „Text“ |
| W3 | Bürgerin | Beitrag bewerten, Paarvergleich | In Ordnung. Ohne Anmeldung führt Antippen direkt zur Anmeldung |
| W4 | Organisation | Entwurf in Begutachtung → Absatz → Stellung nehmen → als Stellungnahme exportieren | In Ordnung; Frist sichtbar in Kachel und Inhaltsverzeichnis |
| W5 | Interessierte | Debatte eines Entwurfs nachvollziehen | Ohne Beiträge: drei Nullen, leere Streitkarte, leere Liste, kein nächster Schritt |
| W6 | Fachleute | Law as Code → Befund → abstimmen (echter Fehler / Fehler der Codierung) | In Ordnung; Seitentitel nannte aber auf allen Unterseiten nur „Law as Code“ |
| W7 | Legistik, Verwaltung | Werkstatt → Begutachtungs-Check → Bericht drucken oder CSV | In Ordnung |
| W8 | Bot-Betreiber | Registrieren als Bot → Zulassung durch Admin → API/MCP | In Ordnung (Für Agenten, API und MCP) |
| W9 | Admin | Admin → Anträge, Meldungen, Muster, Bots | In Ordnung; Kennzahlen oben, Reiter in der Unterleiste |
| W10 | Angemeldete | Konto → Aktivitäten, gefolgte Inhalte, Benachrichtigungen | In Ordnung |

## 3. Befunde und Entscheidungen

Grundsätze, nach denen entschieden wurde:
1. **Eine Funktion, ein Ort.** Gleiches nicht zweimal in verschiedener Form anbieten.
2. **Der Titel sagt, wo man ist.** Überschrift = aktuelle Unterseite.
3. **Farbe trägt Bedeutung.** Schwarz = Beiträge, Blau = codiert, Rot = Befund, Frist, Markierung. Keine Zierfarben.
4. **Leere Zustände zeigen den nächsten Schritt.**
5. **Am Handy zuerst der Inhalt.**

| # | Befund | Prinzip | v3.1 |
|---|---|---|---|
| 1 | **Fehler:** Beim direkten Aufruf einer Unterseite (z. B. `#/projekt`) überschrieb eine nachladende Anfrage die Seite mit der Startseite | – | behoben (auch in der laufenden v2, reine Fehlerkorrektur) |
| 2 | Paragraph: Reiter „Text“ und „Beiträge“ zeigten dieselben Beiträge an zwei Orten, schreiben ging nur in einem | 1 | zusammengelegt zu **„Text und Beiträge“**; Seitenleiste mit Umschalter **Dieser Absatz / Ganzer §**; alte Links auf `/beitraege` öffnen den ganzen Paragraphen |
| 3 | Katalog: Typ-Kacheln und Typ-Auswahl filterten dasselbe; die eigentliche Liste erst nach Klick auf „Alle …“ sichtbar, dazu eine Liste mit eigenem Scrollbalken | 1, 4 | Kacheln entfernt, Anzahl in der Auswahl; **Liste sofort sichtbar**, sortiert nach Beiträgen; kein Scrollen im Scrollen |
| 4 | Vorschläge im Katalog in altem Kartenstil (rote Schreibmaschinenschrift) | 1 | gleiche Beitragskarte wie überall, Ort als Link |
| 5 | Startseite: zwei Suchfelder gleichzeitig; Erklärung ganz unten | 1, W1 | obere Suche auf der Startseite ausgeblendet; **drei Schritte direkt unter der Einleitung** |
| 6 | Unterseiten wiederholten den Bereichstitel („Begutachtung“ über der Stellungnehmer-Tabelle) | 2 | Titel = Unterseite (Debatten, Stellungnehmer, Befunde, Fehlerkarte …) |
| 7 | Seitentitel in fünf Größen | 2 | ein Titelstil für alle Seiten |
| 8 | Farbige Quadrate vor „Law as Code“ (blau) und „Werkstatt“ (rot) in der Navigation: Rot wirkt wie eine Warnung | 3 | entfernt; Werkstatt-Liste in Tinte |
| 9 | Drei Linkfarben (rot, blau, schwarz) | 3 | **ein Linkstil**: Tinte, dezent unterstrichen |
| 10 | Quadrate im Inhaltsverzeichnis ohne Erklärung | 2 | Legende: Beiträge, codiert, Befund |
| 11 | Debatte ohne Beiträge: drei Nullen und leere Karte | 4 | Hinweis mit **„Entwurf lesen und Stellung nehmen“** und Link zu den Stellungnahmen beim Parlament |
| 12 | Stellungnehmer: „Noch nicht auf der Plattform erfasst“ in jeder Zeile | 1 | Zeilenhinweis entfernt |
| 13 | Entwurf nicht abrufbar: Kopfzeile ohne Anmelden, falscher Bereich markiert, knappe Meldung | 4 | eigene Fehlerseite mit „Erneut versuchen“ und Weg zurück; Bereich Begutachtung |
| 14 | Handy: Inhaltsverzeichnis offen über dem Text, Reiter zweizeilig, Kopfzeile ohne Menü-Platz | 5 | Inhaltsverzeichnis **eingeklappt**; Reiter in einer wischbaren Zeile; nach Antippen eines Absatzes Sprung zu Beiträgen und Schreibfeld; kompakte Kopfzeile (Registrieren über Seitenleiste) |
| 15 | Begutachtung als Tabelle (v3) | Wunsch | wieder Kacheln (v2.6.5) |
| 16 | Seitenleiste zum Absatz unübersichtlich | Wunsch | Aktionen oben, ruhige Bewertung (v2.6.6) |

## 4. v3.2 (16.12.2026)

**Bereichsfarben.** Jeder Hauptbereich hat ein farbiges Quadrat in der Navigation; dieselbe Farbe markiert den aktiven Haupt- und Unterreiter, den gewählten Absatz und die Spaltenköpfe der Startseite. So weiß man an der Farbe, in welchem Bereich man ist.

| Bereich | Farbe | Bedeutung |
|---|---|---|
| Geltendes Recht | Grün | gilt |
| Begutachtung | Ocker | in Arbeit, Frist läuft |
| Law as Code | Blau | codiert (wie die Codier-Quadrate) |
| Werkstatt | Rot | Befunde bearbeiten (wie die Befund-Quadrate) |
| Über, Konto, Admin | ohne | – |

Die Status-Quadrate bleiben unverändert: schwarz Beiträge, blau codiert, rot Befund. In der Gestaltung „Lachs“ sind die Bereichsfarben gedämpfte Varianten.

Weitere Punkte:
- **Suche am Handy** im aufgeklappten Menü, auf jeder Seite.
- **Mosaik in neun Bändern** nach den Hauptgruppen der RIS-Systematik (Verfassung und Staat, Justiz, Finanzen, Sicherheit und Verwaltung, Wirtschaft, Arbeit und Soziales, Bildung und Kultur, Gesundheit und Umwelt, Verkehr und Technik), je mit Anzahl und Aktivität. Lücken sind jetzt einem Rechtsgebiet zuzuordnen.
- **Debatten-Richtungen** in der Palette: zurücknehmen rostrot, präzisieren graphit, ausweiten schieferblau; Befundart „Lücke“ ocker statt orange.
- **Konto:** Bereiche (Beiträge, Pakete, Bewertungen, Gefolgt) als Reiter, Filter als kleine Auswahl darunter; zwei Ebenen, klar unterscheidbar.
- **Das Recht in Zahlen:** Ranglisten zeigen fünf Plätze, der Rest klappt auf; doppelte Titelzeilen entfallen.
- Navigation bleibt auch bei schmaleren Fenstern einzeilig.

Bewusst nicht gekürzt: die Admin-Statistik (nur für den Admin, vollständige Daten erwünscht).

## 5. Offen

- Server-Texte „Gremium“ → „Admin“ beim Umschalten der Hauptseite auf v3.
- Mosaik mit echten Daten prüfen (auf der Testdatenbank kaum Aktivität).

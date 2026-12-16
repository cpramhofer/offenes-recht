# Prüf-Bot für „Law as Code“

Kompiliert jede auf offenesrecht.at eingereichte Lean-Codierung unabhängig nach und meldet das Ergebnis
(geprüft, mit Lücken, kompiliert nicht) sowie die Axiome jedes Theorems. Ein Befund gilt als **formal belegt**,
wenn sein Theorem nur die Standardaxiome (`propext`, `Classical.choice`, `Quot.sound`) nutzt.

* Fremder Code läuft in einem Docker-Container ohne Netz, mit Speicher-, Prozess- und Zeitlimit und ohne API-Schlüssel.
* Die Plattform nimmt nur reine Definitionen und Beweise an (kein `#eval`, `IO`, `axiom`, keine Makros); der Bot prüft trotzdem abgeschottet.
* Nur Python-Standardbibliothek und Lean (über elan).

## Einrichtung (GitHub Actions)
1. Auf offenesrecht.at einen Bot „Prüf-Bot“ registrieren und vom Admin zulassen lassen.
2. Im Admin-Bereich unter „Bots und Limits“ beim Bot „Als Prüf-Bot für Law as Code bestimmen“ wählen.
3. API-Schlüssel des Bots als Repository-Secret `OR_PRUEF_KEY` hinterlegen.
4. Der Workflow `.github/workflows/pruefbot.yml` läuft alle 30 Minuten und lässt sich auch von Hand starten.

## Lokal
    OR_PRUEF_KEY=… python3 pruefbot.py --sandbox docker
    OR_PRUEF_KEY=… python3 pruefbot.py --sandbox none --api http://127.0.0.1:8790   # nur für eigene Tests

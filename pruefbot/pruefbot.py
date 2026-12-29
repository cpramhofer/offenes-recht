#!/usr/bin/env python3
"""Prüf-Bot für „Law as Code“ auf Offenes Recht.

Holt die Warteschlange eingereichter Lean-Codierungen, kompiliert jede Einheit unabhängig nach und meldet das Ergebnis:
  ok        – kompiliert, keine Lücke (sorry)
  sorry     – kompiliert, enthält aber unbewiesene Stellen
  error     – kompiliert nicht (Protokoll wird mitgeschickt)
  timeout   – Zeitlimit überschritten
Zu jedem Theorem werden die verwendeten Axiome gemeldet (#print axioms). Ein Befund gilt auf der Plattform als formal belegt,
wenn sein Theorem nur die Standardaxiome (propext, Classical.choice, Quot.sound) nutzt.

Fremder Code läuft mit --sandbox docker in einem Container ohne Netz, mit Speicher-, Prozess- und Zeitlimit und ohne den
API-Schlüssel. Nur Python-Standardbibliothek. Aufruf:
  OR_PRUEF_KEY=… python3 pruefbot.py --sandbox docker          (GitHub Actions)
  OR_PRUEF_KEY=… python3 pruefbot.py --sandbox none --api http://127.0.0.1:8790   (lokaler Test)
"""
import argparse, hashlib, json, os, re, secrets, shutil, subprocess, sys, tempfile, time, urllib.error, urllib.request

def call(api, key, method, path, body=None):
    req = urllib.request.Request(api.rstrip("/") + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json", "User-Agent": "offenes-recht-pruefbot"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r: return json.loads(r.read())
    except urllib.error.HTTPError as e:
        msg = f"{method} {path}: HTTP {e.code} {e.read()[:400]!r}"
        if e.code >= 500 or e.code in (409, 429): raise RuntimeError(msg)   # vorübergehend oder Einheit geändert: weitermachen
        raise SystemExit(msg)                                                # Schlüssel/Rechte falsch: abbrechen

def ensure_toolchain(tc):
    """Gewünschte Lean-Version installieren (elan) und den Pfad zum Lean-Verzeichnis liefern."""
    elan = shutil.which("elan")
    if elan: subprocess.run([elan, "toolchain", "install", tc], check=False, capture_output=True)
    lean = shutil.which("lean")
    if not lean: raise SystemExit("lean nicht gefunden. Bitte elan installieren.")
    out = subprocess.run([lean, "+" + tc, "--print-prefix"] if elan else [lean, "--print-prefix"], capture_output=True, text=True)
    prefix = out.stdout.strip()
    if not prefix or not os.path.isdir(prefix): raise SystemExit("Lean-Verzeichnis nicht gefunden: " + out.stderr)
    ver = subprocess.run([os.path.join(prefix, "bin", "lean"), "--version"], capture_output=True, text=True).stdout.strip()
    return prefix, ver

class Runner:
    def __init__(self, prefix, sandbox, image, timeout):
        self.prefix, self.sandbox, self.image, self.timeout = prefix, sandbox, image, timeout

    def lean(self, work, args):
        """lean im Arbeitsverzeichnis ausführen; Rückgabe (Exitcode oder 'timeout', Ausgabe)."""
        name = "pruef-" + secrets.token_hex(6)
        if self.sandbox == "docker":
            cmd = ["docker", "run", "--rm", "--name", name, "--network", "none", "--memory", "3g", "--memory-swap", "3g", "--cpus", "2", "--pids-limit", "256",
                   "--read-only", "--tmpfs", "/tmp:size=64m", "--security-opt", "no-new-privileges", "--cap-drop", "ALL",
                   "--user", f"{os.getuid()}:{os.getgid()}", "-e", "LEAN_PATH=/w/build", "-e", "HOME=/tmp",
                   "-v", f"{self.prefix}:/lean:ro", "-v", f"{work}:/w", "-w", "/w", self.image, "/lean/bin/lean"] + args
            env = None
        else:
            cmd = [os.path.join(self.prefix, "bin", "lean")] + args
            env = {"LEAN_PATH": os.path.join(work, "build"), "PATH": "/usr/bin:/bin", "HOME": work}
        try:
            p = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, timeout=self.timeout)
            return p.returncode, (p.stdout + p.stderr)
        except subprocess.TimeoutExpired as e:
            if self.sandbox == "docker": subprocess.run(["docker", "kill", name], capture_output=True)
            return "timeout", ((e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or ""))

AX_RE = re.compile(r"^'([^']+)' (?:depends on axioms: \[(.*)\]|does not depend on any axioms)\s*$", re.M)

_built = {}      # fertig übersetzte Voraussetzungen (Basis, Codierung eines Testfalls): Prüfsumme aller beteiligten Dateien → .olean

def check_unit(run, u):
    work = tempfile.mkdtemp(prefix="pruef-")
    try:
        for path, code in u["files"].items():
            if ".." in path or path.startswith("/") or not re.fullmatch(r"[A-Za-z0-9_/]+\.lean", path):
                return {"result": "error", "log": f"Ungültiger Dateiname: {path}", "axioms": {}}
            os.makedirs(os.path.join(work, os.path.dirname(path)), exist_ok=True)
            with open(os.path.join(work, path), "w", encoding="utf-8") as f: f.write(code)
        logs, result = [], "ok"; h = hashlib.sha256()
        for mod in u["build_order"]:
            src = mod.replace(".", "/") + ".lean"; out = "build/" + mod.replace(".", "/") + ".olean"
            os.makedirs(os.path.join(work, os.path.dirname(out)), exist_ok=True)
            h.update((mod + "\0" + u["files"].get(src, "") + "\0").encode()); hk = h.hexdigest(); dep = mod != u["module"]
            if dep and hk in _built:
                with open(os.path.join(work, out), "wb") as f: f.write(_built[hk])
                continue
            rc, text = run.lean(work, [src, "-o", out])
            if dep and rc == 0:
                if len(_built) >= 40: _built.pop(next(iter(_built)))
                with open(os.path.join(work, out), "rb") as f: _built[hk] = f.read()
            if mod == u["module"] or rc != 0:
                logs.append(f"== {mod} ==\n{text.strip() or '(keine Meldungen)'}")
            if rc == "timeout": return {"result": "timeout", "log": "\n".join(logs) + f"\nZeitlimit ({run.timeout} s) überschritten bei {mod}.", "axioms": {}}
            if rc != 0: return {"result": "error", "log": "\n".join(logs), "axioms": {}}
            if mod == u["module"] and "declaration uses 'sorry'" in text: result = "sorry"
        axioms = {}
        if u["theorems"]:
            with open(os.path.join(work, "Pruefung.lean"), "w", encoding="utf-8") as f:
                f.write(f"import {u['module']}\n" + "".join(f"#print axioms {t}\n" for t in u["theorems"]))
            rc, text = run.lean(work, ["Pruefung.lean"])
            found = {m.group(1): [a.strip() for a in (m.group(2) or "").split(",") if a.strip()] for m in AX_RE.finditer(text)}
            for t in u["theorems"]:
                axioms[t] = found.get(t)                                  # None = nicht gefunden (z. B. privat oder anderer Name)
            if any(v and "sorryAx" in v for v in axioms.values()): result = "sorry"
            logs.append("== Axiome ==\n" + "\n".join(f"{t}: {', '.join(v) if v else ('keine' if v == [] else 'nicht gefunden')}" for t, v in axioms.items()))
        return {"result": result, "log": "\n".join(logs), "axioms": axioms}
    finally:
        shutil.rmtree(work, ignore_errors=True)

def check_tests(a, key, t_end, tag):
    """Testfälle (Rules as Code): ein Sachverhalt mit erwartetem Ergebnis, bewiesen gegen die Codierung. Ein Paket, Rückgabe: Anzahl."""
    n = 0
    try:
        q = call(a.api, key, "GET", "/api/v1/lean/tests/queue?limit=50")
        if not q.get("tests"): return 0
        prefix, ver = ensure_toolchain(q["toolchain"]); run = Runner(prefix, a.sandbox, a.image, a.timeout)
        for t in q["tests"]:
            if time.time() > t_end: break
            r = check_unit(run, t)
            res = call(a.api, key, "POST", f"/api/v1/lean/tests/{t['id']}/verify",
                       {"code_sha": t["code_sha"], "toolchain": ver, "result": r["result"], "log": r["log"][-19000:]})
            print(f"{tag}Testfall {t['id']} ({t['key']}): {r['result']} → {res.get('status')}", flush=True); n += 1
    except Exception as e:                              # Server kurz ausgelastet: später weiter statt abbrechen
        print(f"{tag}Testfälle unterbrochen ({e}).", flush=True); time.sleep(30)
    return n

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api", default=os.environ.get("OR_API", "https://offenesrecht.at"))
    ap.add_argument("--sandbox", choices=["docker", "none"], default="docker")
    ap.add_argument("--image", default="ubuntu:24.04")
    ap.add_argument("--timeout", type=int, default=600, help="Sekunden je Lean-Aufruf")
    ap.add_argument("--max", type=int, default=40, help="höchstens so viele Einheiten je Lauf")
    ap.add_argument("--minutes", type=int, default=25, help="Laufzeit begrenzen")
    ap.add_argument("--idle", type=int, default=0, help="bei leerer Warteschlange so viele Minuten auf neue Einreichungen warten, dann beenden")
    ap.add_argument("--no-tests", action="store_true", help="keine Testfälle prüfen (bei parallelen Läufen übernimmt das einer)")
    ap.add_argument("--name", default="", help="Bezeichnung dieses Prüfers in der Ausgabe")
    a = ap.parse_args()
    key = os.environ.get("OR_PRUEF_KEY") or sys.exit("OR_PRUEF_KEY fehlt (API-Schlüssel des Prüf-Bots).")
    t_end, done, tested, idle_since = time.time() + a.minutes * 60, 0, 0, None
    tag = f"[{a.name}] " if a.name else ""
    while done < a.max and time.time() < t_end:
        try:
            q = call(a.api, key, "GET", f"/api/v1/lean/queue?limit={min(10, a.max - done)}")
        except Exception as e:                      # Server kurz nicht erreichbar (Neustart): warten statt abbrechen
            print(f"{tag}Warteschlange nicht erreichbar ({e}); neuer Versuch in 60 s.", flush=True); time.sleep(60); continue
        if not q["units"] and not a.no_tests:        # keine Einheiten offen: inzwischen Testfälle prüfen
            n = check_tests(a, key, t_end, tag)
            if n: tested += n; idle_since = None; continue
        if not q["units"]:
            idle_since = idle_since or time.time()
            if time.time() - idle_since >= a.idle * 60: break
            time.sleep(60); continue
        idle_since = None
        prefix, ver = ensure_toolchain(q["toolchain"])
        run = Runner(prefix, a.sandbox, a.image, a.timeout)
        for u in q["units"]:
            t0 = time.time(); r = check_unit(run, u)
            try:
                res = call(a.api, key, "POST", f"/api/v1/lean/units/{u['id']}/verify",
                           {"code_sha": u["code_sha"], "toolchain": ver, "result": r["result"], "log": r["log"][-19000:], "axioms": r["axioms"]})
            except Exception as e:                  # nicht gemeldet: die Reservierung läuft ab, die Einheit kommt später wieder
                print(f"{tag}Einheit {u['id']}: Ergebnis nicht gemeldet ({e}).", flush=True); time.sleep(10); continue
            print(f"{tag}Einheit {u['id']} ({u['key']}): {r['result']} → {res.get('status')} in {time.time() - t0:.1f} s", flush=True)
            done += 1
            if time.time() > t_end: break
    print(f"{tag}Fertig: {done} Einheiten und {tested} Testfälle geprüft.")

if __name__ == "__main__":
    main()

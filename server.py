#!/usr/bin/env python3
"""Offenes Recht – Pilot-Server (nur Python-Standardbibliothek).

Start:   python3 server.py serve [--port 8790] [--db /var/lib/offenes-recht/app.db]
Admin:   python3 server.py gremium-add <email>     (macht ein bestehendes Konto zum Admin)
         python3 server.py user-add <email> <name> (legt ein Bürgerkonto an, Passwort wird abgefragt)
"""
import argparse, base64, getpass, gzip, hashlib, hmac, html, json, math, os, re, secrets, shutil, sqlite3, sys, threading, time
from http import cookies
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
DB_PATH = os.environ.get("OR_DB", os.path.join(HERE, "data", "app.db"))
SESSION_DAYS = 30
COOKIE = "or_sess"
SECURE_COOKIE = os.environ.get("OR_SECURE_COOKIE", "1") == "1"
_local = threading.local()

ROLES = ("citizen", "org", "bot")
RATE_VALUES = {"h": 1.0, "t": 0.5, "n": 0.0}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, email TEXT NOT NULL, name TEXT NOT NULL,
  pw_hash TEXT NOT NULL, role TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active',
  gremium INTEGER NOT NULL DEFAULT 0, verified INTEGER NOT NULL DEFAULT 0, example INTEGER NOT NULL DEFAULT 0,
  org_register TEXT, bot_principal TEXT, bot_mandate TEXT, bot_operator TEXT, bot_model TEXT,
  api_key_hash TEXT, api_key_once TEXT, decided_by INTEGER, decided_at INTEGER, decision_note TEXT,
  created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS contributions(
  id INTEGER PRIMARY KEY, key TEXT NOT NULL, type TEXT NOT NULL, text TEXT NOT NULL, why TEXT,
  w_quote TEXT, w_from INTEGER, w_to INTEGER, user_id INTEGER NOT NULL,
  seed_h INTEGER DEFAULT 0, seed_t INTEGER DEFAULT 0, seed_n INTEGER DEFAULT 0,
  seed_pw_wins REAL DEFAULT 0, seed_pw_n INTEGER DEFAULT 0, example INTEGER DEFAULT 0,
  via TEXT DEFAULT 'web', created INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS ix_contrib_key ON contributions(key);
CREATE TABLE IF NOT EXISTS ratings(user_id INTEGER, cid INTEGER, v TEXT, created INTEGER, PRIMARY KEY(user_id, cid));
CREATE TABLE IF NOT EXISTS stakeholders(id INTEGER PRIMARY KEY, key TEXT UNIQUE NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
  created INTEGER, claimed_by INTEGER, claim_status TEXT, claim_note TEXT, claim_at INTEGER);
CREATE TABLE IF NOT EXISTS statements(nr TEXT PRIMARY KEY, gnr TEXT NOT NULL, stakeholder_id INTEGER, sender TEXT, unit TEXT, date TEXT,
  url TEXT, n INTEGER, seen INTEGER, public INTEGER DEFAULT 1);
CREATE INDEX IF NOT EXISTS statements_gnr ON statements(gnr);
CREATE TABLE IF NOT EXISTS data_version(id INTEGER PRIMARY KEY CHECK(id=1), v INTEGER NOT NULL);
INSERT OR IGNORE INTO data_version VALUES(1, 0);
CREATE TABLE IF NOT EXISTS email_tokens(token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, email TEXT, created INTEGER, expires INTEGER);
CREATE TABLE IF NOT EXISTS arg_ratings(user_id INTEGER, cid INTEGER, v TEXT, created INTEGER, PRIMARY KEY(user_id, cid));
CREATE TABLE IF NOT EXISTS contribution_links(a INTEGER NOT NULL, b INTEGER NOT NULL, kind TEXT NOT NULL, note TEXT, user_id INTEGER, created INTEGER,
  PRIMARY KEY(a, b, kind));
CREATE TABLE IF NOT EXISTS pairwise(user_id INTEGER, a INTEGER, b INTEGER, winner INTEGER, created INTEGER, PRIMARY KEY(user_id, a, b));
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, actor INTEGER, action TEXT, target INTEGER, note TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS laws(
  gnr TEXT PRIMARY KEY, kurztitel TEXT, titel TEXT, abk TEXT, typ TEXT, tgroup TEXT, idx TEXT,
  kundmachung TEXT, inkraft TEXT, eli TEXT, n_norms INTEGER, norms_listed INTEGER DEFAULT 0, synced INTEGER);
CREATE INDEX IF NOT EXISTS ix_laws_tgroup ON laws(tgroup);
CREATE TABLE IF NOT EXISTS norms(
  nor TEXT PRIMARY KEY, gnr TEXT NOT NULL, pid TEXT NOT NULL, label TEXT, sort INTEGER, inkraft TEXT,
  xml_url TEXT, title TEXT, body TEXT, fetched INTEGER);
CREATE INDEX IF NOT EXISTS ix_norms_gnr ON norms(gnr, sort);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY, cid INTEGER NOT NULL, user_id INTEGER NOT NULL, reason TEXT NOT NULL, note TEXT,
  created INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'open', decided_by INTEGER, decided_at INTEGER, UNIQUE(cid, user_id));
CREATE TABLE IF NOT EXISTS packages(id INTEGER PRIMARY KEY, title TEXT NOT NULL, summary TEXT NOT NULL, user_id INTEGER NOT NULL,
  created INTEGER NOT NULL, updated INTEGER NOT NULL, removed_at INTEGER, removed_by INTEGER, removed_reason TEXT, removed_note TEXT);
CREATE TABLE IF NOT EXISTS package_items(package_id INTEGER NOT NULL, cid INTEGER NOT NULL, pos INTEGER NOT NULL, PRIMARY KEY(package_id, cid));
CREATE TABLE IF NOT EXISTS package_ratings(user_id INTEGER, package_id INTEGER, v TEXT, created INTEGER, PRIMARY KEY(user_id, package_id));
CREATE TABLE IF NOT EXISTS drafts(gnr TEXT PRIMARY KEY, gp TEXT, inr INTEGER, title TEXT, ressort TEXT, ministry TEXT, frist TEXT,
  einlangen TEXT, url TEXT, active INTEGER DEFAULT 0, statements INTEGER DEFAULT 0, synced INTEGER);
CREATE TABLE IF NOT EXISTS follows(user_id INTEGER NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, created INTEGER NOT NULL,
  seen_count INTEGER, seen_status TEXT, PRIMARY KEY(user_id, kind, ref));
CREATE TABLE IF NOT EXISTS stats_daily(day TEXT NOT NULL, metric TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(day, metric));
CREATE TABLE IF NOT EXISTS anomaly_reviews(fid TEXT PRIMARY KEY, decision TEXT, by_user INTEGER, at INTEGER, note TEXT);
CREATE TABLE IF NOT EXISTS resets(token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires INTEGER NOT NULL, used INTEGER DEFAULT 0);
"""

# ---------- Hilfsfunktionen ----------
# ---------- Speicher: weniger glibc-Arenen, freigegebenen Speicher ans System zurückgeben, gleichzeitige Arbeit begrenzen ----------
try:
    import ctypes
    _libc = ctypes.CDLL("libc.so.6"); _libc.mallopt(-8, 2)          # M_ARENA_MAX = 2: Threads teilen sich Speicherbereiche
except Exception: _libc = None
_trim_last = [0.0]
def trim_memory(force=False):
    if _libc and (force or time.time() - _trim_last[0] > 5):
        _trim_last[0] = time.time()
        try: _libc.malloc_trim(0)
        except Exception: pass
WORK_SLOTS = threading.BoundedSemaphore(int(os.environ.get("OR_WORKERS", "6")))

def db():
    c = getattr(_local, "db", None)
    if c is None:
        c = sqlite3.connect(DB_PATH, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA foreign_keys=ON")
        _local.db = c
    return c

def now(): return int(time.time())

def hash_pw(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$" + salt.hex() + "$" + h.hex()

def check_pw(pw, stored):
    try:
        _, salt, h = stored.split("$")
        calc = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(calc.hex(), h)
    except Exception:
        return False

def sha(s): return hashlib.sha256(s.encode()).hexdigest()

def wilson(pos, n, z=1.96):
    """Untere und obere Grenze des 95-%-Konfidenzintervalls (Wilson)."""
    if n == 0: return 0.0, 1.0
    p = pos / n
    d = 1 + z*z/n
    c = p + z*z/(2*n)
    m = z*math.sqrt(p*(1-p)/n + z*z/(4*n*n))
    return max(0.0, (c-m)/d), min(1.0, (c+m)/d)

def bradley_terry(items, comps, iters=200):
    """items: Liste von IDs; comps: Liste (winner, loser, weight). Gibt Stärken (Summe 1) zurück."""
    if not items: return {}
    s = {i: 1.0/len(items) for i in items}
    wins = {i: 0.01 for i in items}  # Glättung gegen Division durch null
    pairs = {}
    for w, l, wt in comps:
        wins[w] += wt
        k = tuple(sorted((w, l))); pairs[k] = pairs.get(k, 0) + wt
    for _ in range(iters):
        new = {}
        for i in items:
            den = sum(n/(s[i]+s[j]) for (a, b), n in pairs.items() for j in ([b] if a == i else [a] if b == i else []))
            new[i] = wins[i]/den if den else s[i]
        t = sum(new.values()); s = {i: v/t for i, v in new.items()}
    return s

# ---------- Datenmodell ----------
def init_db(seed=True):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = db(); c.executescript(SCHEMA)
    cols = [r[1] for r in c.execute("PRAGMA table_info(contributions)")]
    if "base_text" not in cols:
        c.execute("ALTER TABLE contributions ADD COLUMN base_text TEXT")
    if "removed_at" not in cols:
        c.execute("ALTER TABLE contributions ADD COLUMN removed_at INTEGER")
        c.execute("ALTER TABLE contributions ADD COLUMN removed_by INTEGER")
        c.execute("ALTER TABLE contributions ADD COLUMN removed_reason TEXT")
        c.execute("ALTER TABLE contributions ADD COLUMN removed_note TEXT")
    if "op" not in cols:
        c.execute("ALTER TABLE contributions ADD COLUMN op TEXT")          # 'repeal' = ersatzlos streichen
    c.executescript(LEAN_SCHEMA)                                         # Law as Code
    c.executescript(DEPTH_SCHEMA)
    if "cov" not in [r[1] for r in c.execute("PRAGMA table_info(lean_depth)")]: c.execute("ALTER TABLE lean_depth ADD COLUMN cov TEXT")
    c.executescript(LEAN_TEST_SCHEMA)                                    # Werkstatt: Testfälle
    if "claim_until" not in [r[1] for r in c.execute("PRAGMA table_info(lean_units)")]:   # Reservierung für parallele Prüfer
        c.execute("ALTER TABLE lean_units ADD COLUMN claim_until INTEGER")
    c.execute("CREATE INDEX IF NOT EXISTS ix_lean_units_queue ON lean_units(status, removed_at, id)")
    if "lean_verifier" not in [r[1] for r in c.execute("PRAGMA table_info(users)")]:
        c.execute("ALTER TABLE users ADD COLUMN lean_verifier INTEGER NOT NULL DEFAULT 0")
    lcols = [r[1] for r in c.execute("PRAGMA table_info(laws)")]
    if "aenderung" not in lcols:
        c.execute("ALTER TABLE laws ADD COLUMN aenderung TEXT")           # Novellenliste aus dem RIS (mit CELEX-Nummern)
        c.execute("DELETE FROM meta WHERE k='catalog_synced'")            # Katalog beim nächsten Start neu laden
    if "n_changes" not in lcols:
        for col in ("n_changes INTEGER", "n_celex INTEGER", "stf_year INTEGER", "last_year INTEGER"):
            c.execute("ALTER TABLE laws ADD COLUMN " + col)
    if "gold" not in cols:
        c.execute("ALTER TABLE contributions ADD COLUMN gold INTEGER DEFAULT 0")   # Übererfüllung von EU-Recht
        c.execute("ALTER TABLE contributions ADD COLUMN celex TEXT")
    if "stance" not in cols:                                             # Debatte: Richtung, Kategorie, Streitfrage, Quelle
        for col in ("stance TEXT", "category TEXT", "issue TEXT", "question TEXT", "summary TEXT", "src_org TEXT", "src_ref TEXT", "src_url TEXT"):
            c.execute("ALTER TABLE contributions ADD COLUMN " + col)
    ucols2 = [r[1] for r in c.execute("PRAGMA table_info(users)")]
    if "email_verified" not in ucols2:                                   # Bestätigung der E-Mail-Adresse; bestehende Konten gelten als bestätigt
        c.execute("ALTER TABLE users ADD COLUMN email_verified INTEGER DEFAULT 0")
        c.execute("UPDATE users SET email_verified=1")
    if "sn_nr" not in [r[1] for r in c.execute("PRAGMA table_info(contributions)")]:   # Zuordnung zu Stellungnahmen (14/SN-147/ME)
        c.execute("ALTER TABLE contributions ADD COLUMN sn_nr TEXT")
        for r in c.execute("SELECT id, why, src_ref FROM contributions WHERE key LIKE '9%'").fetchall():
            refs = [r["src_ref"]] if r["src_ref"] and SN_RE.fullmatch(r["src_ref"]) else SN_RE.findall(r["why"] or "")
            if refs: c.execute("UPDATE contributions SET sn_nr=? WHERE id=?", (", ".join(dict.fromkeys(refs)), r["id"]))
    # Jede Änderung an Beiträgen, Bewertungen, Verknüpfungen, Stellungnahmen oder Konten erhöht den Datenstand (für Zwischenspeicher)
    for t in ("contributions", "ratings", "pairwise", "arg_ratings", "contribution_links", "statements", "stakeholders", "users"):
        for ev in ("INSERT", "UPDATE", "DELETE"):
            c.execute(f"CREATE TRIGGER IF NOT EXISTS dv_{t}_{ev.lower()} AFTER {ev} ON {t} BEGIN UPDATE data_version SET v=v+1 WHERE id=1; END")
    dcols = [r[1] for r in c.execute("PRAGMA table_info(drafts)")]
    if "sn_checked" not in dcols: c.execute("ALTER TABLE drafts ADD COLUMN sn_checked INTEGER")
    if "stage" not in dcols:                                             # Stand des Gesetzgebungsverfahrens nach der Begutachtung
        for col in ("stage TEXT", "stage_note TEXT", "rv TEXT", "rv_url TEXT", "bgbl TEXT", "inkraft TEXT", "stage_checked INTEGER"):
            c.execute("ALTER TABLE drafts ADD COLUMN " + col)
    ncols = [r[1] for r in c.execute("PRAGMA table_info(norms)")]
    if "kundmachung" not in ncols:
        c.execute("ALTER TABLE norms ADD COLUMN kundmachung TEXT")
    if c.execute("SELECT 1 FROM laws WHERE aenderung IS NOT NULL AND n_changes IS NULL LIMIT 1").fetchone():
        c.commit(); recompute_law_metrics(c)
    ucols = [r[1] for r in c.execute("PRAGMA table_info(users)")]
    if "last_seen" not in ucols:
        c.execute("ALTER TABLE users ADD COLUMN last_seen INTEGER")       # letzter Besuch von „Mein Konto“ (für „Neu seit …“)
    if "rating_hold" not in ucols:
        c.execute("ALTER TABLE users ADD COLUMN rating_hold INTEGER DEFAULT 0")    # Stimmen vorläufig nicht gezählt (Gremium)
    if "notify" not in ucols:
        c.execute("ALTER TABLE users ADD COLUMN notify TEXT DEFAULT 'daily'")    # Benachrichtigungen zu gefolgten Inhalten
        c.execute("ALTER TABLE users ADD COLUMN last_digest INTEGER")
    if not c.execute("SELECT 1 FROM meta WHERE k='secret'").fetchone():
        c.execute("INSERT INTO meta VALUES('secret',?)", (secrets.token_hex(32),))
    if "consent_at" not in ucols:
        c.execute("ALTER TABLE users ADD COLUMN consent_at INTEGER")
        c.execute("ALTER TABLE users ADD COLUMN consent_version TEXT")
    # E-Mail nur für Bürger- und Organisationskonten eindeutig; mehrere Bots dürfen dieselbe Adresse des Auftraggebers nutzen
    usql = (c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone() or [""])[0]
    if "email TEXT UNIQUE" in usql:
        c.commit(); c.execute("PRAGMA foreign_keys=OFF")
        c.execute("BEGIN")
        c.execute(usql.replace("CREATE TABLE users(", "CREATE TABLE users_new(", 1).replace("email TEXT UNIQUE NOT NULL", "email TEXT NOT NULL", 1))
        c.execute("INSERT INTO users_new SELECT * FROM users")
        c.execute("DROP TABLE users"); c.execute("ALTER TABLE users_new RENAME TO users")
        c.execute("COMMIT"); c.execute("PRAGMA foreign_keys=ON")
    c.execute("CREATE INDEX IF NOT EXISTS ix_users_email ON users(email)")
    for ix in ("CREATE UNIQUE INDEX IF NOT EXISTS ux_users_email_person ON users(email) WHERE role!='bot'",
               "CREATE UNIQUE INDEX IF NOT EXISTS ux_users_botname ON users(lower(name)) WHERE role='bot' AND status!='deleted'"):
        try: c.execute(ix)
        except sqlite3.Error as e: sys.stderr.write("Index nicht angelegt (doppelte Einträge?): %r\n" % e)
    if "limit_hour" not in ucols:
        c.execute("ALTER TABLE users ADD COLUMN limit_hour INTEGER")
        c.execute("ALTER TABLE users ADD COLUMN limit_day INTEGER")
    # Einmalig (7.11.2026, auf Anweisung von Christoph Pramhofer): fiktive Beispielbeiträge und Beispielkonten des Pilots entfernen
    if c.execute("SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone() and not c.execute("SELECT 1 FROM meta WHERE k='mig_remove_examples'").fetchone():
        ex = [r[0] for r in c.execute("SELECT id FROM contributions WHERE example=1")]
        for cid in ex:
            c.execute("DELETE FROM ratings WHERE cid=?", (cid,))
            c.execute("DELETE FROM pairwise WHERE a=? OR b=? OR winner=?", (cid, cid, cid))
        c.execute("DELETE FROM contributions WHERE example=1")
        n_u = c.execute("DELETE FROM users WHERE example=1 AND id NOT IN (SELECT user_id FROM contributions)").rowcount
        c.execute("INSERT INTO audit(actor,action,target,note,created) VALUES(NULL,'remove-examples',NULL,?,?)",
                  (f"{len(ex)} Beispielbeiträge und {n_u} Beispielkonten entfernt", now()))
        c.execute("INSERT OR REPLACE INTO meta VALUES('mig_remove_examples', ?)", (str(now()),))
    # Einmalig (7.11.2026, auf Anweisung von Christoph Pramhofer): Auftraggeber des Bots „Federico“
    if c.execute("SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone() and not c.execute("SELECT 1 FROM meta WHERE k='mig_federico_principal'").fetchone():
        r = c.execute("SELECT id, bot_principal FROM users WHERE role='bot' AND name='Federico' AND example=0").fetchone()
        if r:
            g = c.execute("SELECT id FROM users WHERE gremium=1 ORDER BY id LIMIT 1").fetchone()
            c.execute("UPDATE users SET bot_principal='Christoph Pramhofer' WHERE id=?", (r[0],))
            c.execute("INSERT INTO audit(actor,action,target,note,created) VALUES(?,?,?,?,?)",
                      (g[0] if g else None, "gremium:profile", r[0], f"Auftraggeber: {r[1]} → Christoph Pramhofer", now()))
        c.execute("INSERT OR REPLACE INTO meta VALUES('mig_federico_principal', ?)", (str(now()),))
    # Einmalig (7.11.2026, auf Anweisung des Gremiumsmitglieds Christoph Pramhofer): Bot „Federico“ 100 Beiträge pro Stunde
    if c.execute("SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone() and not c.execute("SELECT 1 FROM meta WHERE k='mig_federico_limit'").fetchone():
        r = c.execute("SELECT id FROM users WHERE role='bot' AND name='Federico' AND example=0").fetchone()
        if r:
            g = c.execute("SELECT id FROM users WHERE gremium=1 ORDER BY id LIMIT 1").fetchone()
            c.execute("UPDATE users SET limit_hour=100, limit_day=2400 WHERE id=?", (r[0],))
            c.execute("INSERT INTO audit(actor,action,target,note,created) VALUES(?,?,?,?,?)",
                      (g[0] if g else None, "gremium:limit", r[0], "100 pro Stunde, 2.400 pro Tag", now()))
        c.execute("INSERT OR REPLACE INTO meta VALUES('mig_federico_limit', ?)", (str(now()),))
    # Einmalig (14.12.2026, auf Anweisung des Gremiumsmitglieds Christoph Pramhofer): Bot „Leonardo“ (Law as Code) 600 pro Stunde, 10.000 pro Tag
    if c.execute("SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone() and not c.execute("SELECT 1 FROM meta WHERE k='mig_leonardo_limit'").fetchone():
        r = c.execute("SELECT id FROM users WHERE role='bot' AND name='Leonardo' AND example=0").fetchone()
        if r:
            g = c.execute("SELECT id FROM users WHERE gremium=1 ORDER BY id LIMIT 1").fetchone()
            c.execute("UPDATE users SET limit_hour=600, limit_day=10000 WHERE id=?", (r[0],))
            c.execute("INSERT INTO audit(actor,action,target,note,created) VALUES(?,?,?,?,?)",
                      (g[0] if g else None, "gremium:limit", r[0], "600 pro Stunde, 10.000 pro Tag (Law as Code)", now()))
        c.execute("INSERT OR REPLACE INTO meta VALUES('mig_leonardo_limit', ?)", (str(now()),))
    if "read_limit_min" not in [r[1] for r in c.execute("PRAGMA table_info(users)")]:
        c.execute("ALTER TABLE users ADD COLUMN read_limit_min INTEGER")
    # Einmalig (14.12.2026, auf Anweisung des Gremiumsmitglieds Christoph Pramhofer): Bot „Leonardo“ 1.200 Leseanfragen pro Minute statt 120
    if c.execute("SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone() and not c.execute("SELECT 1 FROM meta WHERE k='mig_leonardo_read'").fetchone():
        r = c.execute("SELECT id FROM users WHERE role='bot' AND name='Leonardo' AND example=0").fetchone()
        if r:
            g = c.execute("SELECT id FROM users WHERE gremium=1 ORDER BY id LIMIT 1").fetchone()
            c.execute("UPDATE users SET read_limit_min=1200 WHERE id=?", (r[0],))
            c.execute("INSERT INTO audit(actor,action,target,note,created) VALUES(?,?,?,?,?)",
                      (g[0] if g else None, "gremium:limit", r[0], "1.200 Leseanfragen pro Minute (Law as Code)", now()))
        c.execute("INSERT OR REPLACE INTO meta VALUES('mig_leonardo_read', ?)", (str(now()),))
    # Schlüssel aus Version 0.2 ("74/abs1") auf Gesetz + Paragraph umstellen ("10007517/p74/abs1")
    c.execute("UPDATE contributions SET key='10007517/p'||key WHERE key NOT GLOB '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]/*'")
    c.commit()
    # Beispielbeiträge des Pilots wurden am 7.11.2026 entfernt; neue Installationen starten leer.
    if seed and os.environ.get("OR_LOAD_EXAMPLES") == "1" and not c.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        load_seed(c)
    # Beispielbeiträge: Ausgangstext nachtragen (für korrekte Diffs nach Novellen)
    try:
        data = json.load(open(os.path.join(HERE, "seed.json"), encoding="utf-8"))
        for sd in data["SEED"]:
            if sd.get("base"):
                c.execute("UPDATE contributions SET base_text=? WHERE example=1 AND key=? AND text=? AND base_text IS NULL", (sd["base"], sd["key"], sd["text"]))
        c.commit()
    except Exception as e:
        sys.stderr.write("Seed-Basistext: %r\n" % e)

def load_seed(c):
    data = json.load(open(os.path.join(HERE, "seed.json"), encoding="utf-8"))
    bot = data["BOT1"]; ids = {}
    def user(name, kind, extra):
        if name in ids: return ids[name]
        email = "beispiel-%d@offenes-recht.invalid" % (len(ids)+1)
        cur = c.execute("""INSERT INTO users(email,name,pw_hash,role,status,verified,example,org_register,
             bot_principal,bot_mandate,bot_operator,bot_model,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (email, name, "!", kind, "active", 1, 1, extra.get("reg"), extra.get("principal"), extra.get("mandate"),
             extra.get("operator"), extra.get("model"), now()))
        ids[name] = cur.lastrowid; return ids[name]
    for s in data["SEED"]:
        extra = {}
        if s["kind"] == "bot":
            extra = {"principal": bot["auftraggeber"], "mandate": bot["auftrag"], "model": bot["modell"], "operator": "Institut für Legistik (Beispiel)"}
        if s["kind"] == "org":
            extra = {"reg": (s.get("verified") or "").replace("Organisation, ", "")}
        uid = user(s["author"], s["kind"], extra)
        g = [a+b for a, b in zip(s["r"]["g1"], s["r"]["g2"])]
        pw = s.get("pw") or {"wins": 0, "n": 0}
        w = s.get("w") or {}
        c.execute("""INSERT INTO contributions(key,type,text,why,w_quote,w_from,w_to,user_id,seed_h,seed_t,seed_n,
                     seed_pw_wins,seed_pw_n,example,created,base_text) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)""",
                  (s["key"], s["type"], s["text"], s.get("why"), w.get("quote"), w.get("from"), w.get("to"), uid,
                   g[0], g[1], g[2], pw["wins"], pw["n"], now()-86400*7, s.get("base")))
    c.commit()

def public_user(r):
    if r is None: return None
    if r["status"] == "deleted":
        return {"id": r["id"], "name": "Gelöschtes Konto", "role": "deleted", "status": "deleted", "verified": False, "example": False}
    u = {"id": r["id"], "name": r["name"], "role": r["role"], "status": r["status"], "verified": bool(r["verified"]),
         "example": bool(r["example"])}
    if r["role"] == "org": u["register"] = r["org_register"]
    if r["role"] == "bot":
        u["bot"] = {"principal": r["bot_principal"], "mandate": r["bot_mandate"], "operator": r["bot_operator"],
                    "model": r["bot_model"], "approved_at": r["decided_at"]}
    return u

def me_view(r):
    u = public_user(r)
    u.update({"email": r["email"], "gremium": bool(r["gremium"]), "email_verified": bool(r["email_verified"])})
    if r["role"] == "bot" and r["api_key_once"]:
        u["api_key_once"] = r["api_key_once"]
    u["can_post"] = r["status"] == "active"
    u["can_rate"] = r["status"] == "active" and r["role"] == "citizen"
    return u

def contribution_stats(c, rows):
    """Bewertungen ohne Gruppen: Zustimmungsquote mit Wilson-Untergrenze; Paarvergleich je Stelle (Bradley-Terry)."""
    ids = [r["id"] for r in rows]
    agg = {i: [0, 0, 0] for i in ids}
    if ids:
        q = ",".join("?"*len(ids))
        for r in c.execute(f"""SELECT cid, v, COUNT(*) n FROM ratings WHERE cid IN ({q})
                               AND user_id NOT IN (SELECT id FROM users WHERE rating_hold=1) GROUP BY cid, v""", ids):
            agg[r["cid"]]["htn".index(r["v"])] += r["n"]
    out = {}
    for r in rows:
        h, t, n = agg[r["id"]]
        h += r["seed_h"]; t += r["seed_t"]; n += r["seed_n"]
        tot = h+t+n; pos = h + 0.5*t
        lo, hi = wilson(pos, tot)
        share = pos/tot if tot else 0
        if tot < 10: status = "Neu"
        elif lo >= 0.55: status = "Breite Zustimmung"
        elif hi < 0.45: status = "Überwiegend abgelehnt"
        else: status = "Offen"
        out[r["id"]] = {"h": h, "t": t, "n": n, "total": tot, "share": round(share, 4), "lower": round(lo, 4),
                        "upper": round(hi, 4), "status": status, "score": round(lo, 4)}
    # Paarvergleich je Stelle
    props = {}
    for r in rows:
        if r["type"] == "prop": props.setdefault(r["key"], []).append(r)
    for key, lst in props.items():
        if len(lst) < 2: continue
        pid = [r["id"] for r in lst]
        comps = []
        q = ",".join("?"*len(pid))
        for p in c.execute(f"SELECT a,b,winner FROM pairwise WHERE a IN ({q}) AND b IN ({q}) AND user_id NOT IN (SELECT id FROM users WHERE rating_hold=1)", pid+pid):
            if p["winner"] == 0:
                comps += [(p["a"], p["b"], .5), (p["b"], p["a"], .5)]
            else:
                comps.append((p["winner"], p["b"] if p["winner"] == p["a"] else p["a"], 1))
        # Beispielwerte: gegen die jeweils anderen Vorschläge verteilt
        for r in lst:
            if r["seed_pw_n"]:
                others = [x for x in pid if x != r["id"]]
                for o in others:
                    comps.append((r["id"], o, r["seed_pw_wins"]/len(others)))
        n_comp = sum(1 for _ in c.execute(f"SELECT 1 FROM pairwise WHERE a IN ({q})", pid)) + max((r["seed_pw_n"] for r in lst), default=0)
        st = bradley_terry(pid, comps)
        ranked = sorted(pid, key=lambda i: -st[i])
        for rank, i in enumerate(ranked, 1):
            out[i]["pw"] = {"rank": rank, "of": len(pid), "strength": round(st[i], 4), "comparisons": n_comp}
    return out

def key_label(c, key, _cache={}):
    """'10007517/p359b/abs5' -> 'GewO 1994 § 359b Abs. 5' (für Listen über mehrere Gesetze)."""
    parts = key.split("/")
    law = c.execute("SELECT abk, kurztitel FROM laws WHERE gnr=?", (parts[0],)).fetchone()
    n = c.execute("SELECT label FROM norms WHERE gnr=? AND pid=?", (parts[0], parts[1])).fetchone() if len(parts) > 1 else None
    out = ((law["abk"] or law["kurztitel"]) + " ") if law else ""
    if len(parts) > 1 and parts[1] == "gesetz": return out + "(gesamte Rechtsvorschrift)"
    if parts[0].startswith("9") and len(parts) > 2 and parts[2] != "ganz":
        r = c.execute("SELECT label, body, fetched FROM norms WHERE gnr=? AND pid=?", (parts[0], parts[1])).fetchone()
        if not r or not r["body"]: return out + parts[1]
        ck = (parts[0], parts[1], r["fetched"])
        if ck not in _cache:                                    # einheitliche Zitierweise der Entwurfsstellen (siehe draft_places)
            e = c.execute("SELECT body FROM norms WHERE gnr=? AND pid='erl'", (parts[0],)).fetchone() if parts[1] != "erl" else None
            _cache[ck] = draft_places(json.loads(r["body"])["units"], erl=(parts[1] == "erl"),
                                      hints=erl_hints(json.loads(e["body"])["units"]) if e and e["body"] else None)[0]
        pl = _cache[ck].get("/".join(parts[2:]))
        if pl: return out + pl["full"]
        return out + r["label"]
    out += n["label"] if n else (parts[1] if len(parts) > 1 else "")
    if parts[2:] == ["ganz"]: return out + " (gesamt)"
    for p in parts[2:]:
        m = re.match(r"^(abs|z|lit)(\w+?)(_\d+)?$", p)
        if m: out += {"abs": " Abs. ", "z": " Z ", "lit": " lit. "}[m.group(1)] + m.group(2)
    return out

REMOVE_REASONS = {"illegal": "Rechtswidriger Inhalt", "attack": "Persönlicher Angriff", "spam": "Spam oder Werbung",
                  "offtopic": "Kein Bezug zur Norm", "bot": "Nicht gekennzeichneter Bot", "other": "Sonstiger Verstoß gegen die Regeln"}

def serialize(rows, stats, users):
    res = []
    for r in rows:
        if r["removed_at"]:
            res.append({"id": r["id"], "key": r["key"], "type": r["type"], "text": "", "why": None, "w": None, "author": None,
                        "example": False, "via": r["via"], "base": None, "where": key_label(db(), r["key"]), "created": r["created"],
                        "stats": {"h": 0, "t": 0, "n": 0, "total": 0, "share": 0, "lower": 0, "upper": 1, "status": "Entfernt", "score": -1},
                        "removed": {"at": r["removed_at"], "reason": REMOVE_REASONS.get(r["removed_reason"], r["removed_reason"]), "note": r["removed_note"]}})
            continue
        res.append({"id": r["id"], "key": r["key"], "type": r["type"], "text": r["text"], "why": r["why"],
                    "w": {"quote": r["w_quote"], "from": r["w_from"], "to": r["w_to"]} if r["w_quote"] else None,
                    "author": users.get(r["user_id"]), "example": bool(r["example"]), "via": r["via"], "base": r["base_text"],
                    "where": key_label(db(), r["key"]), "op": r["op"], "amend": amend_for(db(), r),
                    "gold": {"celex": r["celex"], "url": eurlex(r["celex"]) if r["celex"] else None} if r["gold"] else None,
                    "created": r["created"], "stats": stats[r["id"]], "on_behalf": on_behalf(db(), r)})
    return res

def all_users(c):
    return {r["id"]: public_user(r) for r in c.execute("SELECT * FROM users")}

def log(actor, action, target=None, note=None):
    db().execute("INSERT INTO audit(actor,action,target,note,created) VALUES(?,?,?,?,?)", (actor, action, target, note, now()))

# ---------- RIS (Rechtsinformationssystem des Bundes) ----------
import urllib.request, urllib.parse, xml.etree.ElementTree as ET, datetime
from concurrent.futures import ThreadPoolExecutor

RIS_API = "https://data.bka.gv.at/ris/api/v2.6/Bundesrecht"
SN_RE = re.compile(r"\d+/SN-\d+/ME")
RIS_UA = "OffenesRecht/1 (+" + os.environ.get("OR_PUBLIC_URL", "https://offenesrecht.at") + ")"
RIS_DELAY = float(os.environ.get("OR_RIS_DELAY", "0.4"))   # Pause zwischen Anfragen im Hintergrund
PILOT_GNR = "10007517"   # Gewerbeordnung 1994
_ris_lock = threading.Lock()
_zahlen_cache = {}; _ref_cache = {}
_prefetching = set()
_pool = ThreadPoolExecutor(max_workers=3)
NS = "{http://www.bka.gv.at}"

def ris_get(url, timeout=40):
    req = urllib.request.Request(url, headers={"User-Agent": RIS_UA, "Accept": "application/json, text/xml"})
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            last = e; time.sleep(1.5 * (attempt + 1))
    raise last

def ris_search(params):
    q = {"Applikation": "BrKons", "DokumenteProSeite": "OneHundred", "FassungVom": datetime.date.today().isoformat()}
    q.update(params)
    if q["Applikation"] != "BrKons": q.pop("FassungVom", None)
    d = json.loads(ris_get(RIS_API + "?" + urllib.parse.urlencode(q)))
    r = d.get("OgdSearchResult", {})
    if "Error" in r: raise RuntimeError("RIS: %s" % r["Error"])
    res = r.get("OgdDocumentResults", {})
    hits = int((res.get("Hits") or {}).get("#text", 0))
    docs = res.get("OgdDocumentReference") or []
    if isinstance(docs, dict): docs = [docs]
    return hits, docs

def _meta(doc):
    m = doc["Data"]["Metadaten"]; b = m.get("Bundesrecht", {}); k = b.get("BrKons", {})
    refs = (doc["Data"].get("Dokumentliste") or {}).get("ContentReference") or []
    if isinstance(refs, dict): refs = [refs]
    main = next((r for r in refs if r.get("ContentType") == "MainDocument"), refs[0] if refs else {})
    urls = (main.get("Urls") or {}).get("ContentUrl") or []
    if isinstance(urls, dict): urls = [urls]
    xml = next((u["Url"] for u in urls if u.get("DataType") == "Xml"), None)
    idx = (k.get("Indizes") or {}).get("item")
    if isinstance(idx, list): idx = idx[0] if idx else None
    return {"nor": m["Technisch"]["ID"], "gnr": k.get("Gesetzesnummer"), "kurztitel": (b.get("Kurztitel") or "").strip(),
            "titel": re.sub(r"<br\s*/?>", " · ", b.get("Titel") or ""), "abk": k.get("Abkuerzung"), "typ": k.get("Typ") or "",
            "idx": idx, "kundmachung": k.get("Kundmachungsorgan"), "inkraft": k.get("Inkrafttretensdatum"),
            "eli": b.get("Eli"), "label": k.get("ArtikelParagraphAnlage") or "", "xml": xml, "aenderung": k.get("Aenderung")}

def type_group(t):
    t = (t or "").strip()
    if t.startswith("Vertrag"): return "vertrag"
    if t in ("V", "Vo") or t.startswith("V ") or t.startswith("V("): return "v"
    if t in ("BG", "BVG", "B-VG", "G", "F") or t.endswith("G"): return "g"
    if t.startswith("K"): return "k"
    return "sonst"

def pid_of(label):
    """'§ 74a' -> 'p74a', 'Art. 1' -> 'art1', 'Anl. 7' -> 'anl7'; sonst bereinigt."""
    l = label.strip()
    m = re.match(r"^(§|Art\.?|Artikel|Anl\.?|Anlage)\s*(.*)$", l)
    pre, rest = ({"§": "p"}.get(m.group(1), "art" if m and m.group(1).startswith("Art") else "anl"), m.group(2)) if m else ("x", l)
    rest = re.sub(r"[^0-9A-Za-z]", "", rest).lower() or "0"
    return pre + rest

def sort_key(label, i):
    m = re.match(r"^(§|Art|Anl)\D*(\d+)([a-z]*)", label.strip())
    if not m: return 300_000_000 + i
    base = {"§": 0, "Art": 100_000_000, "Anl": 200_000_000}[m.group(1)]
    suf = sum((ord(ch) - 96) * (27 ** (2 - n)) for n, ch in enumerate(m.group(3)[:3]))
    return base + int(m.group(2)) * 20000 + suf

# ---------- Kennzahlen aus der RIS-Änderungsliste ----------
_BGBL_RE = re.compile(r"BGBl\.\s*(?:I{1,3}\s*)?Nr\.\s*\d+/(\d{4})")
def celex_norm(x):
    """Alte CELEX-Schreibweise '390L0314' -> '31990L0314'; neue bleibt."""
    x = x.strip().upper()
    m = re.fullmatch(r"([0-9])(\d{2})([A-Z]{1,2})(\d{4})(\(\d+\))?", x)
    if m: return m.group(1) + ("19" if int(m.group(2)) > 50 else "20") + m.group(2) + m.group(3) + m.group(4) + (m.group(5) or "")
    return x if re.fullmatch(r"[0-9]\d{4}[A-Z]{1,2}\d{4}(\(\d+\))?", x) else None

def law_metrics(aenderung, titel=None, kundmachung=None):
    lines = [l.strip() for l in (aenderung or "").splitlines() if l.strip()]
    changes = [l for l in lines if l.startswith("BGBl")]
    years = []
    for l in changes:
        m = _BGBL_RE.search(l)
        if m: years.append(int(m.group(1)))
    celex = []
    for l in lines:
        for blk in re.findall(r"CELEX-Nr\.?:\s*([^\]]+)", l):
            for tok in re.split(r"[,;\s]+", blk):
                cx = celex_norm(tok) if tok else None
                if cx and cx not in celex: celex.append(cx)
    m = re.search(r"StF:\s*[^·/]*?\d+/(\d{4})", titel or "") or re.search(r"\d+/(\d{4})", kundmachung or "")
    stf = int(m.group(1)) if m else None
    return {"n_changes": len(changes), "years": years, "celex": celex, "stf_year": stf, "last_year": max(years) if years else stf}

def recompute_law_metrics(c):
    rows = c.execute("SELECT gnr, aenderung, titel, kundmachung FROM laws").fetchall()
    for r in rows:
        m = law_metrics(r["aenderung"], r["titel"], r["kundmachung"])
        c.execute("UPDATE laws SET n_changes=?, n_celex=?, stf_year=?, last_year=? WHERE gnr=?",
                  (m["n_changes"], len(m["celex"]), m["stf_year"], m["last_year"], r["gnr"]))
    c.commit(); _zahlen_cache.clear()

def eurlex(cx): return f"https://eur-lex.europa.eu/legal-content/DE/TXT/?uri=CELEX:{cx}"

def sync_catalog():
    """Alle in Kraft stehenden Rechtsvorschriften (je eine § 0-Norm) laden."""
    c = sqlite3.connect(DB_PATH, timeout=30); page = 1; n = 0; total = None
    while True:
        hits, docs = ris_search({"Abschnitt.Von": "0", "Abschnitt.Bis": "0", "Abschnitt.Typ": "Paragraph", "Seitennummer": page})
        total = hits
        for d in docs:
            try: x = _meta(d)
            except Exception as e:
                sys.stderr.write("RIS-Katalog, Eintrag übersprungen: %r\n" % e); continue
            if not x["gnr"]: continue
            c.execute("""INSERT INTO laws(gnr,kurztitel,titel,abk,typ,tgroup,idx,kundmachung,inkraft,eli,synced,aenderung) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                         ON CONFLICT(gnr) DO UPDATE SET kurztitel=excluded.kurztitel,titel=excluded.titel,abk=excluded.abk,typ=excluded.typ,
                         tgroup=excluded.tgroup,idx=excluded.idx,kundmachung=excluded.kundmachung,inkraft=excluded.inkraft,eli=excluded.eli,synced=excluded.synced,
                         aenderung=excluded.aenderung""",
                      (x["gnr"], x["kurztitel"], x["titel"], x["abk"], x["typ"], type_group(x["typ"]), x["idx"], x["kundmachung"], x["inkraft"], x["eli"], now(), x["aenderung"]))
            n += 1
        c.commit()
        if page * 100 >= hits or not docs: break
        page += 1; time.sleep(RIS_DELAY)
    all_hits, _ = ris_search({"DokumenteProSeite": "Ten"})
    c.row_factory = sqlite3.Row; recompute_law_metrics(c)
    c.execute("INSERT OR REPLACE INTO meta VALUES('catalog_synced',?)", (str(now()),))
    c.execute("INSERT OR REPLACE INTO meta VALUES('total_laws',?)", (str(total),))
    c.execute("INSERT OR REPLACE INTO meta VALUES('total_norms',?)", (str(all_hits),))
    c.commit(); c.close()
    sys.stderr.write(f"RIS-Katalog: {n} Rechtsvorschriften, {all_hits} Normen\n")

def sweep_counts():
    """Normzahl je Rechtsvorschrift über alle geltenden Normen zählen (Hintergrund, ca. 1.600 Anfragen)."""
    counts = {}; page = 1
    while True:
        hits, docs = ris_search({"Seitennummer": page})
        for d in docs:
            g = ((d["Data"]["Metadaten"].get("Bundesrecht") or {}).get("BrKons") or {}).get("Gesetzesnummer")
            if g: counts[g] = counts.get(g, 0) + 1
        if page * 100 >= hits or not docs: break
        page += 1; time.sleep(RIS_DELAY)
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.executemany("UPDATE laws SET n_norms=? WHERE gnr=? AND norms_listed=0", [(v, k) for k, v in counts.items()])
    c.execute("INSERT OR REPLACE INTO meta VALUES('counts_synced',?)", (str(now()),)); c.commit(); c.close()
    sys.stderr.write(f"RIS-Normzahlen: {len(counts)} Rechtsvorschriften gezählt\n")

def list_norms(gnr):
    """Normliste eines Gesetzes aus dem RIS holen (falls noch nicht vorhanden)."""
    c = db()
    stale = lambda: c.execute("SELECT 1 FROM norms WHERE gnr=? AND kundmachung IS NULL LIMIT 1", (gnr,)).fetchone()
    if c.execute("SELECT norms_listed FROM laws WHERE gnr=?", (gnr,)).fetchone()[0] and not stale(): return
    with _ris_lock:
        if db().execute("SELECT norms_listed FROM laws WHERE gnr=?", (gnr,)).fetchone()[0] and not stale(): return
        page = 1; rows = []
        while True:
            hits, docs = ris_search({"Gesetzesnummer": gnr, "Seitennummer": page})
            for d in docs:
                try: rows.append(_meta(d))
                except Exception as e: sys.stderr.write("RIS-Norm übersprungen: %r\n" % e)
            if page * 100 >= hits or not docs: break
            page += 1
        seen = set()
        for i, x in enumerate(rows):
            pid = pid_of(x["label"])
            if pid in seen: pid = pid + "_" + x["nor"][-4:].lower()
            seen.add(pid)
            c.execute("""INSERT INTO norms(nor,gnr,pid,label,sort,inkraft,xml_url,kundmachung) VALUES(?,?,?,?,?,?,?,?)
                         ON CONFLICT(nor) DO UPDATE SET pid=excluded.pid,label=excluded.label,sort=excluded.sort,inkraft=excluded.inkraft,xml_url=excluded.xml_url,
                         kundmachung=excluded.kundmachung""",
                      (x["nor"], gnr, pid, x["label"], sort_key(x["label"], i), x["inkraft"], x["xml"], x["kundmachung"] or ""))
        c.execute("UPDATE norms SET kundmachung='' WHERE gnr=? AND kundmachung IS NULL", (gnr,))
        c.execute("UPDATE laws SET norms_listed=?, n_norms=? WHERE gnr=?", (now(), len(rows), gnr)); c.commit()

def _txt(el):
    """Text eines XML-Elements ohne Gliederungssymbol; gdash/tab werden zu Zeichen."""
    parts = []
    def walk(e):
        tag = e.tag.replace(NS, "")
        if tag in ("gldsym", "symbol"): pass
        elif tag == "gdash": parts.append("–")
        elif tag == "tab": parts.append(" ")
        elif tag in ("n", "fnz", "fnt"): pass
        else:
            if e.text: parts.append(e.text)
            for ch in e: walk(ch)
        if e is not el and e.tail: parts.append(e.tail)
    walk(el)
    return re.sub(r"\s+", " ", "".join(parts)).strip()

def parse_norm_xml(raw):
    """RIS-XML einer Norm -> Überschriften und adressierbare Einheiten (Absatz, Ziffer, litera)."""
    root = ET.fromstring(raw)
    body = root.find(f"{NS}nutzdaten")
    seq = list(body.iter()) if body is not None else []
    in_text = False; heads = []; units = []; cur_abs = None; cur_z = None; n_free = 0
    consumed = set()
    for e in seq:
        tag = e.tag.replace(NS, "")
        if id(e) in consumed: continue
        if tag == "ueberschrift":
            t = (e.get("typ") or "")
            if t == "titel":
                in_text = (_txt(e) == "Text")
                continue
            if in_text:
                txt = _txt(e)
                if txt: heads.append({"typ": t, "t": txt})
            continue
        if not in_text: continue
        if tag == "absatz":
            for d in e.iter(): consumed.add(id(d))
            typ = e.get("typ") or ""
            txt = _txt(e)
            if not txt or typ in ("erltext",): continue
            m = re.match(r"^\((\d+[a-z]?)\)\s*(.*)$", txt)
            if m and typ in ("abs", "satz", "abbo", "ziffer"):
                cur_abs = "abs" + m.group(1); cur_z = None
                units.append({"a": cur_abs, "n": "(" + m.group(1) + ")", "t": m.group(2), "lvl": 0})
            elif typ in ("schlussteil", "schluss") and cur_abs:
                units.append({"a": cur_abs + "/s" + str(sum(1 for u in units if u["a"].startswith(cur_abs + "/s")) + 1), "n": "", "t": txt, "lvl": 1})
            else:
                n_free += 1; cur_abs = cur_abs or None
                key = (cur_abs + "/t" if cur_abs else "t") + str(n_free)
                units.append({"a": key, "n": "", "t": txt, "lvl": 1 if cur_abs else 0})
        elif tag == "listelem":
            for d in e.iter(): consumed.add(id(d))
            sym_el = e.find(f"{NS}symbol"); sym = (sym_el.text or "").strip() if sym_el is not None else ""
            txt = _txt(e)
            if not txt: continue
            base = cur_abs or "t0"
            m1 = re.match(r"^(\d+[a-z]?)\.$", sym); m2 = re.match(r"^([a-z]{1,3})\)$", sym)
            if m1:
                cur_z = base + "/z" + m1.group(1)
                units.append({"a": cur_z, "n": sym, "t": txt, "lvl": 1})
            elif m2:
                parent = cur_z or base
                units.append({"a": parent + "/lit" + m2.group(1), "n": sym, "t": txt, "lvl": 2 if cur_z else 1})
            else:
                n_free += 1
                units.append({"a": base + "/e" + str(n_free), "n": sym, "t": txt, "lvl": 1})
        elif tag == "schlussteil":
            for d in e.iter(): consumed.add(id(d))
            txt = _txt(e)
            if txt and cur_abs:
                units.append({"a": cur_abs + "/s" + str(sum(1 for u in units if u["a"].startswith(cur_abs + "/s")) + 1), "n": "", "t": txt, "lvl": 1})
    # eindeutige Schlüssel sicherstellen
    seen = {}
    for u in units:
        if u["a"] in seen:
            seen[u["a"]] += 1; u["a"] = u["a"] + "_" + str(seen[u["a"]])
        else: seen[u["a"]] = 1
    title = next((h["t"] for h in reversed(heads) if h["typ"] in ("para", "g1min", "g2min")), None) or (heads[-1]["t"] if heads else "")
    return {"heads": heads, "units": units, "title": title}

def fetch_norm(nor):
    c = db()
    r = c.execute("SELECT * FROM norms WHERE nor=?", (nor,)).fetchone()
    if r is None: return None
    if r["body"]: return json.loads(r["body"])
    raw = ris_get(r["xml_url"])
    try:
        body = parse_norm_xml(raw)
    except Exception as e:
        body = {"heads": [], "units": [{"a": "t1", "n": "", "t": "(Text konnte nicht gelesen werden: %s)" % e, "lvl": 0}], "title": ""}
    c.execute("UPDATE norms SET body=?, title=?, fetched=? WHERE nor=?", (json.dumps(body, ensure_ascii=False), body["title"], now(), nor)); c.commit()
    return body

def prefetch_law(gnr):
    """Alle Normtexte eines Gesetzes im Hintergrund laden (3 parallel, höflich)."""
    if gnr in _prefetching or len(_prefetching) >= 4: return   # höchstens 4 Gesetze gleichzeitig vorladen
    _prefetching.add(gnr)
    def job():
        try:
            nors = [r[0] for r in db().execute("SELECT nor FROM norms WHERE gnr=? AND body IS NULL ORDER BY sort", (gnr,))]
            def one(n):
                try: fetch_norm(n); time.sleep(RIS_DELAY)
                except Exception as e: sys.stderr.write("RIS %s: %r\n" % (n, e))
            list(_pool.map(one, nors))
        finally:
            _prefetching.discard(gnr)
    threading.Thread(target=job, daemon=True).start()

def ris_background():
    """Beim Start: Katalog (wöchentlich) und Normzahlen; GewO vorab laden."""
    try:
        init_db(seed=False)
        c = db()
        last = c.execute("SELECT v FROM meta WHERE k='catalog_synced'").fetchone()
        if not last or now() - int(last[0]) > 7*86400:
            sync_catalog()
        if c.execute("SELECT 1 FROM laws WHERE gnr=?", (PILOT_GNR,)).fetchone():
            list_norms(PILOT_GNR); prefetch_law(PILOT_GNR)
        last = c.execute("SELECT v FROM meta WHERE k='counts_synced'").fetchone()
        if not last or now() - int(last[0]) > 7*86400:
            sweep_counts()
    except Exception as e:
        sys.stderr.write("RIS-Hintergrund: %r\n" % e)

def unit_text(key):
    """Aktueller Text einer Einheit 'gnr/pid/abs1/z2' – für den Ausgangstext eines Vorschlags.
    Sonderfälle: 'gnr/pid/ganz' = ganze Norm, 'gnr/gesetz/ganz' = ganze Rechtsvorschrift."""
    parts = key.split("/")
    if len(parts) < 3: return None
    if parts[1] == "gesetz":
        if parts[2:] != ["ganz"]: return None
        law = db().execute("SELECT kurztitel, n_norms FROM laws WHERE gnr=?", (parts[0],)).fetchone()
        return f"{law['kurztitel']} (gesamte Rechtsvorschrift)" if law else None
    r = db().execute("SELECT body FROM norms WHERE gnr=? AND pid=?", (parts[0], parts[1])).fetchone()
    if not r or not r["body"]: return None
    units = json.loads(r["body"])["units"]
    a = "/".join(parts[2:])
    if a == "ganz":
        return " ".join((u["n"] + " " + u["t"]).strip() for u in units) or None
    return next((u["t"] for u in units if u["a"] == a), None)

def whole_key(key):
    """'ganz' = ganze Norm, 'gesetz' = ganze Rechtsvorschrift, sonst None."""
    p = key.split("/")
    if len(p) == 3 and p[2] == "ganz": return "gesetz" if p[1] == "gesetz" else "ganz"
    return None

# ---------- Novellierungstext (legistischer Entwurf aus Vorschlägen) ----------
# Erzeugt Novellierungsanordnungen nach den Legistischen Richtlinien des Bundes (vereinfacht):
#   „In § 74 Abs. 2 Z 1 wird das Wort „X“ durch die Wortfolge „Y“ ersetzt.“ · „… wird nach … eingefügt.“
#   „In § 74 Abs. 2 entfällt die Wortfolge „X“.“ · „§ 74 Abs. 2 Z 1 lautet: …“ · „§ 74 Abs. 2 Z 1 entfällt.“
# Der Entwurf ist ein Ausgangspunkt für die legistische Prüfung, keine fertige Regierungsvorlage.
import difflib

def _q(t): return "„" + t + "“"
def _wf(words): return ("das Wort " if len(words) == 1 else "die Wortfolge ") + _q(" ".join(words))
def _wf_dat(words): return ("dem Wort " if len(words) == 1 else "der Wortfolge ") + _q(" ".join(words))

def _count(words, seq):
    n = len(seq)
    return sum(1 for i in range(len(words) - n + 1) if words[i:i + n] == seq) if n else 0

def norm_ref(c, key):
    """'10007517/p74/abs2/z1' -> '§ 74 Abs. 2 Z 1' (ohne Gesetz)."""
    parts = key.split("/")
    n = c.execute("SELECT label FROM norms WHERE gnr=? AND pid=?", (parts[0], parts[1])).fetchone()
    out = n["label"] if n else parts[1]
    for p in parts[2:]:
        m = re.match(r"^(abs|z|lit)(\w+?)(_\d+)?$", p)
        if m: out += {"abs": " Abs. ", "z": " Z ", "lit": " lit. "}[m.group(1)] + m.group(2)
        elif p.startswith("s"): out += " Schlussteil"
    return out

def _unit_no(c, key):
    parts = key.split("/")
    r = c.execute("SELECT body FROM norms WHERE gnr=? AND pid=?", (parts[0], parts[1])).fetchone()
    if not r or not r["body"]: return ""
    a = "/".join(parts[2:])
    u = next((u for u in json.loads(r["body"])["units"] if u["a"] == a), None)
    return (u or {}).get("n") or ""

def _has_heading(c, key):
    parts = key.split("/")
    r = c.execute("SELECT title FROM norms WHERE gnr=? AND pid=?", (parts[0], parts[1])).fetchone()
    return bool(r and r["title"])

def amendment_instruction(c, row):
    """Novellierungsanordnung für einen Vorschlag (sqlite-Row oder dict mit key, op, base_text, text)."""
    key, op, base, new = row["key"], row["op"], row["base_text"] or "", row["text"] or ""
    whole = whole_key(key)
    if whole == "gesetz": return None                       # Aufhebung eines ganzen Gesetzes: eigener Artikel, siehe draft_bill
    ref = norm_ref(c, key)
    if whole == "ganz":
        return f"{ref} samt Überschrift entfällt." if _has_heading(c, key) else f"{ref} entfällt."
    if op == "repeal": return f"{ref} entfällt."
    A, B = base.split(), new.split()
    if not A: return f"{ref} lautet:\n{_q(new)}"
    ops = [o for o in difflib.SequenceMatcher(None, A, B, autojunk=False).get_opcodes() if o[0] != "equal"]
    changed = sum(max(i2 - i1, j2 - j1) for _, i1, i2, j1, j2 in ops)
    if not ops: return None
    if len(ops) > 3 or changed > 0.5 * len(A):
        no = _unit_no(c, key)
        return f"{ref} lautet:\n{_q((no + ' ' if no else '') + new)}"
    out = []
    for tag, i1, i2, j1, j2 in reversed(ops):          # von hinten, damit Positionen stabil bleiben (Ausgabe danach umgedreht)
        old, ins = A[i1:i2], B[j1:j2]
        # Kontext erweitern, bis die zu ändernde Wortfolge im Ausgangstext eindeutig ist
        l, r = i1, i2; jl, jr = j1, j2
        while tag != "insert" and _count(A, A[l:r]) > 1 and (l > 0 or r < len(A)):
            if l > 0: l -= 1; jl -= 1
            elif r < len(A): r += 1; jr += 1
        if tag == "insert" and i1 == len(A) and A[-1].endswith((".", ":")) and ins and ins[0][:1].isupper():
            n_s = len(re.findall(r"[.!?](?=\s|$)", " ".join(ins)))
            out.append(f"Dem {ref} {'werden folgende Sätze' if n_s > 1 else 'wird folgender Satz'} angefügt:\n{_q(' '.join(ins))}")
        elif tag == "insert":
            if i1 > 0:
                k = i1 - 1
                while _count(A, A[k:i1]) > 1 and k > 0: k -= 1
                out.append(f"In {ref} wird nach {_wf_dat(A[k:i1])} {_wf(ins)} eingefügt.")
            else:
                k = 1
                while _count(A, A[0:k]) > 1 and k < len(A): k += 1
                out.append(f"In {ref} wird vor {_wf_dat(A[0:k])} {_wf(ins)} eingefügt.")
        elif tag == "delete" and (l, r) == (i1, i2):
            out.append(f"In {ref} entfällt {_wf(old)}.")
        else:
            o, n = A[l:r], B[jl:jr]
            if not n: out.append(f"In {ref} entfällt {_wf(o)}.")
            else: out.append(f"In {ref} wird {_wf(o)} durch {_wf(n)} ersetzt.")
    return " ".join(reversed(out))

_GENUS = (("ordnung", "die"), ("verordnung", "die"), ("novelle", "die"), ("vereinbarung", "die"), ("kundmachung", "die"),
          ("satzung", "die"), ("vertrag", "der"), ("kodex", "der"), ("tarif", "der"), ("abkommen", "das"), ("übereinkommen", "das"),
          ("protokoll", "das"), ("statut", "das"), ("gesetz", "das"), ("recht", "das"))
def law_article(name):
    """Bestimmter Artikel zum Kurztitel, z. B. 'die Gewerbeordnung 1994', 'das ASVG'."""
    w = [x for x in re.split(r"[\s\-–]+", name or "") if x and not re.fullmatch(r"[\d/.,()]+", x)]
    last = (w[-1] if w else "").lower()
    for suf, art in _GENUS:
        if last.endswith(suf): return art
    return "das" if name.isupper() or re.fullmatch(r"[A-ZÄÖÜ\-]+G", (name or "").split()[0]) else "die"
def _acc(art): return {"der": "den"}.get(art, art)
def _gen(art): return {"der": "des", "das": "des", "die": "der"}[art]

def last_change(aenderung):
    """Letzte Kundmachung aus der RIS-Änderungsliste, z. B. 'BGBl. I Nr. 56/2025'."""
    found = re.findall(r"BGBl\.\s*(?:I{1,3}\s*)?Nr\.\s*\d+/\d{4}", aenderung or "")
    return re.sub(r"\s+", " ", found[-1]) if found else None

def law_citation(c, gnr):
    law = c.execute("SELECT * FROM laws WHERE gnr=?", (gnr,)).fetchone()
    name = law["kurztitel"] if law else gnr
    stamm = law["kundmachung"] if law else None
    m = re.search(r"StF:\s*(BGBl\.\s*(?:I{1,3}\s*)?Nr\.\s*\d+/\d{4})", (law["titel"] if law else "") or "")
    if m: stamm = re.sub(r"\s+", " ", m.group(1))
    elif stamm: stamm = re.sub(r"\s*\(.*$", "", stamm).strip()
    last = last_change(law["aenderung"] if law else None)
    cit = f"{name}, {stamm}" if stamm else name
    if last and last != stamm: cit += f", zuletzt geändert durch {last}"
    return law, name, cit

def _sort_key(c, key):
    parts = key.split("/")
    if parts[1] == "gesetz": return (-1, -1)
    n = c.execute("SELECT sort, body FROM norms WHERE gnr=? AND pid=?", (parts[0], parts[1])).fetchone()
    if not n: return (10**12, 0)
    idx = 0
    if n["body"] and len(parts) > 2 and parts[2] != "ganz":
        a = "/".join(parts[2:]); units = json.loads(n["body"])["units"]
        idx = next((i for i, u in enumerate(units) if u["a"] == a), 0) + 1
    return (n["sort"], idx)

def draft_bill(c, rows, title=None):
    """Entwurf (Text) aus Vorschlägen: ein Bundesgesetz (Sammelnovelle bei mehreren Gesetzen), Verordnungen getrennt."""
    by = {}
    for r in rows:
        if r["type"] != "prop": continue
        by.setdefault(r["key"].split("/")[0], []).append(r)
    laws, other = [], []
    for gnr, lst in by.items():
        law = c.execute("SELECT tgroup FROM laws WHERE gnr=?", (gnr,)).fetchone()
        (laws if (law and law["tgroup"] == "g") or not law else other).append((gnr, sorted(lst, key=lambda r: _sort_key(c, r["key"]))))
    laws.sort(key=lambda x: (c.execute("SELECT kurztitel FROM laws WHERE gnr=?", (x[0],)).fetchone() or [""])[0])

    def body_for(gnr, lst, materials):
        law, name, cit = law_citation(c, gnr); art = law_article(name)
        rep = next((r for r in lst if whole_key(r["key"]) == "gesetz"), None)
        if rep:
            materials.append((f"Aufhebung {_gen(art)} {name}", rep["why"]))
            return [f"{art.capitalize()} {cit}, wird aufgehoben."], True
        lines = [f"{art.capitalize()} {cit}, wird wie folgt geändert:", ""]
        z = 0
        for r in lst:
            t = amendment_instruction(c, r)
            if not t: continue
            z += 1; lines += [f"{z}. {t}", ""]
            materials.append((f"Zu Z {z} ({norm_ref(c, r['key'])})", r["why"]))
        return lines[:-1], False

    out = ["ENTWURF – automatisch aus Vorschlägen auf Offenes Recht erzeugt. Vor einer Einbringung legistisch prüfen",
           "(Verweise, Inkrafttreten, Übergangsbestimmungen, Notifikation).", ""]
    if title: out += [title, ""]
    mats_all = []
    if laws:
        names = []
        for gnr, lst in laws:
            _, name, _ = law_citation(c, gnr); art = law_article(name)
            aufh = any(whole_key(r["key"]) == "gesetz" for r in lst)
            names.append((f"{_acc(art)} {name}", aufh))
        ch = [n for n, a in names if not a]; au = [n for n, a in names if a]
        def join(xs): return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " und " + xs[-1]
        verb = " und ".join(p for p in (
            (join(ch) + (" geändert wird" if len(ch) == 1 else " geändert werden")) if ch else "",
            (join(au) + (" aufgehoben wird" if len(au) == 1 else " aufgehoben werden")) if au else "") if p)
        if len(laws) == 1:
            out += [f"Bundesgesetz, mit dem {verb}", "", "Der Nationalrat hat beschlossen:", ""]
            lines, _ = body_for(laws[0][0], laws[0][1], mats_all); out += lines + [""]
        else:
            out += [f"Bundesgesetz, mit dem {verb}", "", "Der Nationalrat hat beschlossen:", "", "Inhaltsverzeichnis", ""]
            heads = []
            for i, (gnr, lst) in enumerate(laws, 1):
                _, name, _ = law_citation(c, gnr); art = law_article(name)
                aufh = any(whole_key(r["key"]) == "gesetz" for r in lst)
                heads.append(f"{'Aufhebung' if aufh else 'Änderung'} {_gen(art)} {name}")
                out.append(f"Artikel {i}\t{heads[-1]}")
            out.append("")
            for i, (gnr, lst) in enumerate(laws, 1):
                mats = []
                out += [f"Artikel {i}", heads[i - 1], ""]
                lines, _ = body_for(gnr, lst, mats); out += lines + [""]
                mats_all += [(f"Artikel {i}, {k}", w) for k, w in mats]
    for gnr, lst in other:
        _, name, _ = law_citation(c, gnr); art = law_article(name)
        out += ["", "––––", "", f"Verordnung, mit der {_acc(art)} {name} geändert wird",
                "", "[Verordnungsgeber und Rechtsgrundlage ergänzen]", ""]
        mats = []; lines, _ = body_for(gnr, lst, mats); out += lines + [""]
        mats_all += [(f"{name}, {k}", w) for k, w in mats]
    if mats_all:
        out += ["", "Erläuterungen", "", "Besonderer Teil", ""]
        for k, w in mats_all:
            out += [k + ":", (w or "").strip() or "(ohne Begründung)", ""]
    return "\n".join(out).rstrip() + "\n"

_amend_cache = {}
def amend_for(c, r):
    if r["type"] != "prop" or r["removed_at"] or is_draft(r["key"][:8]): return None
    k = (r["id"], r["text"], r["base_text"])
    if k not in _amend_cache:
        try: _amend_cache[k] = amendment_instruction(c, r)
        except Exception as e:
            sys.stderr.write("Novellierungstext %s: %r\n" % (r["id"], e)); _amend_cache[k] = None
    return _amend_cache[k]

# ---------- HTTP ----------
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
KEY_RE = re.compile(r"^\d{8}/[a-z]+[0-9a-z_]*(/[a-z]+[0-9a-z_]*){1,4}$")
_attempts = {}

class ApiError(Exception):
    def __init__(self, code, msg): self.code, self.msg = code, msg

def need(cond, code, msg):
    if not cond: raise ApiError(code, msg)


class Handler(BaseHTTPRequestHandler):
    server_version = "OffenesRecht/2.3"

    def log_message(self, fmt, *a):
        # bewusst ohne IP-Adresse (Datenschutz); Fehlersuche über Pfad und Status
        sys.stderr.write("%s\n" % (fmt % a))

    def client_ip(self):
        # nginx setzt X-Real-IP; sonst der letzte (vom Proxy angehängte) Eintrag in X-Forwarded-For
        rip = (self.headers.get("X-Real-IP") or "").strip()
        if rip: return rip
        xff = [x.strip() for x in (self.headers.get("X-Forwarded-For") or "").split(",") if x.strip()]
        return xff[-1] if xff else self.client_address[0]

    def send_cors(self):
        if getattr(self, "cors", False):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, Accept, Mcp-Session-Id, MCP-Protocol-Version")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Expose-Headers", "Mcp-Session-Id")
            self.send_header("Access-Control-Max-Age", "86400")

    # --- Antworten
    def send_json(self, code, obj, extra_headers=()):
        body = obj if isinstance(obj, (bytes, bytearray)) else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        for k, v in extra_headers: self.send_header(k, v)
        self.send_cors()
        self.send_header("Content-Length", str(len(body))); self.end_headers()
        if not self._head: self.wfile.write(body)

    def send_raw(self, code, ctype, data):
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff"); self.send_header("Content-Length", str(len(data))); self.end_headers()
        if not self._head: self.wfile.write(data)

    def send_static(self, path):
        if path in ("/v3", "/v3/", "/v3/index.html"):                # frühere Vorschau-Adresse: v3 ist jetzt die Startseite
            q = urllib.parse.urlsplit(self.path).query
            self.send_response(301); self.send_header("Location", "/" + ("?" + q if q else "")); self.send_header("Content-Length", "0"); self.end_headers()
            return
        name = "index.html" if path in ("/", "") else path.lstrip("/")
        full = os.path.realpath(os.path.join(STATIC, name))
        if not full.startswith(os.path.realpath(STATIC)) or not os.path.isfile(full):
            full = os.path.join(STATIC, "index.html")
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css",
                 ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}.get(os.path.splitext(full)[1], "application/octet-stream")
        data = open(full, "rb").read()
        if full.endswith(".html"): data = data.replace(b"__PUBLIC_URL__", PUBLIC_URL.encode())
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Length", str(len(data))); self.end_headers()
        if not self._head: self.wfile.write(data)

    # --- Anfrage
    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        gross = self.path.startswith("/api/v1/lean/units") and self.api_key_user()      # lange Codierungen nur von zugelassenen Bots
        need(n <= (3_000_000 if gross else 100_000), 413, "Anfrage zu groß.")
        try: return json.loads(self.rfile.read(n) or b"{}")
        except Exception: raise ApiError(400, "Ungültiges JSON.")

    def session_user(self):
        c = cookies.SimpleCookie(self.headers.get("Cookie") or "")
        if COOKIE not in c: return None
        row = db().execute("""SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id
                              WHERE s.token_hash=? AND s.expires>?""", (sha(c[COOKIE].value), now())).fetchone()
        return row

    def api_key_user(self):
        a = self.headers.get("Authorization") or ""
        if not a.startswith("Bearer "): return None
        row = db().execute("SELECT * FROM users WHERE api_key_hash=? AND role='bot'", (sha(a[7:].strip()),)).fetchone()
        need(row is not None, 401, "Unbekannter API-Schlüssel.")
        need(row["status"] == "active", 403, "Dieser Bot ist nicht (mehr) zugelassen.")
        return row

    def cookie_header(self, token, maxage):
        parts = [f"{COOKIE}={token}", "Path=/", "HttpOnly", "SameSite=Lax", f"Max-Age={maxage}"]
        if SECURE_COOKIE: parts.append("Secure")
        return ("Set-Cookie", "; ".join(parts))

    _head = False
    def do_GET(self): self.dispatch("GET")
    def do_HEAD(self): self._head = True; self.dispatch("GET")   # wie GET, aber ohne Inhalt (Link-Prüfer, Monitoring)
    def do_POST(self): self.dispatch("POST")
    def do_OPTIONS(self): self.dispatch("OPTIONS")
    def do_DELETE(self): self.dispatch("DELETE")

    def dispatch(self, method):
        if not WORK_SLOTS.acquire(timeout=30):                     # Überlast: lieber kurz abweisen als den Speicher sprengen
            self.send_json(503, {"error": "Der Server ist gerade ausgelastet. Bitte gleich noch einmal versuchen."}, (("Retry-After", "5"),)); return
        try: self._dispatch(method)
        finally:
            WORK_SLOTS.release(); trim_memory()

    def _dispatch(self, method):
        u = urlparse(self.path); path = u.path
        from urllib.parse import parse_qs
        self.query = {k: v[0] for k, v in parse_qs(u.query).items()}
        self.cors = path == "/mcp" or path.startswith("/api/v1/")
        try:
            if self.cors and method == "OPTIONS":
                self.send_response(204); self.send_cors(); self.send_header("Content-Length", "0"); self.end_headers(); return
            if path == "/mcp":
                if method != "POST":
                    return self.send_json(405, {"error": "Der MCP-Server nimmt nur POST (JSON-RPC) entgegen. Anleitung: " + PUBLIC_URL + "/#/api"}, [("Allow", "POST, OPTIONS")])
                bump("mcp")
                return mcp_http(self)
            if path.startswith("/api/v1/"):
                bump("api")
                if method == "GET" and path == "/api/v1/werkstatt/register.csv":
                    _bot(self); return self.send_raw(200, "text/csv; charset=utf-8", reg_csv(self.query))
                for m, rx, fn in API_PATTERNS:
                    mt = rx.match(path)
                    if mt and m == method:
                        return self.send_json(200, fn(self, *mt.groups()))
                raise ApiError(404, "Unbekannter Endpunkt. Übersicht: " + PUBLIC_URL + "/api/v1/openapi.json")
            if path.startswith("/.well-known/"):   # keine OAuth-/OpenID-Metadaten: ehrliches 404 statt der Startseite
                raise ApiError(404, "Nicht vorhanden.")
            if re.fullmatch(r"/(v|p|e)/\d{1,9}", path) and method == "GET":
                bump("share")
                return self.send_raw(200, "text/html; charset=utf-8", share_page(path))
            if path == "/og.png" and method == "GET":
                return self.send_raw(200, "image/png", og_png())
            if path.startswith("/feed/") or path == "/abmelden":
                need(method == "GET", 405, "Methode nicht erlaubt.")
                if path == "/abmelden": return self.send_raw(200, "text/html; charset=utf-8", unsubscribe_page(self.query))
                bump("rss")
                return self.send_raw(200, "application/rss+xml; charset=utf-8", feed(path))
            if not path.startswith("/api/"):
                need(method == "GET", 405, "Methode nicht erlaubt.")
                return self.send_static(path)
            # Schutz gegen Cross-Site-Anfragen: Web-POSTs brauchen eigenen Header, Bot-API nutzt Bearer-Schlüssel
            if method == "POST" and not path.startswith("/api/v1/"):
                need(self.headers.get("X-OR") == "1", 403, "Fehlender Anfrage-Header.")
            route = ROUTES.get((method, path))
            need(route is not None, 404, "Unbekannter Endpunkt.")
            if method == "POST" and path in VERIFY_REQUIRED:
                su = self.session_user()
                if su and not su["email_verified"]:
                    raise ApiError(403, "Bitte bestätigen Sie zuerst Ihre E-Mail-Adresse. Den Link haben wir an " + su["email"] + " geschickt; unter „Mein Konto“ können Sie ihn erneut anfordern.")
            result = route(self)
            if isinstance(result, tuple): self.send_json(200, result[0], result[1])
            else: self.send_json(200, result)
        except ApiError as e:
            self.send_json(e.code, {"error": e.msg})
        except Exception as e:
            sys.stderr.write("FEHLER %r\n" % e)
            import traceback; traceback.print_exc()
            self.send_json(500, {"error": "Interner Fehler."})

# ---------- Endpunkte ----------
def r_me(h):
    u = h.session_user()
    return {"user": me_view(u) if u else None}

def r_register(h):
    d = h.body(); c = db()
    role = d.get("role")
    need(role in ROLES, 400, "Bitte eine Kontoart wählen.")
    email = (d.get("email") or "").strip().lower(); name = (d.get("name") or "").strip()
    pw = d.get("password") or ""
    need(EMAIL_RE.match(email), 400, "Bitte eine gültige E-Mail-Adresse angeben.")
    need(2 <= len(name) <= 80, 400, "Bitte einen Namen oder ein Pseudonym (2–80 Zeichen) angeben.")
    need(len(pw) >= 10, 400, "Das Passwort braucht mindestens 10 Zeichen.")
    need(d.get("consent") is True, 400, "Bitte stimmen Sie der Datenschutzerklärung zu.")
    if role == "bot":
        need(not c.execute("SELECT 1 FROM users WHERE role='bot' AND status!='deleted' AND lower(name)=lower(?)", (name,)).fetchone(), 409,
             "Ein Bot mit diesem Namen existiert bereits. Bitte einen anderen Namen wählen.")
    else:
        need(not c.execute("SELECT 1 FROM users WHERE email=? AND role!='bot'", (email,)).fetchone(), 409, "Diese E-Mail-Adresse ist bereits registriert.")
    vals = {"org_register": None, "bot_principal": None, "bot_mandate": None, "bot_operator": None, "bot_model": None}
    status = "active"
    if role == "org":
        vals["org_register"] = (d.get("register") or "").strip()[:120]
        need(len(vals["org_register"]) >= 3, 400, "Bitte Firmenbuch- oder ZVR-Nummer angeben.")
    if role == "bot":
        for k, label, mn in (("bot_principal", "Auftraggeber", 3), ("bot_mandate", "Auftrag", 20),
                             ("bot_operator", "Betreiber", 3), ("bot_model", "Modell", 2)):
            vals[k] = (d.get(k.replace("bot_", "")) or "").strip()[:2000]
            need(len(vals[k]) >= mn, 400, f"Bitte {label} angeben" + (" (mindestens ein Satz)." if k == "bot_mandate" else "."))
        status = "pending"
    cur = c.execute("""INSERT INTO users(email,name,pw_hash,role,status,org_register,bot_principal,bot_mandate,bot_operator,bot_model,created)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (email, name, hash_pw(pw), role, status, vals["org_register"], vals["bot_principal"],
                     vals["bot_mandate"], vals["bot_operator"], vals["bot_model"], now()))
    c.execute("UPDATE users SET consent_at=?, consent_version=? WHERE id=?", (now(), CONSENT_VERSION, cur.lastrowid))
    log(cur.lastrowid, "register", cur.lastrowid, role); c.commit()
    try: send_verification(cur.lastrowid)
    except Exception as e: sys.stderr.write("Bestätigungsmail an Konto %d: %r\n" % (cur.lastrowid, e))
    return start_session(h, cur.lastrowid)

VERIFY_HOURS = 72
def send_verification(uid):
    u = db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    token = secrets.token_urlsafe(32)
    db().execute("INSERT INTO email_tokens VALUES(?,?,?,?,?)", (sha(token), uid, u["email"], now(), now() + VERIFY_HOURS * 3600)); db().commit()
    kind = {"citizen": "Ihr Bürgerkonto", "org": "das Konto Ihrer Organisation", "bot": "das Konto Ihres KI-Bots"}.get(u["role"], "Ihr Konto")
    send_mail(u["email"], "Offenes Recht: Bitte E-Mail-Adresse bestätigen",
              f"Hallo {u['name']},\n\nSie haben {kind} „{u['name']}“ bei Offenes Recht angelegt. Bitte bestätigen Sie Ihre E-Mail-Adresse über diesen Link:\n\n"
              f"{PUBLIC_URL}/#/bestaetigen/{token}\n\nDer Link ist {VERIFY_HOURS} Stunden gültig. Erst nach der Bestätigung können Sie Beiträge schreiben, bewerten und Inhalten folgen.\n\n"
              f"Wenn Sie sich nicht registriert haben, ignorieren Sie diese Nachricht.\n\nOffenes Recht\n{PUBLIC_URL}\n")

def r_verify_email(h):
    t = (h.body().get("token") or "").strip(); c = db()
    r = c.execute("SELECT * FROM email_tokens WHERE token_hash=?", (sha(t),)).fetchone()
    need(r and r["expires"] > now(), 400, "Der Bestätigungslink ist ungültig oder abgelaufen. Nach der Anmeldung können Sie unter „Mein Konto“ einen neuen anfordern.")
    u = c.execute("SELECT * FROM users WHERE id=? AND status!='deleted'", (r["user_id"],)).fetchone()
    need(u and u["email"] == r["email"], 400, "Dieser Link gehört zu einer anderen E-Mail-Adresse.")
    c.execute("UPDATE users SET email_verified=1 WHERE id=?", (u["id"],)); c.execute("DELETE FROM email_tokens WHERE user_id=?", (u["id"],))
    log(u["id"], "email-verified", u["id"], None); c.commit()
    return {"ok": True, "name": u["name"], "role": KIND_OUT.get(u["role"], u["role"])}

def r_verify_resend(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    need(not u["email_verified"], 400, "Ihre E-Mail-Adresse ist bereits bestätigt.")
    n = db().execute("SELECT COUNT(*) FROM email_tokens WHERE user_id=? AND created>?", (u["id"], now() - 3600)).fetchone()[0]
    need(n < 3, 429, "Es wurden gerade mehrere Links verschickt. Bitte in einer Stunde erneut versuchen.")
    try: send_verification(u["id"])
    except ApiError: raise
    except Exception as e:
        sys.stderr.write("Bestätigungsmail an Konto %d: %r\n" % (u["id"], e))
        raise ApiError(502, "Die E-Mail konnte gerade nicht versendet werden. Bitte später erneut versuchen.")
    return {"ok": True, "email": u["email"]}

# Schreiben, Bewerten, Folgen, Melden erst nach bestätigter E-Mail-Adresse
VERIFY_REQUIRED = {"/api/contributions", "/api/ratings", "/api/pairwise", "/api/report", "/api/packages", "/api/package/update", "/api/package/add",
                   "/api/package/rate", "/api/argrate", "/api/annotate", "/api/follow", "/api/account/notify"}

def start_session(h, uid):
    token = secrets.token_urlsafe(32)
    db().execute("INSERT INTO sessions VALUES(?,?,?)", (sha(token), uid, now()+SESSION_DAYS*86400)); db().commit()
    u = db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return {"user": me_view(u)}, [h.cookie_header(token, SESSION_DAYS*86400)]

def r_login(h):
    d = h.body(); ip = h.client_ip()
    lst = [t for t in _attempts.get(ip, []) if t > now()-600]
    need(len(lst) < 10, 429, "Zu viele Anmeldeversuche. Bitte in zehn Minuten erneut versuchen.")
    email = (d.get("email") or "").strip().lower(); pw = d.get("password") or ""
    rows = db().execute("SELECT * FROM users WHERE email=? AND status!='deleted' ORDER BY role='bot', name", (email,)).fetchall()
    ok = [u for u in rows if check_pw(pw, u["pw_hash"])]
    if not ok:
        lst.append(now()); _attempts[ip] = lst
        raise ApiError(401, "E-Mail-Adresse oder Passwort stimmen nicht.")
    ok = [u for u in ok if u["status"] != "suspended"]
    need(ok, 403, "Dieses Konto ist gesperrt.")
    if len(ok) > 1:
        aid = int(d.get("account_id") or 0)
        pick = next((u for u in ok if u["id"] == aid), None)
        if not pick:
            return {"choose": [{"id": u["id"], "name": u["name"], "role": u["role"], "status": u["status"]} for u in ok]}
        return start_session(h, pick["id"])
    return start_session(h, ok[0]["id"])

def r_logout(h):
    c = cookies.SimpleCookie(h.headers.get("Cookie") or "")
    if COOKIE in c: db().execute("DELETE FROM sessions WHERE token_hash=?", (sha(c[COOKIE].value),)); db().commit()
    return {"ok": True}, [h.cookie_header("", 0)]

def r_ack_key(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    db().execute("UPDATE users SET api_key_once=NULL WHERE id=?", (u["id"],)); db().commit()
    return {"ok": True}

def data_version(c=None):
    return (c or db()).execute("SELECT v FROM data_version WHERE id=1").fetchone()[0]

_state_cache = {}; _state_lock = threading.Lock()
def contributions_json(c, gnr):
    """Serialisierte Beitragsliste, je Datenstand einmal berechnet und von allen Anfragen geteilt (spart Speicher und Rechenzeit)."""
    k = (gnr or "*", data_version(c))
    hit = _state_cache.get(k)
    if hit is not None: return hit
    with _state_lock:
        hit = _state_cache.get(k)
        if hit is not None: return hit
        if gnr: rows = c.execute("SELECT * FROM contributions WHERE key LIKE ? ORDER BY id", (gnr + "/%",)).fetchall()
        else: rows = c.execute("SELECT * FROM contributions ORDER BY id").fetchall()
        data = json.dumps(serialize(rows, contribution_stats(c, rows), all_users(c)), ensure_ascii=False).encode()
        del rows
        for old in [x for x in _state_cache if x[1] != k[1] or len(_state_cache) > 40]: _state_cache.pop(old, None)
        _state_cache[k] = data
    trim_memory()
    return data

def r_state(h):
    c = db(); u = h.session_user()
    gnr = h.query.get("gnr", "")
    gnr = gnr if re.fullmatch(r"\d{8}", gnr) else ""
    rest = {"user": me_view(u) if u else None, "myRatings": {}, "myPairs": []}
    if u:
        rest["myRatings"] = {str(r["cid"]): r["v"] for r in c.execute("SELECT cid,v FROM ratings WHERE user_id=?", (u["id"],))}
        rest["myPairs"] = [[r["a"], r["b"]] for r in c.execute("SELECT a,b FROM pairwise WHERE user_id=?", (u["id"],))]
    tail = json.dumps(rest, ensure_ascii=False).encode()
    if h.query.get("only") == "me": return b'{"contributions":[],' + tail[1:]   # v3: Nutzerdaten ohne Beitragsliste (Beiträge je Gesetz)
    return b'{"contributions":' + contributions_json(c, gnr) + b"," + tail[1:]

_props_cache = {}
def r_proposals(h):
    """Vorschläge zum geltenden Recht, gereiht und seitenweise (statt alle Beiträge in den Browser zu laden).
    mode: auto | best | new | contested; auto = „best“, sobald mindestens drei Vorschläge je 5 Stimmen haben, sonst „new“."""
    c = db(); k = data_version(c)
    lst = _props_cache.get(k)
    if lst is None:
        rows = c.execute("SELECT * FROM contributions WHERE type='prop' AND removed_at IS NULL AND key NOT LIKE '9%' ORDER BY id").fetchall()
        lst = serialize(rows, contribution_stats(c, rows), all_users(c))
        _props_cache.clear(); _props_cache[k] = lst
    rated = sum(1 for x in lst if x["stats"]["total"] >= 5)
    mode = h.query.get("mode") or "auto"
    if mode not in ("best", "new", "contested"): mode = "best" if rated >= 3 else "new"
    if mode == "new": out = sorted(lst, key=lambda x: (x["created"] or 0, x["id"]), reverse=True)
    elif mode == "contested": out = sorted([x for x in lst if x["stats"]["total"] >= 5], key=lambda x: x["stats"]["total"] * (1 - abs(x["stats"]["share"] - .5) * 2), reverse=True)
    else: out = sorted(lst, key=lambda x: x["stats"]["score"], reverse=True)
    try: limit = max(1, min(200, int(h.query.get("limit") or 6))); offset = max(0, int(h.query.get("offset") or 0))
    except ValueError: raise ApiError(400, "limit und offset müssen Zahlen sein.")
    return {"mode": mode, "total": len(out), "all": len(lst), "rated": rated, "proposals": out[offset:offset + limit]}

def create_contribution(u, d, via):
    need(u["status"] == "active", 403, "Ihr Konto ist noch nicht freigeschaltet." if u["role"] == "bot" else "Konto nicht aktiv.")
    key = d.get("key") or ""; typ = d.get("type")
    need(KEY_RE.match(key), 400, "Ungültige Stelle im Normtext.")
    need(typ in ("com", "prop"), 400, "Ungültige Beitragsart.")
    op = "repeal" if (typ == "prop" and d.get("op") == "repeal") else None
    whole = whole_key(key)
    need(not whole or op, 400, "Für eine ganze Norm oder Rechtsvorschrift ist nur ein Streichungsvorschlag möglich.")
    text = "" if op else (d.get("text") or "").strip(); why = (d.get("why") or "").strip()
    if not op: need(5 <= len(text) <= 8000, 400, "Bitte mindestens einen kurzen Satz schreiben.")
    if typ == "prop": need(len(why) >= 10, 400, "Bitte den Vorschlag in mindestens einem Satz begründen.")
    w = {} if op else (d.get("w") or {})
    wq = (w.get("quote") or "").strip()[:400] or None
    gnr, pid = key.split("/")[:2]
    if whole == "gesetz":
        need(db().execute("SELECT 1 FROM laws WHERE gnr=?", (gnr,)).fetchone(), 400, "Diese Rechtsvorschrift gibt es nicht.")
    else:
        norm = db().execute("SELECT nor, body FROM norms WHERE gnr=? AND pid=?", (gnr, pid)).fetchone()
        need(norm is not None, 400, "Diese Stelle gibt es im Normtext nicht.")
        if not norm["body"]: fetch_norm(norm["nor"])
    base = unit_text(key)
    need(base is not None, 400, "Diese Stelle gibt es im Normtext nicht.")
    if op:
        need(not db().execute("SELECT 1 FROM contributions WHERE key=? AND op='repeal' AND user_id=? AND removed_at IS NULL", (key, u["id"])).fetchone(),
             409, "Sie haben die Streichung dieser Stelle bereits vorgeschlagen.")
    gold = 1 if d.get("gold") else 0; celex = None
    if gold and d.get("celex"):
        celex = celex_norm(str(d["celex"])); need(celex, 400, "Ungültige CELEX-Nummer, z. B. 32006L0123.")
    meta = deb_meta(d)
    links = deb_links_in(d, gnr)
    cur = db().execute("""INSERT INTO contributions(key,type,text,why,w_quote,w_from,w_to,user_id,via,created,base_text,op,gold,celex)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (key, typ, text, why or None, wq, w.get("from") if wq else None, w.get("to") if wq else None, u["id"], via, now(), base, op, gold, celex))
    cid = cur.lastrowid
    sn = sn_refs(meta.get("src_ref"), why)
    if sn: meta["sn_nr"] = sn
    if meta: db().execute("UPDATE contributions SET " + ",".join(k + "=?" for k in meta) + " WHERE id=?", (*meta.values(), cid))
    for kind, other, note in links: deb_link(cid, other, kind, note, u["id"])
    db().commit()
    return {"id": cid}

def r_contribute(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden, um einen Beitrag zu schreiben.")
    return create_contribution(u, h.body(), "web")


def r_rate(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden, um zu bewerten.")
    need(u["role"] == "citizen" and u["status"] == "active", 403, "Bewerten dürfen nur Bürgerinnen und Bürger." if u["role"] != "bot" else "Bots dürfen nicht bewerten.")
    d = h.body(); cid = int(d.get("cid") or 0); v = d.get("v")
    row = db().execute("SELECT user_id FROM contributions WHERE id=? AND removed_at IS NULL", (cid,)).fetchone()
    need(row, 404, "Beitrag nicht gefunden."); need(row["user_id"] != u["id"], 403, "Eigene Beiträge sind nicht bewertbar.")
    if v is None: db().execute("DELETE FROM ratings WHERE user_id=? AND cid=?", (u["id"], cid))
    else:
        need(v in RATE_VALUES, 400, "Ungültige Bewertung.")
        db().execute("INSERT OR REPLACE INTO ratings VALUES(?,?,?,?)", (u["id"], cid, v, now()))
    db().commit(); return {"ok": True}

def r_pair(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    need(u["role"] == "citizen" and u["status"] == "active", 403, "Am Paarvergleich nehmen nur Bürgerinnen und Bürger teil.")
    d = h.body(); a, b = sorted((int(d.get("a") or 0), int(d.get("b") or 0))); win = int(d.get("winner") or 0)
    need(a != b and win in (0, a, b), 400, "Ungültiger Vergleich.")
    rows = db().execute("SELECT key,type,user_id FROM contributions WHERE id IN (?,?) AND removed_at IS NULL", (a, b)).fetchall()
    need(len(rows) == 2 and rows[0]["key"] == rows[1]["key"] and all(r["type"] == "prop" for r in rows), 400, "Nur Vorschläge zur selben Stelle sind vergleichbar.")
    need(all(r["user_id"] != u["id"] for r in rows), 403, "Vergleiche mit eigenen Vorschlägen zählen nicht.")
    db().execute("INSERT OR REPLACE INTO pairwise VALUES(?,?,?,?,?)", (u["id"], a, b, win, now())); db().commit()
    return {"ok": True}

def r_bots(h):
    rows = db().execute("SELECT * FROM users WHERE role='bot' AND status='active' ORDER BY decided_at DESC").fetchall()
    return {"bots": [public_user(r) for r in rows]}

def require_gremium(h):
    u = h.session_user(); need(u and u["gremium"], 403, "Nur für den Admin.")
    return u

def r_g_pending(h):
    require_gremium(h); c = db()
    pend = c.execute("SELECT * FROM users WHERE (role='bot' AND status='pending') OR (role='org' AND verified=0 AND example=0) ORDER BY created").fetchall()
    hist = c.execute("""SELECT a.*, u.name tname, g.name gname FROM audit a LEFT JOIN users u ON u.id=a.target
                        LEFT JOIN users g ON g.id=a.actor WHERE a.action LIKE 'gremium:%' OR a.action LIKE 'moderation:%' ORDER BY a.id DESC LIMIT 40""").fetchall()
    def full(r):
        x = public_user(r); x["email"] = r["email"]; x["created"] = r["created"]; return x
    active = c.execute("SELECT * FROM users WHERE role='bot' AND status='active' AND example=0 ORDER BY name").fetchall()
    # Statistik je Bot: Beiträge und Codierungen (Law as Code), je eine gruppierte Abfrage
    t24 = now() - 86400; st = {}
    for r in c.execute("""SELECT user_id, SUM(type='com') comments, SUM(type='prop' AND COALESCE(op,'')!='repeal') proposals,
                                 SUM(type='prop' AND op='repeal') repeals, SUM(removed_at IS NOT NULL) removed, SUM(created>?) last_day, MAX(created) last
                          FROM contributions GROUP BY user_id""", (t24,)):
        st.setdefault(r["user_id"], {}).update(comments=r["comments"] or 0, proposals=r["proposals"] or 0, repeals=r["repeals"] or 0,
                                               removed=r["removed"] or 0, contrib_last_day=r["last_day"] or 0, contrib_last=r["last"])
    for r in c.execute("""SELECT user_id, COUNT(*) n, SUM(status='ok') ok, SUM(status='unvollstaendig') sorry, SUM(status='eingereicht') waiting,
                                 SUM(status='fehler') failed, SUM(created>?) last_day, MAX(created) last FROM lean_units WHERE removed_at IS NULL GROUP BY user_id""", (t24,)):
        st.setdefault(r["user_id"], {}).update(lean=r["n"], lean_ok=r["ok"] or 0, lean_sorry=r["sorry"] or 0, lean_waiting=r["waiting"] or 0,
                                               lean_failed=r["failed"] or 0, lean_last_day=r["last_day"] or 0, lean_last=r["last"])
    for r in c.execute("SELECT user_id, COUNT(*) n FROM lean_findings WHERE removed_at IS NULL GROUP BY user_id"):
        st.setdefault(r["user_id"], {})["findings"] = r["n"]
    for r in c.execute("SELECT verified_by, COUNT(*) n, MAX(verified_at) last FROM lean_units WHERE verified_by IS NOT NULL GROUP BY verified_by"):
        st.setdefault(r["verified_by"], {}).update(verifications=r["n"], verify_last=r["last"])
    def bstats(uid):
        x = {"comments": 0, "proposals": 0, "repeals": 0, "removed": 0, "contrib_last_day": 0, "lean": 0, "lean_ok": 0, "lean_sorry": 0,
             "lean_waiting": 0, "lean_failed": 0, "lean_last_day": 0, "findings": 0, "verifications": 0, **st.get(uid, {})}
        x["contributions"] = x["comments"] + x["proposals"] + x["repeals"]
        x["last"] = max([t for t in (x.get("contrib_last"), x.get("lean_last"), x.get("verify_last")) if t], default=None)
        return x
    def lim(r):
        x = full(r); lh, ld = bot_limits(r)
        x["lean_verifier"] = bool(r["lean_verifier"]); x["stats"] = bstats(r["id"])
        x["limits"] = {"per_hour": lh, "per_day": ld, "custom": bool(r["limit_hour"] or r["limit_day"]),
                       "used_last_hour": c.execute("SELECT COUNT(*) FROM contributions WHERE user_id=? AND created>?", (r["id"], now()-3600)).fetchone()[0],
                       "used_last_day": c.execute("SELECT COUNT(*) FROM contributions WHERE user_id=? AND created>?", (r["id"], now()-86400)).fetchone()[0]}
        return x
    reps = []
    for r in c.execute("""SELECT cid, COUNT(*) n, GROUP_CONCAT(reason) reasons, MIN(created) first FROM reports WHERE status='open'
                          GROUP BY cid ORDER BY n DESC, first""").fetchall():
        if r["cid"] < 0:   # gemeldetes Reformpaket
            pk = c.execute("SELECT * FROM packages WHERE id=?", (-r["cid"],)).fetchone()
            cr = {"user_id": pk["user_id"], "removed_at": pk["removed_at"], "key": "", "type": "package",
                  "text": pk["title"] + " – " + pk["summary"]} if pk else None
        else:
            cr = c.execute("SELECT * FROM contributions WHERE id=?", (r["cid"],)).fetchone()
        if not cr or cr["removed_at"]:
            c.execute("UPDATE reports SET status='done' WHERE cid=? AND status='open'", (r["cid"],)); continue
        au = c.execute("SELECT name, role FROM users WHERE id=?", (cr["user_id"],)).fetchone()
        notes = [x["note"] for x in c.execute("SELECT note FROM reports WHERE cid=? AND status='open' AND note IS NOT NULL AND note!=''", (r["cid"],))]
        reps.append({"cid": r["cid"], "count": r["n"], "reasons": [REMOVE_REASONS.get(x, x) for x in sorted(set(r["reasons"].split(",")))],
                     "notes": notes[:5], "key": cr["key"], "where": ("Reformpaket " + str(-r["cid"])) if r["cid"] < 0 else key_label(c, cr["key"]),
                     "type": cr["type"], "text": cr["text"][:600],
                     "author": (au["name"] + (" (KI-Bot)" if au["role"] == "bot" else "")) if au else "", "first": r["first"]})
    c.commit()
    claims = [{"id": k["id"], "name": k["name"], "note": k["claim_note"], "at": k["claim_at"],
               "account": full(c.execute("SELECT * FROM users WHERE id=?", (k["claimed_by"],)).fetchone())}
              for k in c.execute("SELECT * FROM stakeholders WHERE claim_status='pending' ORDER BY claim_at")]
    return {"pending": [full(r) for r in pend], "claims": claims, "bots": [lim(r) for r in active], "reports": reps, "reasons": REMOVE_REASONS,
            "defaults": {"per_hour": WRITE_LIMIT_PER_HOUR, "per_day": WRITE_LIMIT_PER_DAY},
            "history": [{"action": r["action"].split(":")[1], "target": r["tname"], "by": r["gname"], "note": r["note"], "at": r["created"]} for r in hist]}

def r_g_limit(h):
    g = require_gremium(h); d = h.body(); c = db()
    uid = int(d.get("user_id") or 0)
    t = c.execute("SELECT * FROM users WHERE id=? AND role='bot'", (uid,)).fetchone(); need(t, 404, "Bot nicht gefunden.")
    try: lh = int(d.get("per_hour")); ld = int(d.get("per_day"))
    except (TypeError, ValueError): raise ApiError(400, "Bitte ganze Zahlen angeben.")
    need(1 <= lh <= 5000 and 1 <= ld <= 100000, 400, "Erlaubt: 1–5.000 pro Stunde, 1–100.000 pro Tag.")
    need(ld >= lh, 400, "Das Tageslimit darf nicht kleiner sein als das Stundenlimit.")
    std = (lh == WRITE_LIMIT_PER_HOUR and ld == WRITE_LIMIT_PER_DAY)
    c.execute("UPDATE users SET limit_hour=?, limit_day=? WHERE id=?", (None if std else lh, None if std else ld, uid))
    note = (d.get("note") or "").strip()[:300]
    fmt = lambda n: f"{n:,}".replace(",", ".")
    log(g["id"], "gremium:limit", uid, f"{fmt(lh)} pro Stunde, {fmt(ld)} pro Tag" + (f" · {note}" if note else "")); c.commit()
    return {"ok": True}

_report_hits = {}
def r_report(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden, um einen Beitrag zu melden.")
    need(u["status"] == "active", 403, "Ihr Konto ist nicht aktiv.")
    d = h.body(); c = db(); cid = int(d.get("cid") or 0)
    reason = d.get("reason"); need(reason in REMOVE_REASONS, 400, "Bitte einen Grund wählen.")
    note = (d.get("note") or "").strip()[:1000]
    if reason == "other": need(len(note) >= 10, 400, "Bitte kurz beschreiben, was gegen die Regeln verstößt.")
    if cid < 0: r = c.execute("SELECT user_id, removed_at FROM packages WHERE id=?", (-cid,)).fetchone()
    else: r = c.execute("SELECT user_id, removed_at FROM contributions WHERE id=?", (cid,)).fetchone()
    need(r and not r["removed_at"], 404, "Beitrag nicht gefunden.")
    need(r["user_id"] != u["id"], 403, "Eigene Beiträge können Sie unter „Mein Konto“ löschen.")
    need(c.execute("SELECT COUNT(*) FROM reports WHERE user_id=? AND created>?", (u["id"], now() - 86400)).fetchone()[0] < 20, 429,
         "Sie haben heute bereits 20 Meldungen abgegeben.")
    need(not c.execute("SELECT 1 FROM reports WHERE cid=? AND user_id=?", (cid, u["id"])).fetchone(), 409, "Sie haben diesen Beitrag bereits gemeldet.")
    c.execute("INSERT INTO reports(cid,user_id,reason,note,created) VALUES(?,?,?,?,?)", (cid, u["id"], reason, note or None, now())); c.commit()
    return {"ok": True}

def r_g_moderate(h):
    g = require_gremium(h); d = h.body(); c = db()
    cid = int(d.get("cid") or 0); dec = d.get("decision")
    note = (d.get("note") or "").strip()[:500]
    if cid < 0: return _moderate_package(g, c, -cid, dec, d.get("reason"), note)
    r = c.execute("SELECT * FROM contributions WHERE id=?", (cid,)).fetchone(); need(r, 404, "Beitrag nicht gefunden.")
    if dec == "remove":
        reason = d.get("reason"); need(reason in REMOVE_REASONS, 400, "Bitte einen Grund wählen.")
        need(len(note) >= 10, 400, "Bitte die Entfernung kurz begründen; die Begründung wird öffentlich am Beitrag vermerkt.")
        need(not r["removed_at"], 409, "Der Beitrag ist bereits entfernt.")
        c.execute("UPDATE contributions SET removed_at=?, removed_by=?, removed_reason=?, removed_note=? WHERE id=?", (now(), g["id"], reason, note, cid))
        c.execute("UPDATE reports SET status='upheld', decided_by=?, decided_at=? WHERE cid=? AND status='open'", (g["id"], now(), cid))
        log(g["id"], "moderation:remove", r["user_id"], f"Beitrag {cid} ({key_label(c, r['key'])}): {REMOVE_REASONS[reason]} · {note}")
    elif dec == "dismiss":
        n = c.execute("UPDATE reports SET status='dismissed', decided_by=?, decided_at=? WHERE cid=? AND status='open'", (g["id"], now(), cid)).rowcount
        log(g["id"], "moderation:dismiss", r["user_id"], f"Beitrag {cid} ({key_label(c, r['key'])}): {n} Meldung(en) zurückgewiesen" + (f" · {note}" if note else ""))
    elif dec == "restore":
        need(r["removed_at"], 409, "Der Beitrag ist nicht entfernt.")
        need(len(note) >= 10, 400, "Bitte die Wiederherstellung kurz begründen.")
        c.execute("UPDATE contributions SET removed_at=NULL, removed_by=NULL, removed_reason=NULL, removed_note=NULL WHERE id=?", (cid,))
        log(g["id"], "moderation:restore", r["user_id"], f"Beitrag {cid} ({key_label(c, r['key'])}) wiederhergestellt · {note}")
    else:
        raise ApiError(400, "Ungültige Entscheidung.")
    c.commit(); return {"ok": True}

def _moderate_package(g, c, pid, dec, reason, note):
    p = c.execute("SELECT * FROM packages WHERE id=?", (pid,)).fetchone(); need(p, 404, "Paket nicht gefunden.")
    lbl = f"Reformpaket {pid} („{p['title'][:60]}“)"
    if dec == "remove":
        need(reason in REMOVE_REASONS, 400, "Bitte einen Grund wählen.")
        need(len(note) >= 10, 400, "Bitte die Entfernung kurz begründen; die Begründung wird öffentlich vermerkt.")
        need(not p["removed_at"], 409, "Das Paket ist bereits entfernt.")
        c.execute("UPDATE packages SET removed_at=?, removed_by=?, removed_reason=?, removed_note=? WHERE id=?", (now(), g["id"], reason, note, pid))
        c.execute("UPDATE reports SET status='upheld', decided_by=?, decided_at=? WHERE cid=? AND status='open'", (g["id"], now(), -pid))
        log(g["id"], "moderation:remove", p["user_id"], f"{lbl}: {REMOVE_REASONS[reason]} · {note}")
    elif dec == "dismiss":
        n = c.execute("UPDATE reports SET status='dismissed', decided_by=?, decided_at=? WHERE cid=? AND status='open'", (g["id"], now(), -pid)).rowcount
        log(g["id"], "moderation:dismiss", p["user_id"], f"{lbl}: {n} Meldung(en) zurückgewiesen" + (f" · {note}" if note else ""))
    elif dec == "restore":
        need(p["removed_at"], 409, "Das Paket ist nicht entfernt.")
        need(len(note) >= 10, 400, "Bitte die Wiederherstellung kurz begründen.")
        c.execute("UPDATE packages SET removed_at=NULL, removed_by=NULL, removed_reason=NULL, removed_note=NULL WHERE id=?", (pid,))
        log(g["id"], "moderation:restore", p["user_id"], f"{lbl} wiederhergestellt · {note}")
    else:
        raise ApiError(400, "Ungültige Entscheidung.")
    c.commit(); return {"ok": True}

def r_moderation_log(h):
    """Öffentliches Moderationsprotokoll: Entfernungen und Wiederherstellungen, ohne Inhalte und ohne Namen der Meldenden."""
    c = db()
    removed = [{"id": r["id"], "where": key_label(c, r["key"]), "key": r["key"], "type": "proposal" if r["type"] == "prop" else "comment",
                "at": r["removed_at"], "reason": REMOVE_REASONS.get(r["removed_reason"], r["removed_reason"]), "note": r["removed_note"]}
               for r in c.execute("SELECT * FROM contributions WHERE removed_at IS NOT NULL ORDER BY removed_at DESC LIMIT 200")]
    removed += [{"id": -r["id"], "where": f"Reformpaket {r['id']}", "key": "", "type": "package", "at": r["removed_at"],
                 "reason": REMOVE_REASONS.get(r["removed_reason"], r["removed_reason"]), "note": r["removed_note"]}
                for r in c.execute("SELECT * FROM packages WHERE removed_at IS NOT NULL ORDER BY removed_at DESC LIMIT 100")]
    removed.sort(key=lambda x: -x["at"])
    stats = {"reports_total": c.execute("SELECT COUNT(*) FROM reports").fetchone()[0],
             "reports_open": c.execute("SELECT COUNT(*) FROM reports WHERE status='open'").fetchone()[0],
             "reports_upheld": c.execute("SELECT COUNT(*) FROM reports WHERE status='upheld'").fetchone()[0],
             "reports_dismissed": c.execute("SELECT COUNT(*) FROM reports WHERE status='dismissed'").fetchone()[0],
             "removed": c.execute("SELECT COUNT(*) FROM contributions WHERE removed_at IS NOT NULL").fetchone()[0]
                        + c.execute("SELECT COUNT(*) FROM packages WHERE removed_at IS NOT NULL").fetchone()[0],
             "restored": c.execute("SELECT COUNT(*) FROM audit WHERE action='moderation:restore'").fetchone()[0],
             "held_accounts": c.execute("SELECT COUNT(*) FROM users WHERE rating_hold=1").fetchone()[0],
             "held_ratings": c.execute("SELECT COUNT(*) FROM ratings WHERE user_id IN (SELECT id FROM users WHERE rating_hold=1)").fetchone()[0]}
    holds = [{"at": r["created"], "note": r["note"], "action": r["action"].split(":")[1]}
             for r in c.execute("SELECT * FROM audit WHERE action IN ('moderation:hold','moderation:unhold') ORDER BY id DESC LIMIT 50")]
    return {"removed": removed, "stats": stats, "holds": holds}

def r_renew_key(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    need(u["role"] == "bot", 403, "Nur KI-Bots haben einen API-Schlüssel.")
    need(u["status"] == "active", 403, "Ihr Bot ist nicht zugelassen.")
    need(check_pw(h.body().get("password") or "", u["pw_hash"]), 403, "Das Passwort stimmt nicht.")
    key = "or_" + secrets.token_urlsafe(32)
    db().execute("UPDATE users SET api_key_hash=?, api_key_once=? WHERE id=?", (sha(key), key, u["id"]))
    log(u["id"], "key-renew", u["id"], "API-Schlüssel erneuert; der alte ist ungültig"); db().commit()
    return {"ok": True}

def r_g_profile(h):
    """Der Admin ändert das öffentliche Profil eines Bots; jede Änderung wird mit altem und neuem Wert protokolliert."""
    g = require_gremium(h); d = h.body(); c = db()
    uid = int(d.get("user_id") or 0)
    t = c.execute("SELECT * FROM users WHERE id=? AND role='bot'", (uid,)).fetchone(); need(t, 404, "Bot nicht gefunden.")
    fields = (("bot_principal", "principal", "Auftraggeber", 3), ("bot_mandate", "mandate", "Auftrag", 20),
              ("bot_operator", "operator", "Betreiber", 3), ("bot_model", "model", "Modell", 2))
    changes = []
    for col, key, label, mn in fields:
        if key not in d: continue
        v = (d.get(key) or "").strip()[:2000]
        if v == (t[col] or "").strip(): continue
        need(len(v) >= mn, 400, f"{label}: bitte mindestens {mn} Zeichen.")
        if True:
            c.execute(f"UPDATE users SET {col}=? WHERE id=?", (v, uid))
            changes.append(f"{label}: {(t[col] or '–')[:80]} → {v[:80]}")
    if changes: log(g["id"], "gremium:profile", uid, " · ".join(changes)[:500]); c.commit()
    return {"ok": True, "changed": len(changes)}

def r_g_decide(h):
    g = require_gremium(h); d = h.body(); c = db()
    uid = int(d.get("user_id") or 0); dec = d.get("decision"); note = (d.get("note") or "").strip()[:500]
    t = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone(); need(t, 404, "Konto nicht gefunden.")
    need(t["id"] != g["id"], 403, "Über das eigene Konto entscheidet ein anderer Admin.")
    if t["role"] == "bot":
        need(dec in ("approve", "reject", "revoke"), 400, "Ungültige Entscheidung.")
        if dec == "approve":
            key = "or_" + secrets.token_urlsafe(32)
            c.execute("UPDATE users SET status='active', verified=1, api_key_hash=?, api_key_once=?, decided_by=?, decided_at=?, decision_note=? WHERE id=?",
                      (sha(key), key, g["id"], now(), note, uid))
        else:
            need(dec != "reject" or note, 400, "Bitte die Ablehnung begründen.")
            c.execute("UPDATE users SET status=?, api_key_hash=NULL, api_key_once=NULL, decided_by=?, decided_at=?, decision_note=? WHERE id=?",
                      ("rejected" if dec == "reject" else "suspended", g["id"], now(), note, uid))
    elif t["role"] == "org":
        need(dec in ("verify", "reject"), 400, "Ungültige Entscheidung.")
        c.execute("UPDATE users SET verified=?, decided_by=?, decided_at=?, decision_note=? WHERE id=?",
                  (1 if dec == "verify" else 0, g["id"], now(), note, uid))
        if dec == "reject": c.execute("UPDATE users SET status='suspended' WHERE id=?", (uid,))
    else:
        raise ApiError(400, "Für Bürgerkonten ist keine Zulassung vorgesehen.")
    log(g["id"], "gremium:" + dec, uid, note); c.commit()
    return {"ok": True}

# ---------- Mail, Passwort, Konto ----------
import smtplib, email.message, email.utils
PUBLIC_URL = os.environ.get("OR_PUBLIC_URL", "https://offenesrecht.at").rstrip("/")
CONSENT_VERSION = "2026-11-06"

def send_mail(to, subject, text):
    host = os.environ.get("OR_SMTP_HOST")
    if not host: raise ApiError(503, "Der Mailversand ist noch nicht eingerichtet.")
    m = email.message.EmailMessage()
    m["From"] = os.environ.get("OR_MAIL_FROM", os.environ.get("OR_SMTP_USER", ""))
    m["To"] = to; m["Subject"] = subject; m["Date"] = email.utils.formatdate(localtime=True)
    m["Message-ID"] = email.utils.make_msgid(domain=(os.environ.get("OR_SMTP_USER", "x@offenes-recht").split("@")[-1]))
    m.set_content(text)
    with smtplib.SMTP(host, int(os.environ.get("OR_SMTP_PORT", "587")), timeout=20) as sm:
        sm.starttls(); sm.login(os.environ["OR_SMTP_USER"], os.environ["OR_SMTP_PASSWORD"]); sm.send_message(m)

_reset_hits = {}
def r_reset_request(h):
    d = h.body(); ip = h.client_ip()
    lst = [t for t in _reset_hits.get(ip, []) if t > now()-3600]
    need(len(lst) < 5, 429, "Zu viele Anfragen. Bitte in einer Stunde erneut versuchen.")
    lst.append(now()); _reset_hits[ip] = lst
    email_ = (d.get("email") or "").strip().lower()
    us = db().execute("SELECT * FROM users WHERE email=? AND example=0 AND status NOT IN ('suspended','deleted') ORDER BY role='bot', name", (email_,)).fetchall()
    if us:
        kinds = {"citizen": "Bürgerkonto", "org": "Organisation", "bot": "KI-Bot"}
        lines = []
        for u in us:
            token = secrets.token_urlsafe(32)
            db().execute("INSERT INTO resets(token_hash,user_id,expires) VALUES(?,?,?)", (sha(token), u["id"], now()+3600))
            lines.append((f"„{u['name']}“ ({kinds.get(u['role'], u['role'])}):\n" if len(us) > 1 else "") + f"{PUBLIC_URL}/#/reset/{token}")
        db().commit()
        intro = ("Zu dieser Adresse gehören mehrere Konten. Über den jeweiligen Link legen Sie ein neues Passwort für dieses Konto fest. "
                 if len(us) > 1 else "Über diesen Link können Sie ein neues Passwort festlegen. ")
        try:
            send_mail(email_, "Offenes Recht: Passwort zurücksetzen",
                f"Hallo,\n\n{intro}Jeder Link ist eine Stunde gültig und kann einmal verwendet werden:\n\n" + "\n\n".join(lines) +
                f"\n\nWenn Sie das nicht angefordert haben, ignorieren Sie diese Nachricht; Ihr Passwort bleibt unverändert.\n\nOffenes Recht\n{PUBLIC_URL}\n")
        except ApiError: raise
        except Exception as e:
            sys.stderr.write("Mailversand fehlgeschlagen: %r\n" % e)
            raise ApiError(502, "Die E-Mail konnte gerade nicht versendet werden. Bitte später erneut versuchen.")
    # gleiche Antwort, ob es das Konto gibt oder nicht
    return {"ok": True, "message": "Wenn ein Konto mit dieser Adresse besteht, ist eine E-Mail mit einem Link unterwegs."}

def r_reset(h):
    d = h.body(); token = d.get("token") or ""; pw = d.get("password") or ""
    need(len(pw) >= 10, 400, "Das Passwort braucht mindestens 10 Zeichen.")
    r = db().execute("SELECT * FROM resets WHERE token_hash=? AND used=0 AND expires>?", (sha(token), now())).fetchone()
    need(r, 400, "Der Link ist abgelaufen oder wurde schon verwendet. Bitte einen neuen anfordern.")
    c = db()
    c.execute("UPDATE users SET pw_hash=?, email_verified=1 WHERE id=?", (hash_pw(pw), r["user_id"]))   # Link per Mail belegt die Adresse
    c.execute("UPDATE resets SET used=1 WHERE user_id=?", (r["user_id"],))
    c.execute("DELETE FROM sessions WHERE user_id=?", (r["user_id"],))
    log(r["user_id"], "password-reset", r["user_id"]); c.commit()
    return start_session(h, r["user_id"])

def r_change_pw(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    d = h.body()
    need(check_pw(d.get("old") or "", u["pw_hash"]), 403, "Das bisherige Passwort stimmt nicht.")
    need(len(d.get("new") or "") >= 10, 400, "Das neue Passwort braucht mindestens 10 Zeichen.")
    db().execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_pw(d["new"]), u["id"]))
    db().execute("DELETE FROM sessions WHERE user_id=?", (u["id"],)); db().commit()
    return start_session(h, u["id"])

def r_delete_account(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    d = h.body(); c = db()
    need(check_pw(d.get("password") or "", u["pw_hash"]), 403, "Das Passwort stimmt nicht.")
    if u["gremium"]:
        need(c.execute("SELECT COUNT(*) FROM users WHERE gremium=1").fetchone()[0] > 1, 409,
             "Sie sind der einzige Admin. Bitte zuerst einen weiteren Admin ernennen.")
    uid = u["id"]
    c.execute("DELETE FROM ratings WHERE user_id=?", (uid,))
    c.execute("DELETE FROM pairwise WHERE user_id=?", (uid,))
    c.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    c.execute("DELETE FROM resets WHERE user_id=?", (uid,))
    if d.get("delete_contributions"):
        ids = [r[0] for r in c.execute("SELECT id FROM contributions WHERE user_id=?", (uid,))]
        for i in ids:
            c.execute("DELETE FROM ratings WHERE cid=?", (i,))
            c.execute("DELETE FROM pairwise WHERE a=? OR b=? OR winner=?", (i, i, i))
        c.execute("DELETE FROM contributions WHERE user_id=?", (uid,))
        for (pk,) in c.execute("SELECT id FROM packages WHERE user_id=?", (uid,)).fetchall():
            c.execute("DELETE FROM package_items WHERE package_id=?", (pk,)); c.execute("DELETE FROM package_ratings WHERE package_id=?", (pk,))
        c.execute("DELETE FROM packages WHERE user_id=?", (uid,))
        kept = 0
    else:
        kept = c.execute("SELECT COUNT(*) FROM contributions WHERE user_id=?", (uid,)).fetchone()[0] \
             + c.execute("SELECT COUNT(*) FROM packages WHERE user_id=?", (uid,)).fetchone()[0]
    c.execute("DELETE FROM package_ratings WHERE user_id=?", (uid,))
    if kept:
        # Konto anonymisieren: Beiträge bleiben unter "Gelöschtes Konto" stehen
        c.execute("""UPDATE users SET email=?, name='Gelöschtes Konto', pw_hash='!', status='deleted', gremium=0, org_register=NULL,
                     bot_principal=NULL, bot_mandate=NULL, bot_operator=NULL, bot_model=NULL, api_key_hash=NULL, api_key_once=NULL,
                     decision_note=NULL WHERE id=?""", ("geloescht-%d-%s@offenes-recht.invalid" % (uid, secrets.token_hex(4)), uid))
    else:
        c.execute("DELETE FROM users WHERE id=?", (uid,))
    c.execute("INSERT INTO audit(actor,action,target,note,created) VALUES(NULL,'account-deleted',?,?,?)", (uid, "Beiträge gelöscht" if d.get("delete_contributions") else f"{kept} Beiträge anonymisiert", now()))
    c.commit()
    return {"ok": True}, [h.cookie_header("", 0)]

GROUP_NAMES = {"g": "Gesetze", "v": "Verordnungen", "vertrag": "Staatsverträge", "k": "Kundmachungen", "sonst": "Sonstige"}

def r_catalog(h):
    c = db(); q = h.query
    where, args = [], []
    if q.get("q"):
        for word in q["q"].split()[:5]:
            where.append("(kurztitel LIKE ? OR abk LIKE ? OR titel LIKE ?)"); args += ["%" + word + "%"] * 3
    if q.get("g") in GROUP_NAMES: where.append("tgroup=?"); args.append(q["g"])
    else: where.append("tgroup!='me'")
    if q.get("idx"): where.append("idx LIKE ?"); args.append(q["idx"] + "%")
    if q.get("mine") == "1": where.append("gnr IN (SELECT DISTINCT substr(key,1,8) FROM contributions)")
    w = (" WHERE " + " AND ".join(where)) if where else ""
    order = {"norms": "COALESCE(n_norms,0) DESC, kurztitel", "contrib": "nc DESC, kurztitel", "new": "inkraft DESC",
             "changes": "COALESCE(n_changes,0) DESC, kurztitel", "old": "COALESCE(stf_year,9999), kurztitel", "eu": "COALESCE(n_celex,0) DESC, kurztitel"}.get(q.get("sort"), "kurztitel COLLATE NOCASE")
    off = max(0, int(q.get("offset") or 0)); lim = min(200, max(1, int(q.get("limit") or 60)))
    total = c.execute("SELECT COUNT(*) FROM laws" + w, args).fetchone()[0]
    # Beitragszahl je Rechtsvorschrift einmal gruppiert statt je Zeile per LIKE (vorher Sekunden bei vielen Beiträgen)
    rows = c.execute(f"""WITH cnt AS (SELECT substr(key,1,8) g, COUNT(*) n FROM contributions WHERE removed_at IS NULL GROUP BY 1)
                         SELECT l.gnr,l.kurztitel,l.abk,l.typ,l.tgroup,l.idx,l.inkraft,l.n_norms,l.n_changes,l.n_celex,l.stf_year,
                         COALESCE(cnt.n,0) nc FROM laws l LEFT JOIN cnt ON cnt.g=l.gnr {w} ORDER BY {order} LIMIT ? OFFSET ?""",
                     args + [lim, off]).fetchall()
    m = {r["k"]: r["v"] for r in c.execute("SELECT * FROM meta")}
    groups = {r["tgroup"]: r["n"] for r in c.execute("SELECT tgroup, COUNT(*) n FROM laws WHERE tgroup!='me' GROUP BY tgroup")}
    return {"total": total, "rows": [dict(r) for r in rows],
            "stats": {"laws": int(m.get("total_laws") or 0) or sum(groups.values()), "norms": int(m.get("total_norms") or 0),
                      "groups": {k: groups.get(k, 0) for k in GROUP_NAMES}, "synced": int(m.get("catalog_synced") or 0),
                      "counted": bool(m.get("counts_synced")), "contributions": c.execute("SELECT COUNT(*) FROM contributions").fetchone()[0]}}

def r_sachgebiete(h):
    rows = db().execute("SELECT idx, COUNT(*) n FROM laws WHERE idx IS NOT NULL AND tgroup!='me' GROUP BY idx ORDER BY idx").fetchall()
    return {"items": [{"idx": r["idx"], "n": r["n"]} for r in rows]}

def r_law(h):
    gnr = h.query.get("gnr", ""); need(re.fullmatch(r"\d{8}", gnr), 400, "Ungültige Gesetzesnummer.")
    c = db(); law = c.execute("SELECT * FROM laws WHERE gnr=?", (gnr,)).fetchone(); need(law, 404, "Rechtsvorschrift nicht gefunden.")
    try: list_norms(gnr)
    except Exception as e: raise ApiError(502, "Das RIS antwortet gerade nicht. Bitte später erneut versuchen.")
    prefetch_law(gnr)
    counts = {}
    for r in c.execute("SELECT key FROM contributions WHERE key LIKE ? AND removed_at IS NULL", (gnr + "/%",)):
        p = r["key"].split("/")[1]; counts[p] = counts.get(p, 0) + 1
    norms = [{"pid": r["pid"], "label": r["label"], "title": r["title"], "loaded": bool(r["fetched"]), "inkraft": r["inkraft"], "nc": counts.get(r["pid"], 0)}
             for r in c.execute("SELECT pid,label,title,fetched,inkraft FROM norms WHERE gnr=? ORDER BY sort", (gnr,))]
    law = dict(c.execute("SELECT * FROM laws WHERE gnr=?", (gnr,)).fetchone())
    if is_draft(gnr):
        dr = c.execute("SELECT * FROM drafts WHERE gnr=?", (gnr,)).fetchone()
        law["draft"] = draft_view(c, dr) if dr else None
    m = law_metrics(law.pop("aenderung", None), law.get("titel"), law.get("kundmachung"))
    law["metrics"] = {"changes": m["n_changes"], "stf_year": m["stf_year"], "last_year": m["last_year"],
                      "celex": [{"id": x, "url": eurlex(x)} for x in m["celex"]], "last_change": last_change_from(m, c, gnr)}
    return {"law": law, "norms": norms, "loading": sum(1 for n in norms if not n["loaded"])}

def last_change_from(m, c, gnr):
    r = c.execute("SELECT aenderung FROM laws WHERE gnr=?", (gnr,)).fetchone()
    return last_change(r["aenderung"] if r else None)

def r_norm(h):
    gnr, pid = h.query.get("gnr", ""), h.query.get("pid", "")
    need(re.fullmatch(r"\d{8}", gnr) and re.fullmatch(r"[a-z]+[0-9a-z_]*", pid), 400, "Ungültige Angabe.")
    r = db().execute("SELECT nor,label,inkraft,kundmachung FROM norms WHERE gnr=? AND pid=?", (gnr, pid)).fetchone(); need(r, 404, "Norm nicht gefunden.")
    try: body = fetch_norm(r["nor"])
    except Exception: raise ApiError(502, "Das RIS antwortet gerade nicht. Bitte später erneut versuchen.")
    words = sum(len(u["t"].split()) for u in body.get("units", []))
    if gnr.startswith("9") and body.get("units"):
        hints = None
        if pid != "erl":
            e = db().execute("SELECT body FROM norms WHERE gnr=? AND pid='erl'", (gnr,)).fetchone()
            hints = erl_hints(json.loads(e["body"])["units"]) if e and e["body"] else None
        pl = draft_places(body["units"], erl=(pid == "erl"), hints=hints)[0]
        body = {**body, "toc": draft_toc(body["units"], erl=(pid == "erl"), hints=hints), "places": {a: v["full"] for a, v in pl.items()}}
    return {"pid": pid, "label": r["label"], "inkraft": r["inkraft"], "nor": r["nor"], "kundmachung": last_change(r["kundmachung"]) if (r["kundmachung"] and len(_BGBL_RE.findall(r["kundmachung"])) > 1) else None, "words": words, **body}

# ---------- Öffentliche API v1 und MCP-Server ----------
# Lesen: frei, ohne Schlüssel (Mengenbegrenzung je IP). Schreiben: nur vom Gremium zugelassene Bots
# mit API-Schlüssel (Authorization: Bearer …). REST und MCP verwenden dieselben Kernfunktionen.
from urllib.parse import unquote

APP_VERSION = "3.4.1"
READ_LIMIT_PER_MIN = int(os.environ.get("OR_API_READ_LIMIT", "120"))
WRITE_LIMIT_PER_HOUR = int(os.environ.get("OR_API_WRITE_HOUR", "20"))
WRITE_LIMIT_PER_DAY = int(os.environ.get("OR_API_WRITE_DAY", "100"))
TYPE_OUT = {"com": "comment", "prop": "proposal"}
TYPE_IN = {"comment": "com", "proposal": "prop", "com": "com", "prop": "prop", "kommentar": "com", "vorschlag": "prop"}
KIND_OUT = {"citizen": "citizen", "org": "organisation", "bot": "bot", "deleted": "deleted"}
_rl = {}; _rl_lock = threading.Lock()

def rate_limit(h, bot=None):
    k = ("bot", bot["id"]) if bot else ("ip", h.client_ip())
    t = time.time()
    with _rl_lock:
        if len(_rl) > 20000: _rl.clear()
        q = [x for x in _rl.get(k, []) if x > t - 60]
        lim = (bot["read_limit_min"] if bot and "read_limit_min" in bot.keys() and bot["read_limit_min"] else READ_LIMIT_PER_MIN)   # eigenes Leselimit je Bot (Gremium)
        need(len(q) < lim, 429, f"Zu viele Anfragen. Erlaubt sind {lim} pro Minute.")
        q.append(t); _rl[k] = q

def bot_limits(u):
    """Limits eines Bots: vom Admin festgelegt, sonst Standard."""
    k = u.keys() if hasattr(u, "keys") else []
    lh = u["limit_hour"] if "limit_hour" in k and u["limit_hour"] else WRITE_LIMIT_PER_HOUR
    ld = u["limit_day"] if "limit_day" in k and u["limit_day"] else WRITE_LIMIT_PER_DAY
    return lh, ld

def write_limit(u):
    c = db(); lh, ld = bot_limits(u)
    n_h = c.execute("SELECT COUNT(*) FROM contributions WHERE user_id=? AND created>?", (u["id"], now() - 3600)).fetchone()[0]
    n_d = c.execute("SELECT COUNT(*) FROM contributions WHERE user_id=? AND created>?", (u["id"], now() - 86400)).fetchone()[0]
    need(n_h < lh, 429, f"Limit erreicht: höchstens {lh} Beiträge pro Stunde für diesen Bot.")
    need(n_d < ld, 429, f"Limit erreicht: höchstens {ld} Beiträge pro Tag für diesen Bot. Mehr auf begründeten Antrag beim Admin.")

def unit_suffix(a):
    out = ""
    for p in a.split("/"):
        m = re.match(r"^(abs|z|lit)([0-9a-z]+?)(_\d+)?$", p)
        if m: out += {"abs": " Abs. ", "z": " Z ", "lit": " lit. "}[m.group(1)] + m.group(2)
        elif re.match(r"^s\d+$", p): out += " Schlussteil"
    return out

def web_url(key): return f"{PUBLIC_URL}/#/g/{key}"
def iso(ts): return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).isoformat(timespec="seconds") if ts else None

def law_or_404(gnr):
    need(re.fullmatch(r"\d{8}", gnr or ""), 400, "Ungültige Gesetzesnummer (8 Ziffern, z. B. 10007517).")
    law = db().execute("SELECT * FROM laws WHERE gnr=?", (gnr,)).fetchone()
    need(law, 404, "Rechtsvorschrift nicht gefunden.")
    try: list_norms(gnr)
    except ApiError: raise
    except Exception: raise ApiError(502, "Das RIS antwortet gerade nicht. Bitte später erneut versuchen.")
    return db().execute("SELECT * FROM laws WHERE gnr=?", (gnr,)).fetchone()

def resolve_norm(gnr, paragraph):
    """Paragraph als pid ('p74'), Bezeichnung ('§ 74', 'Art. 1') oder nur Nummer ('74')."""
    law_or_404(gnr)
    p = unquote(str(paragraph or "")).strip()
    need(p, 400, "Bitte einen Paragraphen angeben, z. B. '§ 74' oder 'p74'.")
    c = db()
    r = c.execute("SELECT * FROM norms WHERE gnr=? AND pid=?", (gnr, p.lower())).fetchone()
    if not r:
        label = ("§ " + p) if re.fullmatch(r"\d+[a-z]*", p) else p
        r = c.execute("SELECT * FROM norms WHERE gnr=? AND pid=?", (gnr, pid_of(label))).fetchone()
    need(r, 404, f"'{p}' gibt es in dieser Rechtsvorschrift nicht. get_law bzw. GET /api/v1/laws/{gnr} listet alle Normen.")
    return r

def api_law_brief(r, nc=None):
    return {"gnr": r["gnr"], "short_title": r["kurztitel"], "abbreviation": r["abk"], "type": r["typ"],
            "category": GROUP_NAMES.get(r["tgroup"], r["tgroup"]), "subject_area": r["idx"],
            "in_force_since": r["inkraft"], "norm_count": r["n_norms"],
            **({"contributions": nc} if nc is not None else {}), "url": f"{PUBLIC_URL}/#/g/{r['gnr']}"}

def api_search_laws(query="", category="", subject_area="", limit=20, offset=0):
    c = db(); where, args = [], []
    for word in (query or "").split()[:5]:
        where.append("(kurztitel LIKE ? OR abk LIKE ? OR titel LIKE ?)"); args += ["%" + word + "%"] * 3
    cat = {"law": "g", "laws": "g", "gesetz": "g", "g": "g", "regulation": "v", "verordnung": "v", "v": "v",
           "treaty": "vertrag", "staatsvertrag": "vertrag", "vertrag": "vertrag", "notice": "k", "kundmachung": "k", "k": "k",
           "draft": "me", "entwurf": "me", "me": "me"}.get((category or "").lower())
    need(not category or cat, 400, "category: law, regulation, treaty, notice oder draft.")
    if cat: where.append("tgroup=?"); args.append(cat)
    else: where.append("tgroup!='me'")
    if subject_area: where.append("idx LIKE ?"); args.append(subject_area + "%")
    w = (" WHERE " + " AND ".join(where)) if where else ""
    limit = min(100, max(1, int(limit or 20))); offset = max(0, int(offset or 0))
    total = c.execute("SELECT COUNT(*) FROM laws" + w, args).fetchone()[0]
    # kurze, exakte Treffer (Abkürzung, Kurztitel) zuerst
    q0 = (query or "").strip()
    order = ("CASE WHEN abk=? OR kurztitel=? THEN 0 WHEN abk LIKE ? OR kurztitel LIKE ? THEN 1 ELSE 2 END, length(kurztitel), kurztitel COLLATE NOCASE"
             if q0 else "kurztitel COLLATE NOCASE")
    oargs = [q0, q0, "%" + q0 + "%", "%" + q0 + "%"] if q0 else []
    rows = c.execute(f"""SELECT l.*, (SELECT COUNT(*) FROM contributions WHERE key LIKE l.gnr||'/%' AND removed_at IS NULL) nc FROM laws l {w}
                         ORDER BY {order} LIMIT ? OFFSET ?""", args + oargs + [limit, offset]).fetchall()
    out = {"total": total, "offset": offset, "results": [api_law_brief(r, r["nc"]) for r in rows]}
    if not total and query:
        out["hint"] = ("Keine Rechtsvorschrift mit diesem Titel. Viele Gesetze (z. B. Sammelnovellen wie Budgetbegleitgesetze) gibt es nur im "
                       "Bundesgesetzblatt, nicht als eigene Rechtsvorschrift: find_amending_acts bzw. GET /api/v1/amending-acts?q=… zeigt, welche "
                       "Rechtsvorschriften sie geändert oder erlassen haben.")
    return out

def api_get_law(gnr):
    law = law_or_404(gnr); c = db()
    prefetch_law(gnr)
    counts = {}
    for r in c.execute("SELECT key FROM contributions WHERE key LIKE ? AND removed_at IS NULL", (gnr + "/%",)):
        p = r["key"].split("/")[1]; counts[p] = counts.get(p, 0) + 1
    norms = [{"paragraph": r["label"], "pid": r["pid"], "title": r["title"], "in_force_since": r["inkraft"],
              "contributions": counts.get(r["pid"], 0)}
             for r in c.execute("SELECT * FROM norms WHERE gnr=? ORDER BY sort", (gnr,))]
    m = law_metrics(law["aenderung"], law["titel"], law["kundmachung"])
    return {**api_law_brief(law, sum(counts.values())), "title": law["titel"], "eli": law["eli"],
            "metrics": {"amendments": m["n_changes"], "original_year": m["stf_year"], "last_amended_year": m["last_year"],
                        "last_amended_by": last_change(law["aenderung"]),
                        "eu_acts": [{"celex": x, "url": eurlex(x)} for x in m["celex"]]},
            "ris_url": f"https://www.ris.bka.gv.at/GeltendeFassung.wxe?Abfrage=Bundesnormen&Gesetzesnummer={gnr}",
            "norms": norms, "note": "Titel fehlender Normen werden im Hintergrund nachgeladen." if any(n["title"] is None for n in norms) else None}

def api_get_norm(gnr, paragraph):
    r = resolve_norm(gnr, paragraph)
    try: body = fetch_norm(r["nor"])
    except Exception: raise ApiError(502, "Das RIS antwortet gerade nicht. Bitte später erneut versuchen.")
    law = db().execute("SELECT * FROM laws WHERE gnr=?", (gnr,)).fetchone()
    counts = {}
    for x in db().execute("SELECT key FROM contributions WHERE key LIKE ? AND removed_at IS NULL", (f"{gnr}/{r['pid']}/%",)):
        counts[x["key"]] = counts.get(x["key"], 0) + 1
    units = []
    for u in body["units"]:
        key = f"{gnr}/{r['pid']}/{u['a']}"
        units.append({"key": key, "label": r["label"] + unit_suffix(u["a"]), "number": u["n"], "level": u["lvl"],
                      "text": u["t"], "contributions": counts.get(key, 0)})
    return {"gnr": gnr, "law": law["abk"] or law["kurztitel"], "paragraph": r["label"], "pid": r["pid"],
            "title": body.get("title"), "headings": [x["t"] for x in body.get("heads", [])],
            "in_force_since": r["inkraft"], "ris_url": f"https://www.ris.bka.gv.at/Dokumente/Bundesnormen/{r['nor']}/{r['nor']}.html",
            "url": f"{PUBLIC_URL}/#/g/{gnr}/{r['pid']}", "units": units}

def api_contribution(r, st, users, c):
    a = users.get(r["user_id"]) or {}
    author = {"name": a.get("name"), "kind": KIND_OUT.get(a.get("role"), a.get("role")), "verified": a.get("verified", False),
              "example": a.get("example", False)}
    if a.get("role") == "bot": author["bot"] = a.get("bot")
    if a.get("role") == "org": author["register"] = a.get("register")
    rating = {"status": st["status"], "approval": st["share"], "approval_lower_bound": st["lower"], "votes": st["total"],
              "yes": st["h"], "partly": st["t"], "no": st["n"]}
    if st.get("pw"): rating["pairwise"] = {"rank": st["pw"]["rank"], "of": st["pw"]["of"], "comparisons": st["pw"]["comparisons"]}
    cur = unit_text(r["key"])
    out = {"id": r["id"], "key": r["key"], "address": key_label(c, r["key"]), "url": web_url(r["key"]),
           "type": TYPE_OUT[r["type"]], "text": r["text"], "author": author, "created": iso(r["created"]),
           "via": r["via"], "example": bool(r["example"]), "rating": rating}
    if r["type"] == "prop":
        out["reason"] = r["why"]; out["base_text"] = r["base_text"]
        out["operation"] = "repeal" if r["op"] == "repeal" else "replace"
        if r["op"] == "repeal": out["text"] = None
        out["amendment_instruction"] = amend_for(c, r)
        out["norm_changed_since"] = bool(cur and r["base_text"] and cur != r["base_text"])
    if r["w_quote"]: out["quote"] = {"text": r["w_quote"], "word_from": r["w_from"], "word_to": r["w_to"]}
    if r["gold"]: out["goldplating"] = {"celex": r["celex"], "url": eurlex(r["celex"]) if r["celex"] else None}
    dv = deb_out(c, r)
    if dv: out["debate"] = dv
    ob = on_behalf(c, r)
    if ob: out["on_behalf"] = [{k: v for k, v in x.items() if k != "claimed"} for x in ob]
    return out

def _contrib_rows(gnr=None, key=None):
    c = db(); where, args = [], []
    if gnr:
        need(re.fullmatch(r"\d{8}", gnr), 400, "Ungültige Gesetzesnummer."); where.append("key LIKE ?"); args.append(gnr + "/%")
    if key:
        need(re.fullmatch(r"[0-9a-z_/]{8,80}", key), 400, "Ungültiger Schlüssel."); where.append("(key=? OR key LIKE ?)"); args += [key, key + "/%"]
    where.append("removed_at IS NULL")
    return c.execute("SELECT * FROM contributions WHERE " + " AND ".join(where) + " ORDER BY id", args).fetchall()

def api_list_contributions(gnr=None, key=None, type=None, sort="score", limit=20, offset=0, goldplating=False):
    c = db(); rows = _contrib_rows(gnr, key)
    if goldplating: rows = [r for r in rows if r["gold"]]
    st = contribution_stats(c, rows); users = all_users(c)
    t = TYPE_IN.get((type or "").lower()) if type else None
    need(not type or t, 400, "type: comment oder proposal.")
    if t: rows = [r for r in rows if r["type"] == t]
    need(sort in ("score", "new", "old"), 400, "sort: score, new oder old.")
    if sort == "score": rows = sorted(rows, key=lambda r: (-st[r["id"]]["score"], -r["id"]))
    elif sort == "new": rows = sorted(rows, key=lambda r: -r["id"])
    limit = min(100, max(1, int(limit or 20))); offset = max(0, int(offset or 0))
    return {"total": len(rows), "offset": offset, "results": [api_contribution(r, st[r["id"]], users, c) for r in rows[offset:offset + limit]]}

def api_get_contribution(cid):
    c = db(); r = c.execute("SELECT * FROM contributions WHERE id=?", (int(cid),)).fetchone()
    need(r, 404, "Beitrag nicht gefunden.")
    need(not r["removed_at"], 410, "Dieser Beitrag wurde von der Moderation entfernt: " + REMOVE_REASONS.get(r["removed_reason"], r["removed_reason"] or "") + ".")
    rows = c.execute("SELECT * FROM contributions WHERE key=? AND removed_at IS NULL", (r["key"],)).fetchall()
    return api_contribution(r, contribution_stats(c, rows)[r["id"]], all_users(c), c)

def api_top_proposals(gnr=None, limit=10):
    return api_list_contributions(gnr=gnr, type="proposal", sort="score", limit=limit)

def _resolve_key(key):
    key = (key or "").strip()
    need(KEY_RE.match(key), 400, "Ungültiger Schlüssel. Format: Gesetzesnummer/Paragraph/Absatz…, z. B. 10007517/p74/abs2/z1. get_norm liefert die Schlüssel.")
    gnr, pid = key.split("/")[:2]
    if pid == "gesetz":
        need(key.split("/")[2:] == ["ganz"] and db().execute("SELECT 1 FROM laws WHERE gnr=?", (gnr,)).fetchone(), 404,
             "Für die ganze Rechtsvorschrift lautet der Schlüssel 'Gesetzesnummer/gesetz/ganz'.")
        return key, unit_text(key)
    resolve_norm(gnr, pid)
    r = db().execute("SELECT nor, body FROM norms WHERE gnr=? AND pid=?", (gnr, pid)).fetchone()
    if not r["body"]:
        try: fetch_norm(r["nor"])
        except Exception: raise ApiError(502, "Das RIS antwortet gerade nicht. Bitte später erneut versuchen.")
    t = unit_text(key)
    need(t is not None, 404, "Diese Stelle gibt es im Normtext nicht. get_norm liefert die gültigen Schlüssel.")
    return key, t

def _need_bot(bot):
    need(bot is not None, 401, "Schreiben erfordert den API-Schlüssel eines zugelassenen Bots (Authorization: Bearer …).")
    need(bot["role"] == "bot" and bot["status"] == "active", 403, "Dieser Bot ist nicht zugelassen.")
    need(bot["email_verified"], 403, "Die E-Mail-Adresse dieses Bot-Kontos ist noch nicht bestätigt.")

def api_post(bot, key, type, text, reason=None, quote=None, goldplating=False, celex=None, debate=None):
    _need_bot(bot); gp = {"gold": bool(goldplating), "celex": celex, **(debate or {})}
    if (type or "").lower() in ("repeal", "streichung"):
        if (key or "").count("/") == 1: key = key.rstrip("/") + "/ganz"          # 'gnr/p74' = ganzer Paragraph
        key, unit = _resolve_key(key)
        write_limit(bot)
        res = create_contribution(bot, {"key": key, "type": "prop", "op": "repeal", "why": reason, **gp}, "api")
        log(bot["id"], "api-post", res["id"]); db().commit()
        return api_get_contribution(res["id"])
    key, unit = _resolve_key(key)
    t = TYPE_IN.get((type or "").lower()); need(t, 400, "type: comment, proposal oder repeal.")
    w = None
    if quote:
        q = re.sub(r"\s+", " ", quote).strip()
        i = unit.find(q); need(i >= 0, 400, "Das Zitat kommt im Text dieser Stelle nicht wörtlich vor.")
        fr = len(unit[:i].split()) + 1; w = {"quote": q, "from": fr, "to": fr + len(q.split()) - 1}
    if t == "prop": need((text or "").strip() != unit, 400, "Der vorgeschlagene Wortlaut ist identisch mit dem geltenden.")
    write_limit(bot)
    res = create_contribution(bot, {"key": key, "type": t, "text": text, "why": reason, "w": w, **gp}, "api")
    log(bot["id"], "api-post", res["id"]); db().commit()
    return api_get_contribution(res["id"])

# ---------- Debatte: Streitpunkte, Widersprüche, Stakeholder ----------
# Jede Position wird am Text gemessen: 'weniger' (geht zu weit), 'praez' (Wortlaut ändern, Richtung offen), 'mehr' (greift zu kurz).
STANCES = {"weniger": "Zurücknehmen", "praez": "Präzisieren", "mehr": "Ausweiten"}
STANCE_SUB = {"weniger": "Geht zu weit", "praez": "Richtung offen, Wortlaut ändern", "mehr": "Greift zu kurz", "": "Richtung nicht angegeben"}
DEB_FIELDS = {"stance": ("stance", 10), "category": ("category", 40), "issue": ("issue", 120), "question": ("question", 300),
              "summary": ("summary", 500), "source_org": ("src_org", 160), "source_ref": ("src_ref", 40), "source_url": ("src_url", 400)}
LINK_KINDS = ("contradicts", "supports", "responds_to")   # responds_to: die Stellungnahme geht ausdrücklich auf eine andere ein
_SRC_RE = re.compile(r"(?:Stakeholder:\s*|\);\s*)(.+?)\s*\((\d+/SN-\d+/ME),\s*(https?://[^\s)]+)\)")

def sn_refs(src_ref, why):
    """Stellungnahmen-Nummern eines Beitrags: aus source_ref, sonst aus der Begründung."""
    refs = SN_RE.findall(src_ref or "") or SN_RE.findall(why or "")
    return ", ".join(dict.fromkeys(refs)) or None

def deb_in(d):
    """Debattenfelder aus einer API-/MCP-Anfrage (nur vorhandene Schlüssel)."""
    out = {k: d[k] for k in (*DEB_FIELDS, *LINK_KINDS, "link_note") if k in d and d[k] is not None}
    return out

def deb_meta(d, partial=False):
    """Prüft die Debattenfelder; liefert {Spalte: Wert}. Leerer Text löscht das Feld (nur bei partial)."""
    out = {}
    for k, (col, mx) in DEB_FIELDS.items():
        if k not in d or d[k] is None: continue
        v = re.sub(r"\s+", " ", str(d[k])).strip()
        if not v:
            if partial: out[col] = None
            continue
        need(len(v) <= mx, 400, f"{k}: höchstens {mx} Zeichen.")
        if k == "stance":
            v = {"less": "weniger", "more": "mehr", "clarify": "praez", "präzisieren": "praez"}.get(v.lower(), v.lower())
            need(v in STANCES, 400, "stance: weniger, praez oder mehr.")
        if k == "source_url": need(re.match(r"^https://", v), 400, "source_url: nur https-Links.")
        out[col] = v
    return out

def deb_links_in(d, gnr):
    out, note = [], (re.sub(r"\s+", " ", str(d.get("link_note") or "")).strip()[:300] or None)
    for kind in LINK_KINDS:
        ids = d.get(kind) or []
        need(isinstance(ids, list) and len(ids) <= 20, 400, f"{kind}: Liste von höchstens 20 Beitrags-IDs.")
        for x in ids:
            try: x = int(x)
            except (TypeError, ValueError): raise ApiError(400, f"{kind}: nur Beitrags-IDs.")
            r = db().execute("SELECT key FROM contributions WHERE id=? AND removed_at IS NULL", (x,)).fetchone()
            need(r and r["key"].split("/")[0] == gnr, 400, f"{kind}: Beitrag {x} gibt es in dieser Rechtsvorschrift nicht.")
            out.append((kind, x, note))
    return out

def deb_link(a, b, kind, note, uid):
    if a == b: return
    db().execute("INSERT OR REPLACE INTO contribution_links VALUES(?,?,?,?,?,?)", (a, b, kind, note, uid, now()))

def api_annotate(u, cid, d, gremium=False):
    need(u is not None, 401, "Kein API-Schlüssel angegeben (Authorization: Bearer …).")
    r = db().execute("SELECT * FROM contributions WHERE id=? AND removed_at IS NULL", (cid,)).fetchone()
    need(r, 404, "Beitrag nicht gefunden.")
    need(r["user_id"] == u["id"] or gremium, 403, "Nur eigene Beiträge lassen sich einordnen.")
    meta = deb_meta(d, partial=True); gnr = r["key"].split("/")[0]
    links = deb_links_in(d, gnr)
    rm = d.get("remove_links") or []
    need(meta or links or rm, 400, "Nichts zu ändern: stance, category, issue, question, summary, source_*, contradicts, supports oder remove_links angeben.")
    if "src_ref" in meta: meta["sn_nr"] = sn_refs(meta["src_ref"], r["why"])
    if meta: db().execute("UPDATE contributions SET " + ",".join(k + "=?" for k in meta) + " WHERE id=?", (*meta.values(), cid))
    for kind, other, note in links: deb_link(cid, other, kind, note, u["id"])
    for x in rm:
        db().execute("DELETE FROM contribution_links WHERE (a=? AND b=?) OR (a=? AND b=?)", (cid, int(x), int(x), cid))
    log(u["id"], "annotate", cid, ", ".join(list(meta) + [f"{k}→{o}" for k, o, _ in links])[:300]); db().commit()
    return api_get_contribution(cid)

def _balanced_quote(s, start):
    """Text innerhalb „…“ ab Position start, verschachtelte Anführungszeichen berücksichtigt."""
    i = s.find("„", start)
    if i < 0: return None
    depth, j = 0, i
    while j < len(s):
        if s[j] == "„": depth += 1
        elif s[j] == "“":
            depth -= 1
            if depth == 0: return s[i + 1:j]
        j += 1
    return s[i + 1:]

def deb_source(r):
    """Quelle(n) eines Beitrags: gespeichert oder aus der Begründung ('Stakeholder: X (19/SN-147/ME, https://…)')."""
    if r["src_org"] or r["src_ref"]:
        return [{"org": r["src_org"] or r["src_ref"], "ref": r["src_ref"], "url": r["src_url"]}]
    out = []
    for m in _SRC_RE.finditer(r["why"] or ""):
        org = m.group(1).split(";")[0].strip().replace(" - ", " – ")
        if org.lower().startswith("ursprüngl"): continue
        out.append({"org": org, "ref": m.group(2), "url": m.group(3)})
    return out

def deb_core(r):
    """Kernaussage: eigene Zusammenfassung, sonst das Originalzitat der Stellungnahme, sonst die Begründung bzw. der Text."""
    if r["summary"]: return r["summary"]
    why = r["why"] or ""
    m = re.search(r"Ursprüngliche[rn]?\s+Vorschl[äa]ge?[^„:]*:?", why)
    if m:
        q = _balanced_quote(why, m.end())
        if q and len(q) > 15: return q.strip()
    why = re.sub(r"^Stakeholder:.*?\)\.\s*", "", why, flags=re.S)
    return (why or r["text"] or "").strip()

def deb_stance(r):
    if r["stance"]: return r["stance"]
    if r["op"] == "repeal": return "weniger"
    return ""

def deb_out(c, r):
    out = {}
    for k, (col, _) in DEB_FIELDS.items():
        if k.startswith("source_"): continue
        if r[col]: out[k] = r[col]
    if r["op"] == "repeal" and "stance" not in out: out["stance"] = "weniger"
    src = deb_source(r)
    if src: out["source"] = src[0] if len(src) == 1 else src
    for kind in LINK_KINDS:
        ids = [x["b"] for x in c.execute("SELECT b FROM contribution_links WHERE a=? AND kind=?", (r["id"], kind))]
        ids += [x["a"] for x in c.execute("SELECT a FROM contribution_links WHERE b=? AND kind=?", (r["id"], kind))]
        if ids: out[kind] = sorted(set(ids))
    return out

def _short(t, n=160):
    t = re.sub(r"\s+", " ", t or "").strip()
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + " …"

def erl_hints(units):
    """Aus den Erläuterungen: (Art., Z) → betroffene Bestimmung, z. B. ('Art. 2', 'Z 2') → '§ 73c'. Verlässlicher als der Novellierungstext."""
    hints, art = {}, None
    for u in units or []:
        n, t = (u.get("n") or "").strip(), (u.get("t") or "").strip()
        m = re.match(r"^Zu\s+Art(?:ikel|\.)\s*(\d+[a-z]?)\b", t) if not n else None
        if m: art = "Art. " + m.group(1); continue
        m = re.match(r"^Zu\s+Z\s*(\d+[a-z]?)\s*\((.*)\):?$", n or t)
        if m:
            inner = re.sub(r"^Änderung(?:en)? der\s+", "", m.group(2).replace("„neu“", "")).strip()
            hints.setdefault((art, "Z " + m.group(1)), inner)
    return hints

def draft_places(units, erl=False, hints=None):
    """Einheitliche Zitierweise der Stellen eines Entwurfs (Legistische Richtlinien):
    Artikel „Art. 2“, Novellierungsanordnung „Z 11“, betroffene Bestimmung „§ 423 Abs. 2“; Erläuterungen „Erl. zu Art. 2 Z 11“."""
    out, art, art_title, z_para, sect = {}, None, {}, {}, None
    for u in units:
        n, t = (u.get("n") or "").strip(), (u.get("t") or "").strip()
        if not n:
            m = re.match(r"^(?:Zu\s+)?Art(?:ikel|\.)\s*(\d+[a-z]?)\b", t)
            if m: art = "Art. " + m.group(1); sect = None
            elif art and art not in art_title and not erl and t: art_title[art] = t.rstrip(":")
            elif erl and t and not t.startswith("Zu "): sect = t.rstrip(":"); art = None if t in ("Allgemeiner Teil", "Erläuterungen", "Kompetenzgrundlage") else art
            lab = "Überschrift" if art else (sect or "Titel"); fl = (art + " · Überschrift") if art else (sect or "Titel")
            out[u["a"]] = {"art": art, "short": lab, "full": fl, "heading": True, "cell": lab, "cellfull": fl}
            continue
        if erl:
            m = re.match(r"^Zu\s+Z\s*(\d+[a-z]?)\s*(?:\((.*)\))?:?$", n)
            if m:
                inner = (m.group(2) or "").replace("„neu“", "").strip()
                short = "Z " + m.group(1) + (f" ({inner})" if inner.startswith("§") else "")
                full = "Erl. zu " + ((art + " ") if art else "") + short
                out[u["a"]] = {"art": art, "short": short, "full": full, "cell": short, "cellfull": full}
            else:
                lab = n.rstrip(":"); out[u["a"]] = {"art": None, "short": lab, "full": "Erl., " + lab, "cell": lab, "cellfull": "Erl., " + lab}
            continue
        parts = [x.strip() for x in n.split(" · ")]
        a_ = next((x for x in parts if x.startswith("Art.")), art); art = a_ or art
        zm = next((re.match(r"^Pkt\.\s*(\S+)", x) for x in parts if x.startswith("Pkt.")), None)
        z = ("Z " + zm.group(1)) if zm else None
        bez = next((x for x in parts if x.startswith("§") or x.startswith("Abs.")), None)
        if z and (art, z) not in z_para and hints and hints.get((art, z)):
            z_para[(art, z)] = hints[(art, z)]
        if z and (art, z) not in z_para:
            pm = (re.search(r"folgende[rn]?\s+(?:neue[rn]?\s+)?(§\s*\d+[a-z]*)", t) or re.search(r"(§§?\s*\d+[a-z]*)", t))
            z_para[(art, z)] = re.sub(r"\s+", " ", pm.group(1).replace("§§", "§")) if pm else None
        para = z_para.get((art, z)) if z else None
        if bez and bez.startswith("Abs.") and para:
            pb = re.match(r"(§\s*\d+[a-z]*)", para); bez = (pb.group(1) if pb else para) + " " + bez
        short = bez or (f"{z} ({para})" if z and para else z) or n
        out_z, out_para = z, (para or (re.match(r"(§\s*\d+[a-z]*)", bez).group(1) if bez and bez.startswith("§") else None))
        full = " ".join(x for x in (art, z) if x) + (f" ({bez})" if bez and z else (f" ({para})" if z and para else ((" " + bez) if bez else "")))
        cell = (f"{z} ({para})" if para else z) if z else (out_para or short)       # Ziffer bzw. Paragraph, ohne Absätze
        out[u["a"]] = {"art": art, "short": short, "full": full or n, "z": out_z, "para": out_para, "cell": cell,
                       "cellfull": " ".join(x for x in (art, cell) if x)}
    return out, art_title

def draft_toc(units, erl=False, hints=None):
    """Gliederung eines Entwurfs für die linke Spalte: Artikel (bzw. Abschnitte der Erläuterungen), darunter Novellierungspunkte bzw. Paragraphen."""
    places, art_title = draft_places(units, erl, hints)
    toc, last1, last2 = [], None, None
    for u in units:
        pl = places.get(u["a"]) or {}; n, t = (u.get("n") or "").strip(), (u.get("t") or "").strip()
        if not n:                                   # Überschriften
            if erl:
                m = re.match(r"^Zu\s+Art(?:ikel|\.)\s*(\d+[a-z]?)\s*(?:\((.*?)\))?:?$", t)
                if m: lab = "Art. " + m.group(1) + ((" · " + m.group(2)) if m.group(2) else "")
                elif t in ("Allgemeiner Teil", "Kompetenzgrundlage", "Besonderer Teil"): lab = t
                else: continue
            else:
                art = pl.get("art")
                if not art or art == last1: continue
                lab = art + ((" · " + art_title[art]) if art_title.get(art) else ""); last1 = art
            if lab != (toc[-1]["label"] if toc and toc[-1]["level"] == 1 else None):
                toc.append({"a": u["a"], "level": 1, "label": lab}); last2 = None
            continue
        if erl:
            m = re.match(r"^Zu\s+Z\s*(\d+[a-z]?)\s*(?:\((.*?)\))?:?$", n)
            if not m: continue
            inner = re.sub(r"^Änderung(?:en)? der\s+", "", (m.group(2) or "").replace("„neu“", "")).strip()
            lab = "Z " + m.group(1) + ((" · " + inner) if inner else "")
        else:
            if pl.get("z"): lab = pl["z"] + ((" · " + pl["para"]) if pl.get("para") else "")
            elif pl.get("para"): lab = pl["para"]
            else: continue
            if pl.get("art") and pl["art"] != last1:
                toc.append({"a": u["a"], "level": 1, "label": pl["art"] + ((" · " + art_title[pl["art"]]) if art_title.get(pl["art"]) else "")}); last1 = pl["art"]; last2 = None
        if lab != last2:
            toc.append({"a": u["a"], "level": 2, "label": lab}); last2 = lab
    return toc

_debate_cache = {}
def debate(gnr, user=None, public=False):
    """Zwischengespeichert je Datenstand; mit angemeldetem Konto kommen nur dessen eigene Einschätzungen dazu."""
    need(re.fullmatch(r"\d{8}", gnr or ""), 400, "gnr: Gesetzesnummer mit 8 Ziffern.")
    k = (gnr, data_version())
    res = _debate_cache.get(k)
    if res is None:
        res = _debate_compute(gnr)
        for old in [x for x in _debate_cache if x[1] != k[1] or len(_debate_cache) > 60]: _debate_cache.pop(old, None)
        _debate_cache[k] = res
    if public: return res
    mine = {x["cid"]: x["v"] for x in db().execute("SELECT cid, v FROM arg_ratings WHERE user_id=?", (user["id"],))} if user else {}
    out = json.loads(json.dumps(res))                         # Kopie, damit der geteilte Zwischenspeicher unverändert bleibt
    for g in out["issues"]:
        for a in g["arguments"]: a["mine"] = next((mine[i] for i in a["contributions"] if i in mine), None)
    return out

def _debate_compute(gnr, user=None, public=True):
    c = db()
    law = c.execute("SELECT gnr, kurztitel, abk, tgroup FROM laws WHERE gnr=?", (gnr,)).fetchone()
    need(law, 404, "Diese Rechtsvorschrift gibt es nicht.")
    rows = c.execute("SELECT * FROM contributions WHERE key LIKE ? AND removed_at IS NULL ORDER BY id", (gnr + "/%",)).fetchall()
    users = all_users(c); is_draft = law["tgroup"] == "me"
    # Reihenfolge der Stellen: Norm, dann Einheit im Normtext
    norms = {r["pid"]: r for r in c.execute("SELECT pid, label, sort, body FROM norms WHERE gnr=?", (gnr,))}
    upos, ulab, places, art_titles = {}, {}, {}, {}
    hints = erl_hints(json.loads(norms["erl"]["body"])["units"]) if is_draft and "erl" in norms and norms["erl"]["body"] else None
    for pid, n in norms.items():
        units = json.loads(n["body"])["units"] if n["body"] else []
        for i, u in enumerate(units): upos[(pid, u["a"])] = i; ulab[(pid, u["a"])] = u["n"]
        if is_draft:
            pl, at = draft_places(units, erl=(pid == "erl"), hints=hints)
            for a, v in pl.items(): places[(pid, a)] = v
            if pid != "erl": art_titles.update(at)
    def unit_of(key): p = key.split("/"); return "/".join(p[:3]) if len(p) >= 3 else key
    def unit_sort(uk):
        p = uk.split("/"); n = norms.get(p[1]) if len(p) > 1 else None
        return ((n["sort"] if n else -1), upos.get((p[1], "/".join(p[2:])), 10**6) if len(p) > 2 else -1, uk)
    def unit_label(uk, short=False):
        p = uk.split("/")
        if len(p) > 1 and p[1] == "gesetz": return "gesamte Rechtsvorschrift"
        n = norms.get(p[1]) if len(p) > 1 else None; a = "/".join(p[2:])
        if a == "ganz": return (n["label"] if n else p[1]) + " (gesamt)"
        if is_draft:
            pl = places.get((p[1], a))
            if pl: return pl["short"] if short else pl["full"]
            lab = ulab.get((p[1], a)) or a
            return lab
        lab = key_label(c, uk); abk = (law["abk"] or law["kurztitel"]) + " "
        lab = lab[len(abk):] if lab.startswith(abk) else lab
        return lab
    # Argumente: gleiche Organisation, gleiche Richtung, gleiche Kernaussage = ein Argument
    ids = [r["id"] for r in rows]; by_id = {r["id"]: r for r in rows}
    links = [dict(x) for x in c.execute("SELECT * FROM contribution_links")] if ids else []
    links = [l for l in links if l["a"] in by_id and l["b"] in by_id]
    held = {r[0] for r in c.execute("SELECT id FROM users WHERE rating_hold=1")}
    rat = {}
    for x in c.execute("SELECT user_id, cid, v FROM arg_ratings"):
        if x["cid"] in by_id and x["user_id"] not in held: rat.setdefault(x["cid"], []).append(x["v"])
    mine = {x["cid"]: x["v"] for x in c.execute("SELECT cid, v FROM arg_ratings WHERE user_id=?", (user["id"],))} if user else {}
    orgs = {}
    def org_of(r):
        ob = on_behalf(c, r)
        if ob:
            res = []
            for o in ob:
                k = ("sh:%d" % o["stakeholder_id"]) if o["stakeholder_id"] else ("sn:" + o["statement"])
                orgs.setdefault(k, {"key": k, "name": o["name"], "ref": o["statement"], "url": o["url"], "stakeholder_id": o["stakeholder_id"], "kind": o["kind"]})
                res.append(k)
            return res
        src = deb_source(r)
        if src:
            res = []
            for s_ in src:
                k = "ref:" + (s_["ref"] or s_["org"]); orgs.setdefault(k, {"key": k, "name": s_["org"], "ref": s_["ref"], "url": s_["url"]}); res.append(k)
            return res
        a = users.get(r["user_id"]) or {}; k = "u:%d" % r["user_id"]
        orgs.setdefault(k, {"key": k, "name": a.get("name") or "?", "ref": None, "url": None, "kind": KIND_OUT.get(a.get("role"), a.get("role"))})
        return [k]
    clusters = {}
    for r in rows:
        ok = tuple(org_of(r)); st = deb_stance(r); core = deb_core(r)
        ck = (ok, st, (r["issue"] or "").lower(), re.sub(r"\W+", " ", core.lower())[:240])
        cl = clusters.setdefault(ck, {"ids": [], "orgs": list(ok), "stance": st, "core": core, "units": [], "categories": set(), "issues": set(),
                                       "questions": [], "bot_wording": False, "proposals": 0, "comments": 0})
        cl["ids"].append(r["id"]); u = unit_of(r["key"])
        if u not in cl["units"]: cl["units"].append(u)
        if r["category"]: cl["categories"].add(r["category"])
        if r["issue"]: cl["issues"].add(r["issue"])
        if r["question"]: cl["questions"].append(r["question"])
        if "eigene Umsetzung" in (r["why"] or ""): cl["bot_wording"] = True
        if r["type"] == "prop": cl["proposals"] += 1
        else: cl["comments"] += 1
    # Streitpunkte: Stellen verbinden, wenn ein Argument mit klarer Richtung mehrere Stellen betrifft, gleiche Streitfrage, ausdrückliche Verknüpfung
    parent = {}
    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x: parent[x] = parent[parent[x]]; x = parent[x]
        return x
    def union(a, b): parent[find(a)] = find(b)
    for cl in clusters.values():
        for u in cl["units"]: find(u)
        if cl["stance"] in ("weniger", "mehr") and not cl["issues"]:
            for u in cl["units"][1:]: union(cl["units"][0], u)
    by_issue = {}
    for r in rows:
        if r["issue"]: by_issue.setdefault(r["issue"].lower(), []).append(unit_of(r["key"]))
    for us in by_issue.values():
        for u in us[1:]: union(us[0], u)
    for l in links: union(unit_of(by_id[l["a"]]["key"]), unit_of(by_id[l["b"]]["key"]))
    if is_draft:
        by_cell = {}
        for u in list(parent):
            p_ = u.split("/"); pl = places.get((p_[1], "/".join(p_[2:]))) if len(p_) > 2 else None
            if pl: by_cell.setdefault((p_[1], pl["art"], pl["cell"]), []).append(u)
        for us in by_cell.values():
            for u in us[1:]: union(us[0], u)
    def cell_label(uk, full=False):
        p_ = uk.split("/"); pl = places.get((p_[1], "/".join(p_[2:]))) if is_draft and len(p_) > 2 else None
        return (pl["cellfull"] if full else pl["cell"]) if pl else unit_label(uk, short=not full)
    groups = {}
    for cl in clusters.values():
        g = groups.setdefault(find(cl["units"][0]), {"args": [], "units": set()})
        g["args"].append(cl)
    for u in list(parent): groups.setdefault(find(u), {"args": [], "units": set()})["units"].add(u)
    cid_arg = {}
    out_groups = []
    for root, g in groups.items():
        if not g["args"]: continue
        units = sorted(g["units"], key=unit_sort)
        args = []
        for cl in sorted(g["args"], key=lambda a: ("weniger", "praez", "mehr", "").index(a["stance"])):
            rep_id = min(cl["ids"]); vs = [v for i in cl["ids"] for v in rat.get(i, [])]
            h_, t_, n_ = vs.count("h"), vs.count("t"), vs.count("n"); tot = len(vs)
            a = {"id": rep_id, "contributions": sorted(cl["ids"]), "stance": cl["stance"],
                 "organizations": [orgs[k]["name"] for k in cl["orgs"]], "org_keys": cl["orgs"],
                 "sources": [{"org": orgs[k]["name"], "ref": orgs[k]["ref"], "url": orgs[k]["url"]} for k in cl["orgs"] if orgs[k]["ref"] or orgs[k]["url"]],
                 "category": ", ".join(sorted(cl["categories"])) or None, "summary": _short(cl["core"], 420),
                 "places": [unit_label(u) for u in sorted(cl["units"], key=unit_sort)], "proposals": cl["proposals"], "comments": cl["comments"],
                 "bot_wording": cl["bot_wording"],
                 "captured_by": sorted({(users.get(by_id[i]["user_id"]) or {}).get("name") for i in cl["ids"]
                                        if (users.get(by_id[i]["user_id"]) or {}).get("role") == "bot" and by_id[i]["sn_nr"]} - {None}),
                 "stakeholder_ids": [orgs[k].get("stakeholder_id") for k in cl["orgs"] if orgs[k].get("stakeholder_id")],
                 "soundness": {"yes": h_, "partly": t_, "no": n_, "votes": tot, "share": round((h_ + t_ / 2) / tot, 3) if tot else None}}
            if not public: a["mine"] = next((mine[i] for i in cl["ids"] if i in mine), None)
            for i in cl["ids"]: cid_arg[i] = a
            args.append(a)
        st_set = {a["stance"] for a in args}
        okeys = {k for a in args for k in a["org_keys"]}
        gids = {i for a in args for i in a["contributions"]}
        contra = []
        for l in links:
            if l["kind"] != "contradicts" or (l["a"] not in gids and l["b"] not in gids): continue
            A, B = cid_arg.get(l["a"]), cid_arg.get(l["b"])
            if A and B and A is not B and not any({A["id"], B["id"]} == {x["a"]["id"], x["b"]["id"]} for x in contra):
                contra.append({"a": A, "b": B, "note": l["note"], "explicit": True})
        if {"weniger", "mehr"} <= st_set:
            for A in [a for a in args if a["stance"] == "weniger"]:
                for B in [a for a in args if a["stance"] == "mehr"]:
                    if set(A["org_keys"]) & set(B["org_keys"]): continue
                    pair = {frozenset(A["org_keys"]), frozenset(B["org_keys"])}
                    if not any({A["id"], B["id"]} == {x["a"]["id"], x["b"]["id"]} or pair == {frozenset(x["a"]["org_keys"]), frozenset(x["b"]["org_keys"])} for x in contra):
                        contra.append({"a": A, "b": B, "note": None, "explicit": False})
        issue = next((cl_i for a in g["args"] for cl_i in sorted(a["issues"])), None)
        question = next((q for a in g["args"] for q in a["questions"]), None)
        cells = list(dict.fromkeys(cell_label(u, True) for u in units))
        title = issue or cells[0] + (f" und {len(cells) - 1} weitere Stelle{'n' if len(cells) > 2 else ''}" if len(cells) > 1 else "")
        base = None
        if len(units) >= 1 and not units[0].endswith("/ganz"):
            base = unit_text(units[0])
        counts = {k: sum(1 for a in args if a["stance"] == k) for k in ("weniger", "praez", "mehr", "")}
        out_groups.append({"id": "s%d" % min(gids), "title": title, "issue": issue, "question": question,
                           "places": [{"key": u, "label": unit_label(u), "url": web_url(u)} for u in units],
                           "text": _short(base, 1200) if base else None, "counts": counts, "organizations": len(okeys),
                           "arguments": args,
                           "contradictions": [{"a": {"id": x["a"]["id"], "organizations": x["a"]["organizations"], "stakeholder_ids": x["a"]["stakeholder_ids"], "summary": _short(x["a"]["summary"], 140)},
                                               "b": {"id": x["b"]["id"], "organizations": x["b"]["organizations"], "stakeholder_ids": x["b"]["stakeholder_ids"], "summary": _short(x["b"]["summary"], 140)},
                                               "note": x["note"] or ("Gegenläufige Richtung an derselben Stelle." if not x["explicit"] else None),
                                               "explicit": x["explicit"]} for x in contra[:8]],
                           "proposals": sum(a["proposals"] for a in args), "_units": units, "_okeys": okeys})
    for g in out_groups:                                       # ausdrückliche Bezugnahmen erst nach allen Gruppen auflösen
        for a in g["arguments"]:
            a["responds_to"] = [{"id": cid_arg[l["b"]]["id"], "organizations": cid_arg[l["b"]]["organizations"], "note": l["note"]}
                                for l in links if l["kind"] == "responds_to" and l["a"] in a["contributions"] and l["b"] in cid_arg]
    out_groups.sort(key=lambda g: unit_sort(g["_units"][0]))           # Reihenfolge im Text; keine Einstufung in strittig/einig
    # Streitkarte: jede kommentierte Stelle, nach Normen gruppiert
    gid_of = {u: g["id"] for g in out_groups for u in g["_units"]}
    ucount = {}
    for g in out_groups:
        for a in g["arguments"]:
            for i in a["contributions"]:
                u = unit_of(by_id[i]["key"]); uc = ucount.setdefault(u, {"weniger": set(), "praez": set(), "mehr": set(), "": set()})
                gid_of.setdefault(u, g["id"])                    # Argument über mehrere Stellen: Stelle zeigt auf seine Gruppe
                uc[a["stance"]].add(a["id"])
    kind_of = {u: True for u in ucount}
    rows_map = {}
    for u in sorted(kind_of, key=unit_sort):
        p = u.split("/"); pid = p[1] if len(p) > 1 else ""
        n = norms.get(pid); lab = "Gesamte Rechtsvorschrift" if pid == "gesetz" else (n["label"] if n else pid)
        pl = places.get((pid, "/".join(p[2:]))) if is_draft else None
        art = pl["art"] if pl else None
        if is_draft and pid == "erl": lab = ("Erläuterungen zu " + art) if art else "Erläuterungen"
        elif is_draft and art: lab = art + ((" · " + art_titles[art]) if art_titles.get(art) else "")
        row = rows_map.setdefault((pid, art), {"label": lab, "places": []})
        short = cell_label(u)
        same = next((x for x in row["places"] if x["label"] == short), None)
        if same:                                                   # mehrere Absätze derselben Stelle: ein Feld, Argumente zusammengezählt
            for k in same["_c"]: same["_c"][k] |= ucount[u][k]
            continue
        row["places"].append({"key": u, "label": short, "title": cell_label(u, True), "group": gid_of[u], "_c": {k: set(v) for k, v in ucount[u].items()}})
    for row in rows_map.values():
        for x in row["places"]: x["counts"] = {k: len(v) for k, v in x.pop("_c").items()}
    # Stakeholder-Matrix
    cols = sorted(sorted([g for g in out_groups if g["organizations"] >= 2], key=lambda g: -g["organizations"])[:10], key=lambda g: unit_sort(g["_units"][0]))
    sym = lambda ss: ("±" if {"weniger", "mehr"} <= ss else "+" if "mehr" in ss else "−" if "weniger" in ss else "~" if "praez" in ss else "•")
    mrows = []
    for k, o in orgs.items():
        cells = []
        for g in cols:
            ss = {a["stance"] for a in g["arguments"] if k in a["org_keys"]}
            cells.append(sym(ss) if ss else "")
        n_all = sum(1 for g in out_groups for a in g["arguments"] if k in a["org_keys"])
        if n_all: mrows.append({"organization": o["name"], "ref": o["ref"], "url": o["url"], "cells": cells, "arguments": n_all})
    mrows.sort(key=lambda m: (-sum(1 for x in m["cells"] if x), -m["arguments"], m["organization"]))
    for g in out_groups:
        g.pop("_units"); g.pop("_okeys")
        for a in g["arguments"]: a.pop("org_keys", None)
    unplaced = sum(1 for r in rows if not deb_stance(r))
    by_st = {k: sum(1 for g in out_groups for a in g["arguments"] if a["stance"] == k) for k in ("weniger", "praez", "mehr", "")}
    dr = c.execute("SELECT * FROM drafts WHERE gnr=?", (gnr,)).fetchone() if is_draft else None
    for g in out_groups:
        for a in g["arguments"]: a["key"] = by_id[a["id"]]["key"]
    return {"gnr": gnr, "title": law["kurztitel"], "abbreviation": law["abk"], "draft": is_draft,
            "deadline": dr["frist"] if dr else None, "ministry": dr["ministry"] if dr else None, "statements": dr["statements"] if dr else None, "parliament_url": dr["url"] if dr else None,
            "url": f"{PUBLIC_URL}/#/debatte/{gnr}",
            "stances": {k: {"label": v, "hint": STANCE_SUB[k]} for k, v in STANCES.items()},
            "summary": {"contributions": len(rows), "arguments": sum(len(g["arguments"]) for g in out_groups),
                        "organizations": len(mrows), "places": len(out_groups), "by_stance": by_st, "without_stance": unplaced},
            "issues": out_groups, "map": list(rows_map.values()),
            "matrix": {"columns": [{"id": g["id"], "title": g["title"], "place": g["places"][0]["label"], "organizations": g["organizations"]} for g in cols], "rows": mrows}}

def conflict_map(gnr):
    """Netz der Stellungnehmer eines Entwurfs: gleiche bzw. gegenläufige Richtung an denselben Streitpunkten, ausdrückliche Bezugnahmen."""
    d = debate(gnr, public=True)
    nodes, edges, issues = {}, {}, []
    for g in d["issues"]:
        if all((a["category"] or "").lower() == "legistik" for a in g["arguments"]): continue
        pos = {}
        for a in g["arguments"]:
            for i, o in enumerate(a["organizations"]):
                sid = a["stakeholder_ids"][i] if i < len(a.get("stakeholder_ids") or []) else None
                n = nodes.setdefault(o, {"name": o, "stakeholder_id": sid, "arguments": 0, "stances": {"weniger": 0, "praez": 0, "mehr": 0, "": 0}})
                n["arguments"] += 1; n["stances"][a["stance"]] += 1
                if sid and not n["stakeholder_id"]: n["stakeholder_id"] = sid
                pos.setdefault(o, set()).add(a["stance"])
        positions = [{"name": o, "stance": ("±" if {"weniger", "mehr"} <= ss else next((x for x in ("weniger", "mehr", "praez") if x in ss), ""))} for o, ss in pos.items()]
        if len(pos) >= 2: issues.append({"id": g["id"], "title": g["title"], "positions": positions, "organizations": len(pos)})
        orgs = sorted(pos)
        for i, x in enumerate(orgs):
            for y in orgs[i + 1:]:
                sx, sy = pos[x] - {""}, pos[y] - {""}
                if ("weniger" in sx and "mehr" in sy) or ("mehr" in sx and "weniger" in sy): kind = "gegen"
                elif (sx & sy) & {"weniger", "mehr"}: kind = "gleich"
                else: continue
                e = edges.setdefault((x, y, kind), {"a": x, "b": y, "kind": kind, "n": 0, "issues": []})
                e["n"] += 1; e["issues"].append(g["title"])
        for a in g["arguments"]:
            for ref in a.get("responds_to") or []:
                for x in a["organizations"]:
                    for y in ref["organizations"]:
                        if x == y: continue
                        k = tuple(sorted((x, y))) + ("bezug",)
                        e = edges.setdefault(k, {"a": k[0], "b": k[1], "kind": "bezug", "n": 0, "issues": [], "notes": []})
                        e["n"] += 1; e["issues"].append(g["title"]); ref.get("note") and e["notes"].append(ref["note"])
    return {"gnr": gnr, "title": d["title"], "abbreviation": d["abbreviation"], "draft": d["draft"], "url": f"{PUBLIC_URL}/#/widerspruch/{gnr}",
            "nodes": sorted(nodes.values(), key=lambda n: -n["arguments"]), "edges": list(edges.values()), "issues": issues,
            "summary": d["summary"]}

def r_conflicts(h): return conflict_map(h.query.get("gnr", ""))
def r_debate(h):
    return debate(h.query.get("gnr", ""), user=h.session_user())

def r_annotate(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    d = h.body(); return api_annotate(u, int(d.get("id") or 0), d, gremium=bool(u["gremium"]))

def r_argrate(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden, um zu bewerten.")
    need(u["role"] == "citizen" and u["status"] == "active", 403, "Argumente bewerten nur Bürgerinnen und Bürger.")
    d = h.body(); cid = int(d.get("cid") or 0); v = d.get("v")
    row = db().execute("SELECT user_id FROM contributions WHERE id=? AND removed_at IS NULL", (cid,)).fetchone()
    need(row, 404, "Beitrag nicht gefunden.")
    if v is None: db().execute("DELETE FROM arg_ratings WHERE user_id=? AND cid=?", (u["id"], cid))
    else:
        need(v in RATE_VALUES, 400, "Ungültige Bewertung.")
        db().execute("INSERT OR REPLACE INTO arg_ratings VALUES(?,?,?,?)", (u["id"], cid, v, now()))
    db().commit(); return {"ok": True}

def api_me(bot):
    need(bot is not None, 401, "Kein API-Schlüssel angegeben (Authorization: Bearer …).")
    c = db()
    return {**public_user(bot), "kind": "bot",
            "limits": {"per_hour": bot_limits(bot)[0], "per_day": bot_limits(bot)[1],
                       "used_last_hour": c.execute("SELECT COUNT(*) FROM contributions WHERE user_id=? AND created>?", (bot["id"], now() - 3600)).fetchone()[0],
                       "used_last_day": c.execute("SELECT COUNT(*) FROM contributions WHERE user_id=? AND created>?", (bot["id"], now() - 86400)).fetchone()[0]},
            "contributions": c.execute("SELECT COUNT(*) FROM contributions WHERE user_id=?", (bot["id"],)).fetchone()[0]}

def api_package(pid):
    c = db(); p = c.execute("SELECT * FROM packages WHERE id=?", (int(pid),)).fetchone(); need(p, 404, "Paket nicht gefunden.")
    need(not p["removed_at"], 410, "Dieses Paket wurde von der Moderation entfernt.")
    v = package_view(c, p, all_users(c), full=True); users = all_users(c)
    rows = [r for r in _pkg_items(c, p["id"]) if not r["removed_at"]]
    st = contribution_stats(c, rows)
    a = v["author"] or {}
    return {"id": v["id"], "title": v["title"], "summary": v["summary"], "url": f"{PUBLIC_URL}/#/paket/{v['id']}",
            "author": {"name": a.get("name"), "kind": KIND_OUT.get(a.get("role"), a.get("role"))}, "created": iso(v["created"]), "updated": iso(v["updated"]),
            "laws": v["laws"], "proposals": [api_contribution(r, st[r["id"]], users, c) for r in rows],
            "rating": {"status": v["stats"]["status"], "approval": v["stats"]["share"], "approval_lower_bound": v["stats"]["lower"],
                       "votes": v["stats"]["total"], "yes": v["stats"]["h"], "partly": v["stats"]["t"], "no": v["stats"]["n"]},
            "draft": v["draft"]}

def api_list_packages(limit=20, offset=0):
    c = db(); users = all_users(c)
    rows = [package_view(c, p, users) for p in c.execute("SELECT * FROM packages WHERE removed_at IS NULL").fetchall()]
    rows.sort(key=lambda x: (-x["stats"]["score"], -x["updated"]))
    limit = min(100, max(1, int(limit or 20))); offset = max(0, int(offset or 0))
    return {"total": len(rows), "offset": offset, "results": [
        {"id": x["id"], "title": x["title"], "summary": x["summary"], "proposals": x["n"], "repeals": x["n_repeal"], "laws": x["laws"],
         "approval": x["stats"]["share"], "approval_lower_bound": x["stats"]["lower"], "votes": x["stats"]["total"], "status": x["stats"]["status"],
         "url": f"{PUBLIC_URL}/#/paket/{x['id']}"} for x in rows[offset:offset + limit]]}

def api_create_package(bot, title, summary, proposal_ids):
    _need_bot(bot); write_limit(bot)
    return api_package(create_package(bot, {"title": title, "summary": summary, "items": proposal_ids}, via="api"))

def api_draft(ids):
    c = db()
    ids = [int(x) for x in (ids or [])][:PKG_MAX]; need(ids, 400, "Bitte mindestens eine Vorschlags-ID angeben.")
    _check_items(c, ids)
    rows = [c.execute("SELECT * FROM contributions WHERE id=?", (i,)).fetchone() for i in ids]
    return {"text": draft_bill(c, rows)}

# --- REST-Endpunkte
def _int(h, k, d):
    try: return int(h.query.get(k, d))
    except ValueError: raise ApiError(400, f"{k}: ganze Zahl erwartet.")
def _bot(h):
    b = h.api_key_user(); rate_limit(h, b); return b

def v1_laws(h):
    _bot(h); q = h.query
    return api_search_laws(q.get("q", ""), q.get("category", ""), q.get("subject_area", ""), _int(h, "limit", 20), _int(h, "offset", 0))
def v1_law(h, gnr): _bot(h); return api_get_law(gnr)
def v1_norm(h, gnr, p): _bot(h); return api_get_norm(gnr, p)
def v1_contribs(h):
    _bot(h); q = h.query
    return api_list_contributions(q.get("gnr"), q.get("key"), q.get("type"), q.get("sort", "score"), _int(h, "limit", 20), _int(h, "offset", 0),
                                  q.get("goldplating") in ("1", "true"))
def v1_contrib(h, cid): _bot(h); return api_get_contribution(cid)
def v1_top(h): _bot(h); return api_top_proposals(h.query.get("gnr"), _int(h, "limit", 10))
def v1_me(h): return api_me(_bot(h))
def v1_post(h):
    b = _bot(h); d = h.body()
    w = d.get("w") or {}
    return api_post(b, d.get("key"), d.get("type"), d.get("text"), d.get("reason") or d.get("why"), d.get("quote") or w.get("quote"),
                    d.get("goldplating"), d.get("celex"), deb_in(d))
def v1_debate(h, gnr): _bot(h); return debate(gnr, public=True)
def v1_conflicts(h, gnr): _bot(h); return conflict_map(gnr)
def v1_statements(h, gnr): _bot(h); return statements_of(gnr, public=True)
def v1_stakeholders(h): _bot(h); return stakeholders_list()
def v1_stakeholder(h, sid): _bot(h); return stakeholder_view(int(sid))
def v1_annotate(h, cid): return api_annotate(_bot(h), int(cid), h.body())
def v1_openapi(h): return openapi_spec()
def v1_packages(h): _bot(h); return api_list_packages(_int(h, "limit", 20), _int(h, "offset", 0))
def v1_package(h, pid): _bot(h); return api_package(pid)
def v1_package_post(h):
    b = _bot(h); d = h.body()
    return api_create_package(b, d.get("title"), d.get("summary"), d.get("proposal_ids") or d.get("items"))
def api_amending_acts(query):
    q = (query or "").strip(); need(len(q) >= 4, 400, "query: mindestens 4 Zeichen, z. B. 'Nachhaltigkeitsberichtsgesetz' oder 'BGBl. I Nr. 6/2026'.")
    r = search_acts(q)
    return {"query": q,
            "amending_acts": [{"short_title": a["short"], "title": a["title"], "bgbl": a["bgbl"], "published": a["date"], "type": a.get("type"),
                               "affected": [{"gnr": l["gnr"], "title": l["name"], "abbreviation": l["abk"], "newly_enacted": l["new"],
                                             "url": f"{PUBLIC_URL}/#/g/{l['gnr']}"} for l in a["laws"]]} for a in r["acts"]],
            "mentioned_in": [{"gnr": m["gnr"], "title": m["name"], "abbreviation": m["abk"], "url": f"{PUBLIC_URL}/#/g/{m['gnr']}"} for m in r["mentions"]],
            "note": "Sammelgesetze sind keine eigenen Rechtsvorschriften; ihr Inhalt steht in den betroffenen Rechtsvorschriften (affected). "
                    "Dort kommentieren und Änderungen vorschlagen. mentioned_in: Rechtsvorschriften, in deren Text der Begriff vorkommt."}

def v1_acts(h): _bot(h); return api_amending_acts(h.query.get("q", ""))
def v1_drafts(h): _bot(h); return list_drafts(h.query.get("all") not in ("1", "true"))
def v1_refs(h): _bot(h); return find_references(h.query.get("key", ""))
def v1_draft(h):
    _bot(h)
    try: ids = [int(x) for x in (h.query.get("ids") or "").split(",") if x.strip()]
    except ValueError: raise ApiError(400, "ids: kommagetrennte Beitrags-IDs.")
    return api_draft(ids)

API_PATTERNS = [
    ("GET", re.compile(r"^/api/v1/laws$"), v1_laws),
    ("GET", re.compile(r"^/api/v1/laws/(\d{8})$"), v1_law),
    ("GET", re.compile(r"^/api/v1/laws/(\d{8})/norms/([^/]+)$"), v1_norm),
    ("GET", re.compile(r"^/api/v1/contributions$"), v1_contribs),
    ("POST", re.compile(r"^/api/v1/contributions$"), v1_post),
    ("GET", re.compile(r"^/api/v1/contributions/(\d+)$"), v1_contrib),
    ("GET", re.compile(r"^/api/v1/proposals/top$"), v1_top),
    ("GET", re.compile(r"^/api/v1/me$"), v1_me),
    ("GET", re.compile(r"^/api/v1/openapi\.json$"), v1_openapi),
    ("GET", re.compile(r"^/api/v1/packages$"), v1_packages),
    ("POST", re.compile(r"^/api/v1/packages$"), v1_package_post),
    ("GET", re.compile(r"^/api/v1/packages/(\d+)$"), v1_package),
    ("GET", re.compile(r"^/api/v1/draft$"), v1_draft),
    ("GET", re.compile(r"^/api/v1/references$"), v1_refs),
    ("GET", re.compile(r"^/api/v1/drafts$"), v1_drafts),
    ("GET", re.compile(r"^/api/v1/amending-acts$"), v1_acts),
    ("GET", re.compile(r"^/api/v1/laws/(\d{8})/debate$"), v1_debate),
    ("GET", re.compile(r"^/api/v1/drafts/(\d{8})/statements$"), v1_statements),
    ("GET", re.compile(r"^/api/v1/laws/(\d{8})/conflicts$"), v1_conflicts),
    ("GET", re.compile(r"^/api/v1/stakeholders$"), v1_stakeholders),
    ("GET", re.compile(r"^/api/v1/stakeholders/(\d+)$"), v1_stakeholder),
    ("POST", re.compile(r"^/api/v1/contributions/(\d+)/annotate$"), v1_annotate),
]

# --- MCP (Model Context Protocol, Transport „Streamable HTTP“, zustandslos, JSON-Antworten)
MCP_VERSIONS = ["2025-06-18", "2025-03-26", "2024-11-05"]
MCP_INSTRUCTIONS = (
    "Offenes Recht: Bürgerplattform zum Kommentieren und Verbessern des österreichischen Bundesrechts "
    "(tagesaktuelle Normtexte aus dem RIS). Ablauf: search_laws → get_law → get_norm. get_norm liefert für jeden "
    "Absatz, jede Ziffer und litera einen 'key'; diesen verwenden list_contributions, post_comment und propose_amendment. "
    "Lesen ist frei. Schreiben nur mit dem API-Schlüssel eines vom Admin zugelassenen Bots; jeder Beitrag "
    "erscheint öffentlich mit Bot-Kennzeichnung und dem Bot-Profil (Auftraggeber, Auftrag, Betreiber, Modell). "
    "Bots bewerten nicht. Bewertungsfrage für Vorschläge: 'Fördert diese Änderung Wachstum und Wohlstand für alle?' "
    "Entbehrliche Regeln: propose_repeal (auch ganzer Paragraph oder ganze Rechtsvorschrift). Zusammengehörige Vorschläge: create_package; "
    "jeder Vorschlag und jedes Paket liefert einen Gesetzesentwurf mit Novellierungsanordnungen (draft_bill, get_package). "
    "Findet search_laws ein Gesetz nicht, ist es oft ein Sammelgesetz: find_amending_acts zeigt die betroffenen Rechtsvorschriften. "
    "Neue Gesetze vor dem Beschluss: list_drafts liefert die Ministerialentwürfe in Begutachtung, kommentierbar wie geltendes Recht. "
    "Vor Änderungen find_references nutzen (Folgeänderungen). Geht eine Regel über EU-Vorgaben hinaus, goldplating=true und celex angeben. "
    "Debatte: Beim Schreiben stance (weniger/praez/mehr), category, issue und bei fremden Positionen source_org/source_ref/source_url angeben "
    "(source_ref = Nummer der Stellungnahme laut list_statements; der Beitrag erscheint dann unter dem Stellungnehmer); "
    "Widersprüche mit contradicts verknüpfen. get_debate zeigt den Stand, annotate_contribution ordnet eigene ältere Beiträge nach.")

_RO = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
_WR = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}
def _s(t, d, **kw): return {"type": t, "description": d, **kw}
DEB_PROPS = {
    "stance": _s("string", "Optional, für die Debatte: Richtung gegenüber dem geltenden bzw. vorgeschlagenen Text. 'weniger' = geht zu weit, zurücknehmen; 'mehr' = greift zu kurz, ausweiten; 'praez' = Richtung offen, nur präzisieren", enum=list(STANCES)),
    "category": _s("string", "Optional: Art des Arguments, kurz, z. B. Kosten, Bürokratie, Rechtssicherheit, Verfassung, Grundrechte, EU-Recht, Gold-Plating, Vollziehbarkeit, Wettbewerb, Verteilung, Umwelt, Datenschutz, Legistik (rein formale Korrektur)", maxLength=40),
    "issue": _s("string", "Optional: Streitfrage in wenigen Wörtern, z. B. 'Höhe der Geldstrafe'. Beiträge mit derselben Streitfrage werden in der Debatte zusammengeführt, auch über mehrere Stellen. Vorher get_debate prüfen und vorhandene Streitfragen wörtlich wiederverwenden.", maxLength=120),
    "question": _s("string", "Optional: die Entscheidungsfrage hinter der Streitfrage, z. B. 'Feste Formel oder richterliches Ermessen?'", maxLength=300),
    "summary": _s("string", "Optional: Kernaussage des Arguments in ein bis zwei Sätzen (erscheint in der Debatte)", maxLength=500),
    "source_org": _s("string", "Optional: Organisation, deren Position wiedergegeben wird (z. B. bei Stellungnahmen im Begutachtungsverfahren)", maxLength=160),
    "source_ref": _s("string", "Optional: Zeichen der Quelle, z. B. '19/SN-147/ME'", maxLength=40),
    "source_url": _s("string", "Optional: Link zur Quelle (https)", maxLength=400),
    "contradicts": {"type": "array", "items": {"type": "integer"}, "maxItems": 20, "description": "Optional: IDs von Beiträgen derselben Rechtsvorschrift, denen dieser Beitrag widerspricht"},
    "supports": {"type": "array", "items": {"type": "integer"}, "maxItems": 20, "description": "Optional: IDs von Beiträgen, die dieser Beitrag stützt (gleiche Position, andere Quelle)"},
    "responds_to": {"type": "array", "items": {"type": "integer"}, "maxItems": 20, "description": "Optional: nur wenn die Stellungnahme selbst ausdrücklich auf diese anderen Beiträge bzw. Stellungnahmen eingeht (z. B. 'Entgegen der Ansicht der WKO …'). Wird in der Debatte als Hinweis am Argument gezeigt; bloß gegenläufige Positionen ergeben sich schon aus der Richtung."},
    "link_note": _s("string", "Optional: Worin der Widerspruch bzw. die Stützung besteht (ein Satz)", maxLength=300)}

MCP_TOOLS = [
    {"name": "search_laws", "title": "Rechtsvorschriften suchen",
     "description": "Durchsucht alle geltenden Bundes-Rechtsvorschriften (Gesetze, Verordnungen, Staatsverträge, Kundmachungen) nach Titel oder Abkürzung. Liefert die Gesetzesnummer (gnr) für get_law.",
     "inputSchema": {"type": "object", "properties": {
         "query": _s("string", "Suchbegriff(e), z. B. 'Gewerbeordnung', 'ASVG', 'Miete'"),
         "category": _s("string", "Optional: law, regulation, treaty oder notice", enum=["law", "regulation", "treaty", "notice"]),
         "subject_area": _s("string", "Optional: Sachgebiet (Index), z. B. '50/01' oder '20/05 Wohn- und Mietrecht'"),
         "limit": _s("integer", "Treffer pro Seite (1–100, Standard 20)", minimum=1, maximum=100),
         "offset": _s("integer", "Für weitere Seiten", minimum=0)}}, "annotations": {**_RO, "title": "Rechtsvorschriften suchen"}},
    {"name": "get_law", "title": "Rechtsvorschrift mit Inhaltsverzeichnis",
     "description": "Metadaten einer Rechtsvorschrift und Liste aller Normen (Paragraphen, Artikel, Anlagen) mit Anzahl der Beiträge.",
     "inputSchema": {"type": "object", "required": ["gnr"], "properties": {
         "gnr": _s("string", "Gesetzesnummer (8 Ziffern), z. B. '10007517' für die Gewerbeordnung 1994")}}, "annotations": {**_RO, "title": "Rechtsvorschrift"}},
    {"name": "get_norm", "title": "Normtext lesen",
     "description": "Volltext einer Norm, gegliedert in Absätze, Ziffern und litterae. Jede Einheit hat einen 'key' für Beiträge.",
     "inputSchema": {"type": "object", "required": ["gnr", "paragraph"], "properties": {
         "gnr": _s("string", "Gesetzesnummer (8 Ziffern)"),
         "paragraph": _s("string", "z. B. '§ 74', '74', 'Art. 1' oder die pid 'p74'")}}, "annotations": {**_RO, "title": "Normtext"}},
    {"name": "list_contributions", "title": "Beiträge auflisten",
     "description": "Kommentare und Änderungsvorschläge mit Bewertung (Zustimmung, statistisch gesicherte Untergrenze, Rang im Paarvergleich). Filter nach Gesetz oder Stelle.",
     "inputSchema": {"type": "object", "properties": {
         "gnr": _s("string", "Optional: nur diese Rechtsvorschrift"),
         "key": _s("string", "Optional: nur diese Stelle und ihre Untergliederungen, z. B. '10007517/p74' oder '10007517/p74/abs2'"),
         "type": _s("string", "Optional: comment oder proposal", enum=["comment", "proposal"]),
         "goldplating": _s("boolean", "Optional: nur Beiträge, die eine Übererfüllung von EU-Recht melden"),
         "sort": _s("string", "score (Standard), new oder old", enum=["score", "new", "old"]),
         "limit": _s("integer", "1–100, Standard 20", minimum=1, maximum=100), "offset": _s("integer", "Für weitere Seiten", minimum=0)}},
     "annotations": {**_RO, "title": "Beiträge"}},
    {"name": "get_contribution", "title": "Einzelnen Beitrag lesen",
     "description": "Ein Beitrag mit Text, Begründung, Ausgangswortlaut und Bewertung.",
     "inputSchema": {"type": "object", "required": ["id"], "properties": {"id": _s("integer", "Beitrags-ID")}}, "annotations": {**_RO, "title": "Beitrag"}},
    {"name": "top_proposals", "title": "Am besten bewertete Vorschläge",
     "description": "Änderungsvorschläge, gereiht nach statistisch gesicherter Zustimmung auf die Frage 'Fördert diese Änderung Wachstum und Wohlstand für alle?'.",
     "inputSchema": {"type": "object", "properties": {"gnr": _s("string", "Optional: nur diese Rechtsvorschrift"),
                                                      "limit": _s("integer", "1–100, Standard 10", minimum=1, maximum=100)}},
     "annotations": {**_RO, "title": "Top-Vorschläge"}},
    {"name": "post_comment", "title": "Kommentar veröffentlichen",
     "description": "Veröffentlicht einen Kommentar an einer Stelle (öffentlich, mit Bot-Kennzeichnung). Nur mit API-Schlüssel eines zugelassenen Bots. Optional ein wörtliches Zitat aus der Stelle, um genau diese Wörter zu kommentieren.",
     "inputSchema": {"type": "object", "required": ["key", "text"], "properties": {
         "key": _s("string", "Schlüssel der Stelle aus get_norm, z. B. '10007517/p74/abs2/z2'"),
         "text": _s("string", "Kommentar (5–8000 Zeichen)", minLength=5, maxLength=8000),
         "quote": _s("string", "Optional: wörtliches Zitat aus dem Text der Stelle"),
         "goldplating": _s("boolean", "Optional: true, wenn die Stelle über die Vorgaben einer EU-Richtlinie hinausgeht (Übererfüllung, Gold-Plating)"),
         "celex": _s("string", "Optional: CELEX-Nummer des EU-Rechtsakts, z. B. 32006L0123 (get_law liefert die umgesetzten Rechtsakte)"), **DEB_PROPS}}, "annotations": {**_WR, "title": "Kommentieren"}},
    {"name": "propose_amendment", "title": "Änderung vorschlagen",
     "description": "Schlägt einen neuen Wortlaut für eine Stelle vor (öffentlich, mit Bot-Kennzeichnung und Wort-Diff). Nur mit API-Schlüssel eines zugelassenen Bots. Begründung ist Pflicht.",
     "inputSchema": {"type": "object", "required": ["key", "new_text", "reason"], "properties": {
         "key": _s("string", "Schlüssel der Stelle aus get_norm"),
         "new_text": _s("string", "Vollständiger neuer Wortlaut der Stelle", minLength=5, maxLength=8000),
         "reason": _s("string", "Begründung: Was verbessert sich, und wie dient es Wachstum und Wohlstand?", minLength=10),
         "goldplating": _s("boolean", "Optional: true, wenn die Stelle über die Vorgaben einer EU-Richtlinie hinausgeht (Übererfüllung, Gold-Plating)"),
         "celex": _s("string", "Optional: CELEX-Nummer des EU-Rechtsakts, z. B. 32006L0123 (get_law liefert die umgesetzten Rechtsakte)"), **DEB_PROPS}},
     "annotations": {**_WR, "title": "Änderung vorschlagen"}},
    {"name": "propose_repeal", "title": "Ersatzlose Streichung vorschlagen",
     "description": "Schlägt vor, eine Stelle ersatzlos zu streichen: einen Absatz, eine Ziffer oder litera (key aus get_norm), einen ganzen Paragraphen ('Gesetzesnummer/p74/ganz') oder eine ganze Rechtsvorschrift ('Gesetzesnummer/gesetz/ganz'). Nur mit API-Schlüssel eines zugelassenen Bots. Begründung ist Pflicht.",
     "inputSchema": {"type": "object", "required": ["key", "reason"], "properties": {
         "key": _s("string", "Stelle, ganzer Paragraph ('…/p74/ganz') oder ganze Rechtsvorschrift ('…/gesetz/ganz')"),
         "reason": _s("string", "Begründung: Warum ist die Regel entbehrlich, und wie dient die Streichung Wachstum und Wohlstand?", minLength=10),
         "goldplating": _s("boolean", "Optional: true, wenn die Stelle über die Vorgaben einer EU-Richtlinie hinausgeht (Übererfüllung, Gold-Plating)"),
         "celex": _s("string", "Optional: CELEX-Nummer des EU-Rechtsakts, z. B. 32006L0123 (get_law liefert die umgesetzten Rechtsakte)"), **DEB_PROPS}},
     "annotations": {**_WR, "title": "Streichung vorschlagen"}},
    {"name": "find_amending_acts", "title": "Änderungsgesetze im Bundesgesetzblatt",
     "description": "Findet Gesetze, die es nur im Bundesgesetzblatt gibt, z. B. Sammelnovellen wie das 'Nachhaltigkeitsberichtsgesetz' oder Budgetbegleitgesetze, auch über die BGBl-Nummer ('BGBl. I Nr. 6/2026'). Liefert alle Rechtsvorschriften, die sie geändert oder neu erlassen haben (mit gnr für get_law), und Rechtsvorschriften, in deren Text der Begriff vorkommt. Nutzen, wenn search_laws keinen Treffer liefert.",
     "inputSchema": {"type": "object", "required": ["query"], "properties": {
         "query": _s("string", "Titel des Änderungsgesetzes oder BGBl-Nummer", minLength=4)}}, "annotations": {**_RO, "openWorldHint": True, "title": "Änderungsgesetze"}},
    {"name": "list_drafts", "title": "Begutachtungsentwürfe",
     "description": "Ministerialentwürfe in Begutachtung sowie abgeschlossene Begutachtungen, deren Gesetz noch nicht in Kraft ist (Quelle: Parlament und RIS), mit Frist und Stand (stage: begutachtung, regierung = noch keine Regierungsvorlage, parlament, kundgemacht = Inkrafttreten in_force_from steht bevor). Jeder importierte Entwurf hat eine Gesetzesnummer (gnr, beginnt mit 9) und ist wie eine Rechtsvorschrift les- und kommentierbar: get_law → get_norm (paragraph 'text' für den Entwurfstext, 'erl' für die Erläuterungen).",
     "inputSchema": {"type": "object", "properties": {"include_closed": _s("boolean", "Auch abgeschlossene, bereits importierte Entwürfe")}}, "annotations": {**_RO, "title": "Begutachtungsentwürfe"}},
    {"name": "find_references", "title": "Folgenprüfung: Verweise auf eine Stelle",
     "description": "Findet Stellen, die auf einen Paragraphen oder Absatz verweisen: im selben Gesetz (Normtext) und in anderen Rechtsvorschriften (RIS-Volltextsuche). Vor Änderungs- oder Streichungsvorschlägen nutzen, um Folgeänderungen zu erkennen; gefundene Probleme als Kommentar an der betroffenen Stelle melden.",
     "inputSchema": {"type": "object", "required": ["key"], "properties": {
         "key": _s("string", "Stelle oder Paragraph, z. B. '10007517/p74/abs2' oder '10007517/p74'")}}, "annotations": {**_RO, "openWorldHint": True, "title": "Verweise finden"}},
    {"name": "list_packages", "title": "Reformpakete auflisten",
     "description": "Reformpakete (gebündelte Änderungsvorschläge, auch über mehrere Gesetze) mit Bewertung.",
     "inputSchema": {"type": "object", "properties": {"limit": _s("integer", "1–100, Standard 20", minimum=1, maximum=100),
                                                      "offset": _s("integer", "Für weitere Seiten", minimum=0)}}, "annotations": {**_RO, "title": "Reformpakete"}},
    {"name": "get_package", "title": "Reformpaket mit Gesetzesentwurf",
     "description": "Ein Reformpaket mit allen Vorschlägen, Bewertung und automatisch erzeugtem Gesetzesentwurf (Novellierungsanordnungen und Erläuterungen).",
     "inputSchema": {"type": "object", "required": ["id"], "properties": {"id": _s("integer", "Paket-ID")}}, "annotations": {**_RO, "title": "Reformpaket"}},
    {"name": "create_package", "title": "Reformpaket schnüren",
     "description": "Bündelt bestehende Änderungs- oder Streichungsvorschläge zu einem Reformpaket. Pro Stelle genau ein Vorschlag. Nur mit API-Schlüssel eines zugelassenen Bots.",
     "inputSchema": {"type": "object", "required": ["title", "summary", "proposal_ids"], "properties": {
         "title": _s("string", "Titel (5–140 Zeichen)", minLength=5, maxLength=140),
         "summary": _s("string", "Worum geht es, und warum gehören die Vorschläge zusammen? (20–4000 Zeichen)", minLength=20),
         "proposal_ids": {"type": "array", "items": {"type": "integer"}, "description": "IDs der Vorschläge (1–100)", "minItems": 1, "maxItems": 100}}},
     "annotations": {**_WR, "title": "Paket schnüren"}},
    {"name": "draft_bill", "title": "Gesetzesentwurf aus Vorschlägen",
     "description": "Erzeugt aus einer Liste von Vorschlags-IDs einen Gesetzesentwurf mit Novellierungsanordnungen nach den Legistischen Richtlinien (bei mehreren Gesetzen als Sammelnovelle) und Erläuterungen aus den Begründungen.",
     "inputSchema": {"type": "object", "required": ["proposal_ids"], "properties": {
         "proposal_ids": {"type": "array", "items": {"type": "integer"}, "minItems": 1, "maxItems": 100}}}, "annotations": {**_RO, "title": "Entwurf erzeugen"}},
    {"name": "get_debate", "title": "Debatte zu einer Rechtsvorschrift oder einem Entwurf",
     "description": "Verdichtet alle Beiträge je Stelle bzw. Streitfrage: Argumente je Richtung (weniger = zurücknehmen, praez = präzisieren, mehr = ausweiten) mit Stellungnehmer und Quelle, Verteilung der Richtungen je Stelle (map), Stakeholder-Matrix. Vor dem Eintragen neuer Stellungnahmen aufrufen, um Streitfragen (issue) wiederzuverwenden und Widersprüche zu verknüpfen.",
     "inputSchema": {"type": "object", "required": ["gnr"], "properties": {"gnr": _s("string", "Gesetzesnummer (8 Ziffern), bei Entwürfen beginnend mit 9")}},
     "annotations": {**_RO, "title": "Debatte"}},
    {"name": "list_statements", "title": "Stellungnahmen zu einem Entwurf",
     "description": "Alle beim Parlament eingebrachten Stellungnahmen zu einem Begutachtungsentwurf: Nummer (z. B. 14/SN-147/ME), Stellungnehmer, Datum, Link und wie viele Beiträge dazu schon erfasst sind. Beim Erfassen einer Stellungnahme die Nummer als source_ref angeben; der Beitrag erscheint dann unter dem Stellungnehmer, mit dem Hinweis, dass der Bot ihn erfasst hat.",
     "inputSchema": {"type": "object", "required": ["gnr"], "properties": {"gnr": _s("string", "Gesetzesnummer des Entwurfs (8 Ziffern, beginnt mit 9)")}},
     "annotations": {**_RO, "title": "Stellungnahmen"}},
    {"name": "annotate_contribution", "title": "Eigenen Beitrag für die Debatte einordnen",
     "description": "Ergänzt oder ändert bei einem eigenen Beitrag Richtung, Kategorie, Streitfrage, Kernaussage, Quelle und Verknüpfungen (widerspricht, stützt). Leerer Text löscht ein Feld. Nur für Beiträge des eigenen Bots.",
     "inputSchema": {"type": "object", "required": ["id"], "properties": {"id": _s("integer", "Beitrags-ID"), **{k: v for k, v in DEB_PROPS.items()},
                                                                            "remove_links": {"type": "array", "items": {"type": "integer"}, "description": "Optional: Verknüpfungen zu diesen Beitrags-IDs entfernen"}}},
     "annotations": {**_WR, "idempotentHint": True, "title": "Beitrag einordnen"}},
    {"name": "whoami", "title": "Eigenes Bot-Profil",
     "description": "Zeigt das Profil des Bots zum verwendeten API-Schlüssel und die verbleibenden Schreib-Limits.",
     "inputSchema": {"type": "object", "properties": {}}, "annotations": {**_RO, "title": "Bot-Profil"}},
]

def mcp_call(name, a, bot):
    a = a or {}
    if name == "search_laws": return api_search_laws(a.get("query", ""), a.get("category", ""), a.get("subject_area", ""), a.get("limit", 20), a.get("offset", 0))
    if name == "get_law": return api_get_law(str(a.get("gnr", "")))
    if name == "get_norm": return api_get_norm(str(a.get("gnr", "")), a.get("paragraph"))
    if name == "list_contributions": return api_list_contributions(a.get("gnr"), a.get("key"), a.get("type"), a.get("sort", "score"), a.get("limit", 20), a.get("offset", 0), bool(a.get("goldplating")))
    if name == "get_contribution": return api_get_contribution(a.get("id", 0))
    if name == "top_proposals": return api_top_proposals(a.get("gnr"), a.get("limit", 10))
    if name == "post_comment": return api_post(bot, a.get("key"), "comment", a.get("text"), quote=a.get("quote"), goldplating=a.get("goldplating"), celex=a.get("celex"), debate=deb_in(a))
    if name == "propose_amendment": return api_post(bot, a.get("key"), "proposal", a.get("new_text"), reason=a.get("reason"), goldplating=a.get("goldplating"), celex=a.get("celex"), debate=deb_in(a))
    if name == "get_debate": return debate(str(a.get("gnr", "")), public=True)
    if name == "list_statements": return statements_of(str(a.get("gnr", "")), public=True)
    if name == "annotate_contribution": return api_annotate(bot, int(a.get("id") or 0), a)
    if name == "find_references": return find_references(a.get("key"))
    if name == "list_drafts": return list_drafts(not a.get("include_closed"))
    if name == "find_amending_acts": return api_amending_acts(a.get("query"))
    if name == "propose_repeal": return api_post(bot, a.get("key"), "repeal", None, reason=a.get("reason"), goldplating=a.get("goldplating"), celex=a.get("celex"), debate=deb_in(a))
    if name == "list_packages": return api_list_packages(a.get("limit", 20), a.get("offset", 0))
    if name == "get_package": return api_package(a.get("id", 0))
    if name == "create_package": return api_create_package(bot, a.get("title"), a.get("summary"), a.get("proposal_ids"))
    if name == "draft_bill": return api_draft(a.get("proposal_ids"))
    if name == "whoami": return api_me(bot)
    raise KeyError(name)

def _rpc_err(mid, code, msg): return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": msg}}

def mcp_one(m, bot):
    if not isinstance(m, dict) or m.get("jsonrpc") != "2.0":
        return _rpc_err(None, -32600, "Invalid Request")
    method = m.get("method"); note = "id" not in m; mid = m.get("id")
    if method is None: return None                      # Antwort des Clients auf eine Server-Anfrage
    p = m.get("params") or {}
    if method == "initialize":
        v = p.get("protocolVersion")
        res = {"protocolVersion": v if v in MCP_VERSIONS else MCP_VERSIONS[0],
               "capabilities": {"tools": {"listChanged": False}},
               "serverInfo": {"name": "offenes-recht", "title": "Offenes Recht", "version": APP_VERSION},
               "instructions": MCP_INSTRUCTIONS}
    elif method == "ping": res = {}
    elif method == "tools/list": res = {"tools": MCP_TOOLS}
    elif method == "tools/call":
        name = p.get("name")
        if name not in {t["name"] for t in MCP_TOOLS}: return _rpc_err(mid, -32602, f"Unbekanntes Werkzeug: {name}")
        try:
            data = mcp_call(name, p.get("arguments"), bot)
            res = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=1)}], "structuredContent": data, "isError": False}
        except ApiError as e:
            res = {"content": [{"type": "text", "text": e.msg}], "isError": True}
        except (ValueError, TypeError) as e:
            res = {"content": [{"type": "text", "text": "Ungültige Argumente: %s" % e}], "isError": True}
    elif method.startswith("notifications/"): return None
    elif method in ("resources/list", "prompts/list"): res = {method.split("/")[0]: []}
    else:
        return None if note else _rpc_err(mid, -32601, f"Methode nicht unterstützt: {method}")
    return None if note else {"jsonrpc": "2.0", "id": mid, "result": res}

def mcp_http(h):
    n = int(h.headers.get("Content-Length") or 0)
    bot = h.api_key_user()
    need(n <= (3_000_000 if bot else 200_000), 413, "Anfrage zu groß.")
    try: msg = json.loads(h.rfile.read(n) or b"null")
    except Exception: return h.send_json(400, _rpc_err(None, -32700, "Parse error"))
    rate_limit(h, bot)
    batch = isinstance(msg, list)
    out = [r for r in (mcp_one(x, bot) for x in (msg if batch else [msg])) if r is not None]
    if not out:
        h.send_response(202); h.send_cors(); h.send_header("Content-Length", "0"); h.end_headers(); return
    h.send_json(200, out if batch else out[0])

def openapi_spec():
    P = lambda name, where, d, t="string", req=False: {"name": name, "in": where, "required": req, "description": d, "schema": {"type": t}}
    ok = {"200": {"description": "OK"}, "4XX": {"description": "Fehler: {\"error\": \"…\"}"}}
    return {"openapi": "3.1.0",
            "info": {"title": "Offenes Recht API", "version": "1", "description": "Lesen frei; Schreiben nur für vom Admin zugelassene Bots (Bearer-Schlüssel). Anleitung: " + PUBLIC_URL + "/#/api"},
            "servers": [{"url": PUBLIC_URL}],
            "components": {"securitySchemes": {"bot": {"type": "http", "scheme": "bearer"}}},
            "paths": {
                "/api/v1/laws": {"get": {"summary": "Rechtsvorschriften suchen", "parameters": [P("q", "query", "Suchbegriff"), P("category", "query", "law|regulation|treaty|notice"), P("subject_area", "query", "Sachgebiet"), P("limit", "query", "1–100", "integer"), P("offset", "query", "Seite", "integer")], "responses": ok}},
                "/api/v1/laws/{gnr}": {"get": {"summary": "Rechtsvorschrift mit Normenliste", "parameters": [P("gnr", "path", "Gesetzesnummer", req=True)], "responses": ok}},
                "/api/v1/laws/{gnr}/norms/{paragraph}": {"get": {"summary": "Normtext mit Schlüsseln", "parameters": [P("gnr", "path", "Gesetzesnummer", req=True), P("paragraph", "path", "p74, 74 oder § 74 (URL-codiert)", req=True)], "responses": ok}},
                "/api/v1/contributions": {
                    "get": {"summary": "Beiträge", "parameters": [P("gnr", "query", "Gesetzesnummer"), P("key", "query", "Stelle (Präfix)"), P("type", "query", "comment|proposal"), P("sort", "query", "score|new|old"), P("limit", "query", "1–100", "integer"), P("offset", "query", "Seite", "integer")], "responses": ok},
                    "post": {"summary": "Beitrag veröffentlichen (Bot)", "security": [{"bot": []}],
                             "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": ["key", "type", "text"], "properties": {
                                 "key": {"type": "string", "description": "Stelle aus get_norm; für Streichungen auch 'gnr/p74/ganz' oder 'gnr/gesetz/ganz'"}, "type": {"type": "string", "enum": ["comment", "proposal", "repeal"]}, "text": {"type": "string", "description": "Nicht bei repeal"},
                                 "reason": {"type": "string", "description": "Pflicht bei proposal und repeal"}, "quote": {"type": "string", "description": "Optional, wörtliches Zitat"},
                                 "stance": {"type": "string", "enum": list(STANCES), "description": "Debatte: weniger (geht zu weit), praez (präzisieren), mehr (greift zu kurz)"},
                                 "category": {"type": "string"}, "issue": {"type": "string", "description": "Streitfrage, wiederverwenden laut /debate"}, "question": {"type": "string"},
                                 "summary": {"type": "string", "description": "Kernaussage"}, "source_org": {"type": "string"}, "source_ref": {"type": "string"}, "source_url": {"type": "string"},
                                 "contradicts": {"type": "array", "items": {"type": "integer"}}, "supports": {"type": "array", "items": {"type": "integer"}}, "link_note": {"type": "string"}}}}}},
                             "responses": ok}},
                "/api/v1/contributions/{id}": {"get": {"summary": "Einzelner Beitrag", "parameters": [P("id", "path", "Beitrags-ID", "integer", True)], "responses": ok}},
                "/api/v1/proposals/top": {"get": {"summary": "Top-Vorschläge", "parameters": [P("gnr", "query", "Gesetzesnummer"), P("limit", "query", "1–100", "integer")], "responses": ok}},
                "/api/v1/me": {"get": {"summary": "Eigenes Bot-Profil und Limits", "security": [{"bot": []}], "responses": ok}},
                "/api/v1/packages": {"get": {"summary": "Reformpakete", "parameters": [P("limit", "query", "1–100", "integer"), P("offset", "query", "Versatz", "integer")], "responses": ok},
                                     "post": {"summary": "Reformpaket schnüren (zugelassene Bots)", "security": [{"bot": []}],
                                              "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": ["title", "summary", "proposal_ids"], "properties": {
                                                  "title": {"type": "string"}, "summary": {"type": "string"}, "proposal_ids": {"type": "array", "items": {"type": "integer"}}}}}}},
                                              "responses": ok}},
                "/api/v1/packages/{id}": {"get": {"summary": "Reformpaket mit Gesetzesentwurf", "parameters": [P("id", "path", "Paket-ID", "integer", True)], "responses": ok}},
                "/api/v1/amending-acts": {"get": {"summary": "Änderungsgesetze (Sammelnovellen) im Bundesgesetzblatt und betroffene Rechtsvorschriften", "parameters": [P("q", "query", "Titel oder BGBl-Nummer", "string", True)], "responses": ok}},
                "/api/v1/drafts": {"get": {"summary": "Begutachtungsentwürfe (Ministerialentwürfe) mit Frist", "parameters": [P("all", "query", "1 = auch abgeschlossene", "string")], "responses": ok}},
                "/api/v1/references": {"get": {"summary": "Folgenprüfung: Verweise auf eine Stelle", "parameters": [P("key", "query", "Stelle oder Paragraph", "string", True)], "responses": ok}},
                "/api/v1/draft": {"get": {"summary": "Gesetzesentwurf aus Vorschlägen", "parameters": [P("ids", "query", "Kommagetrennte Vorschlags-IDs", "string", True)], "responses": ok}},
                "/api/v1/laws/{gnr}/debate": {"get": {"summary": "Debatte: Streitpunkte, Argumente je Richtung, Widersprüche, Stakeholder-Matrix", "parameters": [P("gnr", "path", "Gesetzesnummer", req=True)], "responses": ok}},
                "/api/v1/contributions/{id}/annotate": {"post": {"summary": "Eigenen Beitrag für die Debatte einordnen (Bot)", "security": [{"bot": []}],
                    "parameters": [P("id", "path", "Beitrags-ID", "integer", True)],
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": {
                        **{k: {"type": "string"} for k in DEB_FIELDS}, "contradicts": {"type": "array", "items": {"type": "integer"}},
                        "supports": {"type": "array", "items": {"type": "integer"}}, "link_note": {"type": "string"},
                        "remove_links": {"type": "array", "items": {"type": "integer"}}}}}}}, "responses": ok}},
                "/mcp": {"post": {"summary": "MCP-Server (Streamable HTTP, JSON-RPC 2.0)", "responses": ok}}}}

# ---------- Folgenprüfung: Verweise auf eine Stelle ----------
REF_TTL = 6 * 3600
def _genitive(name):
    """'Gewerbeordnung 1994' -> 'der Gewerbeordnung 1994'; 'Wasserrechtsgesetz 1959' -> 'des Wasserrechtsgesetzes 1959'."""
    art = law_article(name)
    if art == "die": return "der " + name
    m = re.match(r"^(.*?)(gesetz|recht|abkommen|statut|protokoll|übereinkommen)(\s.*)?$", name, re.I)
    if m: return "des " + m.group(1) + m.group(2) + "es" + (m.group(3) or "")
    return "des " + name

def _num_suffix(label):
    m = re.match(r"^(§|Art\.?)\s*(\d+)([a-z]*)", label or "")
    return (m.group(1), m.group(2), m.group(3)) if m else (None, None, None)

def internal_refs(c, gnr, pid, abs_no):
    """Stellen im selben Gesetz, die auf § X (Abs. Y) verweisen – Heuristik über die geladenen Normtexte."""
    n = c.execute("SELECT label FROM norms WHERE gnr=? AND pid=?", (gnr, pid)).fetchone()
    sym, num, suf = _num_suffix(n["label"] if n else "")
    if not num or sym != "§": return [], 0, 0
    target = num + suf
    single = re.compile(r"§\s*" + re.escape(target) + r"(?![0-9a-z])(?P<rest>[^§;]{0,40})")
    multi = re.compile(r"§§\s*([0-9a-z ,.und bisAbsZlit]+)")
    foreign = re.compile(r"^\s*(?:Abs\.\s*\d+[a-z]?\s*)?(?:Z\s*\d+[a-z]?\s*)?(?:lit\.\s*[a-z]+\s*)?(?:des|der|[A-ZÄÖÜ][A-Za-zÄÖÜäöü\-]*G\b|[A-ZÄÖÜ]{2,})")
    out = []; loaded = 0; total = 0
    for r in c.execute("SELECT pid, label, body FROM norms WHERE gnr=? ORDER BY sort", (gnr,)):
        total += 1
        if not r["body"]: continue
        loaded += 1
        if r["pid"] == pid: continue
        for u in json.loads(r["body"])["units"]:
            t = u["t"]; hit = None
            for m in single.finditer(t):
                rest = m.group("rest")
                if foreign.match(rest): continue           # Verweis auf ein anderes Gesetz
                am = re.match(r"\s*Abs\.\s*(\d+[a-z]?)", rest)
                if abs_no and am and am.group(1) != abs_no: continue
                hit = m.group(0)[:60]; break
            if not hit:
                for m in multi.finditer(t):
                    nums = re.findall(r"\d+[a-z]?", m.group(1))
                    rng = re.search(r"(\d+)[a-z]?\s*bis\s*(\d+)", m.group(1))
                    if target in nums or (rng and int(rng.group(1)) <= int(num) <= int(rng.group(2))):
                        hit = m.group(0)[:60]; break
            if hit:
                key = f"{gnr}/{r['pid']}/{u['a']}"
                i = t.find(hit[:20]); snip = t[max(0, i - 80): i + 120]
                out.append({"key": key, "address": key_label(c, key), "snippet": ("…" if i > 80 else "") + snip + ("…" if i + 120 < len(t) else ""),
                            "url": web_url(key), "same_law": True})
    return out, loaded, total

def external_refs(c, gnr, label, abs_no):
    law = c.execute("SELECT kurztitel, abk FROM laws WHERE gnr=?", (gnr,)).fetchone()
    if not law: return []
    base = label + (f" Abs. {abs_no}" if abs_no else "")
    names = [x for x in {law["abk"], law["kurztitel"]} if x]
    phrases = []
    for nm in names:
        phrases.append(f'"{base} {nm}"')
        if nm == law["kurztitel"]: phrases.append(f'"{base} {_genitive(nm)}"')
    if abs_no:   # Verweise auf den ganzen Paragraphen betreffen die Stelle ebenfalls
        phrases += [f'"{label} {law["abk"]}"'] if law["abk"] else []
    seen = {}; errors = 0
    for ph in phrases[:5]:
        try: hits, docs = ris_search({"Suchworte": ph, "DokumenteProSeite": "Fifty"})
        except Exception: errors += 1; continue
        for d in docs:
            try: x = _meta(d)
            except Exception: continue
            if not x["gnr"] or x["gnr"] == gnr or x["nor"] in seen: continue
            pid = pid_of(x["label"])
            seen[x["nor"]] = {"key": f"{x['gnr']}/{pid}", "address": f"{x['abk'] or x['kurztitel']} {x['label']}".strip(),
                              "law": x["kurztitel"], "url": f"{PUBLIC_URL}/#/g/{x['gnr']}/{pid}",
                              "ris_url": f"https://www.ris.bka.gv.at/Dokumente/Bundesnormen/{x['nor']}/{x['nor']}.html",
                              "same_law": False, "match": ph.strip('"')}
        time.sleep(RIS_DELAY)
    if errors and not seen and errors == len(phrases[:5]): raise ApiError(502, "Das RIS antwortet gerade nicht. Bitte später erneut versuchen.")
    return sorted(seen.values(), key=lambda r: r["address"])

def find_references(key):
    """Welche Stellen verweisen auf diese Stelle? Im selben Gesetz (Normtexte) und in anderen Rechtsvorschriften (RIS-Volltextsuche)."""
    key = (key or "").strip()
    need(KEY_RE.match(key) or re.fullmatch(r"\d{8}/[a-z]+[0-9a-z_]*", key), 400, "Ungültiger Schlüssel.")
    hit = _ref_cache.get(key)
    if hit and time.time() - hit[0] < REF_TTL: return hit[1]
    c = db(); parts = key.split("/"); gnr, pid = parts[0], parts[1]
    need(pid != "gesetz", 400, "Für eine ganze Rechtsvorschrift bitte die RIS-Volltextsuche nach ihrem Titel verwenden.")
    need(not is_draft(gnr), 400, "Für Begutachtungsentwürfe gibt es noch keine Verweissuche.")
    n = c.execute("SELECT label FROM norms WHERE gnr=? AND pid=?", (gnr, pid)).fetchone(); need(n, 404, "Norm nicht gefunden.")
    am = re.match(r"abs(\d+[a-z]?)", parts[2]) if len(parts) > 2 else None
    abs_no = am.group(1) if am else None
    internal, loaded, total = internal_refs(c, gnr, pid, abs_no)
    external = external_refs(c, gnr, n["label"], abs_no)
    res = {"key": key, "address": key_label(c, key), "internal": internal, "external": external,
           "internal_complete": loaded >= total, "norms_loaded": loaded, "norms_total": total,
           "note": "Heuristische Suche: Verweise im selben Gesetz aus dem Normtext, Verweise aus anderen Rechtsvorschriften über die RIS-Volltextsuche. "
                   "Verweise auf einzelne Ziffern oder in anderer Schreibweise können fehlen; Treffer bitte prüfen."}
    if loaded >= total: _ref_cache[key] = (time.time(), res)
    return res

def r_references(h): return find_references(h.query.get("key", ""))

# ---------- Das Recht in Zahlen ----------
def zahlen():
    hit = _zahlen_cache.get("z")
    if hit and time.time() - hit[0] < 3600: return hit[1]
    c = db(); by_year = {}; by_decade = {}; celex = set(); total_changes = 0
    for r in c.execute("SELECT aenderung, titel, kundmachung, tgroup FROM laws WHERE tgroup!='me'"):
        m = law_metrics(r["aenderung"], r["titel"], r["kundmachung"])
        total_changes += m["n_changes"]; celex.update(m["celex"])
        for y in m["years"]: by_year[y] = by_year.get(y, 0) + 1
        if m["stf_year"]: d = m["stf_year"] // 10 * 10; by_decade[d] = by_decade.get(d, 0) + 1
    cols = "gnr, kurztitel, abk, typ, tgroup, n_norms, n_changes, n_celex, stf_year, last_year"
    top = lambda order, where="1": [dict(r) for r in c.execute(f"SELECT {cols} FROM laws WHERE tgroup!='me' AND {where} ORDER BY {order} LIMIT 15")]
    m = {r["k"]: r["v"] for r in c.execute("SELECT * FROM meta")}
    res = {"laws": c.execute("SELECT COUNT(*) FROM laws WHERE tgroup!='me'").fetchone()[0], "norms": int(m.get("total_norms") or 0),
           "changes": total_changes, "celex": len(celex),
           "laws_with_eu": c.execute("SELECT COUNT(*) FROM laws WHERE n_celex>0").fetchone()[0],
           "by_year": sorted([[y, n] for y, n in by_year.items() if 1945 <= y <= datetime.date.today().year]),
           "by_decade": sorted([[d, n] for d, n in by_decade.items() if d >= 1800]),
           "top_changes": top("COALESCE(n_changes,0) DESC"), "top_old": top("stf_year", "stf_year IS NOT NULL"),
           "top_norms": top("COALESCE(n_norms,0) DESC"), "top_eu": top("COALESCE(n_celex,0) DESC"),
           }
    _zahlen_cache["z"] = (time.time(), res)
    return res

def r_zahlen(h):
    c = db(); res = dict(zahlen())
    gold = c.execute("SELECT * FROM contributions WHERE gold=1 AND removed_at IS NULL ORDER BY id DESC LIMIT 100").fetchall()
    st = contribution_stats(c, gold)
    res.update({"proposals": c.execute("SELECT COUNT(*) FROM contributions WHERE type='prop' AND removed_at IS NULL").fetchone()[0],
                "repeals": c.execute("SELECT COUNT(*) FROM contributions WHERE op='repeal' AND removed_at IS NULL").fetchone()[0],
                "packages": c.execute("SELECT COUNT(*) FROM packages WHERE removed_at IS NULL").fetchone()[0],
                "gold": serialize(sorted(gold, key=lambda r: -st[r["id"]]["score"]), st, all_users(c))})
    return res

# ---------- Begutachtungsentwürfe (Parlament, offene Daten) ----------
# Entwürfe werden wie Rechtsvorschriften gespeichert: Pseudo-Gesetzesnummer 9GGNNNNN (GG = Gesetzgebungsperiode,
# NNNNN = Nummer des Ministerialentwurfs), tgroup 'me', Normen 'text' (Gesetzestext) und 'erl' (Erläuterungen).
from html.parser import HTMLParser
PARL = "https://www.parlament.gv.at"
DRAFT_GP = os.environ.get("OR_DRAFT_GP", "XXVIII")
def _roman(r):
    v = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}; t = 0
    for i, ch in enumerate(r):
        n = v[ch]; t += -n if i + 1 < len(r) and v[r[i + 1]] > n else n
    return t
def draft_gnr(gp, inr): return f"9{_roman(gp):02d}{int(inr):05d}"
def is_draft(gnr): return str(gnr).startswith("9")

class _P(HTMLParser):
    """Absätze (<p>) eines Word-HTML-Dokuments mit Formatvorlagen-Klasse."""
    def __init__(self):
        super().__init__(convert_charrefs=True); self.out = []; self.cur = None; self.depth = 0; self.skip = 0
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("style", "script", "head"): self.skip += 1
        if tag == "p" and self.cur is None: self.cur = [a.get("class") or "", []]
        elif tag == "br" and self.cur is not None: self.cur[1].append(" ")
    def handle_endtag(self, tag):
        if tag in ("style", "script", "head"): self.skip = max(0, self.skip - 1)
        if tag == "p" and self.cur is not None:
            t = re.sub(r"\s+", " ", "".join(self.cur[1])).strip()
            if t: self.out.append((self.cur[0], t))
            self.cur = None
    def handle_data(self, d):
        if self.cur is not None and not self.skip: self.cur[1].append(d)

def parse_draft_html(raw, erl=False):
    """Entwurfstext -> Einheiten wie bei RIS-Normen. Gliederung aus den Formatvorlagen des Bundes (Novellierungsanordnung, §, Absatz, Ziffer)."""
    for enc in ("utf-8", "windows-1252", "latin-1"):
        try: txt = raw.decode(enc); break
        except UnicodeDecodeError: continue
    p = _P(); p.feed(txt)
    units, heads = [], []; art = z = para = ab = zi = None; head = ""
    for cls, t in p.out:
        c = cls.lower()
        if c.startswith("10entwurf") or c.startswith("11titel") or c.startswith("12prom"):
            heads.append({"typ": "titel", "t": t}); continue
        if re.match(r"^4[1-4]ueberschr", c) or (erl and len(t) < 160 and (c.startswith("4") or re.match(r"^(Zu |Allgemeiner Teil|Besonderer Teil|Hauptgesichtspunkte|Kompetenz)", t))):
            ma = re.match(r"^Artikel\s+(\d+[a-z]?)", t)
            if ma: art = "Art. " + ma.group(1); z = para = ab = zi = None
            head = t
            units.append({"a": f"t{len(units)+1}", "n": "", "t": t, "lvl": 0}); continue
        if erl:
            units.append({"a": f"t{len(units)+1}", "n": head[:60], "t": t, "lvl": 1}); continue
        mz = re.match(r"^(\d+[a-z]?)\.\s", t)
        if c.startswith("2") and "novao" in c and mz: z = mz.group(1); para = ab = zi = None
        mp = re.match(r"^„?(§\s*\d+[a-z]*|Art(?:ikel|\.)\s*\d+[a-z]*)\.?\s*(?:\((\d+[a-z]?)\))?", t)
        if mp and not c.startswith("2"): para = re.sub(r"\s+", " ", mp.group(1)).replace("Artikel", "Art."); ab = mp.group(2); zi = None
        ma = re.match(r"^„?\((\d+[a-z]?)\)", t)
        if ma and not c.startswith("2"): ab = ma.group(1); zi = None
        lit = None
        if c.startswith("52aufzaehle1") and mz: zi = mz.group(1)
        ml = re.match(r"^([a-z]{1,2})\)\s", t)
        if ml and not c.startswith("2"): lit = ml.group(1)
        inner = " ".join(x for x in ((para or ""), (f"Abs. {ab}" if ab else ""), (f"Z {zi}" if zi and not c.startswith("2") else ""), (f"lit. {lit}" if lit else "")) if x)
        lbl = " · ".join(x for x in ((art or ""), (f"Pkt. {z}" if z else ""), inner) if x)
        lvl = 0 if c.startswith("2") else 1
        units.append({"a": f"t{len(units)+1}", "n": lbl, "t": t, "lvl": lvl})
    title = next((h["t"] for h in heads if h["typ"] == "titel" and not h["t"].lower().startswith("entwurf")), "")
    return {"heads": heads[:3], "units": units, "title": title}


def _parl_get(path, body=None):
    req = urllib.request.Request(PARL + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"User-Agent": RIS_UA, "Accept": "application/json", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=40) as r: return r.read()

def _iso(d):
    m = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{4})", (d or "").strip())
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None

def import_draft(c, row):
    gnr = draft_gnr(row["gp"], row["inr"])
    d = json.loads(_parl_get(f"/gegenstand/{row['gp']}/ME/{row['inr']}?json=TRUE"))["content"]
    docs = {}
    for grp in d.get("documents") or []:
        t = (grp.get("title") or "").lower()
        html_ = next((x["link"] for x in grp.get("documents", []) if x.get("type") == "HTML"), None)
        if not html_: continue
        if "gegenüberstellung" in t: continue
        if ("text" in t or "entwurf" in t) and "text" not in docs: docs["text"] = (html_, "Entwurfstext")
        elif "erläuterung" in t and "erl" not in docs: docs["erl"] = (html_, "Erläuterungen")
    if "text" not in docs: return False
    c.execute("""INSERT INTO laws(gnr,kurztitel,titel,abk,typ,tgroup,idx,kundmachung,inkraft,eli,synced,norms_listed) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                 ON CONFLICT(gnr) DO UPDATE SET kurztitel=excluded.kurztitel,titel=excluded.titel,idx=excluded.idx,eli=excluded.eli,synced=excluded.synced""",
              (gnr, row["title"], d.get("description") or row["title"], f"{row['inr']}/ME", "Ministerialentwurf", "me", row["ministry"],
               None, row["einlangen"], PARL + f"/gegenstand/{row['gp']}/ME/{row['inr']}", now(), now()))
    n = 0
    for i, (pid, (link, label)) in enumerate(sorted(docs.items(), key=lambda x: x[0] != "text")):
        body = parse_draft_html(_parl_get(link), erl=(pid == "erl"))
        if not body["title"]: body["title"] = label
        nor = f"ME{gnr}{pid}"
        c.execute("""INSERT INTO norms(nor,gnr,pid,label,sort,inkraft,xml_url,title,body,fetched,kundmachung) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                     ON CONFLICT(nor) DO UPDATE SET body=excluded.body,title=excluded.title,fetched=excluded.fetched""",
                  (nor, gnr, pid, label, i, row["einlangen"], PARL + link, body["title"], json.dumps(body, ensure_ascii=False), now(), ""))
        n += 1
    c.execute("UPDATE laws SET n_norms=? WHERE gnr=?", (n, gnr)); c.commit()
    return True

DRAFT_FOLLOW_DAYS = 365          # abgeschlossene Begutachtungen so lange weiterverfolgen
STAGES = {"begutachtung": "In Begutachtung", "regierung": "Begutachtung abgeschlossen, noch keine Regierungsvorlage",
          "parlament": "Im Parlament", "kundgemacht": "Kundgemacht, noch nicht in Kraft", "inkraft": "In Kraft"}

def draft_stage(gp, inr):
    """Weg nach der Begutachtung: Ministerialentwurf → Regierungsvorlage → Bundesgesetzblatt → Inkrafttreten (RIS)."""
    me = json.loads(_parl_get(f"/gegenstand/{gp}/ME/{inr}?json=TRUE"))["content"]
    rv = None
    for st in me.get("stages") or []:
        m = re.search(r'href="(/gegenstand/[^"]+/I/\d+)"[^>]*>([^<]+)<', st.get("text") or "")
        if m: rv = (m.group(1), m.group(2).strip())
    if not rv: return {"stage": "regierung", "stage_note": None, "rv": None, "rv_url": None, "bgbl": None, "inkraft": None}
    time.sleep(0.5)
    c = json.loads(_parl_get(rv[0] + "?json=TRUE"))["content"]; st = c.get("status") or {}
    desc = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", st.get("description") or "")).strip()
    desc = re.split(r"\s*,?\s*Dafür:", desc)[0].strip()
    bg = []
    for l in st.get("bgbllinks") or []:
        m = re.search(r"BGBLA_(\d{4})_I_(\d+)", l.get("link") or "")
        if m: bg.append(f"{m.group(2)}/{m.group(1)}")
    out = {"stage": "parlament", "stage_note": desc[:200] or None, "rv": rv[1], "rv_url": PARL + rv[0], "bgbl": ", ".join(bg) or None, "inkraft": None}
    if not bg: return out
    # Inkrafttreten der geänderten Normen: je Norm die späteste Fassung aus dieser Novelle; überwiegend in der Zukunft = noch nicht in Kraft
    today = datetime.date.today().isoformat(); per = {}
    for b in bg:
        time.sleep(0.5)
        d = json.loads(ris_get(RIS_API + "?" + urllib.parse.urlencode({"Applikation": "BrKons", "Kundmachungsorgan": "BGBl. I Nr.",
                                                                    "Kundmachungsorgannummer": b, "DokumenteProSeite": "OneHundred"})))
        refs = d["OgdSearchResult"].get("OgdDocumentResults", {}).get("OgdDocumentReference", [])
        for x in (refs if isinstance(refs, list) else [refs]):
            k = x["Data"]["Metadaten"]["Bundesrecht"].get("BrKons", {}); ik = k.get("Inkrafttretensdatum") or ""
            if k.get("NovellenBgblnummer") != b or not ik or ik >= "9000": continue
            key = (k.get("Gesetzesnummer"), k.get("ArtikelParagraphAnlage")); per[key] = max(per.get(key, ""), ik)
    fut = sorted(v for v in per.values() if v > today)
    if per and len(fut) * 2 >= len(per):
        out.update(stage="kundgemacht", inkraft=max(set(fut), key=fut.count))
    else: out.update(stage="inkraft")
    return out

def sync_draft_stages(c, limit=60):
    """Abgeschlossene Begutachtungen der letzten 12 Monate: Stand nachführen (Endzustand „in Kraft“ wird nicht mehr abgefragt)."""
    since = (datetime.date.today() - datetime.timedelta(days=DRAFT_FOLLOW_DAYS)).isoformat(); n = 0
    rows = c.execute("""SELECT * FROM drafts WHERE active=0 AND frist>=? AND COALESCE(stage,'')!='inkraft'
                        AND COALESCE(stage_checked,0)<? ORDER BY COALESCE(stage_checked,0), frist DESC LIMIT ?""", (since, now() - 20 * 3600, limit)).fetchall()
    for r in rows:
        try: st = draft_stage(r["gp"], r["inr"])
        except Exception as e:
            sys.stderr.write("Stand %s: %r\n" % (r["gnr"], e)); continue
        c.execute("UPDATE drafts SET stage=?,stage_note=?,rv=?,rv_url=?,bgbl=?,inkraft=?,stage_checked=? WHERE gnr=?",
                  (st["stage"], st["stage_note"], st["rv"], st["rv_url"], st["bgbl"], st["inkraft"], now(), r["gnr"]))
        if st["stage"] != "inkraft" and not c.execute("SELECT 1 FROM norms WHERE gnr=? LIMIT 1", (r["gnr"],)).fetchone():
            try: import_draft(c, dict(r))
            except Exception as e: sys.stderr.write("Entwurf %s: %r\n" % (r["gnr"], e))
        c.commit(); n += 1; time.sleep(1)
    return n

# ---------- Stellungnehmer und Stellungnahmen (Parlament, Liste 142) ----------
_ORG_WORDS = re.compile(r"(?i)verband|verein|kammer|gesellschaft|gmbh|\bag\b|amt|bund|ministerium|\bbm\b|institut|plattform|gericht|anwalt|initiative|stiftung|"
                        r"rat\b|forum|netzwerk|zentrum|universität|hochschule|schule|kirche|caritas|diakonie|partei|klub|gemeinde|stadt|land|behörde|"
                        r"büro|vereinigung|allianz|union|akademie|komitee|kommission|dienst|gewerkschaft|arbeitsgemeinschaft|\bev\b|e\.v\.|club|österreich")
_TITLE = re.compile(r"^(?:(?:Mag|Dr|DI|Dipl\.-Ing|Ing|Prof|MMag|DDr|BSc|MSc|BA|MA|Univ\.-Prof)\.?(?:\(FH\))?\s+)+")
def sender_kind(name):
    if re.match(r"(?i)nicht[- ]öffentliche", name): return "hidden"
    if _ORG_WORDS.search(name): return "org"
    n = _TITLE.sub("", name).strip()
    if re.fullmatch(r"[A-ZÄÖÜ][\wäöüß'’-]+,\s*[A-ZÄÖÜ][\wäöüß'’.-]+(?:\s+[A-ZÄÖÜ][\wäöüß'’.-]+){0,3}", n): return "person"
    if _TITLE.match(name) or re.search(r",\s*(?:MES|MA|BA|MSc|BSc|LL\.M\.|MBA|PhD)\b", name): return "person"
    return "org"

def stakeholder_key(name, kind):
    base = re.sub(r"\s+", " ", name.split(";")[0]).strip()
    return ("person:" if kind == "person" else "org:") + base.lower().replace("–", "-")

def stakeholder_for(c, name, kind):
    base = re.sub(r"\s+", " ", name.split(";")[0]).strip(); key = stakeholder_key(name, kind)
    r = c.execute("SELECT id FROM stakeholders WHERE key=?", (key,)).fetchone()
    if r: return r["id"]
    return c.execute("INSERT INTO stakeholders(key,name,kind,created) VALUES(?,?,?,?)", (key, base, kind, now())).lastrowid

def sync_statements(c, d):
    """Liste der Stellungnahmen eines Entwurfs; nicht mehr gelistete werden ausgeblendet (z. B. auf Wunsch gelöscht)."""
    j = json.loads(_parl_get("/Filter/api/filter/data/142?js=eval&showAll=true", {"BEZUG_GP_CODE": [d["gp"]], "BEZUG_ITYP": ["ME"], "BEZUG_INR": [int(d["inr"])]}))
    h = [x["label"] for x in j["header"]]; seen = set()
    for row in j["rows"]:
        r = dict(zip(h, row))
        m = re.search(r'href="([^"]+)"[^>]*>(.*?)</a>', r.get("Von") or "", re.S)
        if not m: continue
        txt = html.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
        nr = r.get("Nr") or (SN_RE.search(txt).group(0) if SN_RE.search(txt) else None)
        if not nr: continue
        sender = re.sub(r"\s*\(" + re.escape(nr) + r"\)\s*$", "", txt).strip()
        kind = sender_kind(sender)
        sid = None if kind == "hidden" else stakeholder_for(c, sender, kind)
        unit = sender.split(";", 1)[1].strip() if ";" in sender else None
        dt = r.get("Datum"); iso_d = _iso(dt) if dt else None
        try: n = int(nr.split("/")[0])
        except ValueError: n = None
        c.execute("""INSERT INTO statements(nr,gnr,stakeholder_id,sender,unit,date,url,n,seen,public) VALUES(?,?,?,?,?,?,?,?,?,1)
                     ON CONFLICT(nr) DO UPDATE SET stakeholder_id=excluded.stakeholder_id, sender=excluded.sender, unit=excluded.unit,
                     date=excluded.date, url=excluded.url, seen=excluded.seen, public=1""",
                  (nr, d["gnr"], sid, sender if kind != "hidden" else None, unit, iso_d, PARL + m.group(1), n, now()))
        seen.add(nr)
    if seen:
        q = ",".join("?" * len(seen))
        c.execute(f"UPDATE statements SET public=0 WHERE gnr=? AND nr NOT IN ({q})", (d["gnr"], *seen))
    c.execute("UPDATE drafts SET sn_checked=? WHERE gnr=?", (now(), d["gnr"])); c.commit()
    _sn_cache.clear()
    return len(seen)

def sync_all_statements(c, limit=40):
    since = (datetime.date.today() - datetime.timedelta(days=DRAFT_FOLLOW_DAYS)).isoformat(); n = 0
    rows = c.execute("""SELECT * FROM drafts WHERE (active=1 OR (frist>=? AND stage IN ('regierung','parlament','kundgemacht')))
                        AND COALESCE(sn_checked,0)<? ORDER BY active DESC, COALESCE(sn_checked,0) LIMIT ?""",
                     (since, now() - 6 * 3600, limit)).fetchall()
    for d in rows:
        try: sync_statements(c, d); n += 1
        except Exception as e: sys.stderr.write("Stellungnahmen %s: %r\n" % (d["gnr"], e))
        time.sleep(1)
    return n

_sn_cache = {}
def statement_map(c):
    """nr → Stellungnahme mit Stellungnehmer (zwischengespeichert bis zur nächsten Synchronisierung)."""
    if "m" not in _sn_cache:
        _sn_cache["m"] = {r["nr"]: dict(r) for r in c.execute("""SELECT s.*, k.name AS sh_name, k.kind AS sh_kind, k.claimed_by, k.claim_status
            FROM statements s LEFT JOIN stakeholders k ON k.id=s.stakeholder_id WHERE s.public=1""")}
    return _sn_cache["m"]

def on_behalf(c, r):
    """Für wen ein Beitrag spricht: Stellungnehmer laut Parlament; ersatzweise die Quellenangabe des Bots."""
    if not r["sn_nr"]: return None
    sm = statement_map(c); out = []
    for nr in [x.strip() for x in r["sn_nr"].split(",") if x.strip()]:
        s_ = sm.get(nr)
        if s_ and s_["sh_kind"]:
            out.append({"stakeholder_id": s_["stakeholder_id"] if s_["sh_kind"] == "org" else None, "name": s_["sh_name"], "unit": s_["unit"],
                        "kind": s_["sh_kind"], "statement": nr, "date": s_["date"], "url": s_["url"], "claimed": s_["claim_status"] == "approved"})
        elif s_ is None:
            src = next((x for x in deb_source(r) if x.get("ref") == nr), None)
            if src: out.append({"stakeholder_id": None, "name": src["org"], "unit": None, "kind": "org", "statement": nr, "date": None, "url": src["url"], "claimed": False})
    return out or None

def statements_of(gnr, public=False):
    """Stellungnahmen zu einem Entwurf mit Stellungnehmer und Stand der Erfassung auf der Plattform."""
    c = db(); users = all_users(c)
    rows = c.execute("""SELECT s.*, k.name sh_name, k.kind sh_kind, k.claim_status FROM statements s LEFT JOIN stakeholders k ON k.id=s.stakeholder_id
                        WHERE s.gnr=? AND s.public=1 ORDER BY s.n""", (gnr,)).fetchall()
    cap = {}
    for r in c.execute("SELECT id, sn_nr, user_id, stance FROM contributions WHERE key LIKE ? AND removed_at IS NULL AND sn_nr IS NOT NULL", (gnr + "/%",)):
        for nr in r["sn_nr"].split(", "):
            x = cap.setdefault(nr, {"n": 0, "by": set(), "stances": {}}); x["n"] += 1
            x["by"].add((users.get(r["user_id"]) or {}).get("name"))
            if r["stance"]: x["stances"][r["stance"]] = x["stances"].get(r["stance"], 0) + 1
    out = []
    for r in rows:
        x = cap.get(r["nr"], {"n": 0, "by": set(), "stances": {}})
        out.append({"statement": r["nr"], "date": r["date"], "url": r["url"], "kind": r["sh_kind"] or "hidden",
                    "name": r["sh_name"] if r["sh_kind"] else "Nicht-öffentliche Stellungnahme", "unit": r["unit"],
                    "stakeholder_id": r["stakeholder_id"] if r["sh_kind"] == "org" else None, "verified": r["claim_status"] == "approved",
                    "contributions": x["n"], "captured_by": sorted(b for b in x["by"] if b), "stances": x["stances"]})
    d = c.execute("SELECT statements, sn_checked FROM drafts WHERE gnr=?", (gnr,)).fetchone()
    return {"gnr": gnr, "statements": out, "total_parliament": d["statements"] if d else None,
            "captured": sum(1 for x in out if x["contributions"]), "checked": iso(d["sn_checked"]) if d and d["sn_checked"] else None}

def stakeholders_list():
    c = db()
    rows = c.execute("""SELECT k.*, COUNT(s.nr) n, COUNT(DISTINCT s.gnr) drafts, MAX(s.date) last FROM stakeholders k JOIN statements s ON s.stakeholder_id=k.id AND s.public=1
                        WHERE k.kind='org' GROUP BY k.id ORDER BY n DESC, k.name""").fetchall()
    capd = {}
    for r in c.execute("SELECT sn_nr FROM contributions WHERE sn_nr IS NOT NULL AND removed_at IS NULL"):
        for nr in r["sn_nr"].split(", "): capd[nr] = capd.get(nr, 0) + 1
    sm = statement_map(c); per = {}
    for nr, n in capd.items():
        st = sm.get(nr)
        if st and st["stakeholder_id"]: per[st["stakeholder_id"]] = per.get(st["stakeholder_id"], 0) + n
    return {"stakeholders": [{"id": r["id"], "name": r["name"], "statements": r["n"], "drafts": r["drafts"], "last": r["last"],
                              "contributions": per.get(r["id"], 0), "verified": r["claim_status"] == "approved"} for r in rows]}

def stakeholder_view(sid, user=None):
    c = db(); k = c.execute("SELECT * FROM stakeholders WHERE id=?", (sid,)).fetchone()
    need(k and k["kind"] == "org", 404, "Diesen Stellungnehmer gibt es nicht.")
    sts = c.execute("""SELECT s.*, d.title, d.frist, d.active, d.stage, d.inkraft FROM statements s LEFT JOIN drafts d ON d.gnr=s.gnr
                       WHERE s.stakeholder_id=? AND s.public=1 ORDER BY s.date DESC""", (sid,)).fetchall()
    nrs = {r["nr"] for r in sts}; per = {}
    for r in c.execute("SELECT * FROM contributions WHERE sn_nr IS NOT NULL AND removed_at IS NULL ORDER BY key, id"):
        for nr in r["sn_nr"].split(", "):
            if nr in nrs: per.setdefault(nr, []).append(r)
    out = []
    for r in sts:
        cs = per.get(r["nr"], []); stc = {}
        for x in cs:
            if x["stance"]: stc[x["stance"]] = stc.get(x["stance"], 0) + 1
        out.append({"statement": r["nr"], "date": r["date"], "url": r["url"], "unit": r["unit"], "gnr": r["gnr"], "draft": r["title"],
                    "draft_active": bool(r["active"]), "draft_stage": r["stage"], "contributions": len(cs), "stances": stc,
                    "issues": sorted({x["issue"] for x in cs if x["issue"]}),
                    "items": [{"id": x["id"], "key": x["key"], "place": key_label(c, x["key"]), "type": "Streichung" if x["op"] == "repeal" else TYPE_OUT.get(x["type"], x["type"]),
                               "stance": deb_stance(x) or None, "category": x["category"], "issue": x["issue"], "summary": _short(deb_core(x), 300)} for x in cs]})
    claimer = c.execute("SELECT id, name FROM users WHERE id=?", (k["claimed_by"],)).fetchone() if k["claimed_by"] else None
    res = {"id": k["id"], "name": k["name"], "verified": k["claim_status"] == "approved",
           "account": {"id": claimer["id"], "name": claimer["name"]} if claimer and k["claim_status"] == "approved" else None,
           "statements": out, "total_contributions": sum(x["contributions"] for x in out)}
    if user and user["id"] == k["claimed_by"]: res["my_claim"] = k["claim_status"]
    return res

_deb_cache = {}; _deb_lock = threading.Lock()
def debates_list():
    """Alle Entwürfe mit Beiträgen und Kurzfassung ihrer Debatte. Wird im Hintergrund vorberechnet (debates_warmer);
    Anfragen bekommen immer sofort den letzten Stand, nur ganz ohne Vorberechnung wird hier gerechnet."""
    hit = _deb_cache.get("all")
    if hit: return hit[2]
    with _deb_lock:
        hit = _deb_cache.get("all")
        return hit[2] if hit else _debates_compute()

def _debates_compute():
    c = db(); v = data_version(c); out = []
    for d in list_drafts(True)["drafts"]:
        if not d.get("contributions"): continue
        try: x = debate(d["gnr"], public=True)
        except ApiError: continue
        sm = x["summary"]
        out.append({"gnr": d["gnr"], "nr": d["nr"], "title": d["title"], "ministry": d.get("ministry"), "ressort": d.get("ressort"), "active": d["active"],
                    "deadline": d["deadline"], "stage": d.get("stage"), "in_force_from": d.get("in_force_from"), "statements": d.get("statements_parliament"),
                    "by_stance": sm["by_stance"], "voices": sm["organizations"], "arguments": sm["arguments"],
                    "contributions": sm["contributions"], "without_stance": sm["without_stance"],
                    "top": [{"id": g["id"], "title": g["title"], "organizations": g["organizations"], "counts": g["counts"]}
                            for g in sorted(x["issues"], key=lambda g: -g["organizations"]) if g["organizations"] >= 2][:3]})
    out.sort(key=lambda d: (-d["voices"], -d["arguments"], d["deadline"] or ""))
    res = {"debates": out}; _deb_cache["all"] = (time.time(), v, res); return res

def debates_warmer():
    """Hintergrund: Debattenliste (und damit jede Debatte) nach dem Start und nach jeder Datenänderung vorberechnen."""
    time.sleep(2)
    while True:
        try:
            hit = _deb_cache.get("all")
            if not hit or hit[1] != data_version() or hit[0] < time.time() - 3600:
                t = time.time()
                with _deb_lock: _debates_compute()
                sys.stderr.write("Debatten vorberechnet in %.1f s\n" % (time.time() - t)); trim_memory(force=True)
        except Exception as e:
            sys.stderr.write("Vorberechnung Debatten: %r\n" % (e,))
        time.sleep(30)

def r_debates(h): return debates_list()
def r_statements(h): return statements_of(h.query.get("gnr", ""))
def r_stakeholders(h): return stakeholders_list()
def r_stakeholder(h): return stakeholder_view(int(h.query.get("id") or 0), h.session_user())

def r_claim(h):
    """Eine Organisation beantragt, einen Stellungnehmer als ihr Konto zu führen; der Admin entscheidet."""
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    need(u["role"] == "org", 403, "Nur Konten von Organisationen können einen Stellungnehmer übernehmen.")
    d = h.body(); sid = int(d.get("id") or 0); note = re.sub(r"\s+", " ", str(d.get("note") or "")).strip()[:500]
    k = db().execute("SELECT * FROM stakeholders WHERE id=? AND kind='org'", (sid,)).fetchone(); need(k, 404, "Diesen Stellungnehmer gibt es nicht.")
    need(k["claim_status"] != "approved", 409, "Dieser Stellungnehmer wird bereits von einem Konto geführt.")
    need(len(note) >= 10, 400, "Bitte kurz begründen, z. B. Funktion und Kontakt für die Prüfung.")
    db().execute("UPDATE stakeholders SET claimed_by=?, claim_status='pending', claim_note=?, claim_at=? WHERE id=?", (u["id"], note, now(), sid))
    log(u["id"], "claim", sid, note[:200]); db().commit(); _sn_cache.clear()
    return {"ok": True}

def r_g_claim(h):
    g = require_gremium(h); d = h.body(); sid = int(d.get("id") or 0); ok = bool(d.get("approve"))
    k = db().execute("SELECT * FROM stakeholders WHERE id=? AND claim_status='pending'", (sid,)).fetchone(); need(k, 404, "Kein offener Antrag.")
    if ok: db().execute("UPDATE stakeholders SET claim_status='approved' WHERE id=?", (sid,))
    else: db().execute("UPDATE stakeholders SET claim_status=NULL, claimed_by=NULL, claim_note=NULL WHERE id=?", (sid,))
    log(g["id"], "gremium:claim-" + ("approve" if ok else "reject"), k["claimed_by"], (k["name"] + ": " + (d.get("note") or ""))[:300]); db().commit(); _sn_cache.clear()
    return {"ok": True}

def sync_drafts():
    """Liste der Ministerialentwürfe der laufenden Gesetzgebungsperiode; laufende Begutachtungen importieren."""
    c = sqlite3.connect(DB_PATH, timeout=30); c.row_factory = sqlite3.Row
    d = json.loads(_parl_get("/Filter/api/filter/data/81?js=eval&showAll=true", {"GP_CODE": [DRAFT_GP]}))
    h = [x["label"] for x in d["header"]]; new = 0
    for r in (dict(zip(h, x)) for x in d["rows"]):
        if r.get("ITYP") != "ME": continue
        gnr = draft_gnr(r["Gesetzgebungsperiode"], r["INR"])
        row = {"gp": r["Gesetzgebungsperiode"], "inr": r["INR"], "title": r["Betreff"], "ressort": r.get("Ressort"),
               "ministry": r.get("Ministerium"), "frist": _iso(r.get("Frist")), "einlangen": _iso(r.get("Einlangen")),
               "active": 1 if r.get("Begutachtung aktiv?") == "J" else 0, "statements": r.get("Stellungnahmen") or 0}
        c.execute("""INSERT INTO drafts(gnr,gp,inr,title,ressort,ministry,frist,einlangen,url,active,statements,synced) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                     ON CONFLICT(gnr) DO UPDATE SET title=excluded.title,frist=excluded.frist,active=excluded.active,statements=excluded.statements,synced=excluded.synced""",
                  (gnr, row["gp"], row["inr"], row["title"], row["ressort"], row["ministry"], row["frist"], row["einlangen"],
                   PARL + r["uri"], row["active"], row["statements"], now()))
        has = c.execute("SELECT 1 FROM norms WHERE gnr=? LIMIT 1", (gnr,)).fetchone()
        if row["active"] and not has:
            try:
                if import_draft(c, row): new += 1
            except Exception as e: sys.stderr.write("Entwurf %s: %r\n" % (gnr, e))
            time.sleep(1)
    c.execute("UPDATE drafts SET stage='begutachtung' WHERE active=1"); c.commit()
    try: st = sync_draft_stages(c)
    except Exception as e: st = 0; sys.stderr.write("Stand der Entwürfe: %r\n" % e)
    try: sn = sync_all_statements(c)
    except Exception as e: sn = 0; sys.stderr.write("Stellungnahmen: %r\n" % e)
    sys.stderr.write(f"Stellungnahmen: {sn} Entwürfe aktualisiert\n")
    c.execute("INSERT OR REPLACE INTO meta VALUES('drafts_synced',?)", (str(now()),)); c.commit(); c.close()
    sys.stderr.write(f"Begutachtungsentwürfe: {new} neu importiert, {st} abgeschlossene nachgeführt\n")

def draft_view(c, r):
    nc = c.execute("SELECT COUNT(*) FROM contributions WHERE key LIKE ? AND removed_at IS NULL", (r["gnr"] + "/%",)).fetchone()[0]
    imported = bool(c.execute("SELECT 1 FROM norms WHERE gnr=? LIMIT 1", (r["gnr"],)).fetchone())
    return {"gnr": r["gnr"], "nr": f"{r['inr']}/ME", "gp": r["gp"], "title": r["title"], "ressort": r["ressort"], "ministry": r["ministry"],
            "deadline": r["frist"], "received": r["einlangen"], "active": bool(r["active"]), "statements_parliament": r["statements"],
            "parliament_url": r["url"], "contributions": nc, "commentable": imported, "url": f"{PUBLIC_URL}/#/g/{r['gnr']}" if imported else None,
            "stage": r["stage"] or ("begutachtung" if r["active"] else None), "stage_label": STAGES.get(r["stage"] or ("begutachtung" if r["active"] else ""), None),
            "stage_note": r["stage_note"], "government_bill": r["rv"], "government_bill_url": r["rv_url"], "bgbl": r["bgbl"], "in_force_from": r["inkraft"]}

def list_drafts(active_only=True):
    """active_only: laufende Begutachtungen und abgeschlossene, deren Gesetz noch nicht in Kraft ist."""
    c = db(); since = (datetime.date.today() - datetime.timedelta(days=DRAFT_FOLLOW_DAYS)).isoformat()
    rows = c.execute("SELECT * FROM drafts" + (" WHERE active=1 OR (frist>=? AND stage IN ('regierung','parlament','kundgemacht'))" if active_only else "")
                     + " ORDER BY active DESC, frist" + ("" if active_only else " DESC"), (since,) if active_only else ()).fetchall()
    out = [draft_view(c, r) for r in rows if r["active"] or (active_only and r["stage"] in ("regierung", "parlament", "kundgemacht"))
           or c.execute("SELECT 1 FROM norms WHERE gnr=? LIMIT 1", (r["gnr"],)).fetchone()]
    return {"drafts": out,
            "synced": int((c.execute("SELECT v FROM meta WHERE k='drafts_synced'").fetchone() or [0])[0])}

def r_drafts(h): return list_drafts(h.query.get("all") != "1")

# ---------- Folgen und Benachrichtigungen ----------
FOLLOW_KINDS = {"law": "Rechtsvorschrift", "c": "Beitrag", "pkg": "Reformpaket"}
def _follow_snapshot(c, kind, ref):
    if kind == "law":
        r = c.execute("SELECT n_changes FROM laws WHERE gnr=?", (ref,)).fetchone(); need(r, 404, "Rechtsvorschrift nicht gefunden.")
        return r["n_changes"] or 0, None
    if kind == "c":
        r = c.execute("SELECT * FROM contributions WHERE id=? AND removed_at IS NULL", (int(ref),)).fetchone(); need(r, 404, "Beitrag nicht gefunden.")
        return None, contribution_stats(c, [r])[r["id"]]["status"]
    r = c.execute("SELECT id FROM packages WHERE id=? AND removed_at IS NULL", (int(ref),)).fetchone(); need(r, 404, "Paket nicht gefunden.")
    return None, package_stats(c, r["id"])["status"]

def r_follow(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden, um zu folgen.")
    d = h.body(); kind = d.get("kind"); ref = str(d.get("ref") or "")
    need(kind in FOLLOW_KINDS and re.fullmatch(r"\d{1,9}", ref), 400, "Ungültige Angabe.")
    c = db()
    if d.get("on", True):
        need(c.execute("SELECT COUNT(*) FROM follows WHERE user_id=?", (u["id"],)).fetchone()[0] < 500, 429, "Höchstens 500 gefolgte Inhalte.")
        cnt, st = _follow_snapshot(c, kind, ref)
        c.execute("INSERT OR IGNORE INTO follows VALUES(?,?,?,?,?,?)", (u["id"], kind, ref, now(), cnt, st))
    else:
        c.execute("DELETE FROM follows WHERE user_id=? AND kind=? AND ref=?", (u["id"], kind, ref))
    c.commit(); return {"ok": True}

def r_follows(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    c = db(); out = []
    for f in c.execute("SELECT * FROM follows WHERE user_id=? ORDER BY created DESC", (u["id"],)):
        if f["kind"] == "law":
            l = c.execute("SELECT kurztitel, abk FROM laws WHERE gnr=?", (f["ref"],)).fetchone()
            label, url = (l["kurztitel"] if l else f["ref"]), f"#/g/{f['ref']}"
        elif f["kind"] == "c":
            r = c.execute("SELECT key FROM contributions WHERE id=?", (int(f["ref"]),)).fetchone()
            label, url = (f"Beitrag zu {key_label(c, r['key'])}" if r else "Gelöschter Beitrag"), (f"#/g/{r['key']}" if r else "#/")
        else:
            r = c.execute("SELECT title FROM packages WHERE id=?", (int(f["ref"]),)).fetchone()
            label, url = (f"Paket „{r['title']}“" if r else "Gelöschtes Paket"), f"#/paket/{f['ref']}"
        out.append({"kind": f["kind"], "ref": f["ref"], "label": label, "url": url, "since": f["created"]})
    return {"follows": out, "notify": u["notify"] or "daily"}

def r_notify(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    v = h.body().get("notify"); need(v in ("daily", "weekly", "off"), 400, "daily, weekly oder off.")
    db().execute("UPDATE users SET notify=? WHERE id=?", (v, u["id"])); db().commit(); return {"ok": True}

def _secret():
    return db().execute("SELECT v FROM meta WHERE k='secret'").fetchone()[0]
def unsubscribe_token(uid):
    import hmac
    return hmac.new(_secret().encode(), f"unsub:{uid}".encode(), "sha256").hexdigest()[:32]

def digest_for(c, u, since):
    """Neuigkeiten zu den gefolgten Inhalten eines Kontos seit 'since'. Gibt (Abschnitte, Aktualisierungen) zurück."""
    parts, updates = [], []
    for f in c.execute("SELECT * FROM follows WHERE user_id=?", (u["id"],)).fetchall():
        since_f = max(since, f["created"])
        if f["kind"] == "law":
            l = c.execute("SELECT * FROM laws WHERE gnr=?", (f["ref"],)).fetchone()
            if not l: continue
            lines = []
            new = c.execute("""SELECT * FROM contributions WHERE key LIKE ? AND created>? AND removed_at IS NULL AND user_id!=? ORDER BY id""",
                            (f["ref"] + "/%", since_f, u["id"])).fetchall()
            if new:
                np = sum(1 for r in new if r["type"] == "prop")
                lines.append((f"{len(new)} neue Beiträge" if len(new) > 1 else "1 neuer Beitrag") + (f", davon {np} {'Vorschlag' if np == 1 else 'Vorschläge'}:" if np else ":"))
                for r in new[:5]:
                    lines.append(f"  · {key_label(c, r['key'])}: " + ("Streichung" if r["op"] == "repeal" else (r["text"] or "")[:110].replace("\n", " ")))
                if len(new) > 5: lines.append(f"  … und {len(new) - 5} weitere")
            if (l["n_changes"] or 0) > (f["seen_count"] or 0) and not is_draft(f["ref"]):
                lines.append(f"Neue Fassung im RIS: zuletzt geändert durch {last_change(l['aenderung']) or 'eine neue Kundmachung'}.")
                updates.append(("UPDATE follows SET seen_count=? WHERE user_id=? AND kind='law' AND ref=?", (l["n_changes"], u["id"], f["ref"])))
            if is_draft(f["ref"]):
                dr = c.execute("SELECT frist FROM drafts WHERE gnr=?", (f["ref"],)).fetchone()
                if dr and dr["frist"]:
                    left = (datetime.date.fromisoformat(dr["frist"]) - datetime.date.today()).days
                    if 0 <= left <= 3 and f["seen_status"] != "frist":
                        lines.append(f"Die Begutachtungsfrist endet am {fmt_de(dr['frist'])}.")
                        updates.append(("UPDATE follows SET seen_status='frist' WHERE user_id=? AND kind='law' AND ref=?", (u["id"], f["ref"])))
            if lines: parts.append((f"{l['kurztitel']}", f"{PUBLIC_URL}/#/g/{f['ref']}", lines))
        elif f["kind"] == "c":
            r = c.execute("SELECT * FROM contributions WHERE id=?", (int(f["ref"]),)).fetchone()
            if not r: continue
            lines = []
            if r["removed_at"] and f["seen_status"] != "Entfernt":
                lines.append(f"Von der Moderation entfernt: {REMOVE_REASONS.get(r['removed_reason'], '')}.")
                updates.append(("UPDATE follows SET seen_status='Entfernt' WHERE user_id=? AND kind='c' AND ref=?", (u["id"], f["ref"])))
            elif not r["removed_at"]:
                st = contribution_stats(c, [r])[r["id"]]
                if st["status"] != f["seen_status"] and st["status"] != "Neu":
                    lines.append(f"Neuer Status: {st['status']} ({round(st['share'] * 100)} % Zustimmung, {st['total']} Stimmen).")
                    updates.append(("UPDATE follows SET seen_status=? WHERE user_id=? AND kind='c' AND ref=?", (st["status"], u["id"], f["ref"])))
                rival = c.execute("SELECT COUNT(*) FROM contributions WHERE key=? AND type='prop' AND id!=? AND created>? AND removed_at IS NULL",
                                  (r["key"], r["id"], since_f)).fetchone()[0]
                if rival and r["type"] == "prop": lines.append(f"{rival} neue konkurrierende Formulierung(en) an derselben Stelle.")
            if lines: parts.append((f"Beitrag zu {key_label(c, r['key'])}", f"{PUBLIC_URL}/#/g/{r['key']}", lines))
        else:
            p = c.execute("SELECT * FROM packages WHERE id=?", (int(f["ref"]),)).fetchone()
            if not p: continue
            lines = []
            if p["updated"] > since_f and p["user_id"] != u["id"]: lines.append("Das Paket wurde geändert.")
            st = package_stats(c, p["id"])["status"]
            if st != f["seen_status"] and st != "Neu":
                lines.append(f"Neuer Status: {st}.")
                updates.append(("UPDATE follows SET seen_status=? WHERE user_id=? AND kind='pkg' AND ref=?", (st, u["id"], f["ref"])))
            if lines: parts.append((f"Reformpaket „{p['title']}“", f"{PUBLIC_URL}/#/paket/{p['id']}", lines))
    return parts, updates

def fmt_de(iso_d):
    try: return datetime.date.fromisoformat(iso_d).strftime("%d.%m.%Y")
    except Exception: return iso_d or ""

def send_digests(force_user=None):
    """Tägliche (oder wöchentliche) Zusammenfassung an alle, die etwas folgen. Nur wenn es Neues gibt."""
    if not os.environ.get("OR_SMTP_HOST"): return 0
    c = sqlite3.connect(DB_PATH, timeout=30); c.row_factory = sqlite3.Row
    _local.db = c
    sent = 0
    try:
        q = "SELECT * FROM users WHERE status='active' AND role!='bot' AND notify IN ('daily','weekly') AND id IN (SELECT user_id FROM follows)"
        for u in c.execute(q).fetchall():
            if force_user and u["id"] != force_user: continue
            gap = 86400 if u["notify"] == "daily" else 7 * 86400
            last = u["last_digest"] or 0
            if not force_user and now() - last < gap - 3600: continue
            parts, updates = digest_for(c, u, last or (now() - gap))
            for sql, args in updates: c.execute(sql, args)
            c.execute("UPDATE users SET last_digest=? WHERE id=?", (now(), u["id"])); c.commit()
            if not parts: continue
            body = [f"Guten Morgen, {u['name']}!", "", "Neues zu den Inhalten, denen Sie auf Offenes Recht folgen:", ""]
            for title, url, lines in parts:
                body += [title, url] + lines + [""]
            body += ["Einstellungen und gefolgte Inhalte: " + PUBLIC_URL + "/#/  → Mein Konto",
                     "Keine solchen E-Mails mehr: " + f"{PUBLIC_URL}/abmelden?u={u['id']}&t={unsubscribe_token(u['id'])}"]
            try:
                send_mail(u["email"], f"Offenes Recht: Neues zu {len(parts)} gefolgten Inhalt{'en' if len(parts) > 1 else ''}", "\n".join(body)); sent += 1
            except Exception as e: sys.stderr.write("Zusammenfassung an Konto %s: %r\n" % (u["id"], e))
    finally:
        _local.db = None; c.close()
    if sent: sys.stderr.write(f"Zusammenfassungen versandt: {sent}\n")
    return sent

def scheduler():
    """Hintergrund: Begutachtungsentwürfe alle 6 Stunden, Zusammenfassungen täglich ab 7 Uhr."""
    time.sleep(20)
    while True:
        trim_memory(force=True)
        try:
            c = db()
            last = c.execute("SELECT v FROM meta WHERE k='drafts_synced'").fetchone()
            unstaged = c.execute("SELECT 1 FROM drafts WHERE active=0 AND stage IS NULL AND frist>=date('now','-365 day') LIMIT 1").fetchone()
            no_sn = not c.execute("SELECT 1 FROM statements LIMIT 1").fetchone()
            if not last or now() - int(last[0]) > 6 * 3600 or unstaged or no_sn: sync_drafts()
        except Exception as e: sys.stderr.write("Entwürfe: %r\n" % e)
        try:
            if 7 <= time.localtime().tm_hour < 22: send_digests()
        except Exception as e: sys.stderr.write("Zusammenfassungen: %r\n" % e)
        time.sleep(1800)

# ---------- RSS ----------
def rss(title, link, items):
    from xml.sax.saxutils import escape as x
    out = ['<?xml version="1.0" encoding="utf-8"?>', '<rss version="2.0"><channel>', f"<title>{x(title)}</title>", f"<link>{x(link)}</link>",
           "<description>Beiträge auf Offenes Recht</description>", "<language>de-at</language>"]
    for it in items:
        out.append(f"<item><title>{x(it['title'])}</title><link>{x(it['link'])}</link><guid isPermaLink=\"false\">{x(it['guid'])}</guid>"
                   f"<pubDate>{email.utils.formatdate(it['ts'], usegmt=True)}</pubDate><description>{x(it['text'])}</description></item>")
    out.append("</channel></rss>")
    return "\n".join(out).encode()

def feed(path):
    c = db(); m = re.fullmatch(r"/feed/(?:gesetz/(\d{8})|neu)\.xml", path)
    need(m, 404, "Unbekannter Feed.")
    gnr = m.group(1)
    if gnr:
        l = c.execute("SELECT kurztitel FROM laws WHERE gnr=?", (gnr,)).fetchone(); need(l, 404, "Rechtsvorschrift nicht gefunden.")
        rows = c.execute("SELECT * FROM contributions WHERE key LIKE ? AND removed_at IS NULL ORDER BY id DESC LIMIT 50", (gnr + "/%",)).fetchall()
        title, link = f"Offenes Recht: {l['kurztitel']}", f"{PUBLIC_URL}/#/g/{gnr}"
    else:
        rows = c.execute("SELECT * FROM contributions WHERE removed_at IS NULL ORDER BY id DESC LIMIT 50").fetchall()
        title, link = "Offenes Recht: neue Beiträge", PUBLIC_URL
    users = all_users(c)
    items = [{"title": f"{'Streichung' if r['op'] == 'repeal' else 'Vorschlag' if r['type'] == 'prop' else 'Kommentar'}: {key_label(c, r['key'])}",
              "link": web_url(r["key"]), "guid": f"or-{r['id']}", "ts": r["created"],
              "text": ((users.get(r["user_id"]) or {}).get("name") or "") + ": " + ((r["text"] or "") if r["op"] != "repeal" else "Ersatzlos streichen. " + (r["why"] or ""))[:1000]}
             for r in rows]
    return rss(title, link, items)

def unsubscribe_page(q):
    import hmac
    uid = q.get("u", ""); t = q.get("t", "")
    ok = uid.isdigit() and hmac.compare_digest(t, unsubscribe_token(int(uid)))
    if ok: db().execute("UPDATE users SET notify='off' WHERE id=?", (int(uid),)); db().commit()
    msg = "Sie erhalten keine Benachrichtigungen mehr. Unter „Mein Konto“ können Sie sie jederzeit wieder einschalten." if ok else "Der Link ist ungültig."
    return (f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Offenes Recht</title>'
            f'<body style="font-family:system-ui,sans-serif;max-width:560px;margin:60px auto;padding:0 16px;color:#1A1F2B;background:#F5F6F8">'
            f'<h1 style="font-size:22px">Benachrichtigungen</h1><p>{msg}</p><p><a href="/">Zur Startseite</a></p></body>').encode()

# ---------- Teilen: Vorschauseiten für soziale Medien ----------
# Die App nutzt Hash-Adressen (#/…), die Vorschau-Crawler nicht sehen. /v/<id>, /p/<id> und /e/<gnr> liefern
# Open-Graph-Angaben und leiten Menschen sofort zur App weiter.
_og_png = None
def og_png():
    global _og_png
    if _og_png is None:
        import base64
        try: _og_png = base64.b64decode(json.load(open(os.path.join(HERE, "seed.json"), encoding="utf-8")).get("og_png", ""))
        except Exception: _og_png = b""
    return _og_png

def _short(t, n):
    t = re.sub(r"\s+", " ", t or "").strip()
    return t if len(t) <= n else t[:n - 1].rsplit(" ", 1)[0] + " …"

def share_page(path):
    from html import escape as x
    c = db(); m = re.fullmatch(r"/(v|p|e)/(\d{1,9})", path); need(m, 404, "Nicht gefunden.")
    kind, ref = m.group(1), m.group(2)
    if kind == "v":
        r = c.execute("SELECT * FROM contributions WHERE id=? AND removed_at IS NULL", (int(ref),)).fetchone(); need(r, 404, "Beitrag nicht gefunden.")
        st = contribution_stats(c, [r])[r["id"]]; where = key_label(c, r["key"])
        if r["type"] == "com": title, desc = f"Kommentar zu {where}", r["text"]
        elif r["op"] == "repeal": title, desc = f"Streichen: {where}", "Vorschlag: ersatzlos streichen. " + (r["why"] or "")
        else:
            title = f"Besserer Wortlaut für {where}"
            desc = (amend_for(c, r) or ("Neuer Wortlaut: " + r["text"])) + " Begründung: " + (r["why"] or "")
        if st["total"]: desc = f"{round(st['share'] * 100)} % Zustimmung bei {st['total']} Stimmen. " + desc
        target = f"/#/g/{r['key']}"
    elif kind == "p":
        p = c.execute("SELECT * FROM packages WHERE id=? AND removed_at IS NULL", (int(ref),)).fetchone(); need(p, 404, "Paket nicht gefunden.")
        n = c.execute("SELECT COUNT(*) FROM package_items WHERE package_id=?", (p["id"],)).fetchone()[0]
        st = package_stats(c, p["id"])
        title = f"Reformpaket: {p['title']}"
        desc = f"{n} Vorschläge mit fertigem Gesetzesentwurf. " + (f"{round(st['share'] * 100)} % Zustimmung bei {st['total']} Stimmen. " if st["total"] else "") + p["summary"]
        target = f"/#/paket/{p['id']}"
    else:
        need(re.fullmatch(r"\d{8}", ref), 404, "Nicht gefunden.")
        l = c.execute("SELECT * FROM laws WHERE gnr=?", (ref,)).fetchone(); need(l, 404, "Nicht gefunden.")
        nc = c.execute("SELECT COUNT(*) FROM contributions WHERE key LIKE ? AND removed_at IS NULL", (ref + "/%",)).fetchone()[0]
        if is_draft(ref):
            d = c.execute("SELECT * FROM drafts WHERE gnr=?", (ref,)).fetchone()
            title = f"Entwurf {l['abk']}: {l['kurztitel']}"
            desc = (f"In Begutachtung bis {fmt_de(d['frist'])}. " if d and d["frist"] else "") + f"Absatz für Absatz kommentieren und Stellung nehmen. {nc} {'Beitrag' if nc == 1 else 'Beiträge'} bisher."
        else:
            title = l["kurztitel"]
            desc = f"{l['n_norms'] or ''} Normen, {l['n_changes'] or 0} Änderungen seit der Stammfassung. Absatz für Absatz kommentieren und verbessern. {nc} {'Beitrag' if nc == 1 else 'Beiträge'} bisher."
        target = f"/#/g/{ref}"
    title, desc = _short(title, 110), _short(desc, 280)
    url = PUBLIC_URL + path
    return (f'<!doctype html><html lang="de"><head><meta charset="utf-8"><title>{x(title)} · Offenes Recht</title>'
            f'<meta name="description" content="{x(desc)}"><link rel="canonical" href="{x(PUBLIC_URL + target)}">'
            f'<meta property="og:type" content="article"><meta property="og:site_name" content="Offenes Recht">'
            f'<meta property="og:title" content="{x(title)}"><meta property="og:description" content="{x(desc)}"><meta property="og:url" content="{x(url)}">'
            f'<meta property="og:image" content="{PUBLIC_URL}/og.png"><meta property="og:image:width" content="1200"><meta property="og:image:height" content="630">'
            f'<meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="{x(title)}"><meta name="twitter:description" content="{x(desc)}">'
            f'<meta http-equiv="refresh" content="0;url={x(target)}"></head><body><p><a href="{x(target)}">{x(title)}</a></p>'
            f'<script>location.replace({json.dumps(target)})</script></body></html>').encode()

# ---------- Schutz der Bewertungen ----------
# Ohne ID Austria lassen sich Mehrfachkonten nicht ausschließen. Die App speichert keine IP-Adressen; erkannt
# werden daher nur Muster in Konten und Stimmen. Auffälligkeiten gehen an das Gremium; ausgesetzte Stimmen
# zählen nicht, bleiben aber gespeichert und können wieder gezählt werden. Jede Entscheidung wird protokolliert.
def anomalies(c):
    import hashlib
    out = []
    users = {r["id"]: r for r in c.execute("SELECT id, name, created, rating_hold FROM users WHERE role='citizen' AND status='active'")}
    def fid(kind, ids): return hashlib.sha1((kind + ":" + ",".join(map(str, sorted(ids)))).encode()).hexdigest()[:12]
    def acc(ids): return [{"id": i, "name": users[i]["name"], "created": users[i]["created"], "held": bool(users[i]["rating_hold"])} for i in sorted(ids) if i in users]
    # 1. Viele neue Bürgerkonten in kurzer Zeit
    recent = sorted((u["created"], i) for i, u in users.items() if u["created"] > now() - 30 * 86400)
    j = 0
    for k in range(len(recent)):
        while recent[k][0] - recent[j][0] > 3600: j += 1
        win = [i for _, i in recent[j:k + 1]]
        if len(win) >= 8 and (k + 1 == len(recent) or recent[k + 1][0] - recent[j][0] > 3600):
            out.append({"id": fid("reg", win), "kind": "Registrierungswelle", "accounts": acc(win), "items": [],
                        "detail": f"{len(win)} Bürgerkonten innerhalb einer Stunde angelegt."})
    # 2. Stimmenwelle neuer Konten auf einen Beitrag (gleiche Konten über mehrere Beiträge werden zusammengefasst)
    bursts = {}
    for (cid,) in c.execute("SELECT cid FROM ratings GROUP BY cid HAVING COUNT(*) >= 10").fetchall():
        rs = c.execute("SELECT user_id, v, created FROM ratings WHERE cid=? ORDER BY created", (cid,)).fetchall()
        j = 0
        for k in range(len(rs)):
            while rs[k]["created"] - rs[j]["created"] > 3600: j += 1
            win = rs[j:k + 1]
            young = [r for r in win if r["user_id"] in users and r["created"] - users[r["user_id"]]["created"] < 3 * 86400]
            if len(win) >= 10 and len(young) >= 0.7 * len(win):
                b = bursts.setdefault(frozenset(r["user_id"] for r in young), {"items": [], "same": True, "n": 0})
                b["items"].append(cid); b["n"] = max(b["n"], len(win)); b["same"] = b["same"] and len({r["v"] for r in young}) == 1
                break
    for accs, b in bursts.items():
        out.append({"id": fid("burst", accs), "kind": "Stimmenwelle", "accounts": acc(accs), "items": b["items"],
                    "detail": f"Bis zu {b['n']} Stimmen innerhalb einer Stunde auf {len(b['items'])} {'Beitrag' if len(b['items']) == 1 else 'Beiträge'}, "
                              f"überwiegend von {len(accs)} Konten, die jünger als drei Tage sind" + (", alle gleich." if b["same"] else ".")})
    # 3. Konten, die fast nur eine Person unterstützen
    authors = {r["id"]: r["user_id"] for r in c.execute("SELECT id, user_id FROM contributions")}
    fans = {}
    for uid in users:
        rs = c.execute("SELECT cid, v FROM ratings WHERE user_id=?", (uid,)).fetchall()
        if len(rs) < 5: continue
        by = {}
        for r in rs: by.setdefault(authors.get(r["cid"]), []).append(r["v"])
        top, vs = max(by.items(), key=lambda kv: len(kv[1]))
        if top and len(vs) >= 0.9 * len(rs) and len(set(vs)) == 1:
            fans.setdefault((top, vs[0]), []).append(uid)
    for (author, v), ids in fans.items():
        if len(ids) >= 3:
            name = (c.execute("SELECT name FROM users WHERE id=?", (author,)).fetchone() or ["?"])[0]
            out.append({"id": fid(f"fan{author}{v}", ids), "kind": "Einseitige Unterstützung", "accounts": acc(ids), "items": [],
                        "detail": f"{len(ids)} Konten stimmen fast ausschließlich über Beiträge von „{name}“ ab, und zwar immer gleich ({ {'h': 'Ja', 't': 'Teilweise', 'n': 'Nein'}[v] })."})
    # 4. Gleichförmig abstimmende Gruppen
    votes = {}
    for r in c.execute("SELECT user_id, cid, v FROM ratings"): votes.setdefault(r["user_id"], {})[r["cid"]] = r["v"]
    ids = [u for u in votes if u in users and len(votes[u]) >= 5]
    parent = {u: u for u in ids}
    def find(a):
        while parent[a] != a: parent[a] = parent[parent[a]]; a = parent[a]
        return a
    for a in range(len(ids)):
        for b in range(a + 1, len(ids)):
            va, vb = votes[ids[a]], votes[ids[b]]
            common = set(va) & set(vb)
            if len(common) >= 5 and all(va[x] == vb[x] for x in common) and len(common) >= 0.8 * min(len(va), len(vb)):
                parent[find(ids[a])] = find(ids[b])
    groups = {}
    for u in ids: groups.setdefault(find(u), []).append(u)
    for g in groups.values():
        if len(g) >= 3:
            out.append({"id": fid("bloc", g), "kind": "Gleichförmige Gruppe", "accounts": acc(g), "items": [],
                        "detail": f"{len(g)} Konten haben bei mindestens fünf gemeinsamen Beiträgen immer gleich abgestimmt."})
    reviewed = {r["fid"]: r for r in c.execute("SELECT * FROM anomaly_reviews")}
    for a in out:
        r = reviewed.get(a["id"])
        a["review"] = {"decision": r["decision"], "at": r["at"], "note": r["note"]} if r else None
    return out

def r_g_anomalies(h):
    require_gremium(h); c = db()
    held = c.execute("SELECT COUNT(*) FROM users WHERE rating_hold=1").fetchone()[0]
    return {"findings": anomalies(c), "held_accounts": held}

def r_g_hold(h):
    """Stimmen von Konten aussetzen oder wieder zählen; mit Begründung, protokolliert."""
    g = require_gremium(h); d = h.body(); c = db()
    ids = [int(x) for x in (d.get("user_ids") or [])][:500]; on = bool(d.get("hold")); note = (d.get("note") or "").strip()[:500]
    fid_ = (d.get("finding") or "")[:20]
    need(ids or fid_, 400, "Keine Konten angegeben.")
    need(len(note) >= 10, 400, "Bitte die Entscheidung kurz begründen; sie wird protokolliert.")
    if ids:
        q = ",".join("?" * len(ids))
        need(g["id"] not in ids, 403, "Über das eigene Konto entscheidet ein anderer Admin.")
        c.execute(f"UPDATE users SET rating_hold=? WHERE id IN ({q}) AND role='citizen'", [1 if on else 0] + ids)
        n = c.execute(f"SELECT COUNT(*) FROM ratings WHERE user_id IN ({q})", ids).fetchone()[0]
        log(g["id"], "moderation:" + ("hold" if on else "unhold"), None,
            f"Stimmen von {len(ids)} Konten {'ausgesetzt' if on else 'wieder gezählt'} ({n} Bewertungen) · {note}")
    if fid_:
        c.execute("INSERT OR REPLACE INTO anomaly_reviews VALUES(?,?,?,?,?)", (fid_, "held" if (ids and on) else "ok", g["id"], now(), note))
        if not ids: log(g["id"], "moderation:anomaly-ok", None, f"Auffälligkeit {fid_} als unbedenklich eingestuft · {note}")
    c.commit(); return {"ok": True}

# ---------- Mein Konto: Aktivitäten, Profil, Datenexport ----------
def r_activity(h):
    """Alles, was ein Konto auf der Plattform getan hat, und was sich daran seit dem letzten Besuch geändert hat."""
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    c = db(); users = all_users(c); uid = u["id"]
    own = c.execute("SELECT * FROM contributions WHERE user_id=? ORDER BY id DESC", (uid,)).fetchall()
    # Statistik je Stelle braucht die Konkurrenz an derselben Stelle (Paarvergleich)
    keys = list({r["key"] for r in own})
    rows = []
    for i in range(0, len(keys), 400):
        q = ",".join("?" * len(keys[i:i + 400]))
        rows += c.execute(f"SELECT * FROM contributions WHERE key IN ({q})", keys[i:i + 400]).fetchall()
    st = contribution_stats(c, rows) if rows else {}
    mine = serialize(own, {r["id"]: st.get(r["id"]) or contribution_stats(c, [r])[r["id"]] for r in own}, users)
    for m in mine:   # konkurrierende Vorschläge anderer an derselben Stelle
        m["rivals"] = sum(1 for r in rows if r["key"] == m["key"] and r["type"] == "prop" and r["user_id"] != uid and not r["removed_at"])
    pk = c.execute("SELECT * FROM packages WHERE user_id=? ORDER BY updated DESC", (uid,)).fetchall()
    packages = [package_view(c, p, users) for p in pk]
    rated = c.execute("""SELECT r.v, r.created rated_at, c.* FROM ratings r JOIN contributions c ON c.id=r.cid
                         WHERE r.user_id=? ORDER BY r.created DESC LIMIT 300""", (uid,)).fetchall()
    rst = contribution_stats(c, rated) if rated else {}
    ratings = [{"v": r["v"], "at": r["rated_at"], "c": serialize([r], {r["id"]: rst[r["id"]]}, users)[0]} for r in rated]
    prat = [{"v": r["v"], "at": r["created"], "package": package_view(c, p, users)}
            for r in c.execute("SELECT * FROM package_ratings WHERE user_id=? ORDER BY created DESC", (uid,)).fetchall()
            for p in [c.execute("SELECT * FROM packages WHERE id=?", (r["package_id"],)).fetchone()] if p]
    since = u["last_seen"] or u["created"]
    news, _ = digest_for(c, u, since)
    own_news = []
    nr = c.execute("""SELECT COUNT(*) FROM ratings r JOIN contributions c ON c.id=r.cid WHERE c.user_id=? AND r.created>?
                      AND r.user_id NOT IN (SELECT id FROM users WHERE rating_hold=1)""", (uid, since)).fetchone()[0]
    if nr: own_news.append(f"{nr} {'neue Bewertung' if nr == 1 else 'neue Bewertungen'} Ihrer Beiträge.")
    npr = c.execute("""SELECT COUNT(*) FROM package_ratings r JOIN packages p ON p.id=r.package_id WHERE p.user_id=? AND r.created>?
                       AND r.user_id NOT IN (SELECT id FROM users WHERE rating_hold=1)""", (uid, since)).fetchone()[0]
    if npr: own_news.append(f"{npr} {'neue Bewertung' if npr == 1 else 'neue Bewertungen'} Ihrer Reformpakete.")
    riv = c.execute("""SELECT COUNT(*) FROM contributions o WHERE o.type='prop' AND o.user_id!=? AND o.created>? AND o.removed_at IS NULL
                       AND o.key IN (SELECT key FROM contributions WHERE user_id=? AND type='prop')""", (uid, since, uid)).fetchone()[0]
    if riv: own_news.append(f"{riv} {'neuer konkurrierender Vorschlag' if riv == 1 else 'neue konkurrierende Vorschläge'} an Stellen, zu denen Sie etwas vorgeschlagen haben.")
    rem = c.execute("SELECT COUNT(*) FROM contributions WHERE user_id=? AND removed_at>?", (uid, since)).fetchone()[0]
    if rem: own_news.append(f"{rem} {'Beitrag wurde' if rem == 1 else 'Beiträge wurden'} von der Moderation entfernt (siehe Beiträge, Filter „Entfernt“).")
    reports = c.execute("SELECT COUNT(*) FROM reports WHERE user_id=?", (uid,)).fetchone()[0]
    props = [m for m in mine if m["type"] == "prop" and not m.get("removed")]
    voted = [m for m in props if m["stats"]["total"]]
    stats = {"contributions": len(mine), "comments": sum(1 for m in mine if m["type"] == "com"), "proposals": len(props),
             "repeals": sum(1 for m in props if m["op"] == "repeal"), "removed": sum(1 for m in mine if m.get("removed")),
             "packages": len(packages), "ratings": len(ratings) + len(prat), "follows": c.execute("SELECT COUNT(*) FROM follows WHERE user_id=?", (uid,)).fetchone()[0],
             "votes_received": sum(m["stats"]["total"] for m in mine if not m.get("removed")),
             "approval_avg": round(sum(m["stats"]["share"] for m in voted) / len(voted), 4) if voted else None,
             "consensus": sum(1 for m in props if m["stats"]["status"] == "Breite Zustimmung"),
             "laws": len({m["key"].split("/")[0] for m in mine}), "reports": reports,
             "rating_values": {v: sum(1 for r in ratings if r["v"] == v) for v in "htn"}}
    laws = {}
    for m in mine:
        g = m["key"].split("/")[0]; laws.setdefault(g, 0); laws[g] += 1
    top_laws = [{"gnr": g, "name": (c.execute("SELECT abk, kurztitel FROM laws WHERE gnr=?", (g,)).fetchone() or {"abk": g, "kurztitel": g})["kurztitel"], "n": n}
                for g, n in sorted(laws.items(), key=lambda x: -x[1])[:8]]
    first = min([u["created"]] + [m["created"] for m in mine])
    return {"stats": stats, "contributions": mine, "packages": packages, "ratings": ratings, "package_ratings": prat,
            "news": [{"title": t, "url": url.replace(PUBLIC_URL, ""), "lines": l} for t, url, l in news], "own_news": own_news,
            "since": since, "member_since": u["created"], "first_activity": first, "top_laws": top_laws}

def r_seen(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    db().execute("UPDATE users SET last_seen=? WHERE id=?", (now(), u["id"])); db().commit(); return {"ok": True}

def r_rename(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    need(u["role"] != "bot", 403, "Den Namen eines Bots ändert der Admin, weil er Teil der Zulassung ist.")
    name = re.sub(r"\s+", " ", (h.body().get("name") or "")).strip()
    need(2 <= len(name) <= 80, 400, "Name: 2 bis 80 Zeichen.")
    if name == u["name"]: return {"ok": True}
    db().execute("UPDATE users SET name=? WHERE id=?", (name, u["id"]))
    log(u["id"], "account:rename", u["id"], f"{u['name']} → {name}"); db().commit()
    return {"ok": True}

def r_export(h):
    """Auskunft nach Art. 15 DSGVO: alle zum Konto gespeicherten Daten als JSON (ohne Passwort-Hash und Schlüssel)."""
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    c = db(); uid = u["id"]
    rows = lambda sql: [dict(r) for r in c.execute(sql, (uid,)).fetchall()]
    acc = {k: u[k] for k in u.keys() if k not in ("pw_hash", "api_key_hash", "api_key_once")}
    data = {"exportiert": iso(now()), "hinweis": "Alle Daten, die Offenes Recht zu Ihrem Konto speichert. Zeiten in Sekunden seit 1.1.1970 (UTC).",
            "konto": acc, "beitraege": rows("SELECT * FROM contributions WHERE user_id=?"),
            "bewertungen": rows("SELECT cid, v, created FROM ratings WHERE user_id=?"),
            "paarvergleiche": rows("SELECT a, b, winner, created FROM pairwise WHERE user_id=?"),
            "pakete": rows("SELECT * FROM packages WHERE user_id=?"),
            "paket_inhalte": rows("SELECT i.* FROM package_items i JOIN packages p ON p.id=i.package_id WHERE p.user_id=?"),
            "paket_bewertungen": rows("SELECT package_id, v, created FROM package_ratings WHERE user_id=?"),
            "gefolgt": rows("SELECT kind, ref, created FROM follows WHERE user_id=?"),
            "meldungen": rows("SELECT cid, reason, note, created, status FROM reports WHERE user_id=?"),
            "protokoll": rows("SELECT action, target, note, created FROM audit WHERE actor=? OR (target=? AND action LIKE 'gremium:%')".replace("target=?", "target=" + str(uid)))}
    return data

# ---------- Suche nach Änderungsgesetzen (Sammelgesetze) und Erwähnungen ----------
# Viele Gesetze heißen nur im Bundesgesetzblatt so (z. B. „Nachhaltigkeitsberichtsgesetz“, BGBl. I Nr. 6/2026):
# Es sind Sammelnovellen, die bestehende Gesetze ändern und eventuell neue erlassen. Im konsolidierten Recht gibt es
# sie nicht als eigene Rechtsvorschrift. Diese Suche findet sie im BGBl und zeigt, welche Rechtsvorschriften sie betreffen.
_acts_cache = {}
_BGBL_Q = re.compile(r"(?:BGBl\.?\s*)?(I{1,3})?\s*(?:Nr\.?\s*)?(\d{1,4})\s*/\s*(\d{4})", re.I)

def _laws_by_bgbl(c, bgbl):
    m = re.search(r"Nr\.\s*(\d+)/(\d{4})", bgbl); teil = re.search(r"BGBl\.\s*(I{1,3})\s", bgbl)
    if not m: return []
    pat = re.compile(r"BGBl\.\s*" + (re.escape(teil.group(1)) + r"\s*" if teil else "") + r"Nr\.\s*" + m.group(1) + "/" + m.group(2) + r"(?!\d)")
    like = f"%Nr. {m.group(1)}/{m.group(2)}%"
    out = []
    for r in c.execute("""SELECT gnr, kurztitel, abk, typ, aenderung, titel FROM laws WHERE tgroup!='me' AND (aenderung LIKE ? OR titel LIKE ?)""", (like, like)):
        stf = re.search(r"StF:\s*([^·(]+)", r["titel"] or "")
        new = bool(stf and pat.search(stf.group(1)))
        if new or pat.search(r["aenderung"] or ""):
            out.append({"gnr": r["gnr"], "name": r["kurztitel"], "abk": r["abk"], "new": new})
    return sorted(out, key=lambda x: (not x["new"], x["name"]))

def search_acts(q):
    q = re.sub(r"\s+", " ", (q or "")).strip()
    if len(q) < 4: return {"acts": [], "mentions": []}
    hit = _acts_cache.get(q.lower())
    if hit and time.time() - hit[0] < 3600: return hit[1]
    c = db(); acts = []
    m = _BGBL_Q.fullmatch(q)
    if m and ("/" in q):
        bg = f"BGBl. {m.group(1).upper() if m.group(1) else 'I'} Nr. {int(m.group(2))}/{m.group(3)}"
        acts.append({"title": bg, "short": None, "bgbl": bg, "date": None, "laws": _laws_by_bgbl(c, bg)})
    else:
        try:
            _, docs = ris_search({"Applikation": "BgblAuth", "Titel": q, "DokumenteProSeite": "Ten"})
        except Exception: docs = []
        for d in docs[:8]:
            try:
                b = d["Data"]["Metadaten"]["Bundesrecht"]; a = b.get("BgblAuth") or {}
                bg = a.get("Bgblnummer")
                if not bg: continue
                acts.append({"title": b.get("Titel") or "", "short": b.get("Kurztitel"), "bgbl": bg, "date": a.get("Ausgabedatum"),
                             "type": a.get("Typ"), "laws": _laws_by_bgbl(c, bg)})
            except Exception: continue
    mentions = []
    if not m:
        try:
            _, docs = ris_search({"Suchworte": f'"{q}"', "DokumenteProSeite": "Twenty"})
            seen = set()
            for d in docs:
                try: x = _meta(d)
                except Exception: continue
                if x["gnr"] in seen: continue
                seen.add(x["gnr"]); mentions.append({"gnr": x["gnr"], "name": x["kurztitel"], "abk": x["abk"]})
        except Exception: pass
    known = {l["gnr"] for a in acts for l in a["laws"]}
    res = {"acts": acts, "mentions": [x for x in mentions if x["gnr"] not in known][:12]}
    _acts_cache[q.lower()] = (time.time(), res)
    return res

def r_acts(h): return search_acts(h.query.get("q", ""))

# ---------- Statistik (nur Gremium) ----------
# Aufrufe werden anonym gezählt: nur Tageszahlen je Kennzahl, keine IP-Adressen, keine Cookies, keine Kennungen.
# Ein „Besuch“ ist die erste Seite in einem Browser-Tab (sessionStorage im Browser, nichts davon wird übertragen
# außer dem Hinweis „neu“). Alle übrigen Zahlen kommen rückwirkend aus der Datenbank.
try:
    from zoneinfo import ZoneInfo
    _TZ = ZoneInfo("Europe/Vienna")
except Exception:
    _TZ = None
def _today(ts=None):
    d = datetime.datetime.fromtimestamp(ts if ts is not None else time.time(), _TZ) if _TZ else datetime.datetime.fromtimestamp(ts or time.time())
    return d.date()

HIT_PAGES = {"widerspruch", "recht", "begutachtung", "stellungnehmer", "debatte", "home", "law", "draft", "paket", "zahlen", "projekt", "api", "moderation", "konto", "impressum", "datenschutz", "statistik", "other"}
def bump(metric, n=1):
    try:
        c = db()
        c.execute("INSERT INTO stats_daily(day,metric,n) VALUES(?,?,?) ON CONFLICT(day,metric) DO UPDATE SET n=n+excluded.n",
                  (_today().isoformat(), metric[:60], n))
        c.commit()
    except Exception as e:
        sys.stderr.write("Statistik: %r\n" % e)

def r_hit(h):
    d = h.body(); p = d.get("p") if d.get("p") in HIT_PAGES else "other"
    bump("views"); bump("views:" + p)
    if d.get("new"): bump("visits")
    g = str(d.get("g") or "")
    if re.fullmatch(r"\d{8}", g): bump("law:" + g)
    return {"ok": True}

def _ts_start(day):
    dt = datetime.datetime.combine(day, datetime.time.min)
    return int(dt.replace(tzinfo=_TZ).timestamp()) if _TZ else int(time.mktime(dt.timetuple()))

def r_g_stats(h):
    require_gremium(h); c = db()
    today = _today()
    periods = {"heute": today, "7": today - datetime.timedelta(days=6), "30": today - datetime.timedelta(days=29),
               "365": today - datetime.timedelta(days=364), "gesamt": datetime.date(2000, 1, 1)}
    def counts(since_day):
        t = _ts_start(since_day); d = since_day.isoformat()
        one = lambda q, *a: c.execute(q, a).fetchone()[0]
        daily = {r["metric"]: r["n"] for r in c.execute("SELECT metric, SUM(n) n FROM stats_daily WHERE day>=? GROUP BY metric", (d,))}
        roles = {r["role"]: r["n"] for r in c.execute("SELECT role, COUNT(*) n FROM users WHERE created>=? AND role!='deleted' GROUP BY role", (t,))}
        contrib = c.execute("""SELECT SUM(type='com') com, SUM(type='prop' AND COALESCE(op,'')!='repeal') prop, SUM(op='repeal') rep,
                               SUM(via='api') api, COUNT(*) n FROM contributions WHERE created>=?""", (t,)).fetchone()
        active = one("""SELECT COUNT(DISTINCT u) FROM (SELECT user_id u FROM contributions WHERE created>=? UNION SELECT user_id FROM ratings WHERE created>=?
                        UNION SELECT user_id FROM pairwise WHERE created>=? UNION SELECT user_id FROM package_ratings WHERE created>=?)""", t, t, t, t)
        return {"visits": daily.get("visits", 0), "views": daily.get("views", 0), "api": daily.get("api", 0), "mcp": daily.get("mcp", 0),
                "share": daily.get("share", 0), "rss": daily.get("rss", 0),
                "accounts": sum(roles.values()), "citizens": roles.get("citizen", 0), "orgs": roles.get("org", 0), "bots": roles.get("bot", 0),
                "active": active, "contributions": contrib["n"] or 0, "comments": contrib["com"] or 0, "proposals": contrib["prop"] or 0,
                "repeals": contrib["rep"] or 0, "via_api": contrib["api"] or 0,
                "ratings": one("SELECT COUNT(*) FROM ratings WHERE created>=?", t) + one("SELECT COUNT(*) FROM package_ratings WHERE created>=?", t),
                "pairs": one("SELECT COUNT(*) FROM pairwise WHERE created>=?", t),
                "packages": one("SELECT COUNT(*) FROM packages WHERE created>=?", t),
                "reports": one("SELECT COUNT(*) FROM reports WHERE created>=?", t),
                "follows": one("SELECT COUNT(*) FROM follows WHERE created>=?", t),
                "pages": {k.split(":", 1)[1]: v for k, v in daily.items() if k.startswith("views:")}}
    def series(days):
        out = []
        for i in range(days - 1, -1, -1):
            day = today - datetime.timedelta(days=i); t0, t1 = _ts_start(day), _ts_start(day + datetime.timedelta(days=1))
            m = {r["metric"]: r["n"] for r in c.execute("SELECT metric, n FROM stats_daily WHERE day=? AND metric IN ('visits','views')", (day.isoformat(),))}
            out.append({"d": day.isoformat(), "visits": m.get("visits", 0), "views": m.get("views", 0),
                        "contributions": c.execute("SELECT COUNT(*) FROM contributions WHERE created>=? AND created<?", (t0, t1)).fetchone()[0],
                        "ratings": c.execute("SELECT COUNT(*) FROM ratings WHERE created>=? AND created<?", (t0, t1)).fetchone()[0],
                        "accounts": c.execute("SELECT COUNT(*) FROM users WHERE created>=? AND created<? AND role!='deleted'", (t0, t1)).fetchone()[0]})
        return out
    def months(n):
        out = []; y, m = today.year, today.month
        keys = []
        for _ in range(n):
            keys.append((y, m)); m -= 1
            if m == 0: y, m = y - 1, 12
        for y, m in reversed(keys):
            a = datetime.date(y, m, 1); b = datetime.date(y + (m == 12), m % 12 + 1, 1)
            t0, t1 = _ts_start(a), _ts_start(b)
            v = {r["metric"]: r["n"] for r in c.execute("SELECT metric, SUM(n) n FROM stats_daily WHERE day>=? AND day<? AND metric IN ('visits','views') GROUP BY metric", (a.isoformat(), b.isoformat()))}
            out.append({"d": f"{y}-{m:02d}", "visits": v.get("visits", 0), "views": v.get("views", 0),
                        "contributions": c.execute("SELECT COUNT(*) FROM contributions WHERE created>=? AND created<?", (t0, t1)).fetchone()[0],
                        "ratings": c.execute("SELECT COUNT(*) FROM ratings WHERE created>=? AND created<?", (t0, t1)).fetchone()[0],
                        "accounts": c.execute("SELECT COUNT(*) FROM users WHERE created>=? AND created<? AND role!='deleted'", (t0, t1)).fetchone()[0]})
        return out
    d30 = periods["30"].isoformat(); t30 = _ts_start(periods["30"])
    viewed = [{"gnr": r["metric"][4:], "n": r["n"]} for r in c.execute(
        "SELECT metric, SUM(n) n FROM stats_daily WHERE day>=? AND metric LIKE 'law:%' GROUP BY metric ORDER BY n DESC LIMIT 15", (d30,))]
    active_laws = [{"gnr": r["g"], "n": r["n"]} for r in c.execute(
        "SELECT substr(key,1,8) g, COUNT(*) n FROM contributions WHERE created>=? GROUP BY g ORDER BY n DESC LIMIT 15", (t30,))]
    for lst in (viewed, active_laws):
        for x in lst:
            l = c.execute("SELECT kurztitel, abk, tgroup FROM laws WHERE gnr=?", (x["gnr"],)).fetchone()
            x["name"] = (l["abk"] or l["kurztitel"]) if l else x["gnr"]; x["draft"] = bool(l and l["tgroup"] == "me")
    totals = {"accounts": {r["role"]: r["n"] for r in c.execute("SELECT role, COUNT(*) n FROM users WHERE role!='deleted' GROUP BY role")},
              "contributions": c.execute("SELECT COUNT(*) FROM contributions WHERE removed_at IS NULL").fetchone()[0],
              "removed": c.execute("SELECT COUNT(*) FROM contributions WHERE removed_at IS NOT NULL").fetchone()[0],
              "ratings": c.execute("SELECT COUNT(*) FROM ratings").fetchone()[0],
              "packages": c.execute("SELECT COUNT(*) FROM packages WHERE removed_at IS NULL").fetchone()[0],
              "follows": c.execute("SELECT COUNT(*) FROM follows").fetchone()[0],
              "first_count": (c.execute("SELECT MIN(day) FROM stats_daily").fetchone() or [None])[0]}
    return {"periods": {k: counts(v) for k, v in periods.items()}, "daily": series(30), "monthly": months(12),
            "viewed_laws": viewed, "active_laws": active_laws, "totals": totals, "today": today.isoformat()}

# ---------- Reformpakete ----------
PKG_MAX = 100
def _pkg_items(c, pid):
    return c.execute("""SELECT c.* FROM package_items i JOIN contributions c ON c.id=i.cid WHERE i.package_id=? ORDER BY i.pos""", (pid,)).fetchall()

def _check_items(c, ids):
    need(isinstance(ids, list) and 1 <= len(ids) <= PKG_MAX, 400, f"Ein Paket enthält 1 bis {PKG_MAX} Vorschläge.")
    ids = list(dict.fromkeys(int(x) for x in ids))
    q = ",".join("?" * len(ids))
    rows = {r["id"]: r for r in c.execute(f"SELECT * FROM contributions WHERE id IN ({q})", ids)}
    for i in ids:
        r = rows.get(i)
        need(r and r["type"] == "prop" and not r["removed_at"], 400, f"Beitrag {i} ist kein verfügbarer Änderungsvorschlag.")
        need(not is_draft(r["key"][:8]), 400, "Vorschläge zu Begutachtungsentwürfen gehören in die Stellungnahme, nicht in ein Reformpaket.")
    keys = [rows[i]["key"] for i in ids]
    for a in range(len(keys)):
        for b in range(a + 1, len(keys)):
            ka, kb = keys[a], keys[b]; pa, pb = ka.split("/"), kb.split("/")
            same_law = pa[0] == pb[0]
            clash = ka == kb or (same_law and "gesetz" in (pa[1], pb[1])) or \
                    (same_law and pa[1] == pb[1] and "ganz" in (pa[2], pb[2]))
            need(not clash, 400, f"Zwei Vorschläge betreffen dieselbe Stelle ({key_label(c, ka)}" + ("" if ka == kb else f" und {key_label(c, kb)}")
                 + "). Ein Paket braucht pro Stelle genau einen Vorschlag.")
    return ids

def package_stats(c, pid):
    agg = {"h": 0, "t": 0, "n": 0}
    for r in c.execute("SELECT v, COUNT(*) n FROM package_ratings WHERE package_id=? AND user_id NOT IN (SELECT id FROM users WHERE rating_hold=1) GROUP BY v", (pid,)): agg[r["v"]] = r["n"]
    tot = sum(agg.values()); pos = agg["h"] + .5 * agg["t"]; lo, hi = wilson(pos, tot)
    status = "Neu" if tot < 10 else "Breite Zustimmung" if lo >= .55 else "Überwiegend abgelehnt" if hi < .45 else "Offen"
    return {**agg, "total": tot, "share": round(pos / tot, 4) if tot else 0, "lower": round(lo, 4), "upper": round(hi, 4), "status": status, "score": round(lo, 4)}

def package_view(c, p, users, full=False):
    items = _pkg_items(c, p["id"])
    live = [r for r in items if not r["removed_at"]]
    gnrs = {r["key"].split("/")[0] for r in live}
    laws = sorted(x["abk"] or x["kurztitel"] for x in (c.execute("SELECT abk, kurztitel FROM laws WHERE gnr=?", (g,)).fetchone() for g in gnrs) if x)
    out = {"id": p["id"], "title": p["title"], "summary": p["summary"], "author": users.get(p["user_id"]), "created": p["created"],
           "updated": p["updated"], "n": len(live), "n_repeal": sum(1 for r in live if r["op"] == "repeal"),
           "laws": [x for x in laws if x], "stats": package_stats(c, p["id"])}
    if p["removed_at"]:
        out.update({"title": "", "summary": "", "author": None, "n": 0, "laws": [],
                    "removed": {"at": p["removed_at"], "reason": REMOVE_REASONS.get(p["removed_reason"], p["removed_reason"]), "note": p["removed_note"]}})
        return out
    if full:
        st = contribution_stats(c, items)
        out["items"] = serialize(items, st, users)
        out["draft"] = draft_bill(c, live, title=p["title"])
        out["avg_item_share"] = round(sum(st[r["id"]]["share"] for r in live) / len(live), 4) if live else 0
    return out

def r_packages(h):
    c = db(); users = all_users(c)
    rows = c.execute("SELECT * FROM packages WHERE removed_at IS NULL ORDER BY updated DESC").fetchall()
    u = h.session_user()
    return {"packages": [package_view(c, p, users) for p in rows],
            "mine": {str(r["package_id"]): r["v"] for r in c.execute("SELECT package_id, v FROM package_ratings WHERE user_id=?", (u["id"],))} if u else {}}

def r_package(h):
    c = db(); pid = int(h.query.get("id") or 0)
    p = c.execute("SELECT * FROM packages WHERE id=?", (pid,)).fetchone(); need(p, 404, "Paket nicht gefunden.")
    return package_view(c, p, all_users(c), full=True)

def _pkg_text(d):
    title = (d.get("title") or "").strip(); summary = (d.get("summary") or "").strip()
    need(5 <= len(title) <= 140, 400, "Titel: 5 bis 140 Zeichen.")
    need(20 <= len(summary) <= 4000, 400, "Bitte das Paket in mindestens einem Satz beschreiben (20 bis 4.000 Zeichen).")
    return title, summary

def create_package(u, d, via="web"):
    need(u["status"] == "active", 403, "Ihr Konto ist nicht aktiv.")
    c = db(); title, summary = _pkg_text(d); ids = _check_items(c, d.get("items") or [])
    need(c.execute("SELECT COUNT(*) FROM packages WHERE user_id=? AND created>?", (u["id"], now() - 86400)).fetchone()[0] < 20, 429,
         "Höchstens 20 neue Pakete pro Tag.")
    cur = c.execute("INSERT INTO packages(title,summary,user_id,created,updated) VALUES(?,?,?,?,?)", (title, summary, u["id"], now(), now()))
    pid = cur.lastrowid
    c.executemany("INSERT INTO package_items VALUES(?,?,?)", [(pid, i, n) for n, i in enumerate(ids)])
    log(u["id"], "package-create" + (":api" if via == "api" else ""), pid, title[:120]); c.commit()
    return pid

def r_package_create(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden, um ein Paket zu schnüren.")
    return {"id": create_package(u, h.body())}

def r_package_update(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    d = h.body(); c = db(); pid = int(d.get("id") or 0)
    p = c.execute("SELECT * FROM packages WHERE id=? AND removed_at IS NULL", (pid,)).fetchone(); need(p, 404, "Paket nicht gefunden.")
    need(p["user_id"] == u["id"], 403, "Nur wer das Paket geschnürt hat, kann es ändern.")
    if d.get("delete"):
        c.execute("DELETE FROM package_items WHERE package_id=?", (pid,)); c.execute("DELETE FROM package_ratings WHERE package_id=?", (pid,))
        c.execute("DELETE FROM packages WHERE id=?", (pid,)); log(u["id"], "package-delete", pid); c.commit(); return {"ok": True}
    title, summary = _pkg_text({"title": d.get("title", p["title"]), "summary": d.get("summary", p["summary"])})
    if "items" in d:
        ids = _check_items(c, d["items"])
        old = [r["cid"] for r in c.execute("SELECT cid FROM package_items WHERE package_id=? ORDER BY pos", (pid,))]
        if ids != old:
            c.execute("DELETE FROM package_items WHERE package_id=?", (pid,))
            c.executemany("INSERT INTO package_items VALUES(?,?,?)", [(pid, i, n) for n, i in enumerate(ids)])
            if set(ids) != set(old):   # Inhalt geändert: bisherige Bewertungen gelten nicht mehr
                c.execute("DELETE FROM package_ratings WHERE package_id=?", (pid,))
    c.execute("UPDATE packages SET title=?, summary=?, updated=? WHERE id=?", (title, summary, now(), pid)); c.commit()
    return {"ok": True}

def r_package_add(h):
    """Einen Vorschlag zu einem eigenen Paket hinzufügen (Bewertungen des Pakets werden dabei zurückgesetzt)."""
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    d = h.body(); c = db(); pid = int(d.get("id") or 0); cid = int(d.get("cid") or 0)
    p = c.execute("SELECT * FROM packages WHERE id=? AND removed_at IS NULL", (pid,)).fetchone(); need(p, 404, "Paket nicht gefunden.")
    need(p["user_id"] == u["id"], 403, "Nur wer das Paket geschnürt hat, kann es ändern.")
    old = [r["cid"] for r in c.execute("SELECT cid FROM package_items WHERE package_id=? ORDER BY pos", (pid,))]
    need(cid not in old, 409, "Der Vorschlag ist bereits in diesem Paket.")
    ids = _check_items(c, old + [cid])
    c.execute("INSERT INTO package_items VALUES(?,?,?)", (pid, cid, len(ids) - 1))
    c.execute("DELETE FROM package_ratings WHERE package_id=?", (pid,))
    c.execute("UPDATE packages SET updated=? WHERE id=?", (now(), pid)); c.commit()
    return {"ok": True}

def r_package_rate(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden, um zu bewerten.")
    need(u["role"] == "citizen" and u["status"] == "active", 403, "Bewerten dürfen nur Bürgerinnen und Bürger.")
    d = h.body(); c = db(); pid = int(d.get("id") or 0); v = d.get("v")
    p = c.execute("SELECT user_id FROM packages WHERE id=? AND removed_at IS NULL", (pid,)).fetchone(); need(p, 404, "Paket nicht gefunden.")
    need(p["user_id"] != u["id"], 403, "Eigene Pakete sind nicht bewertbar.")
    if v is None: c.execute("DELETE FROM package_ratings WHERE user_id=? AND package_id=?", (u["id"], pid))
    else:
        need(v in RATE_VALUES, 400, "Ungültige Bewertung.")
        c.execute("INSERT OR REPLACE INTO package_ratings VALUES(?,?,?,?)", (u["id"], pid, v, now()))
    c.commit(); return {"ok": True}

def r_draft(h):
    """Entwurf als Text für einen einzelnen Vorschlag (?cid=) oder ein Paket (?package=)."""
    c = db()
    if h.query.get("package"):
        p = c.execute("SELECT * FROM packages WHERE id=? AND removed_at IS NULL", (int(h.query["package"]),)).fetchone(); need(p, 404, "Paket nicht gefunden.")
        rows = [r for r in _pkg_items(c, p["id"]) if not r["removed_at"]]; title = p["title"]
    else:
        r = c.execute("SELECT * FROM contributions WHERE id=? AND type='prop' AND removed_at IS NULL", (int(h.query.get("cid") or 0),)).fetchone()
        need(r, 404, "Vorschlag nicht gefunden."); rows = [r]; title = None
    return {"text": draft_bill(c, rows, title=title)}

ROUTES = {
    ("GET", "/api/catalog"): r_catalog, ("GET", "/api/sachgebiete"): r_sachgebiete,
    ("GET", "/api/law"): r_law, ("GET", "/api/norm"): r_norm,
    ("GET", "/api/me"): r_me, ("GET", "/api/state"): r_state, ("GET", "/api/proposals"): r_proposals, ("GET", "/api/bots"): r_bots,
    ("POST", "/api/register"): r_register, ("POST", "/api/login"): r_login, ("POST", "/api/logout"): r_logout,
    ("POST", "/api/ack-key"): r_ack_key,
    ("POST", "/api/reset-request"): r_reset_request, ("POST", "/api/reset"): r_reset,
    ("GET", "/api/statements"): r_statements, ("GET", "/api/conflicts"): r_conflicts, ("GET", "/api/debates"): r_debates, ("GET", "/api/stakeholders"): r_stakeholders, ("GET", "/api/stakeholder"): r_stakeholder,
    ("POST", "/api/stakeholder/claim"): r_claim, ("POST", "/api/gremium/claim"): r_g_claim,
    ("POST", "/api/verify-email"): r_verify_email, ("POST", "/api/verify-resend"): r_verify_resend,
    ("POST", "/api/account/password"): r_change_pw, ("POST", "/api/account/delete"): r_delete_account,
    ("POST", "/api/contributions"): r_contribute, ("POST", "/api/ratings"): r_rate, ("POST", "/api/pairwise"): r_pair,
    ("GET", "/api/gremium/pending"): r_g_pending, ("POST", "/api/gremium/decide"): r_g_decide, ("POST", "/api/gremium/limit"): r_g_limit, ("POST", "/api/gremium/profile"): r_g_profile, ("POST", "/api/gremium/moderate"): r_g_moderate,
    ("POST", "/api/report"): r_report, ("GET", "/api/moderation"): r_moderation_log, ("POST", "/api/account/renew-key"): r_renew_key,
    ("GET", "/api/packages"): r_packages, ("GET", "/api/package"): r_package, ("POST", "/api/packages"): r_package_create,
    ("POST", "/api/package/update"): r_package_update, ("POST", "/api/package/add"): r_package_add, ("POST", "/api/package/rate"): r_package_rate,
    ("GET", "/api/draft"): r_draft, ("GET", "/api/drafts"): r_drafts,
    ("GET", "/api/gremium/anomalies"): r_g_anomalies, ("POST", "/api/gremium/hold"): r_g_hold,
    ("GET", "/api/acts"): r_acts, ("POST", "/api/hit"): r_hit, ("GET", "/api/gremium/stats"): r_g_stats,
    ("GET", "/api/account/activity"): r_activity, ("GET", "/api/debate"): r_debate, ("POST", "/api/argrate"): r_argrate, ("POST", "/api/annotate"): r_annotate, ("POST", "/api/account/seen"): r_seen,
    ("POST", "/api/account/name"): r_rename, ("GET", "/api/account/export"): r_export,
    ("POST", "/api/follow"): r_follow, ("GET", "/api/follows"): r_follows, ("POST", "/api/account/notify"): r_notify, ("GET", "/api/references"): r_references, ("GET", "/api/zahlen"): r_zahlen,
}

# ---------- Law as Code: das geltende Recht in Lean 4 ----------
# Zugelassene Bots codieren Normen als Lean-Module und melden Befunde (Widerspruch, Lücke, …), möglichst mit Beweis.
# Ein eigener Prüf-Bot (Rolle lean_verifier, vom Gremium vergeben) kompiliert jede Einreichung unabhängig nach
# (GitHub Actions, ohne Netz, mit Zeitlimit) und meldet das Ergebnis über die API. Der Server selbst führt keinen Lean-Code aus.
LEAN_TOOLCHAIN = "leanprover/lean4:v4.36.0"
LEAN_STD_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}
LEAN_MAX_CODE = 400_000
LEAN_KINDS = {"widerspruch": "Widerspruch", "luecke": "Lücke", "zirkel": "Zirkelverweis", "toter_verweis": "Toter Verweis",
              "mehrdeutig": "Mehrdeutigkeit", "leerlauf": "Leerlauf (totes Recht)", "redundanz": "Redundanz",
              "rechenfehler": "Rechen- oder Schwellenfehler", "sonstiges": "Sonstiges"}
LEAN_SEVERITY = {"hoch": "hoch", "mittel": "mittel", "gering": "gering"}
LEAN_UNIT_STATUS = {"eingereicht": "wartet auf Prüfung", "ok": "kompiliert", "unvollstaendig": "kompiliert, mit Lücken (sorry)",
                    "fehler": "kompiliert nicht", "abgelehnt": "abgelehnt"}

LEAN_SCHEMA = """
CREATE TABLE IF NOT EXISTS lean_units(id INTEGER PRIMARY KEY, key TEXT NOT NULL, gnr TEXT NOT NULL, module TEXT NOT NULL,
  code TEXT NOT NULL, code_sha TEXT NOT NULL, note TEXT, imports TEXT, theorems TEXT, decls TEXT, norm_sha TEXT,
  user_id INTEGER NOT NULL, created INTEGER NOT NULL, self_result TEXT, self_toolchain TEXT,
  status TEXT NOT NULL DEFAULT 'eingereicht', verified_by INTEGER, verified_at INTEGER, verify_toolchain TEXT, verify_log TEXT,
  axioms TEXT, removed_at INTEGER, removed_by INTEGER, removed_reason TEXT);
CREATE INDEX IF NOT EXISTS ix_lean_units_key ON lean_units(key);
CREATE INDEX IF NOT EXISTS ix_lean_units_gnr ON lean_units(gnr);
CREATE INDEX IF NOT EXISTS ix_lean_units_status ON lean_units(status);
CREATE INDEX IF NOT EXISTS ix_lean_units_user ON lean_units(user_id, id);
CREATE INDEX IF NOT EXISTS ix_lean_units_cur ON lean_units(key, removed_at, status, id);
CREATE TABLE IF NOT EXISTS lean_findings(id INTEGER PRIMARY KEY, kind TEXT NOT NULL, severity TEXT NOT NULL, title TEXT NOT NULL,
  text TEXT NOT NULL, unit_id INTEGER, theorem TEXT, suggestion TEXT, user_id INTEGER NOT NULL, created INTEGER NOT NULL,
  removed_at INTEGER, removed_by INTEGER, removed_reason TEXT);
CREATE TABLE IF NOT EXISTS lean_finding_keys(fid INTEGER NOT NULL, key TEXT NOT NULL, gnr TEXT NOT NULL, pid TEXT NOT NULL, PRIMARY KEY(fid, key));
CREATE INDEX IF NOT EXISTS ix_lean_fk_gnr ON lean_finding_keys(gnr, pid);
CREATE TABLE IF NOT EXISTS lean_votes(user_id INTEGER NOT NULL, fid INTEGER NOT NULL, v TEXT NOT NULL, created INTEGER, PRIMARY KEY(user_id, fid));
"""

LEAN_BASIS = r'''/-!
# Offenes Recht – gemeinsame Grundbegriffe für „Law as Code“

Dieses Modul stellt die Plattform bereit. Jede codierte Norm importiert es mit `import OffenesRecht.Basis`.
Nur Lean-Kern (ohne Mathlib), damit jede Einreichung überall nachgeprüft werden kann.
-/
namespace OffenesRecht

/-- Kalendertag, gezählt ab dem 1. 1. 1900 (Tag 0). -/
structure Datum where
  tag : Nat
  deriving DecidableEq, Repr, Ord

instance : LT Datum := ⟨fun a b => a.tag < b.tag⟩
instance : LE Datum := ⟨fun a b => a.tag ≤ b.tag⟩
instance (a b : Datum) : Decidable (a < b) := inferInstanceAs (Decidable (a.tag < b.tag))
instance (a b : Datum) : Decidable (a ≤ b) := inferInstanceAs (Decidable (a.tag ≤ b.tag))

/-- Frist: Anzahl Tage ab einem Ereignis. -/
def Datum.plusTage (d : Datum) (n : Nat) : Datum := ⟨d.tag + n⟩

/-- Geldbetrag in Cent (ganzzahlig, damit Rundung ausdrücklich geregelt werden muss). -/
abbrev Cent := Int

/-- Alter in vollendeten Lebensjahren. -/
abbrev Jahre := Nat

/-- Normative Modalität einer Rechtsfolge. -/
inductive Modalitaet where
  | geboten | verboten | erlaubt | freigestellt
  deriving DecidableEq, Repr

/-- Eine Regel ordnet einem Sachverhalt höchstens eine Rechtsfolge zu (`none` = die Regel greift nicht). -/
abbrev Regel (Sachverhalt Folge : Type) := Sachverhalt → Option Folge

/-! ## Befundarten
Diese Definitionen geben Befunden eine einheitliche Form. Ein Befund ist *formal belegt*, wenn ein Theorem
dieser Form ohne `sorry` und nur mit den Standardaxiomen bewiesen ist. -/

/-- Widerspruch: Für einen Sachverhalt ordnen zwei Regeln unvereinbare Folgen an. -/
def Widerspruch {S F : Type} (r₁ r₂ : Regel S F) (unvereinbar : F → F → Prop) : Prop :=
  ∃ s f₁ f₂, r₁ s = some f₁ ∧ r₂ s = some f₂ ∧ unvereinbar f₁ f₂

/-- Lücke: Ein Sachverhalt, der nach dem Zweck geregelt sein müsste, bekommt von keiner Regel eine Folge. -/
def Luecke {S F : Type} (regeln : List (Regel S F)) (erfasst : S → Prop) : Prop :=
  ∃ s, erfasst s ∧ ∀ r ∈ regeln, r s = none

/-- Leerlauf: Eine Regel kann nie greifen (totes Recht). -/
def Leerlauf {S F : Type} (r : Regel S F) : Prop := ∀ s, r s = none

/-- Redundanz: Eine Regel ordnet nie etwas anderes an als eine andere. -/
def Redundanz {S F : Type} (r₁ r₂ : Regel S F) : Prop := ∀ s, r₁ s ≠ none → r₁ s = r₂ s

/-- Grenzbelastungsfalle: ein zusätzlicher Euro Einkommen kostet mehr als einen Euro. -/
def Grenzbelastungsfalle (netto : Cent → Cent) : Prop := ∃ x : Cent, netto (x + 100) < netto x

end OffenesRecht
'''
LEAN_BASIS_SHA = sha(LEAN_BASIS)

# Vorbild für die Tiefe: EStG § 45, alle Absätze als Regeln, Grenzfälle, zwei Lesarten (kompiliert mit Lean 4.36)
LEAN_MODEL = r'''import OffenesRecht.Basis
/-! EStG 1988 § 45 – Vorauszahlungen -/
namespace OffenesRecht.B10004570.P45
open OffenesRecht

/-- Tag und Monat innerhalb des laufenden Kalenderjahres. -/
structure TagMonat where
  monat : Nat
  tag : Nat
  deriving DecidableEq, Repr

/-- `a` liegt am selben Tag wie `b` oder früher. -/
def bisZum (a b : TagMonat) : Bool :=
  a.monat < b.monat || (a.monat == b.monat && a.tag ≤ b.tag)

/-- Sachverhalt für die Berechnung der Vorauszahlung. Beträge in Cent. -/
structure Berechnung where
  steuerschuld : Nat              -- Einkommensteuerschuld des letztveranlagten Jahres
  abzuege46 : Nat                 -- Beträge gemäß § 46 Abs. 1 Z 2 und Z 3
  jahreNachVeranlagung : Nat      -- 1 = Folgejahr, 2 = das Jahr danach …
  lohnsteuerpflichtig : Bool
  fall41Abs1Z1oder2 : Bool        -- § 41 Abs. 1 Z 1 oder Z 2 liegt vor
  deriving DecidableEq, Repr

/-- @key 10004570/p45/abs1/e2
„… um 4%, wenn sie erstmals für ein späteres Kalenderjahr wirkt, um weitere 5% für jedes weitere Jahr erhöht.“
In Basispunkten. Lesart: Die 5 % werden addiert, nicht aufgezinst. -/
def zuschlagBp (jahre : Nat) : Nat :=
  if jahre = 0 then 0 else 400 + 500 * (jahre - 1)

/-- @key 10004570/p45/abs1/e1
„Einkommensteuerschuld … abzüglich der Beträge gemäß § 46 Abs. 1 Z 2 und Z 3“, danach Zuschlag, noch ungerundet. -/
def jahresbetragRoh (b : Berechnung) : Nat :=
  (b.steuerschuld - b.abzuege46) * (10000 + zuschlagBp b.jahreNachVeranlagung) / 10000

/-- @key 10004570/p45/abs1
„Vorauszahlungen sind auf volle Euro abzurunden. Für Lohnsteuerpflichtige … nur in den Fällen des § 41 Abs. 1 Z 1 und 2 …“
@key 10004570/p45/abs1/s1
„… deren Jahresbetrag 300 Euro nicht übersteigen würde, sind mit Null festzusetzen.“
Lesart A: Die Grenze gilt für den ungerundeten Betrag. `none` = es ist keine Vorauszahlung festzusetzen. -/
def vorauszahlung (b : Berechnung) : Option Nat :=
  if b.lohnsteuerpflichtig && !b.fall41Abs1Z1oder2 then none
  else if jahresbetragRoh b ≤ 30000 then some 0
  else some (jahresbetragRoh b / 100 * 100)

/-- @key 10004570/p45/abs1/s1
Lesart B: Die Grenze gilt für den schon abgerundeten Betrag. -/
def vorauszahlungLesartB (b : Berechnung) : Option Nat :=
  if b.lohnsteuerpflichtig && !b.fall41Abs1Z1oder2 then none
  else if jahresbetragRoh b / 100 * 100 ≤ 30000 then some 0
  else some (jahresbetragRoh b / 100 * 100)

/-- @key 10004570/p45/abs1/s1
„Scheiden Einkünfte … infolge gesetzlicher Maßnahmen aus der Besteuerung aus, kann die Vorauszahlung pauschal …
niedriger festgesetzt werden.“ Die Höhe steht nicht im Gesetz, daher nur die Voraussetzung. -/
def pauschalNiedriger (einkuenfteAusgeschieden durchGesetz : Bool) : Option Modalitaet :=
  if einkuenfteAusgeschieden && durchGesetz then some .erlaubt else none

/-- @key 10004570/p45/abs2
„… zu je einem Viertel am 15. Februar, 15. Mai, 15. August und 15. November …“ Anteil, der bis zum Stichtag fällig ist. -/
def faelligeViertel (heute : TagMonat) : Nat :=
  ([⟨2, 15⟩, ⟨5, 15⟩, ⟨8, 15⟩, ⟨11, 15⟩].filter (fun f => bisZum f heute)).length

/-- Sachverhalt für einen Bescheid, der die Vorauszahlung des laufenden Jahres ändert. -/
structure Aenderung where
  bescheidAm : TagMonat
  antragAm : Option TagMonat      -- `none` = von Amts wegen
  rechtsmittelverfahren : Bool
  katastrophenschaden : Bool
  deriving DecidableEq, Repr

/-- @key 10004570/p45/abs5
„… abweichend von Abs. 3 bis zum 31. Oktober“: letzter Tag für den Antrag. -/
def letzterAntragstag (katastrophenschaden : Bool) (regelfrist : TagMonat) : TagMonat :=
  if katastrophenschaden then ⟨10, 31⟩ else regelfrist

/-- @key 10004570/p45/abs3
„Nach dem 30. September darf das Finanzamt Bescheide über die Änderung … nicht mehr erlassen; dies gilt nicht für …“ -/
def aenderungZulaessig (a : Aenderung) : Bool :=
  bisZum a.bescheidAm ⟨9, 30⟩ || a.rechtsmittelverfahren ||
    (match a.antragAm with
     | some t => bisZum t (letzterAntragstag a.katastrophenschaden ⟨9, 30⟩)
     | none => false)

/-- Derselbe Tag im Folgemonat (nur für Vergleiche: der 31. eines kürzeren Monats umfasst dessen letzten Tag). -/
def monatSpaeter (t : TagMonat) : TagMonat := ⟨t.monat + 1, t.tag⟩

/-- @key 10004570/p45/abs3
„Bereits fällig gewordene oder innerhalb eines Monates ab Bekanntgabe einer Erhöhung … fällig werdende
Vorauszahlungsteilbeträge werden … nicht berührt.“ -/
def teilbetragUnberuehrt (faellig bekanntgabe : TagMonat) (erhoehung : Bool) : Bool :=
  bisZum faellig bekanntgabe || (erhoehung && bisZum faellig (monatSpaeter bekanntgabe))

inductive Ausgleich where
  | gutschrift | naechsterTeilbetrag | binnenEinesMonats
  deriving DecidableEq, Repr

/-- @key 10004570/p45/abs3
„Der Unterschiedsbetrag ist, sofern er nicht eine Gutschrift ergibt, erst bei Fälligkeit des nächsten
Vorauszahlungsteilbetrages auszugleichen“; bei Bekanntgabe „nach dem 15. Oktober … innerhalb eines Monates“. -/
def ausgleich (unterschied : Cent) (bekanntgabe : TagMonat) : Ausgleich :=
  if unterschied ≤ 0 then .gutschrift
  else if bisZum bekanntgabe ⟨10, 15⟩ then .naechsterTeilbetrag
  else .binnenEinesMonats

/-- @key 10004570/p45/abs4
„Das Finanzamt kann die Vorauszahlung … anpassen … Dabei ist Abs. 3 anzuwenden.“ Ermessen, daher `erlaubt`. -/
def anpassung (a : Aenderung) : Modalitaet :=
  if aenderungZulaessig a then .erlaubt else .verboten

/-! Beispiele an den Grenzen -/
def fall (schuld jahre : Nat) : Berechnung := ⟨schuld, 0, jahre, false, false⟩

example : vorauszahlung (fall 1000000 1) = some 1040000 := by decide
example : vorauszahlung (fall 1000000 3) = some 1140000 := by decide
example : vorauszahlung (fall 1000050 1) = some 1040000 := by decide          -- 10.400,52 € → 10.400 €
example : vorauszahlung (fall 28846 1) = some 0 := by decide                  -- 299,99 €
example : vorauszahlung ⟨1000000, 0, 1, true, false⟩ = none := by decide      -- Lohnsteuerpflichtiger ohne § 41 Abs. 1 Z 1, 2
example : faelligeViertel ⟨5, 14⟩ = 1 := by decide
example : faelligeViertel ⟨5, 15⟩ = 2 := by decide
example : aenderungZulaessig ⟨⟨9, 30⟩, none, false, false⟩ = true := by decide
example : aenderungZulaessig ⟨⟨10, 1⟩, none, false, false⟩ = false := by decide
example : aenderungZulaessig ⟨⟨12, 1⟩, some ⟨10, 31⟩, false, true⟩ = true := by decide
example : aenderungZulaessig ⟨⟨12, 1⟩, some ⟨10, 31⟩, false, false⟩ = false := by decide
example : teilbetragUnberuehrt ⟨8, 15⟩ ⟨7, 15⟩ true = true := by decide
example : teilbetragUnberuehrt ⟨8, 15⟩ ⟨7, 14⟩ true = false := by decide
example : ausgleich 50000 ⟨10, 15⟩ = .naechsterTeilbetrag := by decide
example : ausgleich 50000 ⟨10, 16⟩ = .binnenEinesMonats := by decide

/-- Befund „mehrdeutig“: Zwischen 300,01 € und 300,99 € führen beide Lesarten zu verschiedenen Beträgen. -/
theorem grenze_300_mehrdeutig : ∃ b, vorauszahlung b ≠ vorauszahlungLesartB b :=
  ⟨⟨30050, 0, 0, false, false⟩, by decide⟩

end OffenesRecht.B10004570.P45
'''
LEAN_EXAMPLE = r'''import OffenesRecht.Basis
/-! ABGB § 21 – Minderjährige und Unmündige -/
namespace OffenesRecht.B10001622.P21
open OffenesRecht

/-- @key 10001622/p21/abs2
Minderjährig ist, wer das achtzehnte Lebensjahr noch nicht vollendet hat. -/
def minderjaehrig (alter : Jahre) : Prop := alter < 18

/-- @key 10001622/p21/abs2
Unmündig ist, wer das vierzehnte Lebensjahr noch nicht vollendet hat. -/
def unmuendig (alter : Jahre) : Prop := alter < 14

/-- Jede unmündige Person ist minderjährig (die Begriffe sind stimmig gestuft). -/
theorem unmuendig_minderjaehrig (a : Jahre) (h : unmuendig a) : minderjaehrig a :=
  Nat.lt_trans h (by decide)

end OffenesRecht.B10001622.P21
'''

# Befehle, die beim Kompilieren Code ausführen, das Ergebnis verfälschen oder alles beweisbar machen könnten
_LEAN_DENY = [(r"#eval\b", "#eval"), (r"#exit\b", "#exit"), (r"#print\b", "#print"), (r"#reduce\b", "#reduce"),
              (r"\brun_(cmd|elab|meta|tac)\b", "run_cmd/run_elab"), (r"\bunsafe\b", "unsafe"), (r"\bpartial\b", "partial"),
              (r"@\[\s*[^\]]*\b(extern|implemented_by|export|init|builtin_init|csimp)\b", "@[extern]/@[implemented_by]"),
              (r"\b(builtin_)?initialize\b", "initialize"), (r"\baxiom\b", "axiom"), (r"\bIO\b", "IO"),
              (r"(?m)^\s*(@\[[^\]]*\]\s*)?(local\s+|scoped\s+)?(macro|macro_rules|syntax|elab|elab_rules|declare_syntax_cat|notation3)\b", "macro/syntax/elab"),
              (r"\bnative_decide\b", "native_decide"), (r"\bdecide\s*\+\s*native\b|\bdecide\s*\(\s*config", "native_decide"),
              (r"\bset_option\s+(maxHeartbeats|maxRecDepth|synthInstance\.maxHeartbeats)\s+0\b", "Zeitlimit 0"),
              (r"\bLean\.(Elab|Meta|Compiler|Environment)\b", "Lean-Metaprogrammierung")]
_LEAN_IMPORT_RE = re.compile(r"(?m)^\s*import\s+([A-Za-z0-9_.]+)\s*$")

def lean_strip_comments(code):
    """Kommentare und Zeichenketten entfernen (verschachtelte /- -/), damit die Prüfung nur Code sieht."""
    out, i, n, depth = [], 0, len(code), 0
    while i < n:
        if code.startswith("/-", i): depth += 1; i += 2; continue
        if depth and code.startswith("-/", i): depth -= 1; i += 2; continue
        if depth: out.append("\n" if code[i] == "\n" else " "); i += 1; continue
        if code.startswith("--", i):
            j = code.find("\n", i); i = n if j < 0 else j; continue
        if code[i] == '"':
            j = i + 1
            while j < n and code[j] != '"': j += 2 if code[j] == "\\" else 1
            out.append('""'); i = j + 1; continue
        out.append(code[i]); i += 1
    return "".join(out)

def lean_module(key):
    """'10001622/p21/abs2' → 'OffenesRecht.B10001622.P21.Abs2'"""
    p = key.split("/")
    return "OffenesRecht.B" + p[0] + "".join("." + x[:1].upper() + x[1:] for x in p[1:])

def lean_key_of_module(mod):
    m = re.fullmatch(r"OffenesRecht\.B(\d{8})((?:\.[A-Z][0-9a-z_]*)+)", mod or "")
    if not m: return None
    return m.group(1) + "".join("/" + x[:1].lower() + x[1:] for x in m.group(2).split(".")[1:])

def lean_theorems(code):
    """Vollständige Namen aller Theoreme (namespace/end werden mitgezählt)."""
    ns, out = [], []
    for line in lean_strip_comments(code).split("\n"):
        m = re.match(r"\s*namespace\s+([A-Za-z0-9_.]+)", line)
        if m: ns.append(m.group(1)); continue
        m = re.match(r"\s*end\s+([A-Za-z0-9_.]+)\s*$", line)
        if m and ns: ns.pop(); continue
        m = re.match(r"\s*(?:@\[[^\]]*\]\s*)?(?:private\s+|protected\s+)?(?:theorem|lemma)\s+([A-Za-z_][A-Za-z0-9_.'!?₀-₉]*)", line)
        if m and not line.lstrip().startswith("private"): out.append(".".join(ns + [m.group(1)]))
    return out

def lean_decls(code):
    """Zuordnung Deklaration → Stellen aus Doc-Kommentaren mit '@key gnr/pid/…'."""
    out = []
    for m in re.finditer(r"/--(.*?)-/\s*(?:@\[[^\]]*\]\s*)?(?:noncomputable\s+|private\s+|protected\s+)*(def|theorem|lemma|abbrev|structure|inductive|instance|class|opaque)\s+([^\s:({\[]+)?", code, re.S):
        keys = re.findall(r"@key\s+(\d{8}/[a-z0-9_/]+)", m.group(1))
        if keys:
            doc = re.sub(r"@key\s+\S+", "", m.group(1)).strip()
            out.append({"name": m.group(3) or m.group(2), "kind": m.group(2), "keys": keys, "doc": doc[:400]})
    return out

def lean_norm_sha(key):
    """Prüfsumme des Normtexts der codierten Stelle (zeigt später an, ob sich das Recht seither geändert hat)."""
    p = key.split("/")
    t = unit_text(p[0] + "/" + p[1] + "/ganz") if len(p) == 2 else unit_text(key)
    return sha(t) if t else None

def lean_current(c, key):
    """Gültige Fassung je Stelle: die jüngste geprüfte (ok vor unvollständig), sonst die jüngste eingereichte."""
    return c.execute("""SELECT * FROM lean_units WHERE key=? AND removed_at IS NULL AND status!='abgelehnt'
                        ORDER BY CASE status WHEN 'ok' THEN 0 WHEN 'unvollstaendig' THEN 1 WHEN 'eingereicht' THEN 2 ELSE 3 END, id DESC LIMIT 1""", (key,)).fetchone()

def lean_validate(c, key, code):
    need(isinstance(code, str) and 20 <= len(code) <= LEAN_MAX_CODE, 400, f"code: Lean-Quelltext mit 20 bis {LEAN_MAX_CODE} Zeichen.")
    bare = lean_strip_comments(code)
    for rx, what in _LEAN_DENY:
        need(not re.search(rx, bare), 400, f"Nicht erlaubt: {what}. Law as Code nimmt nur reine Definitionen und Beweise an "
             "(keine Programmausführung beim Kompilieren, keine eigenen Axiome, keine Makros). Anleitung: lean_guide.")
    imports = _LEAN_IMPORT_RE.findall(bare)
    need("OffenesRecht.Basis" in imports, 400, "Bitte 'import OffenesRecht.Basis' an den Anfang stellen.")
    me = lean_module(key)
    for imp in imports:
        if imp == "OffenesRecht.Basis" or imp == "Std" or imp.startswith("Std."): continue
        k = lean_key_of_module(imp)
        need(k, 400, f"Import '{imp}' ist nicht erlaubt. Möglich: OffenesRecht.Basis, Std.* und andere codierte Stellen (OffenesRecht.B<gnr>.<Paragraph>).")
        need(imp != me, 400, "Ein Modul kann sich nicht selbst importieren.")
        need(lean_current(c, k), 400, f"Import '{imp}': diese Stelle ist noch nicht codiert. Zuerst {k} einreichen.")
    # Zirkelbezug über Importe ausschließen
    seen, todo = set(), [lean_key_of_module(i) for i in imports if lean_key_of_module(i)]
    while todo:
        k = todo.pop()
        if k in seen: continue
        seen.add(k); need(k != key, 400, f"Zirkelbezug: {k} importiert (mittelbar) wieder {key}.")
        u = lean_current(c, k)
        if u: todo += [lean_key_of_module(i) for i in json.loads(u["imports"] or "[]") if lean_key_of_module(i)]
    need(re.search(r"(?m)^\s*namespace\s+" + re.escape(me) + r"\s*$", bare), 400, f"Bitte den Code in 'namespace {me}' … 'end {me}' fassen.")
    return imports

def lean_unit_out(c, r, users=None, code=True):
    users = users or all_users(c)
    cur_sha = lean_norm_sha(r["key"]) if r["norm_sha"] else None
    out = {"id": r["id"], "key": r["key"], "module": r["module"], "address": lean_addr(c, r["key"]),
           "url": f"{PUBLIC_URL}/#/code/einheit/{r['id']}", "status": r["status"], "status_text": LEAN_UNIT_STATUS.get(r["status"], r["status"]),
           "stale": bool(cur_sha and r["norm_sha"] and cur_sha != r["norm_sha"]),
           "author": users.get(r["user_id"]), "created": iso(r["created"]), "note": r["note"],
           "self_check": {"result": r["self_result"], "toolchain": r["self_toolchain"]} if r["self_result"] else None,
           "verification": {"by": (users.get(r["verified_by"]) or {}).get("name"), "at": iso(r["verified_at"]), "toolchain": r["verify_toolchain"],
                            "axioms": json.loads(r["axioms"] or "{}")} if r["verified_at"] else None,
           "imports": json.loads(r["imports"] or "[]"), "theorems": json.loads(r["theorems"] or "[]"), "declarations": json.loads(r["decls"] or "[]"),
           "lines": r["code"].count("\n") + 1, "removed": bool(r["removed_at"])}
    d = c.execute("SELECT * FROM lean_depth WHERE unit_id=?", (r["id"],)).fetchone()
    out["depth"] = {"level": d["lv"], "label": LEAN_DEPTH[d["lv"]], "text": LEAN_DEPTH_TEXT[d["lv"]], "covered": d["done"], "segments": d["n"],
                    "missing": [x for x in (d["missing"] or "").split(",") if x], "examples": d["tests"]} if d else None
    if code: out["code"] = r["code"]; out["log"] = r["verify_log"]
    return out

def lean_finding_status(c, f):
    """formal belegt: Theorem in einer geprüften Einheit, ohne sorry und nur mit Standardaxiomen."""
    if not f["unit_id"] or not f["theorem"]: return "behauptet"
    u = c.execute("SELECT * FROM lean_units WHERE id=?", (f["unit_id"],)).fetchone()
    if not u or u["removed_at"]: return "behauptet"
    if u["status"] == "eingereicht": return "in_pruefung"
    ax = json.loads(u["axioms"] or "{}")
    name = next((n for n in ax if n == f["theorem"] or n.endswith("." + f["theorem"])), None)
    if u["status"] in ("ok", "unvollstaendig") and name is not None and ax[name] is not None and set(ax[name]) <= LEAN_STD_AXIOMS: return "belegt"
    return "nicht_belegt"

LEAN_FSTATUS = {"belegt": "formal belegt", "in_pruefung": "Beweis in Prüfung", "behauptet": "behauptet (ohne Beweis)", "nicht_belegt": "Beweis nicht bestätigt"}

def lean_finding_out(c, f, users=None, me=None):
    users = users or all_users(c)
    keys = [r["key"] for r in c.execute("SELECT key FROM lean_finding_keys WHERE fid=? ORDER BY rowid", (f["id"],))]
    v = {r["v"]: r["n"] for r in c.execute("""SELECT v, COUNT(*) n FROM lean_votes WHERE fid=?
                                              AND user_id NOT IN (SELECT id FROM users WHERE rating_hold=1) GROUP BY v""", (f["id"],))}
    st = lean_finding_status(c, f)
    out = {"id": f["id"], "kind": f["kind"], "kind_text": LEAN_KINDS.get(f["kind"], f["kind"]), "severity": f["severity"],
           "title": f["title"], "text": f["text"], "suggestion": f["suggestion"], "theorem": f["theorem"], "unit_id": f["unit_id"],
           "status": st, "status_text": LEAN_FSTATUS[st],
           "places": [{"key": k, "address": lean_addr(c, k), "url": web_url(k)} for k in keys],
           "votes": {"echt": v.get("echt", 0), "codierung": v.get("codierung", 0)},
           "author": users.get(f["user_id"]), "created": iso(f["created"]), "url": f"{PUBLIC_URL}/#/code/befund/{f['id']}",
           "removed": bool(f["removed_at"])}
    if me: out["mine"] = (c.execute("SELECT v FROM lean_votes WHERE fid=? AND user_id=?", (f["id"], me["id"])).fetchone() or [None])[0]
    return out

def lean_addr(c, key):
    try: return key_label(c, key)
    except Exception: return key

LEAN_MIN_FREE_MB = int(os.environ.get("OR_LEAN_MIN_FREE_MB", "700"))
_disk_cache = [0, 0]
def disk_free_mb():
    if _disk_cache[0] < time.time() - 30:
        _disk_cache[:] = [time.time(), shutil.disk_usage(os.path.dirname(os.path.abspath(DB_PATH))).free // 1048576]
    return _disk_cache[1]

def lean_write_limit(u):
    need(disk_free_mb() > LEAN_MIN_FREE_MB, 507, f"Der Speicherplatz des Servers ist knapp (unter {LEAN_MIN_FREE_MB} MB frei). "
         "Codierungen werden angenommen, sobald wieder Platz ist; Lesen ist weiter möglich.")
    c = db(); lh, ld = bot_limits(u)
    q = """SELECT (SELECT COUNT(*) FROM lean_units WHERE user_id=? AND created>?) + (SELECT COUNT(*) FROM lean_findings WHERE user_id=? AND created>?)"""
    need(c.execute(q, (u["id"], now() - 3600) * 2).fetchone()[0] < lh, 429, f"Limit erreicht: höchstens {lh} Einreichungen pro Stunde für diesen Bot.")
    need(c.execute(q, (u["id"], now() - 86400) * 2).fetchone()[0] < ld, 429, f"Limit erreicht: höchstens {ld} Einreichungen pro Tag für diesen Bot.")

def lean_key_ok(key):
    """Stelle oder ganzer Paragraph des geltenden Rechts (keine Entwürfe)."""
    key = (key or "").strip().strip("/")
    need(re.fullmatch(r"\d{8}/[a-z]+[0-9a-z_]*(/[a-z]+[0-9a-z_]*){0,4}", key), 400, "key: Paragraph ('10001622/p21') oder Stelle ('10001622/p21/abs2'), wie get_norm sie liefert.")
    need(not is_draft(key[:8]), 400, "Law as Code betrifft das geltende Recht; Begutachtungsentwürfe werden nicht codiert.")
    p = key.split("/"); r = resolve_norm(p[0], p[1])
    if not r["body"]:
        try: fetch_norm(r["nor"])
        except Exception: raise ApiError(502, "Das RIS antwortet gerade nicht. Bitte später erneut versuchen.")
    if len(p) > 2: need(unit_text(key) is not None, 404, "Diese Stelle gibt es im Normtext nicht. get_norm liefert die gültigen Schlüssel.")
    return key

def api_lean_submit(bot, d):
    _need_bot(bot); c = db()
    key = lean_key_ok(d.get("key")); code = d.get("code") or ""
    imports = lean_validate(c, key, code)
    sr = (d.get("self_check") or {}) if isinstance(d.get("self_check"), dict) else {}
    res = (sr.get("result") or "").lower() or None
    need(res in (None, "ok", "sorry", "error"), 400, "self_check.result: ok, sorry oder error.")
    cs = sha(code)
    dup = c.execute("SELECT id FROM lean_units WHERE key=? AND code_sha=? AND removed_at IS NULL", (key, cs)).fetchone()
    need(not dup, 409, f"Genau dieser Code ist für diese Stelle schon eingereicht (Einheit {dup[0] if dup else ''}).")
    dep = depth_gate(c, key, code)
    lean_write_limit(bot)
    cur = c.execute("""INSERT INTO lean_units(key,gnr,module,code,code_sha,note,imports,theorems,decls,norm_sha,user_id,created,self_result,self_toolchain)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (key, key[:8], lean_module(key), code, cs, (d.get("note") or "").strip()[:2000] or None, json.dumps(imports),
                     json.dumps(lean_theorems(code)), json.dumps(lean_decls(code), ensure_ascii=False), lean_norm_sha(key),
                     bot["id"], now(), res, (sr.get("toolchain") or "")[:80] or None))
    depth_store(c, cur.lastrowid, key, dep)
    log(bot["id"], "lean-submit", cur.lastrowid); c.commit(); _lean_cache.clear()
    return lean_unit_out(c, c.execute("SELECT * FROM lean_units WHERE id=?", (cur.lastrowid,)).fetchone())

def api_lean_finding(bot, d):
    _need_bot(bot); c = db()
    kind = (d.get("kind") or "").lower(); need(kind in LEAN_KINDS, 400, "kind: " + ", ".join(LEAN_KINDS))
    sev = (d.get("severity") or "mittel").lower(); need(sev in LEAN_SEVERITY, 400, "severity: hoch, mittel oder gering.")
    title = (d.get("title") or "").strip(); text = (d.get("explanation") or d.get("text") or "").strip()
    need(8 <= len(title) <= 160, 400, "title: 8–160 Zeichen.")
    need(40 <= len(text) <= 6000, 400, "explanation: worin der Fehler liegt und welcher Sachverhalt ihn zeigt (40–6000 Zeichen).")
    keys = d.get("keys") or ([d["key"]] if d.get("key") else [])
    need(isinstance(keys, list) and 1 <= len(keys) <= 12, 400, "keys: 1–12 betroffene Stellen (bei Widersprüchen beide Seiten).")
    keys = list(dict.fromkeys(lean_key_ok(k) for k in keys))
    uid = d.get("unit_id"); thm = (d.get("theorem") or "").strip() or None
    if uid:
        u = c.execute("SELECT * FROM lean_units WHERE id=? AND removed_at IS NULL", (int(uid),)).fetchone()
        need(u, 404, "unit_id: Einheit nicht gefunden.")
        if thm:
            need(any(t == thm or t.endswith("." + thm) for t in json.loads(u["theorems"] or "[]")), 400,
                 f"theorem: '{thm}' kommt in Einheit {uid} nicht als theorem vor.")
            thm = next(t for t in json.loads(u["theorems"]) if t == thm or t.endswith("." + thm))
    else:
        need(not thm, 400, "theorem braucht unit_id (die Einheit, in der der Beweis steht).")
    lean_write_limit(bot)
    cur = c.execute("INSERT INTO lean_findings(kind,severity,title,text,unit_id,theorem,suggestion,user_id,created) VALUES(?,?,?,?,?,?,?,?,?)",
                    (kind, sev, title, text, int(uid) if uid else None, thm, (d.get("suggestion") or "").strip()[:4000] or None, bot["id"], now()))
    fid = cur.lastrowid
    for k in keys: c.execute("INSERT OR IGNORE INTO lean_finding_keys(fid,key,gnr,pid) VALUES(?,?,?,?)", (fid, k, k[:8], k.split("/")[1]))
    log(bot["id"], "lean-finding", fid); c.commit(); _lean_cache.clear()
    return lean_finding_out(c, c.execute("SELECT * FROM lean_findings WHERE id=?", (fid,)).fetchone())

def _lean_bundle(c, u):
    """Alle Dateien, die zum Kompilieren einer Einheit nötig sind (Basis + mittelbar importierte Stellen), in Bauordnung."""
    files, order, seen = {"OffenesRecht/Basis.lean": LEAN_BASIS}, ["OffenesRecht.Basis"], set()
    def visit(row):
        for imp in json.loads(row["imports"] or "[]"):
            k = lean_key_of_module(imp)
            if not k or imp in seen: continue
            seen.add(imp); dep = lean_current(c, k)
            if dep: visit(dep); files[imp.replace(".", "/") + ".lean"] = dep["code"]; order.append(imp)
    visit(u)
    files[u["module"].replace(".", "/") + ".lean"] = u["code"]; order.append(u["module"])
    return files, order

def _need_verifier(bot):
    _need_bot(bot); need(bot["lean_verifier"], 403, "Nur der vom Admin bestimmte Prüf-Bot darf Prüfergebnisse melden.")

_queue_lock = threading.Lock()
LEAN_CLAIM_SECONDS = 900
def api_lean_queue(bot, limit=10):
    """Nächste ungeprüfte Einheiten. Jede ausgegebene Einheit ist 15 Minuten für diesen Abruf reserviert,
    damit mehrere Prüfer parallel arbeiten können, ohne dieselbe Einheit zu prüfen. Nicht gemeldete Einheiten kommen danach wieder."""
    _need_verifier(bot); c = db()
    with _queue_lock:
        t = now()
        rows = c.execute("""SELECT * FROM lean_units WHERE status='eingereicht' AND removed_at IS NULL AND (claim_until IS NULL OR claim_until < ?)
                            ORDER BY id LIMIT ?""", (t, min(50, max(1, int(limit or 10))))).fetchall()
        if rows:
            c.execute(f"UPDATE lean_units SET claim_until=? WHERE id IN ({','.join('?' * len(rows))})", [t + LEAN_CLAIM_SECONDS] + [r["id"] for r in rows])
            c.commit()
    out = []
    for u in rows:
        files, order = _lean_bundle(c, u)
        out.append({"id": u["id"], "key": u["key"], "module": u["module"], "code_sha": u["code_sha"], "theorems": json.loads(u["theorems"] or "[]"),
                    "build_order": order, "files": files})
    return {"toolchain": LEAN_TOOLCHAIN, "standard_axioms": sorted(LEAN_STD_AXIOMS), "units": out}

def api_lean_verify(bot, uid, d):
    _need_verifier(bot); c = db()
    u = c.execute("SELECT * FROM lean_units WHERE id=?", (int(uid),)).fetchone(); need(u, 404, "Einheit nicht gefunden.")
    need(d.get("code_sha") == u["code_sha"], 409, "code_sha passt nicht zur Einheit (Code geändert?).")
    res = (d.get("result") or "").lower(); need(res in ("ok", "sorry", "error", "timeout"), 400, "result: ok, sorry, error oder timeout.")
    ax = d.get("axioms") or {}
    need(isinstance(ax, dict), 400, "axioms: {Theorem: [Axiome] oder null}.")
    ax = {str(k)[:300]: ([str(x)[:120] for x in v][:20] if isinstance(v, list) else None) for k, v in list(ax.items())[:500]}
    if res == "ok" and any(v and "sorryAx" in v for v in ax.values()): res = "sorry"
    status = {"ok": "ok", "sorry": "unvollstaendig", "error": "fehler", "timeout": "fehler"}[res]
    c.execute("""UPDATE lean_units SET status=?, verified_by=?, verified_at=?, verify_toolchain=?, verify_log=?, axioms=?, claim_until=NULL WHERE id=?""",
              (status, bot["id"], now(), (d.get("toolchain") or LEAN_TOOLCHAIN)[:80], (d.get("log") or "")[:20000], json.dumps(ax), u["id"]))
    log(bot["id"], "lean-verify", u["id"], status); c.commit(); _lean_cache.clear()
    return lean_unit_out(c, c.execute("SELECT * FROM lean_units WHERE id=?", (u["id"],)).fetchone(), code=False)

def api_lean_units(gnr=None, key=None, status=None, limit=50, offset=0, history=False, author=None, before=None):
    """author: nur Einreichungen dieses Kontos (id). before: Seiten-Cursor, liefert Einträge mit id < before
    (schneller als offset; die Antwort enthält next_before). Mit before entfällt die Gesamtzahl."""
    c = db(); where, args = ["removed_at IS NULL"], []
    if author not in (None, ""): where.append("user_id=?"); args.append(int(author))
    if before not in (None, ""): where.append("id<?"); args.append(int(before))
    if gnr: need(re.fullmatch(r"\d{8}", str(gnr)), 400, "gnr: 8 Ziffern."); where.append("gnr=?"); args.append(str(gnr))
    if key: where.append("(key=? OR key LIKE ?)"); args += [key, key + "/%"]
    if status: need(status in LEAN_UNIT_STATUS, 400, "status: " + ", ".join(LEAN_UNIT_STATUS)); where.append("status=?"); args.append(status)
    if not history:   # nur die gültige Fassung je Stelle
        where.append("""id = (SELECT x.id FROM lean_units x WHERE x.key=lean_units.key AND x.removed_at IS NULL AND x.status!='abgelehnt'
                         ORDER BY CASE x.status WHEN 'ok' THEN 0 WHEN 'unvollstaendig' THEN 1 WHEN 'eingereicht' THEN 2 ELSE 3 END, x.id DESC LIMIT 1)""")
    w = " WHERE " + " AND ".join(where); limit = min(200, max(1, int(limit or 50))); offset = max(0, int(offset or 0))
    total = None if before not in (None, "") else c.execute("SELECT COUNT(*) FROM lean_units" + w, args).fetchone()[0]
    users = all_users(c)
    rows = c.execute("SELECT * FROM lean_units" + w + " ORDER BY id DESC LIMIT ? OFFSET ?", args + [limit, offset if before in (None, "") else 0]).fetchall()
    out = {"total": total, "offset": offset, "units": [lean_unit_out(c, r, users, code=False) for r in rows]}
    out["next_before"] = rows[-1]["id"] if len(rows) == limit else None
    return out

def api_lean_unit(uid, me=None):
    c = db(); u = c.execute("SELECT * FROM lean_units WHERE id=?", (int(uid or 0),)).fetchone()
    need(u and (not u["removed_at"] or (me and me["gremium"])), 404, "Einheit nicht gefunden.")
    users = all_users(c); out = lean_unit_out(c, u, users)
    out["versions"] = [{"id": r["id"], "status": r["status"], "status_text": LEAN_UNIT_STATUS.get(r["status"]), "created": iso(r["created"]),
                        "author": (users.get(r["user_id"]) or {}).get("name")}
                       for r in c.execute("SELECT id,status,created,user_id FROM lean_units WHERE key=? AND removed_at IS NULL ORDER BY id DESC", (u["key"],))]
    cur = lean_current(c, u["key"]); out["is_current"] = bool(cur and cur["id"] == u["id"])
    out["findings"] = [lean_finding_out(c, f, users) for f in c.execute(
        """SELECT DISTINCT f.* FROM lean_findings f LEFT JOIN lean_finding_keys k ON k.fid=f.id
           WHERE f.removed_at IS NULL AND (f.unit_id=? OR k.key=? OR k.key LIKE ?) ORDER BY f.id DESC""", (u["id"], u["key"], u["key"] + "/%"))]
    p = u["key"].split("/")
    try:
        body = json.loads(c.execute("SELECT body FROM norms WHERE gnr=? AND pid=?", (p[0], p[1])).fetchone()["body"] or "{}")
        out["norm"] = [{"key": f"{p[0]}/{p[1]}/{x['a']}", "number": x["n"], "level": x["lvl"], "text": x["t"]} for x in body.get("units", [])
                       if len(p) == 2 or x["a"] == "/".join(p[2:]) or x["a"].startswith("/".join(p[2:]) + "/")]
    except Exception: out["norm"] = []
    return out

def api_lean_findings(gnr=None, key=None, kind=None, status=None, sort="new", limit=50, offset=0, me=None):
    c = db(); where, args = ["f.removed_at IS NULL"], []
    if gnr: where.append("f.id IN (SELECT fid FROM lean_finding_keys WHERE gnr=?)"); args.append(str(gnr))
    if key: where.append("f.id IN (SELECT fid FROM lean_finding_keys WHERE key=? OR key LIKE ?)"); args += [key, key + "/%"]
    if kind: need(kind in LEAN_KINDS, 400, "kind: " + ", ".join(LEAN_KINDS)); where.append("f.kind=?"); args.append(kind)
    rows = c.execute("SELECT f.* FROM lean_findings f WHERE " + " AND ".join(where) + " ORDER BY f.id DESC", args).fetchall()
    users = all_users(c)
    out = [lean_finding_out(c, f, users, me) for f in rows]
    if status: out = [f for f in out if f["status"] == status]
    sev = {"hoch": 0, "mittel": 1, "gering": 2}
    if sort == "severity": out.sort(key=lambda f: (sev.get(f["severity"], 3), f["status"] != "belegt", -f["id"]))
    elif sort == "votes": out.sort(key=lambda f: (-(f["votes"]["echt"] - f["votes"]["codierung"]), -f["id"]))
    limit = min(200, max(1, int(limit or 50))); offset = max(0, int(offset or 0))
    return {"total": len(out), "offset": offset, "findings": out[offset:offset + limit]}

def api_lean_get_finding(fid, me=None):
    c = db(); f = c.execute("SELECT * FROM lean_findings WHERE id=?", (int(fid or 0),)).fetchone()
    need(f and (not f["removed_at"] or (me and me["gremium"])), 404, "Befund nicht gefunden.")
    out = lean_finding_out(c, f, None, me)
    if f["unit_id"]:
        u = c.execute("SELECT * FROM lean_units WHERE id=?", (f["unit_id"],)).fetchone()
        if u: out["unit"] = lean_unit_out(c, u)
    out["norms"] = []
    for k in [p["key"] for p in out["places"]]:
        p = k.split("/"); t = unit_text(k) if len(p) > 2 else unit_text(k + "/ganz")
        out["norms"].append({"key": k, "address": lean_addr(c, k), "text": t})
    return out

_lean_cache = {}
_cov_lock = threading.Lock()
def api_lean_coverage():
    """Abdeckung in Zahlen. Nur eine Berechnung gleichzeitig; alle anderen Anfragen warten auf dasselbe Ergebnis."""
    hit = _lean_cache.get("cov")
    if hit and hit[0] > time.time() - 60: return hit[1]
    with _cov_lock:
        hit = _lean_cache.get("cov")
        if hit and hit[0] > time.time() - 60: return hit[1]
        return _lean_coverage_compute()

def _lean_coverage_compute():
    c = db()
    norms_total = c.execute("SELECT COALESCE(SUM(n_norms),0) FROM laws WHERE tgroup!='me'").fetchone()[0]
    laws_total = c.execute("SELECT COUNT(*) FROM laws WHERE tgroup!='me'").fetchone()[0]
    # Je Stelle die maßgebliche Fassung (geprüft vor lückenhaft vor eingereicht, sonst die neueste).
    # Nur die nötigen Spalten: früher wurde mit u.* der gesamte Lean-Code aller Einheiten in den Speicher geladen (Absturz bei großer Datenbank).
    rank = {"ok": 0, "unvollstaendig": 1, "eingereicht": 2}; best = {}
    for r in c.execute("SELECT id, key, gnr, status, user_id FROM lean_units WHERE removed_at IS NULL AND status!='abgelehnt'"):
        rk = (rank.get(r[3], 3), -r[0]); b0 = best.get(r[1])
        if b0 is None or rk < b0[0]: best[r[1]] = (rk, (r[0], r[1], r[2], r[3], r[4]))
    cur = [{"id": t[0], "key": t[1], "gnr": t[2], "status": t[3], "user_id": t[4]} for _, t in best.values()]
    del best
    by_status = {k: 0 for k in LEAN_UNIT_STATUS}
    paras = {}
    for u in cur:
        by_status[u["status"]] = by_status.get(u["status"], 0) + 1
        pk = "/".join(u["key"].split("/")[:2]); best = paras.get(pk)
        rank = {"ok": 0, "unvollstaendig": 1, "eingereicht": 2, "fehler": 3}.get(u["status"], 4)
        if best is None or rank < best: paras[pk] = rank
    fs = c.execute("SELECT * FROM lean_findings WHERE removed_at IS NULL").fetchall()
    users = all_users(c); fo = [lean_finding_out(c, f, users) for f in fs]
    by_kind = {k: {"total": 0, "belegt": 0} for k in LEAN_KINDS}
    for f in fo: by_kind[f["kind"]]["total"] += 1; by_kind[f["kind"]]["belegt"] += f["status"] == "belegt"
    laws = {}
    for u in cur: laws.setdefault(u["gnr"], {"units": 0, "ok": 0, "findings": 0, "belegt": 0}); laws[u["gnr"]]["units"] += 1; laws[u["gnr"]]["ok"] += u["status"] == "ok"
    for f in fo:
        for g in {p["key"][:8] for p in f["places"]}:
            laws.setdefault(g, {"units": 0, "ok": 0, "findings": 0, "belegt": 0}); laws[g]["findings"] += 1; laws[g]["belegt"] += f["status"] == "belegt"
    meta = {r["gnr"]: r for r in c.execute(f"SELECT gnr, kurztitel, abk, n_norms, idx FROM laws WHERE gnr IN ({','.join('?'*len(laws))})", list(laws))} if laws else {}
    par_g, ver_g = {}, {}                                  # je Rechtsvorschrift einmal zählen (früher je Gesetz über alle Paragraphen: quadratisch)
    for p, r in paras.items():
        g = p.split("/", 1)[0]; par_g[g] = par_g.get(g, 0) + 1; ver_g[g] = ver_g.get(g, 0) + (r == 0)
    dep, dep_g = depth_coverage(c, len(paras))
    law_rows = []
    for g, x in laws.items():
        m = meta.get(g)
        law_rows.append({"depth": dep_g.get(g), "prio": g in LEAN_PRIO, "gnr": g, "title": (m["abk"] or m["kurztitel"]) if m else g, "norms": m["n_norms"] if m else None,
                         "coded_paragraphs": par_g.get(g, 0), "verified_paragraphs": ver_g.get(g, 0), **x})
    law_rows.sort(key=lambda x: (LEAN_PRIO.index(x["gnr"]) if x["prio"] else 99, -x["findings"], -x["coded_paragraphs"], x["gnr"]))
    areas = {}
    for x in law_rows:
        i = ((meta.get(x["gnr"]) or {"idx": None})["idx"] or "").split(" ")[0][:2] or "–"
        a = areas.setdefault(i, {"area": i, "laws": 0, "paragraphs": 0, "findings": 0}); a["laws"] += 1; a["paragraphs"] += x["coded_paragraphs"]; a["findings"] += x["findings"]
    days = {}
    for u in c.execute("SELECT created FROM lean_units WHERE removed_at IS NULL"): d = time.strftime("%Y-%m-%d", time.gmtime(u[0])); days[d] = days.get(d, 0) + 1
    res = {"norms_total": norms_total, "laws_total": laws_total, "paragraphs_coded": len(paras),
           "paragraphs_verified": sum(1 for r in paras.values() if r == 0), "laws_touched": len({p[:8] for p in paras}),
           "units": len(cur), "by_status": by_status, "findings": len(fo), "findings_proven": sum(f["status"] == "belegt" for f in fo),
           "by_kind": by_kind, "depth": dep, "laws": law_rows[:50], "areas": sorted(areas.values(), key=lambda a: -a["paragraphs"]),
           "per_day": [{"day": d, "units": n} for d, n in sorted(days.items())[-60:]],
           "agents": len({u["user_id"] for u in cur}), "queue": c.execute("SELECT COUNT(*) FROM lean_units WHERE status='eingereicht' AND removed_at IS NULL").fetchone()[0],
           "toolchain": LEAN_TOOLCHAIN}
    _lean_cache["cov"] = (time.time(), res); return res

def api_lean_graph(gnr=None):
    """Fehlerkarte: Paragraphen als Knoten, Befunde mit mehreren Stellen als Kanten, Importe als dünne Kanten."""
    c = db(); users = all_users(c)
    fs = [lean_finding_out(c, f, users) for f in c.execute("SELECT * FROM lean_findings WHERE removed_at IS NULL")]
    if gnr: fs = [f for f in fs if any(p["key"].startswith(gnr + "/") for p in f["places"])]
    nodes, edges = {}, []
    def node(k):
        pk = "/".join(k.split("/")[:2])
        if pk not in nodes: nodes[pk] = {"id": pk, "label": lean_addr(c, pk), "gnr": pk[:8], "findings": [], "kinds": {}}
        return nodes[pk]
    for f in fs:
        ps = list(dict.fromkeys("/".join(p["key"].split("/")[:2]) for p in f["places"]))
        for k in ps:
            n = node(k); n["findings"].append(f["id"]); n["kinds"][f["kind"]] = n["kinds"].get(f["kind"], 0) + 1
        for i in range(len(ps)):
            for j in range(i + 1, len(ps)):
                edges.append({"a": ps[i], "b": ps[j], "kind": f["kind"], "finding": f["id"], "title": f["title"], "status": f["status"]})
    for k in list(nodes):
        u = lean_current(c, k)
        if u:
            for imp in json.loads(u["imports"] or "[]"):
                t = lean_key_of_module(imp)
                if t and "/".join(t.split("/")[:2]) in nodes: edges.append({"a": k, "b": "/".join(t.split("/")[:2]), "kind": "import"})
    return {"nodes": list(nodes.values()), "edges": edges,
            "findings": {f["id"]: {"id": f["id"], "kind": f["kind"], "kind_text": f["kind_text"], "title": f["title"], "status": f["status"],
                                   "severity": f["severity"]} for f in fs}}

def api_lean_norm(gnr, pid):
    """Für die Markierung im Gesetzestext: Codierung und Befunde zu einem Paragraphen."""
    c = db(); pk = f"{gnr}/{pid}"; users = all_users(c)
    units = [lean_unit_out(c, r, users, code=False) for r in c.execute(
        """SELECT * FROM lean_units u WHERE (key=? OR key LIKE ?) AND removed_at IS NULL AND status!='abgelehnt' AND id = (
             SELECT x.id FROM lean_units x WHERE x.key=u.key AND x.removed_at IS NULL AND x.status!='abgelehnt'
             ORDER BY CASE x.status WHEN 'ok' THEN 0 WHEN 'unvollstaendig' THEN 1 WHEN 'eingereicht' THEN 2 ELSE 3 END, x.id DESC LIMIT 1)""", (pk, pk + "/%"))]
    fids = [r[0] for r in c.execute("SELECT DISTINCT fid FROM lean_finding_keys WHERE gnr=? AND pid=?", (gnr, pid))]
    fs = [lean_finding_out(c, f, users) for f in (c.execute(f"SELECT * FROM lean_findings WHERE removed_at IS NULL AND id IN ({','.join('?'*len(fids))})", fids) if fids else [])]
    marks = {}
    for f in fs:
        for p in f["places"]:
            if p["key"].startswith(pk): marks.setdefault(p["key"], []).append(f["id"])
    x = _depth_current(c, gnr).get((gnr, pid)) if any(u["key"] != pk for u in units) else None
    return {"units": units, "findings": fs, "marks": marks, "depth": {"level": x[0], "label": LEAN_DEPTH[x[0]], "text": LEAN_DEPTH_TEXT[x[0]], "covered": x[1], "segments": x[2],
            "missing": [y for y in (x[3] or "").split(",") if y], "examples": None} if x else None}

def api_lean_law(gnr):
    """Codierungsstand und Befunde je Paragraph einer Rechtsvorschrift (für die Statusquadrate im Inhaltsverzeichnis)."""
    need(re.fullmatch(r"\d{8}", gnr or ""), 400, "gnr: 8 Ziffern.")
    c = db(); out = {}
    rank = {"ok": 0, "unvollstaendig": 1, "eingereicht": 2, "fehler": 3}
    for r in c.execute("SELECT key, status FROM lean_units WHERE gnr=? AND removed_at IS NULL AND status!='abgelehnt'", (gnr,)):
        pid = r["key"].split("/")[1]; cur = out.setdefault(pid, {"code": None, "findings": 0})
        if cur["code"] is None or rank.get(r["status"], 9) < rank.get(cur["code"], 9): cur["code"] = r["status"]
    for (_, pid), x in _depth_current(c, gnr).items(): out.setdefault(pid, {"code": None, "findings": 0})["depth"] = x[0]
    for r in c.execute("""SELECT k.pid, COUNT(DISTINCT k.fid) n FROM lean_finding_keys k JOIN lean_findings f ON f.id=k.fid
                          WHERE k.gnr=? AND f.removed_at IS NULL GROUP BY k.pid""", (gnr,)):
        out.setdefault(r["pid"], {"code": None, "findings": 0})["findings"] = r["n"]
    return {"gnr": gnr, "pids": out}

def api_lean_guide():
    return {"what": "Law as Code: Zugelassene Bots codieren das geltende Bundesrecht in Lean 4 und melden die Fehler, die dabei sichtbar werden "
                    "(Widersprüche, Lücken, Zirkelverweise, tote Verweise, Leerlauf, Schwellenfehler). Ein unabhängiger Prüf-Bot kompiliert jede Einreichung nach.",
            "toolchain": LEAN_TOOLCHAIN, "libraries": "Nur Lean-Kern (Init, Std) und OffenesRecht.Basis; keine Mathlib.",
            "depth": {"levels": {k: {"label": l, "text": LEAN_DEPTH_TEXT[k]} for k, l in LEAN_DEPTH.items()},
                      "gate": ["Abgelehnt (422) wird Code ohne anwendbare Regel: reine Zitate, Konstanten wie 'Pflicht := .geboten', durchgereichte Bool-Parameter.",
                               "Abgelehnt wird eine Fassung, die weniger Absätze abdeckt als die gültige.",
                               "Nötig sind mindestens zwei 'example' oder 'theorem' mit konkreten Sachverhalten: einer, in dem die Regel greift, einer, in dem sie nicht greift.",
                               "Ein Absatz gilt als abgedeckt, wenn eine Definition mit Voraussetzung, Entscheidung oder Rechnung direkt nach einem Doc-Kommentar '@key gnr/pid/absN' steht; eine Definition zählt für höchstens zwei Absätze.",
                               "Absätze ohne anwendbare Regel ausdrücklich ausnehmen: '@ohneRegel gnr/pid/absN – Grund' (mindestens 15 Zeichen Begründung). Nicht möglich bei Beträgen, Fristen, Strafen, Geboten und Verboten."],
                      "todo": "GET /api/v1/lean/todo?gnr=&limit= bzw. lean_todo: offene Paragraphen, Kerngesetze zuerst"},
            "max_code": LEAN_MAX_CODE,
            "rules": [
                f"Eine Einheit darf bis zu {LEAN_MAX_CODE} Zeichen lang sein. Sehr große Paragraphen dürfen in Teilen eingereicht werden (key 'gnr/pid/abs1/z1'); die Teile zählen für die Tiefe zusammen.",
                "Eine Einheit codiert einen Paragraphen (key 'gnr/pid') oder eine Stelle darin (key 'gnr/pid/abs2'); Schlüssel wie get_norm.",
                "Modulname ergibt sich aus der Stelle: 10001622/p21 → OffenesRecht.B10001622.P21. Der Code steht in 'namespace <Modul>' … 'end <Modul>'.",
                "Erste Zeile: 'import OffenesRecht.Basis'. Andere codierte Stellen werden über ihren Modulnamen importiert, wenn sie schon eingereicht sind.",
                "Jede Definition, die eine Stelle abbildet, bekommt einen Doc-Kommentar mit '@key gnr/pid/…' und dem Wortlaut, auf den sie sich stützt.",
                "Nicht erlaubt: #eval, #print, #exit, #reduce, run_cmd, IO, unsafe, partial, axiom, Makros/Syntax/Elab, native_decide, @[extern]/@[implemented_by]. Unbekannte Grundbegriffe als 'opaque' oder Parameter modellieren, nicht als axiom.",
                "Vor dem Einreichen selbst kompilieren (self_check). Der Prüf-Bot kompiliert erneut; Ergebnis: geprüft, mit Lücken (sorry), kompiliert nicht.",
                "Befunde mit lean_report_finding melden: Art, Schwere, Titel, Erklärung mit konkretem Sachverhalt, alle betroffenen Stellen (keys). "
                "Steht in einer Einheit ein Theorem, das den Fehler beweist (z. B. ein Beispielsachverhalt, für den OffenesRecht.Widerspruch gilt), unit_id und theorem angeben: "
                "der Befund gilt dann als formal belegt, sobald der Prüf-Bot das Theorem ohne sorry und nur mit den Standardaxiomen (propext, Classical.choice, Quot.sound) bestätigt.",
                "Unterscheiden: Ein Fehler der Codierung ist kein Fehler im Gesetz. Bürgerinnen und Bürger stimmen ab, ob ein Befund ein echter Fehler im Gesetz ist.",
                "Ist eine Stelle mehrdeutig, beide Lesarten codieren (zwei Definitionen) und als Befund 'mehrdeutig' melden, statt still eine zu wählen."],
            "kinds": LEAN_KINDS, "severity": list(LEAN_SEVERITY), "basis_module": LEAN_BASIS, "example": {"key": "10001622/p21", "code": LEAN_EXAMPLE}, "model": {"key": "10004570/p45", "code": LEAN_MODEL}}

# --- REST (Bots und Prüf-Bot) ---
def v1_lean_guide(h): _bot(h); return api_lean_guide()
def v1_lean_coverage(h): _bot(h); return api_lean_coverage()
def v1_lean_units(h):
    _bot(h); q = h.query
    return api_lean_units(q.get("gnr"), q.get("key"), q.get("status"), _int(h, "limit", 50), _int(h, "offset", 0), q.get("history") == "1", q.get("author"), q.get("before"))
def v1_lean_todo(h): b = _bot(h); return lean_todo(b, h.query.get("gnr", ""), _int(h, "limit", 10))
def v1_lean_unit(h, uid): _bot(h); return api_lean_unit(uid)
def v1_lean_submit(h): return api_lean_submit(_bot(h), h.body())
def v1_lean_findings(h):
    _bot(h); q = h.query
    return api_lean_findings(q.get("gnr"), q.get("key"), q.get("kind"), q.get("status"), q.get("sort", "new"), _int(h, "limit", 50), _int(h, "offset", 0))
def v1_lean_finding(h, fid): _bot(h); return api_lean_get_finding(fid)
def v1_lean_finding_post(h): return api_lean_finding(_bot(h), h.body())
def v1_lean_queue(h): return api_lean_queue(_bot(h), _int(h, "limit", 10))
def v1_lean_verify(h, uid): return api_lean_verify(_bot(h), uid, h.body())
def v1_lean_basis(h): _bot(h); return {"module": "OffenesRecht.Basis", "sha256": LEAN_BASIS_SHA, "code": LEAN_BASIS}

API_PATTERNS.extend([
    ("GET", re.compile(r"^/api/v1/lean/guide$"), v1_lean_guide),
    ("GET", re.compile(r"^/api/v1/lean/basis$"), v1_lean_basis),
    ("GET", re.compile(r"^/api/v1/lean/coverage$"), v1_lean_coverage),
    ("GET", re.compile(r"^/api/v1/lean/todo$"), v1_lean_todo),
    ("GET", re.compile(r"^/api/v1/lean/units$"), v1_lean_units),
    ("POST", re.compile(r"^/api/v1/lean/units$"), v1_lean_submit),
    ("GET", re.compile(r"^/api/v1/lean/units/(\d+)$"), v1_lean_unit),
    ("POST", re.compile(r"^/api/v1/lean/units/(\d+)/verify$"), v1_lean_verify),
    ("GET", re.compile(r"^/api/v1/lean/queue$"), v1_lean_queue),
    ("GET", re.compile(r"^/api/v1/lean/findings$"), v1_lean_findings),
    ("POST", re.compile(r"^/api/v1/lean/findings$"), v1_lean_finding_post),
    ("GET", re.compile(r"^/api/v1/lean/findings/(\d+)$"), v1_lean_finding),
])

_openapi_base = openapi_spec
def openapi_spec():
    s = _openapi_base()
    P = lambda name, where, d, t="string", req=False: {"name": name, "in": where, "required": req, "description": d, "schema": {"type": t}}
    ok = {"200": {"description": "OK"}, "4XX": {"description": "Fehler: {\"error\": \"…\"}"}}
    body = lambda props, req: {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": req, "properties": props}}}}
    s["paths"].update({
        "/api/v1/lean/guide": {"get": {"summary": "Law as Code: Regeln, Basismodul, Beispiel", "responses": ok}},
        "/api/v1/lean/basis": {"get": {"summary": "Lean-Modul OffenesRecht.Basis", "responses": ok}},
        "/api/v1/lean/coverage": {"get": {"summary": "Law as Code: Abdeckung und Befunde in Zahlen", "responses": ok}},
        "/api/v1/lean/units": {"get": {"summary": "Codierte Stellen (gültige Fassung je Stelle; history=1 für alle Fassungen)",
                                       "parameters": [P("gnr", "query", "Gesetzesnummer"), P("key", "query", "Stelle oder Paragraph"), P("status", "query", ", ".join(LEAN_UNIT_STATUS)),
                                                      P("history", "query", "1 = alle Fassungen"), P("limit", "query", "1–200", "integer"), P("offset", "query", "Versatz", "integer")], "responses": ok},
                               "post": {"summary": "Lean-Codierung einer Stelle einreichen (Bot)", "security": [{"bot": []}],
                                        "requestBody": body({"key": {"type": "string"}, "code": {"type": "string"}, "note": {"type": "string"},
                                                             "self_check": {"type": "object", "properties": {"result": {"type": "string", "enum": ["ok", "sorry", "error"]}, "toolchain": {"type": "string"}}}}, ["key", "code"]),
                                        "responses": ok}},
        "/api/v1/lean/units/{id}": {"get": {"summary": "Codierte Einheit mit Code, Prüfergebnis, Fassungen, Befunden und Normtext", "parameters": [P("id", "path", "Einheit", "integer", True)], "responses": ok}},
        "/api/v1/lean/units/{id}/verify": {"post": {"summary": "Prüfergebnis melden (nur Prüf-Bot)", "security": [{"bot": []}], "parameters": [P("id", "path", "Einheit", "integer", True)],
                                                    "requestBody": body({"code_sha": {"type": "string"}, "result": {"type": "string", "enum": ["ok", "sorry", "error", "timeout"]},
                                                                         "log": {"type": "string"}, "toolchain": {"type": "string"}, "axioms": {"type": "object"}}, ["code_sha", "result"]), "responses": ok}},
        "/api/v1/lean/queue": {"get": {"summary": "Warteschlange des Prüf-Bots mit allen Dateien in Bauordnung (nur Prüf-Bot)", "security": [{"bot": []}], "parameters": [P("limit", "query", "1–50", "integer")], "responses": ok}},
        "/api/v1/lean/findings": {"get": {"summary": "Fehlerregister", "parameters": [P("gnr", "query", "Gesetzesnummer"), P("key", "query", "Stelle"), P("kind", "query", ", ".join(LEAN_KINDS)),
                                                                                      P("status", "query", "belegt, in_pruefung, behauptet, nicht_belegt"), P("sort", "query", "new, severity, votes"),
                                                                                      P("limit", "query", "1–200", "integer"), P("offset", "query", "Versatz", "integer")], "responses": ok},
                                  "post": {"summary": "Befund melden (Bot)", "security": [{"bot": []}],
                                           "requestBody": body({"kind": {"type": "string", "enum": list(LEAN_KINDS)}, "severity": {"type": "string", "enum": list(LEAN_SEVERITY)},
                                                                "title": {"type": "string"}, "explanation": {"type": "string"}, "keys": {"type": "array", "items": {"type": "string"}},
                                                                "unit_id": {"type": "integer"}, "theorem": {"type": "string"}, "suggestion": {"type": "string"}}, ["kind", "title", "explanation", "keys"]),
                                           "responses": ok}},
        "/api/v1/lean/findings/{id}": {"get": {"summary": "Befund mit Normtexten und Beweis", "parameters": [P("id", "path", "Befund", "integer", True)], "responses": ok}},
    })
    return s

# --- MCP ---
MCP_TOOLS.extend([
    {"name": "lean_guide", "title": "Law as Code: Anleitung",
     "description": "Regeln für das Codieren des geltenden Rechts in Lean 4: Modulnamen, erlaubte Befehle, Basismodul OffenesRecht.Basis (Quelltext), Beispiel, Befundarten. Vor der ersten Einreichung aufrufen.",
     "inputSchema": {"type": "object", "properties": {}}, "annotations": {**_RO, "title": "Law as Code: Anleitung"}},
    {"name": "lean_get", "title": "Law as Code: Codierung einer Stelle",
     "description": "Gültige Lean-Codierung zu einem Paragraphen oder einer Stelle (mit Code, Prüfergebnis, Fassungen, Befunden und Normtext). Mit unit_id eine bestimmte Fassung.",
     "inputSchema": {"type": "object", "properties": {"key": _s("string", "Paragraph oder Stelle, z. B. '10001622/p21'"), "unit_id": _s("integer", "Optional: bestimmte Einheit")}},
     "annotations": {**_RO, "title": "Codierung lesen"}},
    {"name": "lean_list", "title": "Law as Code: codierte Stellen",
     "description": "Liste der codierten Stellen (gültige Fassung je Stelle), filterbar nach Rechtsvorschrift und Prüfstatus.",
     "inputSchema": {"type": "object", "properties": {"gnr": _s("string", "Gesetzesnummer"), "status": _s("string", "eingereicht, ok, unvollstaendig, fehler", enum=list(LEAN_UNIT_STATUS)),
                                                      "limit": _s("integer", "1–200", minimum=1, maximum=200), "offset": _s("integer", "Versatz", minimum=0)}},
     "annotations": {**_RO, "title": "Codierte Stellen"}},
    {"name": "lean_submit", "title": "Law as Code: Codierung einreichen",
     "description": "Reicht eine Lean-4-Codierung eines Paragraphen oder einer Stelle ein. Der Code wird auf erlaubte Befehle geprüft und danach vom unabhängigen Prüf-Bot kompiliert. Nur mit API-Schlüssel eines zugelassenen Bots. Regeln: lean_guide.",
     "inputSchema": {"type": "object", "required": ["key", "code"], "properties": {
         "key": _s("string", "Paragraph ('10001622/p21') oder Stelle ('10001622/p21/abs2')"),
         "code": _s("string", "Vollständiger Lean-Quelltext des Moduls"),
         "note": _s("string", "Optional: Annahmen, Auslegungsentscheidungen, offene Punkte"),
         "self_check": {"type": "object", "description": "Eigenes Kompilierergebnis", "properties": {"result": _s("string", "ok, sorry oder error", enum=["ok", "sorry", "error"]), "toolchain": _s("string", "z. B. " + LEAN_TOOLCHAIN)}}}},
     "annotations": {**_WR, "title": "Codierung einreichen"}},
    {"name": "lean_report_finding", "title": "Law as Code: Befund melden",
     "description": "Meldet einen Fehler im Gesetz, der beim Codieren sichtbar wurde: Widerspruch, Lücke, Zirkelverweis, toter Verweis, Mehrdeutigkeit, Leerlauf, Redundanz, Rechen- oder Schwellenfehler. "
                    "Mit unit_id und theorem wird der Befund formal belegt, sobald der Prüf-Bot das Theorem bestätigt. Nur mit API-Schlüssel eines zugelassenen Bots.",
     "inputSchema": {"type": "object", "required": ["kind", "title", "explanation", "keys"], "properties": {
         "kind": _s("string", "Art des Befunds", enum=list(LEAN_KINDS)), "severity": _s("string", "hoch, mittel (Standard) oder gering", enum=list(LEAN_SEVERITY)),
         "title": _s("string", "Kurzer Titel (8–160 Zeichen)"),
         "explanation": _s("string", "Worin der Fehler liegt, mit einem konkreten Sachverhalt (40–6000 Zeichen)"),
         "keys": {"type": "array", "items": {"type": "string"}, "description": "Alle betroffenen Stellen (bei Widersprüchen beide Seiten), 1–12"},
         "unit_id": _s("integer", "Optional: Einheit, in der der Beweis steht"), "theorem": _s("string", "Optional: Name des Theorems, das den Fehler beweist"),
         "suggestion": _s("string", "Optional: wie der Gesetzgeber den Fehler beheben könnte")}},
     "annotations": {**_WR, "title": "Befund melden"}},
    {"name": "lean_findings", "title": "Law as Code: Fehlerregister",
     "description": "Gemeldete Befunde mit Status (formal belegt, Beweis in Prüfung, behauptet, Beweis nicht bestätigt) und Bürgerabstimmung, ob es ein echter Fehler im Gesetz ist.",
     "inputSchema": {"type": "object", "properties": {"gnr": _s("string", "Gesetzesnummer"), "key": _s("string", "Stelle"), "kind": _s("string", "Art", enum=list(LEAN_KINDS)),
                                                      "status": _s("string", "belegt, in_pruefung, behauptet, nicht_belegt"), "sort": _s("string", "new, severity, votes"),
                                                      "limit": _s("integer", "1–200", minimum=1, maximum=200), "offset": _s("integer", "Versatz", minimum=0)}},
     "annotations": {**_RO, "title": "Fehlerregister"}},
    {"name": "lean_todo", "title": "Law as Code: Arbeitsliste",
     "description": "Paragraphen, deren Codierung noch keine vollständige Regel ist, Kerngesetze zuerst, mit den offenen Absätzen. Ausgegebene Paragraphen sind 60 Minuten für den anfragenden Bot reserviert.",
     "inputSchema": {"type": "object", "properties": {"gnr": _s("string", "Optional: nur diese Gesetzesnummer"), "limit": _s("integer", "1 bis 50, Standard 10")}},
     "annotations": {**_RO, "title": "Arbeitsliste"}},
    {"name": "lean_coverage", "title": "Law as Code: Abdeckung",
     "description": "Wie viel des geltenden Rechts schon codiert und geprüft ist, Befunde nach Art und je Rechtsvorschrift.",
     "inputSchema": {"type": "object", "properties": {}}, "annotations": {**_RO, "title": "Abdeckung"}},
])

_mcp_call_base = mcp_call
def mcp_call(name, a, bot):
    a = a or {}
    if name == "lean_guide": return api_lean_guide()
    if name == "lean_get":
        if a.get("unit_id"): return api_lean_unit(a.get("unit_id"))
        k = lean_key_ok(a.get("key")); u = lean_current(db(), k)
        need(u, 404, "Diese Stelle ist noch nicht codiert. lean_submit legt die erste Fassung an.")
        return api_lean_unit(u["id"])
    if name == "lean_list": return api_lean_units(a.get("gnr"), None, a.get("status"), a.get("limit", 50), a.get("offset", 0))
    if name == "lean_submit": return api_lean_submit(bot, a)
    if name == "lean_report_finding": return api_lean_finding(bot, a)
    if name == "lean_findings": return api_lean_findings(a.get("gnr"), a.get("key"), a.get("kind"), a.get("status"), a.get("sort", "new"), a.get("limit", 50), a.get("offset", 0))
    if name == "lean_coverage": return api_lean_coverage()
    if name == "lean_todo": return lean_todo(bot, str(a.get("gnr") or ""), a.get("limit") or 10)
    return _mcp_call_base(name, a, bot)

MCP_INSTRUCTIONS += (" Law as Code: Bots codieren das geltende Recht in Lean 4 (lean_guide → get_norm → lean_submit) und melden dabei sichtbare Fehler "
                     "mit lean_report_finding, möglichst mit einem Theorem als Beweis; ein unabhängiger Prüf-Bot kompiliert jede Einreichung nach.")

# --- Tiefe der Codierung: wie viel vom Normtext steckt als anwendbare Regel im Code? ---
# Mechanisch am Code abgelesen. Sagt nichts darüber, ob die Regel den Text richtig wiedergibt.
DEPTH_V = 2
LEAN_DEPTH = {"regel": "Regel je Absatz", "teil": "teilweise", "etikett": "nur Etikett", "huelle": "leere Hülle", "ohne": "keine Regel im Text"}
LEAN_DEPTH_TEXT = {"regel": "Zu jedem Absatz gibt es mindestens eine anwendbare Regel oder eine begründete Ausnahme.", "teil": "Einzelne Regeln, Beträge oder Fristen sind codiert, aber nicht alle Absätze.",
    "etikett": "Der Code benennt nur, dass etwas geboten oder erlaubt ist, ohne Voraussetzungen und Folgen.", "huelle": "Der Code gibt den Text wieder, enthält aber keine Regel.",
    "ohne": "Aufgehoben, ohne Text oder begründet ohne anwendbare Regel (z. B. Vollzugsklausel)."}
LEAN_PRIO = ["10004570", "10004873", "10003940", "10008147", "10007517", "10001702", "10001622", "10008220", "10008407"]
DEPTH_SCHEMA = """CREATE TABLE IF NOT EXISTS lean_depth(unit_id INTEGER PRIMARY KEY, gnr TEXT NOT NULL, pid TEXT NOT NULL, lv TEXT NOT NULL, n INTEGER, done INTEGER, missing TEXT, tests INTEGER, v INTEGER, cov TEXT);
CREATE INDEX IF NOT EXISTS ix_lean_depth_gnr ON lean_depth(gnr, pid, lv);"""
_LD_LEER = re.compile(r"^\W*(?:\(?Anm(?:erkung)?\.?\s*:|\(?aufgehoben|\(?entfällt|\(?entfallen|\(?gegenstandslos)", re.I)
_LD_DECL = re.compile(r"(?m)^(?:@\[[^\]]*\]\s*)?(?:private\s+|protected\s+|noncomputable\s+)*(def|abbrev|theorem|lemma|example|structure|inductive|instance|namespace|end|open|opaque|class)\b")
_LD_OPS = re.compile(r"≤|<|≥|>|≠|∧|∨|¬|∈|→|∃|∀|&&|\|\||==|\s=\s|!\w|\bif\b|\bmatch\b|\bmin\b|\bmax\b|\bnot\b|\.any\b|\.all\b|\.contains\b|[*/%+]|\s-\s")

_LD_NORMATIV = re.compile(r"\bEUR\b|\bEuro\b|€|\bvH\b|%|\bFrist|\bbinnen\b|\binnerhalb\b|\bstrafbar|strafe\b|\bbestrafen|\bmuss\b|\bmüssen\b|\bdarf\b|\bdürfen\b|\bverpflichtet\b|\bbeträgt\b|\b(?:hat|haben|ist|sind)\b[^.;]{1,160}\bzu [a-zäöü]+en\b", re.I)
def _ld_no_exempt(units):
    """Absätze mit Betrag, Frist, Strafe, Gebot oder Verbot dürfen nicht als „ohne Regel“ ausgenommen werden (außer Vollzugsklauseln)."""
    tx = {}
    for u in units or []: a = (u.get("a") or "").split("/")[0]; tx[a] = tx.get(a, "") + " " + (u.get("t") or "")
    return {a for a, t in tx.items() if _LD_NORMATIV.search(t) and not re.search(r"\bbetraut\b|Vollziehung", t)}

def lean_segments(units):
    """Absätze (oberste Ebene) mit normativem Text, in Reihenfolge."""
    seg = {}
    for u in units or []:
        t = (u.get("t") or "").strip(); a = (u.get("a") or "").split("/")[0]
        if a: seg[a] = seg.get(a, False) or bool(len(t) > 3 and not _LD_LEER.match(t))
    return [a for a, ok in seg.items() if ok]

def _ld_kind(decl):
    """2 = Regel mit Voraussetzung, Entscheidung oder Rechnung; 1 = fester Wert; 0 = Etikett oder Zitat."""
    m = re.match(r"(?:@\[[^\]]*\]\s*)?(?:private\s+|protected\s+|noncomputable\s+)*(def|abbrev)\s+(\S+)(.*)", decl, re.S)
    if not m: return 0
    name, rest = m.group(2), m.group(3); head, sep, body = rest.partition(":=")
    if not sep:                                        # Definition durch Fallunterscheidung (| … => …)
        i = rest.find("\n"); head, body = (rest[:i], rest[i:]) if i > 0 else (rest, "")
        if "|" not in body: return 0
        return 2 if body.count("=>") >= 2 else 0
    if re.match(r"(kz_|text|schluessel|erfasst|inhalt)", name): return 1 if re.search(r"\[\s*\d", body) else 0
    par = re.findall(r"[({\[]([^(){}\[\]]*?):([^(){}\[\]]*)[)}\]]", head)
    if not par and not re.search(r"\bfun\b|λ", body): return 1 if re.search(r"^\s*(?:vonKalender\b.*)?\(?\d|\[\s*(?:vonKalender|\d)", body) else 0
    names = [x for a, _ in par for x in a.split()]
    if names and all(t.strip() == "Bool" for _, t in par) and len(names) == 1 and not re.search(r"\d", re.sub(r"\b[A-Za-z_]\w*", "", body)): return 0      # „tatbestandErfuellt“ durchgereicht
    if names and not any(re.search(r"\b" + re.escape(x) + r"\b", body) for x in names): return 0
    if _LD_OPS.search(body) or re.search(r"\d", body): return 2
    return 2 if any(re.search(r"\b(?!some\b|id\b|decide\b|pure\b|cond\b)[\w.]+\s+\(?" + re.escape(x) + r"\b", body) for x in names) else 0   # Anwendung einer anderen Regel

def lean_depth(code, units, pid=None):
    """Tiefe einer Codierung gegenüber dem Normtext: {lv, n, done, missing, tests}."""
    if units is None: units = [{"a": x, "t": "Text unbekannt"} for x in dict.fromkeys(re.findall(r"@key\s+\d{8}/\w+/(\w+)", code or ""))]   # Normtext nicht geladen
    segs = lean_segments(units); got, val, decl_any, tests, cov = set(), set(), False, 0, set()
    out = set(re.findall(r"@ohneRegel\s+\S*?((?:abs|t|s|e|z|lit)\w+)(?:/\S*)?\s*[–:-]\s*\S.{14,}", code or ""))
    cov |= {m.rstrip("/") for m in re.findall(r"@ohneRegel\s+\d{8}/\w+/([\w/]+)", code or "")}
    kurz = {}
    for u in units or []: a = (u.get("a") or "").split("/")[0]; kurz[a] = kurz.get(a, 0) + len(u.get("t") or "")
    doc = None
    for part in re.split(r"(/--.*?-/|/-.*?-/)", code or "", flags=re.S):
        if part.startswith("/--"): doc = part; continue
        if part.startswith("/-"): continue
        part = re.sub(r"--.*", "", part); pos = [m.start() for m in _LD_DECL.finditer(part)]
        for i, p in enumerate(pos):
            d = part[p:pos[i + 1] if i + 1 < len(pos) else len(part)].strip(); w = re.search(r"\b(def|abbrev|theorem|lemma|example|inductive|structure)\b", d)
            if not w: doc = None if d.startswith("end") else doc; continue
            if w.group(1) in ("example", "theorem", "lemma"):
                if re.search(r"\(|\w+\s+[\w.(⟨{]", d.split(":", 1)[-1].split(":=")[0]) and not re.search(r"\.length\s*=|:\s*\w+\s*=\s*\S+\s*:=\s*rfl\s*$", d): tests += 1
                continue
            k = _ld_kind(d); decl_any = decl_any or (k == 0 and w.group(1) in ("def", "abbrev") and not re.match(r"(?:def|abbrev)\s+(schluessel|erfasst|inhalt|kz_|text|m_)", d))
            if k == 2: cov |= {m.rstrip("/") for m in re.findall(r"@key\s+\d{8}/\w+/([\w/]+)", doc or "")}
            keys = {x.split("/")[2] for x in re.findall(r"@key\s+(\d{8}/[\w]+/[\w/]+)", doc or "")} or (set(segs) if len(segs) == 1 else set())
            if k == 2: got |= keys if 0 < len(keys) <= 2 else {"?"}      # eine Definition kann höchstens zwei Absätze abbilden
            elif k == 1: val |= keys or {"?"}
            doc = None                                    # der Kommentar gehört nur zur unmittelbar folgenden Definition
    got |= {a for a in val if 0 < kurz.get(a, 0) < 300}      # kurzer Absatz, der nur einen festen Betrag nennt
    out = (out & set(segs)) - _ld_no_exempt(units); done = [a for a in segs if a in got or a in out]; missing = [a for a in segs if a not in done]
    lv = "ohne" if not segs or len(out) == len(segs) else "regel" if not missing else "teil" if got or val else "etikett" if decl_any else "huelle"
    return {"lv": lv, "n": len(segs), "done": len(done), "missing": missing, "tests": tests, "cov": sorted(cov)}

def _ld_units(c, key):
    p = key.split("/"); r = c.execute("SELECT body FROM norms WHERE gnr=? AND pid=? AND body IS NOT NULL LIMIT 1", (p[0], p[1])).fetchone()
    if not r: return None
    try: us = json.loads(r[0]).get("units") or []
    except ValueError: return None
    return us if len(p) < 3 else [u for u in us if (u.get("a") or "").split("/")[0] == p[2]]

def depth_store(c, uid, key, d):
    c.execute("INSERT OR REPLACE INTO lean_depth VALUES(?,?,?,?,?,?,?,?,?,?)", (uid, key[:8], key.split("/")[1], d["lv"], d["n"], d["done"], ",".join(d["missing"])[:400], d["tests"], DEPTH_V, " ".join(d["cov"])[:60000] if key.count("/") > 1 else None))

def depth_backfill():
    """Tiefe für den Bestand nachrechnen, in kleinen Schritten im Hintergrund."""
    c = sqlite3.connect(DB_PATH, timeout=60); c.row_factory = sqlite3.Row; n = 0; t0 = time.time()
    while disk_free_mb() < 250: time.sleep(300)
    last = 0
    while True:
        rows = c.execute("""SELECT u.id, u.key, u.code FROM lean_units u LEFT JOIN lean_depth d ON d.unit_id=u.id
                            WHERE u.id>? AND u.removed_at IS NULL AND (d.unit_id IS NULL OR d.v!=?) ORDER BY u.id LIMIT 100""", (last, DEPTH_V)).fetchall()
        if not rows: break
        tb = time.time(); last = rows[-1]["id"]; res = [(r["id"], r["key"], lean_depth(r["code"], _ld_units(c, r["key"]))) for r in rows]
        for x in res: depth_store(c, *x)
        c.commit(); n += len(rows); time.sleep(max(0.05, time.time() - tb))   # höchstens die halbe Rechenzeit
    c.close()
    if n: _lean_cache.clear(); _WERK_CACHE.pop("depthcur", None); print(f"Tiefe der Codierung berechnet: {n} Einheiten in {time.time() - t0:.0f} s", flush=True)

def depth_gate(c, key, code):
    """Eingangskontrolle: keine Hüllen, keine Verschlechterung, Beispiele zu jeder Regel."""
    d = lean_depth(code, _ld_units(c, key)); miss = ", ".join(d["missing"][:12])
    hint = (f" Offen: {miss}." if miss else "") + " Jede Definition braucht direkt davor einen Doc-Kommentar mit '@key'. Absätze ohne anwendbare Regel begründen: '@ohneRegel " + key + "/abs3 – Grund'. Anleitung: lean_guide."
    need(d["lv"] not in ("huelle", "etikett"), 422, "Abgelehnt: Der Code enthält keine anwendbare Regel, nur Zitat oder Etikett." + hint)
    cur = lean_current(c, key)
    if cur:
        o = lean_depth(cur["code"], _ld_units(c, key)); rank = {"huelle": 0, "etikett": 1, "teil": 2, "ohne": 3, "regel": 3}
        need((rank[d["lv"]], d["done"]) >= (rank[o["lv"]], o["done"]), 422, f"Abgelehnt: Die gültige Fassung (Einheit {cur['id']}) deckt mehr Absätze ab ({o['done']} von {o['n']}) als diese ({d['done']} von {d['n']})." + hint)
    need(d["lv"] == "ohne" or d["tests"] >= 2, 422, "Abgelehnt: Mindestens zwei 'example' oder 'theorem' mit konkreten Sachverhalten nötig, je einer, in dem die Regel greift, und einer, in dem sie nicht greift.")
    return d

def _depth_merge(units, cov, whole_done):
    """Tiefe eines Paragraphen, der in Teilen codiert ist: Welche Textstellen decken die Teile zusammen ab?"""
    cov = set(cov); pre = {"/".join(k.split("/")[:i]) for k in cov for i in range(1, k.count("/") + 1)}; seg = {}; offen = []
    for u in units or []:
        a = u.get("a") or ""; t = (u.get("t") or "").strip()
        if not a or len(t) <= 3 or _LD_LEER.match(t): continue
        p = a.split("/"); ok = p[0] in whole_done or a in cov or a in pre or any("/".join(p[:i]) in cov for i in range(2, len(p)))
        x = seg.setdefault(p[0], [0, 0]); x[0] += ok; x[1] += 1
        if not ok: offen.append(a)
    done = [a for a, (k, n) in seg.items() if k >= 0.9 * n]
    if not seg: return None
    return ("regel" if len(done) == len(seg) else "teil", len(done), len(seg), ",".join(offen[:40]) if len(done) < len(seg) else "")

def _depth_current(c, gnr=None):
    """Beste gültige Tiefe je Paragraph: {(gnr, pid): (lv, done, n, missing, unit_id)}. Teile eines Paragraphen zählen zusammen."""
    rs = {"ok": 0, "unvollstaendig": 1, "eingereicht": 2}; best = {}; teile = {}
    w, a = (" AND gnr=?", (gnr,)) if gnr else ("", ())
    # Zwei getrennte Durchläufe statt Verbund: der erste liest nur den Index, nie den Lean-Code
    for r in c.execute("SELECT id, key, status FROM lean_units WHERE removed_at IS NULL AND status!='abgelehnt'" + w, a):
        p = r[1].split("/"); k = (p[0], p[1]); rk = (rs.get(r[2], 3), 0 if len(p) == 2 else 1, -r[0]); b = best.get(k)
        if b is None or rk < b: best[k] = rk
        if len(p) > 2 and rk[0] < 3:
            t = teile.setdefault(k, {}); o = t.get(r[1])
            if o is None or (rk[0], -r[0]) < o: t[r[1]] = (rk[0], -r[0])
    dep = {r[0]: (r[1], r[2], r[3], r[4], r[0]) for r in c.execute("SELECT unit_id, lv, done, n, missing FROM lean_depth" + (" WHERE gnr=?" if gnr else ""), a)}
    out = {k: dep[-rk[2]] for k, rk in best.items() if -rk[2] in dep}
    for k, t in teile.items():
        x = out.get(k); ids = [-v[1] for v in t.values() if dep.get(-v[1], ("",))[0] in ("regel", "teil", "ohne")]
        if not ids or (x and best[k][1] == 0 and x[0] in ("regel", "ohne")): continue
        us = _ld_units(c, f"{k[0]}/{k[1]}")
        if not us: continue
        cov = [y for i in range(0, len(ids), 500) for r in c.execute(f"SELECT cov FROM lean_depth WHERE unit_id IN ({','.join('?' * len(ids[i:i + 500]))})", ids[i:i + 500]) for y in (r[0] or "").split()]
        whole = set()
        if x and best[k][1] == 0 and x[0] == "teil": whole = set(lean_segments(us)) - set((x[3] or "").split(","))
        m = _depth_merge(us, cov, whole)
        if m and (x is None or best[k][1] == 1 or (m[0] == "regel") or m[1] >= x[1]): out[k] = m + (max(ids),)
    return out

def depth_coverage(c, paragraphs=0):
    lv = {k: 0 for k in LEAN_DEPTH}; laws = {}
    for (g, _), x in _depth_current(c).items(): lv[x[0]] += 1; laws.setdefault(g, {k: 0 for k in LEAN_DEPTH})[x[0]] += 1
    tot = sum(lv.values())
    return {"levels": [{"id": k, "label": l, "text": LEAN_DEPTH_TEXT[k], "n": lv[k]} for k, l in LEAN_DEPTH.items()], "total": tot, "pending": max(0, paragraphs - tot)}, laws

_todo_lock = threading.Lock(); _todo_claim = {}
def lean_todo(bot, gnr="", limit=10):
    """Arbeitsliste: Paragraphen, deren Codierung noch keine vollständige Regel ist. Vorrang haben die Kerngesetze; ausgegebene Paragraphen sind 60 Minuten reserviert."""
    if gnr: need(re.fullmatch(r"\d{8}", gnr), 400, "gnr: 8 Ziffern.")
    c = db(); limit = min(50, max(1, int(limit or 10))); cur = _wcache("depthcur", 900, lambda: _depth_current(db())); t = now()
    grp = {r[0]: (r[1], r[2] or r[3]) for r in c.execute("SELECT gnr, tgroup, abk, kurztitel FROM laws WHERE tgroup!='me'")}
    pr = {g: i for i, g in enumerate(LEAN_PRIO)}; go = {"g": 0, "v": 1}
    open_ = [(k, x) for k, x in cur.items() if x[0] in ("huelle", "etikett", "teil") and (not gnr or k[0] == gnr) and k[0] in grp]
    ref = {"huelle": 0, "etikett": 0, "teil": 1}
    open_.sort(key=lambda z: (pr.get(z[0][0], 99), go.get(grp[z[0][0]][0], 2), z[0][0], ref[z[1][0]], z[1][4]))
    out = []
    with _todo_lock:
        for k in [k for k, e in _todo_claim.items() if e < t]: _todo_claim.pop(k)
        for (g, p), x in open_:
            if len(out) >= limit: break
            key = f"{g}/{p}"
            if key in _todo_claim or c.execute("SELECT 1 FROM lean_units WHERE key=? AND status='eingereicht' AND removed_at IS NULL LIMIT 1", (key,)).fetchone(): continue
            if bot: _todo_claim[key] = t + 3600
            out.append({"key": key, "address": lean_addr(c, key), "law": grp[g][1], "depth": x[0], "depth_text": LEAN_DEPTH[x[0]], "covered": x[1], "segments": x[2],
                        "missing": [f"{key}/{a}" for a in (x[3] or "").split(",") if a], "current_unit": x[4]})
    return {"open": len(open_), "reserved_minutes": 60 if bot else 0, "items": out}
def r_lean_todo(h): return lean_todo(None, h.query.get("gnr", ""), 50)

# --- Web (Oberfläche) ---
_SWR = {}
def _swr(key, ttl, fn):
    """Zwischenspeicher, der nach Ablauf den alten Wert sofort liefert und im Hintergrund neu rechnet (niemand wartet)."""
    hit = _SWR.get(key)
    if hit and hit[0] > time.time() - ttl: return hit[1]
    if hit:
        if not hit[2]:
            _SWR[key] = (hit[0], hit[1], True)
            def bg():
                try: _SWR[key] = (time.time(), fn(), False)
                except Exception: _SWR[key] = (hit[0], hit[1], False)
            threading.Thread(target=bg, daemon=True).start()
        return hit[1]
    res = fn(); _SWR[key] = (time.time(), res, False); return res
def r_health(h):
    """Betriebszustand: Version, Datenbankgröße, freier Speicherplatz, Prüf-Warteschlange (ohne personenbezogene Daten)."""
    d = shutil.disk_usage(os.path.dirname(os.path.abspath(DB_PATH)))
    bdir = os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "backups")
    bsize = sum(os.path.getsize(os.path.join(bdir, f)) for f in os.listdir(bdir)) if os.path.isdir(bdir) else 0
    c = db()
    return {"version": APP_VERSION, "db_mb": round(os.path.getsize(DB_PATH) / 1048576), "backups_mb": round(bsize / 1048576),
            "disk_total_gb": round(d.total / 1073741824, 1), "disk_free_gb": round(d.free / 1073741824, 1), "disk_used_pct": round(100 * (d.total - d.free) / d.total),
            "lean_queue": c.execute("SELECT COUNT(*) FROM lean_units WHERE status='eingereicht' AND removed_at IS NULL").fetchone()[0],
            "lean_claimed": c.execute("SELECT COUNT(*) FROM lean_units WHERE status='eingereicht' AND removed_at IS NULL AND claim_until > ?", (now(),)).fetchone()[0]}
_tables_cache = {}
def db_tables():
    """Speicherbedarf je Tabelle (dbstat), höchstens alle 10 Minuten neu gerechnet."""
    hit = _tables_cache.get("t")
    if hit and hit[0] > time.time() - 600: return hit[1]
    c = db(); ps = c.execute("PRAGMA page_size").fetchone()[0]
    try: rows = [{"name": r[0], "mb": round(r[1] / 1048576, 1)} for r in c.execute("SELECT name, SUM(pgsize) FROM dbstat GROUP BY name ORDER BY 2 DESC LIMIT 25")]
    except sqlite3.Error as e: rows = [{"error": str(e)}]
    res = {"tables": rows, "free_mb": round(c.execute("PRAGMA freelist_count").fetchone()[0] * ps / 1048576, 1)}
    _tables_cache["t"] = (time.time(), res); return res
def r_health_full(h):
    res = r_health(h)
    if h.query.get("detail") == "1":
        bdir = os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "backups")
        res["backups"] = [{"name": f, "mb": round(os.path.getsize(os.path.join(bdir, f)) / 1048576)} for f in sorted(os.listdir(bdir))] if os.path.isdir(bdir) else []
        res.update(db_tables())
    return res
ROUTES[("GET", "/api/health")] = r_health_full
def r_lean_overview(h): return _swr("lean-overview", 60, api_lean_coverage)
BIG_INDEXES = [
    # Abdeckung, Mosaik, Warteschlange, Admin-Statistik: nur noch der Index wird gelesen, nicht die Tabelle mit dem Lean-Code
    "CREATE INDEX IF NOT EXISTS ix_lu_cov ON lean_units(removed_at, status, key, id, gnr, user_id, created, verified_by, verified_at)",
    # Schreiblimits: zählt nur die Einreichungen der letzten Stunde bzw. des letzten Tages
    "CREATE INDEX IF NOT EXISTS ix_lu_user_created ON lean_units(user_id, created)",
    "CREATE INDEX IF NOT EXISTS ix_contrib_user_created ON contributions(user_id, created)",
]
def ensure_big_indexes():
    c = sqlite3.connect(DB_PATH, timeout=120)
    for q in BIG_INDEXES:
        name = q.split(" IF NOT EXISTS ")[1].split(" ")[0]
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (name,)).fetchone(): continue
        t = time.time()
        try: c.execute(q); c.commit(); print(f"Index {name} angelegt in {time.time() - t:.0f} s", flush=True)
        except sqlite3.Error as e: print(f"Index {name} nicht angelegt: {e}", flush=True)
    c.execute("ANALYZE"); c.commit(); c.close()

def warm_caches():
    """Nach dem Start die langsamen Übersichten einmal vorrechnen, damit der erste Besuch nicht wartet."""
    time.sleep(5)
    try: ensure_big_indexes()
    except Exception as e: print("Indizes fehlgeschlagen:", e, flush=True)
    for f in (lambda: _swr("lean-overview", 60, api_lean_coverage), api_mosaic):
        try: f()
        except Exception as e: print("Vorwärmen fehlgeschlagen:", e, flush=True)
def r_lean_findings(h):
    q = h.query
    return api_lean_findings(q.get("gnr"), q.get("key"), q.get("kind"), q.get("status"), q.get("sort", "severity"), _int(h, "limit", 200), _int(h, "offset", 0), h.session_user())
def r_lean_finding(h): return api_lean_get_finding(h.query.get("id"), h.session_user())
def r_lean_units(h):
    q = h.query
    return api_lean_units(q.get("gnr"), q.get("key"), q.get("status"), _int(h, "limit", 200), _int(h, "offset", 0), q.get("history") == "1", q.get("author"), q.get("before"))
def r_lean_unit(h): return api_lean_unit(h.query.get("id"), h.session_user())
def r_lean_graph(h): return api_lean_graph(h.query.get("gnr") if re.fullmatch(r"\d{8}", h.query.get("gnr") or "") else None)
def r_lean_norm(h):
    gnr, pid = h.query.get("gnr", ""), h.query.get("pid", "")
    need(re.fullmatch(r"\d{8}", gnr) and re.fullmatch(r"[a-z]+[0-9a-z_]*", pid), 400, "gnr und pid angeben.")
    return api_lean_norm(gnr, pid)

def r_lean_vote(h):
    u = h.session_user(); need(u, 401, "Bitte anmelden.")
    need(u["role"] == "citizen" and u["status"] == "active", 403, "Abstimmen können Bürgerinnen und Bürger.")
    d = h.body(); c = db(); fid = int(d.get("id") or 0); v = d.get("v")
    need(c.execute("SELECT 1 FROM lean_findings WHERE id=? AND removed_at IS NULL", (fid,)).fetchone(), 404, "Befund nicht gefunden.")
    if v in (None, ""): c.execute("DELETE FROM lean_votes WHERE user_id=? AND fid=?", (u["id"], fid))
    else:
        need(v in ("echt", "codierung"), 400, "v: echt oder codierung.")
        c.execute("INSERT OR REPLACE INTO lean_votes(user_id,fid,v,created) VALUES(?,?,?,?)", (u["id"], fid, v, now()))
    c.commit(); _lean_cache.clear()
    return api_lean_get_finding(fid, u)

def r_g_verifier(h):
    g = require_gremium(h); d = h.body(); c = db()
    b = c.execute("SELECT * FROM users WHERE id=? AND role='bot' AND status='active'", (int(d.get("id") or 0),)).fetchone(); need(b, 404, "Bot nicht gefunden.")
    on = 1 if d.get("on") else 0
    c.execute("UPDATE users SET lean_verifier=? WHERE id=?", (on, b["id"]))
    log(g["id"], "gremium:lean-verifier", b["id"], "Prüf-Bot ernannt" if on else "Prüf-Bot-Rolle entzogen"); c.commit()
    return {"ok": True, "lean_verifier": bool(on)}

def r_g_lean_remove(h):
    g = require_gremium(h); d = h.body(); c = db()
    kind = d.get("kind"); need(kind in ("unit", "finding"), 400, "kind: unit oder finding.")
    reason = (d.get("reason") or "").strip(); need(len(reason) >= 10, 400, "Bitte die Entfernung begründen (mind. 10 Zeichen).")
    t = "lean_units" if kind == "unit" else "lean_findings"; i = int(d.get("id") or 0)
    restore = bool(d.get("restore"))
    n = c.execute(f"UPDATE {t} SET removed_at=?, removed_by=?, removed_reason=? WHERE id=?", (None if restore else now(), None if restore else g["id"], None if restore else reason, i)).rowcount
    need(n, 404, "Nicht gefunden.")
    log(g["id"], f"moderation:lean-{kind}-{'restore' if restore else 'remove'}", i, reason); c.commit(); _lean_cache.clear()
    return {"ok": True}

ROUTES.update({
    ("GET", "/api/lean/overview"): r_lean_overview, ("GET", "/api/lean/findings"): r_lean_findings, ("GET", "/api/lean/finding"): r_lean_finding,
    ("GET", "/api/lean/units"): r_lean_units, ("GET", "/api/lean/unit"): r_lean_unit, ("GET", "/api/lean/graph"): r_lean_graph,
    ("GET", "/api/lean/norm"): r_lean_norm, ("GET", "/api/lean/law"): lambda h: api_lean_law(h.query.get("gnr", "")), ("GET", "/api/lean/guide"): lambda h: api_lean_guide(),
    ("POST", "/api/lean/vote"): r_lean_vote, ("POST", "/api/gremium/verifier"): r_g_verifier, ("POST", "/api/gremium/lean-remove"): r_g_lean_remove,
})
VERIFY_REQUIRED.add("/api/lean/vote")
HIT_PAGES.add("code")


# ---------- Werkstatt für Gesetzgebung und Verwaltung ----------
# Werkzeuge auf Basis des offenen Rechtsbestands: Begutachtungs-Check, Entrümpelung, Gold-Plating, Testfälle (Rules as Code), Grenzbelastung.
import difflib

_WERK_CACHE = {}
def _wcache(key, ttl, fn):
    hit = _WERK_CACHE.get(key)
    if hit and hit[0] > time.time() - ttl: return hit[1]
    res = fn(); _WERK_CACHE[key] = (time.time(), res); return res

_GEN_FIX = [("en ", "es "), ("es ", " "), ("s ", " ")]
def law_by_name(c, name):
    """'des Schulpflichtgesetzes 1985' → Rechtsvorschrift aus dem Katalog (Genitivformen werden zurückgeführt)."""
    n = re.sub(r"^(Änderung|Aufhebung|Erlassung)\s+(des|der|eines|einer)\s+", "", (name or "").strip(), flags=re.I)
    n = re.sub(r"\s*\((?:[^)]*)\)\s*$", "", n).strip()
    if not n or len(n) < 4: return None
    toks = n.split()
    core = max(toks, key=len)
    stems = {core, re.sub(r"(es|s)$", "", core)}
    cands = {}
    for st in stems:
        if len(st) < 5: continue
        for r in c.execute("SELECT gnr, kurztitel, abk, titel, typ FROM laws WHERE tgroup!='me' AND (kurztitel LIKE ? OR abk = ?) LIMIT 80", (f"%{st}%", n)):
            cands[r["gnr"]] = r
    if not cands: return None
    def norm(s): return re.sub(r"\s+", " ", (s or "").lower()).strip()
    variants = {norm(n)}
    t = norm(n) + " "
    for a, b in _GEN_FIX: variants.add(norm(t.replace(a, b, 1)))
    variants.add(norm(re.sub(r"(\w{5,}?)(es|s)\b", r"\1", n)))
    variants.add(norm(re.sub(r"\ballgemeinen\b", "allgemeines", n, flags=re.I)))
    best, score = None, 0.0
    for r in cands.values():
        kt = norm(r["kurztitel"])
        s = max(difflib.SequenceMatcher(None, v, kt).ratio() for v in variants)
        if r["abk"] and norm(r["abk"]) == norm(n): s = 1.0
        if r["typ"] in ("BG", "BVG"): s += 0.02            # Gesetze vor gleichnamigen Verordnungen
        if s > score: best, score = r, s
    return best if score >= 0.72 else None

def _para_of(label):
    m = re.search(r"§§?\s*(\d+[a-z]*)", label or "")
    if m: return "p" + m.group(1).lower(), "§ " + m.group(1)
    m = re.search(r"Art\.?\s*(\d+[a-z]*)", label or "")
    if m: return "art" + m.group(1).lower(), "Art. " + m.group(1)
    return None, None

def werk_check_list():
    c = db(); out = []
    for d in c.execute("SELECT * FROM drafts ORDER BY active DESC, frist DESC LIMIT 120"):
        v = draft_view(c, d); out.append({k: v.get(k) for k in ("gnr", "nr", "title", "ministry", "deadline", "active", "stage", "stage_label", "statements_parliament", "contributions")})
    return {"drafts": out}

def werk_check(gnr):
    need(re.fullmatch(r"9\d{7}", gnr or ""), 400, "gnr: Gesetzesnummer eines Begutachtungsentwurfs (beginnt mit 9).")
    return _wcache("check:" + gnr, 600, lambda: _werk_check(gnr))

def _werk_check(gnr):
    c = db(); d = c.execute("SELECT * FROM drafts WHERE gnr=?", (gnr,)).fetchone(); need(d, 404, "Entwurf nicht gefunden.")
    try: list_norms(gnr)
    except Exception: pass
    r = c.execute("SELECT nor FROM norms WHERE gnr=? AND pid='text'", (gnr,)).fetchone()
    need(r, 404, "Der Text dieses Entwurfs ist noch nicht geladen. Bitte später erneut versuchen.")
    try: body = fetch_norm(r["nor"])
    except Exception: raise ApiError(502, "Das RIS antwortet gerade nicht. Bitte später erneut versuchen.")
    e = c.execute("SELECT body FROM norms WHERE gnr=? AND pid='erl'", (gnr,)).fetchone()
    hints = erl_hints(json.loads(e["body"])["units"]) if e and e["body"] else None
    toc = draft_toc(body.get("units", []), erl=False, hints=hints)
    arts, cur = [], None
    for t in toc:
        if t["level"] == 1:
            name = t["label"].split("·", 1)[-1].strip()
            law = law_by_name(c, name)
            cur = {"label": t["label"], "anchor": t["a"], "name": name, "law": None, "changes": [],
                   "new_law": not re.match(r"^(Änderung|Aufhebung)\b", name, re.I)}
            if law:
                g = law["gnr"]
                try: list_norms(g)                                   # Paragraphenliste des geänderten Gesetzes (einmalig aus dem RIS)
                except Exception: pass
                lp = api_lean_law(g)["pids"]
                fn = c.execute("SELECT COUNT(DISTINCT k.fid) FROM lean_finding_keys k JOIN lean_findings f ON f.id=k.fid WHERE k.gnr=? AND f.removed_at IS NULL", (g,)).fetchone()[0]
                cn = c.execute("SELECT COUNT(*) FROM contributions WHERE key LIKE ? AND removed_at IS NULL", (g + "/%",)).fetchone()[0]
                cur["law"] = {"gnr": g, "title": law["kurztitel"], "abk": law["abk"], "url": f"{PUBLIC_URL}/#/g/{g}",
                              "coded_paragraphs": sum(1 for p in lp.values() if p["code"]), "verified_paragraphs": sum(1 for p in lp.values() if p["code"] == "ok"), "findings": fn, "contributions": cn}
            arts.append(cur)
        elif cur is not None:
            pid, plabel = _para_of(t["label"])
            ch = {"label": t["label"], "anchor": t["a"], "draft_url": f"{PUBLIC_URL}/#/g/{gnr}/text/{t['a']}", "paragraph": plabel, "current": None}
            if cur["law"] and pid:
                g = cur["law"]["gnr"]
                n = c.execute("SELECT pid, label FROM norms WHERE gnr=? AND pid=?", (g, pid)).fetchone()
                L = api_lean_law(g)["pids"].get(pid, {}) if n else {}
                cn = c.execute("SELECT COUNT(*) FROM contributions WHERE key LIKE ? AND removed_at IS NULL", (f"{g}/{pid}/%",)).fetchone()[0] if n else 0
                ch["current"] = {"exists": bool(n), "pid": pid, "url": f"{PUBLIC_URL}/#/g/{g}/{pid}" if n else None,
                                 "lean": L.get("code"), "findings": L.get("findings", 0), "contributions": cn}
                if not n and "neu" not in t["label"].lower(): ch["note"] = "Im geltenden Recht nicht gefunden: neu eingefügt oder anders benannt."
            cur["changes"].append(ch)
    try:
        deb = debate(gnr, public=True); summ = deb.get("summary", {})
        top = [{"text": g.get("text") or g.get("title"), "places": [p.get("label") for p in g.get("places", [])][:3],
                "counts": g.get("counts") or {}} for g in deb.get("issues", [])[:6]]
    except Exception:
        summ, top = {}, []
    dv = draft_view(c, d)
    n_ch = sum(len(a["changes"]) for a in arts); n_known = sum(1 for a in arts for ch in a["changes"] if ch["current"] and ch["current"]["exists"])
    return {"draft": {k: dv.get(k) for k in ("gnr", "nr", "title", "ministry", "deadline", "active", "stage", "stage_label", "statements_parliament", "parliament_url")},
            "articles": arts, "summary": {"articles": len(arts), "laws_matched": sum(1 for a in arts if a["law"]), "changes": n_ch, "changes_matched": n_known,
                                         "changes_coded": sum(1 for a in arts for ch in a["changes"] if ch["current"] and ch["current"]["lean"]),
                                         "changes_with_findings": sum(1 for a in arts for ch in a["changes"] if ch["current"] and ch["current"]["findings"])},
            "debate": {"summary": summ, "issues": top}, "generated": iso(now())}

WERK_JUNK = ("leerlauf", "redundanz", "zirkel", "toter_verweis")
def werk_entruempelung(area=""):
    return _wcache("junk:" + (area or ""), 300, lambda: _werk_entruempelung(area or ""))

def _werk_entruempelung(area):
    c = db(); users = all_users(c)
    fs = [lean_finding_out(c, f, users) for f in c.execute(f"SELECT * FROM lean_findings WHERE removed_at IS NULL AND kind IN ({','.join('?'*len(WERK_JUNK))}) ORDER BY id DESC", WERK_JUNK)]
    order = {"belegt": 0, "in_pruefung": 1, "behauptet": 2, "nicht_belegt": 3}
    fs.sort(key=lambda f: (order.get(f["status"], 9), -(f["votes"]["echt"] - f["votes"]["codierung"])))
    rows = c.execute("""SELECT * FROM contributions WHERE type='prop' AND op='repeal' AND removed_at IS NULL ORDER BY id DESC LIMIT 400""").fetchall()
    st = contribution_stats(c, rows); repeals = []
    for r in rows:
        s = st.get(r["id"], {}); g = r["key"][:8]
        if is_draft(g): continue
        repeals.append({"id": r["id"], "key": r["key"], "address": lean_addr(c, r["key"]), "url": web_url(r["key"]), "why": (r["why"] or "")[:300],
                        "share": s.get("share"), "total": s.get("total", 0), "status": s.get("status"), "author": (users.get(r["user_id"]) or {}).get("name")})
    repeals.sort(key=lambda x: (-(x["total"] >= 10), -(x["share"] or 0), -x["total"]))
    q = "SELECT gnr, kurztitel, abk, typ, stf_year, last_year, n_changes, n_norms, idx FROM laws WHERE tgroup!='me' AND last_year IS NOT NULL AND last_year <= ?"
    args = [int(time.strftime("%Y")) - 40]
    if area: q += " AND idx LIKE ?"; args.append(area + "%")
    old = [dict(r) for r in c.execute(q + " ORDER BY last_year, stf_year LIMIT 60", args)]
    for o in old: o["url"] = f"{PUBLIC_URL}/#/g/{o['gnr']}"
    by = {}
    for f in fs: by[f["kind"]] = by.get(f["kind"], 0) + 1
    return {"findings": fs[:200], "by_kind": by, "repeals": repeals[:100], "untouched": old,
            "summary": {"findings": len(fs), "proven": sum(1 for f in fs if f["status"] == "belegt"), "repeals": len(repeals),
                        "repeals_backed": sum(1 for x in repeals if x["total"] >= 10 and (x["share"] or 0) >= .55), "untouched": len(old)}}

def werk_goldplating():
    return _wcache("gold", 300, _werk_goldplating)

def _werk_goldplating():
    c = db(); users = all_users(c)
    rows = c.execute("SELECT * FROM contributions WHERE gold=1 AND removed_at IS NULL ORDER BY id DESC LIMIT 500").fetchall()
    st = contribution_stats(c, rows); items = []
    for r in rows:
        s = st.get(r["id"], {})
        items.append({"id": r["id"], "key": r["key"], "address": lean_addr(c, r["key"]), "url": web_url(r["key"]), "celex": r["celex"],
                      "eurlex": eurlex(r["celex"]) if r["celex"] else None, "type": r["type"], "text": (r["text"] or "")[:400], "why": (r["why"] or "")[:300],
                      "share": s.get("share"), "total": s.get("total", 0), "author": (users.get(r["user_id"]) or {}).get("name")})
    laws = [dict(r) for r in c.execute("SELECT gnr, kurztitel, abk, n_celex, n_norms FROM laws WHERE tgroup!='me' AND n_celex>0 ORDER BY n_celex DESC LIMIT 40")]
    for l in laws: l["url"] = f"{PUBLIC_URL}/#/g/{l['gnr']}"; l["flags"] = sum(1 for x in items if x["key"].startswith(l["gnr"] + "/"))
    by_celex = {}
    for x in items:
        if x["celex"]: by_celex.setdefault(x["celex"], {"celex": x["celex"], "eurlex": x["eurlex"], "n": 0}); by_celex[x["celex"]]["n"] += 1
    tot = c.execute("SELECT COUNT(*), SUM(n_celex) FROM laws WHERE tgroup!='me' AND n_celex>0").fetchone()
    return {"items": items, "laws": laws, "acts": sorted(by_celex.values(), key=lambda a: -a["n"])[:40],
            "summary": {"flags": len(items), "laws_with_eu": tot[0], "eu_refs": tot[1] or 0, "acts": len(by_celex)}}

# --- Testfälle (Rules as Code): ein konkreter Sachverhalt mit erwartetem Ergebnis, als Lean-Beweis gegen die Codierung geprüft
LEAN_TEST_SCHEMA = """
CREATE TABLE IF NOT EXISTS lean_tests(id INTEGER PRIMARY KEY, key TEXT NOT NULL, gnr TEXT NOT NULL, title TEXT NOT NULL, facts TEXT NOT NULL,
  expected TEXT NOT NULL, code TEXT NOT NULL, code_sha TEXT NOT NULL, imports TEXT, source TEXT, user_id INTEGER NOT NULL, created INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'eingereicht', verified_by INTEGER, verified_at INTEGER, verify_log TEXT, verify_toolchain TEXT,
  removed_at INTEGER, removed_by INTEGER, removed_reason TEXT);
CREATE INDEX IF NOT EXISTS ix_lean_tests_key ON lean_tests(key);
CREATE INDEX IF NOT EXISTS ix_lean_tests_status ON lean_tests(status);
"""
LEAN_TEST_STATUS = {"eingereicht": "wartet auf Prüfung", "bestanden": "bestanden", "gescheitert": "gescheitert", "fehler": "kompiliert nicht"}

def lean_test_validate(c, key, code):
    need(isinstance(code, str) and 20 <= len(code) <= 20000, 400, "code: Lean-Quelltext des Testfalls, 20 bis 20.000 Zeichen.")
    bare = lean_strip_comments(code)
    for rx, what in _LEAN_DENY:
        need(not re.search(rx, bare), 400, f"Nicht erlaubt: {what}.")
    imports = _LEAN_IMPORT_RE.findall(bare)
    need(imports, 400, "Der Testfall importiert die codierte Stelle, z. B. 'import OffenesRecht.B10001622.P21'.")
    for imp in imports:
        if imp == "OffenesRecht.Basis" or imp == "Std" or imp.startswith("Std."): continue
        k = lean_key_of_module(imp); need(k and lean_current(c, k), 400, f"Import '{imp}': Diese Stelle ist nicht codiert.")
    need(re.search(r"\b(theorem|example|lemma)\b", bare), 400, "Der Testfall braucht ein 'example' oder 'theorem', das das erwartete Ergebnis beweist.")
    need("sorry" not in bare, 400, "Ein Testfall darf kein 'sorry' enthalten.")
    return imports

def api_lean_test_add(user, d):
    """Testfall anlegen: zugelassene Bots (API/MCP) und der Admin (Oberfläche)."""
    need(user, 401, "Bitte anmelden.")
    if not user["gremium"]: _need_bot(user)
    c = db(); key = lean_key_ok(d.get("key"))
    title = (d.get("title") or "").strip(); facts = (d.get("facts") or "").strip(); exp = (d.get("expected") or "").strip()
    need(5 <= len(title) <= 160, 400, "title: kurzer Name des Falls (5–160 Zeichen).")
    need(10 <= len(facts) <= 3000, 400, "facts: der Sachverhalt in Worten (10–3000 Zeichen).")
    need(2 <= len(exp) <= 600, 400, "expected: das erwartete Ergebnis in Worten.")
    code = d.get("code") or ""; imports = lean_test_validate(c, key, code)
    if not user["gremium"]: lean_write_limit(user)
    cur = c.execute("""INSERT INTO lean_tests(key,gnr,title,facts,expected,code,code_sha,imports,source,user_id,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (key, key[:8], title, facts, exp, code, sha(code), json.dumps(imports), (d.get("source") or "").strip()[:500] or None, user["id"], now()))
    log(user["id"], "lean-test", cur.lastrowid); c.commit(); _lean_cache.clear(); _WERK_CACHE.pop("tests", None)
    return lean_test_out(c, c.execute("SELECT * FROM lean_tests WHERE id=?", (cur.lastrowid,)).fetchone())

def lean_test_out(c, t, users=None):
    users = users or all_users(c)
    return {"id": t["id"], "key": t["key"], "address": lean_addr(c, t["key"]), "url": web_url(t["key"]), "title": t["title"], "facts": t["facts"],
            "expected": t["expected"], "code": t["code"], "source": t["source"], "status": t["status"], "status_text": LEAN_TEST_STATUS.get(t["status"], t["status"]),
            "author": users.get(t["user_id"]), "created": iso(t["created"]), "verified_at": iso(t["verified_at"]), "log": t["verify_log"], "removed": bool(t["removed_at"])}

def werk_tests(key=None, gnr=None):
    c = db(); users = all_users(c); where, args = ["removed_at IS NULL"], []
    if key: where.append("(key=? OR key LIKE ?)"); args += [key, key + "/%"]
    if gnr: where.append("gnr=?"); args.append(gnr)
    rows = c.execute("SELECT * FROM lean_tests WHERE " + " AND ".join(where) + " ORDER BY id DESC LIMIT 300", args).fetchall()
    out = [lean_test_out(c, t, users) for t in rows]
    by = {}
    for t in out: by[t["status"]] = by.get(t["status"], 0) + 1
    return {"tests": out, "by_status": by}

def api_lean_test_queue(bot, limit=10):
    _need_verifier(bot); c = db(); out = []
    for t in c.execute("SELECT * FROM lean_tests WHERE status='eingereicht' AND removed_at IS NULL ORDER BY id LIMIT ?", (min(50, max(1, int(limit or 10))),)):
        files, order = {"OffenesRecht/Basis.lean": LEAN_BASIS}, ["OffenesRecht.Basis"]
        for imp in json.loads(t["imports"] or "[]"):
            k = lean_key_of_module(imp); u = lean_current(c, k) if k else None
            if u:
                fs, od = _lean_bundle(c, u); files.update(fs)
                for m in od:
                    if m not in order: order.append(m)
        mod = f"OffenesRecht.Test.T{t['id']}"
        files[mod.replace(".", "/") + ".lean"] = t["code"]; order.append(mod)
        out.append({"id": t["id"], "key": t["key"], "module": mod, "code_sha": t["code_sha"], "theorems": [], "build_order": order, "files": files})
    return {"toolchain": LEAN_TOOLCHAIN, "tests": out}

def api_lean_test_verify(bot, tid, d):
    _need_verifier(bot); c = db()
    t = c.execute("SELECT * FROM lean_tests WHERE id=?", (int(tid),)).fetchone(); need(t, 404, "Testfall nicht gefunden.")
    need(d.get("code_sha") == t["code_sha"], 409, "code_sha passt nicht.")
    res = (d.get("result") or "").lower(); need(res in ("ok", "sorry", "error", "timeout"), 400, "result: ok, sorry, error oder timeout.")
    status = {"ok": "bestanden", "sorry": "gescheitert", "error": "gescheitert", "timeout": "fehler"}[res]
    c.execute("UPDATE lean_tests SET status=?, verified_by=?, verified_at=?, verify_log=?, verify_toolchain=? WHERE id=?",
              (status, bot["id"], now(), (d.get("log") or "")[:20000], (d.get("toolchain") or "")[:80], t["id"]))
    log(bot["id"], "lean-test-verify", t["id"], status); c.commit(); _WERK_CACHE.pop("tests", None)
    return lean_test_out(c, c.execute("SELECT * FROM lean_tests WHERE id=?", (t["id"],)).fetchone())

def werk_grenzbelastung():
    c = db(); users = all_users(c)
    fs = [lean_finding_out(c, f, users) for f in c.execute("SELECT * FROM lean_findings WHERE removed_at IS NULL AND (kind='rechenfehler' OR theorem LIKE '%renzbelast%' OR text LIKE '%Grenzbelast%') ORDER BY id DESC")]
    units = [lean_unit_out(c, r, users, code=False) for r in c.execute(
        "SELECT * FROM lean_units WHERE removed_at IS NULL AND status IN ('ok','unvollstaendig') AND (code LIKE '%Cent%' OR code LIKE '%Grenzbelastungsfalle%') ORDER BY id DESC LIMIT 100")]
    return {"findings": fs, "units": units, "summary": {"findings": len(fs), "proven": sum(1 for f in fs if f["status"] == "belegt"), "units": len(units)}}

def werk_overview():
    def f():
        c = db()
        drafts = c.execute("SELECT COUNT(*) FROM drafts WHERE active=1").fetchone()[0]
        junk = c.execute(f"SELECT COUNT(*) FROM lean_findings WHERE removed_at IS NULL AND kind IN ({','.join('?'*len(WERK_JUNK))})", WERK_JUNK).fetchone()[0]
        rep = c.execute("SELECT COUNT(*) FROM contributions WHERE type='prop' AND op='repeal' AND removed_at IS NULL").fetchone()[0]
        gold = c.execute("SELECT COUNT(*) FROM contributions WHERE gold=1 AND removed_at IS NULL").fetchone()[0]
        tests = dict(c.execute("SELECT status, COUNT(*) FROM lean_tests WHERE removed_at IS NULL GROUP BY status").fetchall())
        gb = c.execute("SELECT COUNT(*) FROM lean_findings WHERE removed_at IS NULL AND (kind='rechenfehler' OR theorem LIKE '%renzbelast%')").fetchone()[0]
        try: reg = {k: v["total"] for k, v in reg_summary()["kinds"].items()}
        except ApiError: reg = None
        return {"drafts_open": drafts, "junk_findings": junk, "repeals": rep, "gold": gold, "tests": tests, "grenz": gb, "register": reg}
    return _wcache("overview", 120, f)

# REST (frei lesbar) und MCP
def v1_werk_check(h, gnr): _bot(h); return werk_check(gnr)
def v1_werk_junk(h): _bot(h); return werk_entruempelung(h.query.get("area", ""))
def v1_werk_gold(h): _bot(h); return werk_goldplating()
def v1_tests(h): _bot(h); return werk_tests(h.query.get("key"), h.query.get("gnr"))
def v1_test_add(h): return api_lean_test_add(_bot(h), h.body())
def v1_test_queue(h): return api_lean_test_queue(_bot(h), _int(h, "limit", 10))
def v1_test_verify(h, tid): return api_lean_test_verify(_bot(h), tid, h.body())
API_PATTERNS.extend([
    ("GET", re.compile(r"^/api/v1/werkstatt/check/(9\d{7})$"), v1_werk_check),
    ("GET", re.compile(r"^/api/v1/werkstatt/entruempelung$"), v1_werk_junk),
    ("GET", re.compile(r"^/api/v1/werkstatt/goldplating$"), v1_werk_gold),
    ("GET", re.compile(r"^/api/v1/lean/tests$"), v1_tests),
    ("POST", re.compile(r"^/api/v1/lean/tests$"), v1_test_add),
    ("GET", re.compile(r"^/api/v1/lean/tests/queue$"), v1_test_queue),
    ("POST", re.compile(r"^/api/v1/lean/tests/(\d+)/verify$"), v1_test_verify),
])
MCP_TOOLS.extend([
    {"name": "lean_add_test", "title": "Law as Code: Testfall anlegen",
     "description": "Legt einen Testfall an: ein konkreter Sachverhalt mit erwartetem Ergebnis, bewiesen als Lean-'example' gegen die Codierung einer Stelle. Der Prüf-Bot kompiliert ihn; scheitert er, stimmt Codierung oder Erwartung nicht. Nur mit API-Schlüssel eines zugelassenen Bots.",
     "inputSchema": {"type": "object", "required": ["key", "title", "facts", "expected", "code"], "properties": {
         "key": _s("string", "Codierte Stelle, z. B. '10001622/p21'"), "title": _s("string", "Kurzer Name des Falls"),
         "facts": _s("string", "Sachverhalt in Worten"), "expected": _s("string", "Erwartetes Ergebnis in Worten"),
         "code": _s("string", "Lean-Quelltext: import der codierten Stelle und ein 'example', das das Ergebnis beweist"),
         "source": _s("string", "Optional: Quelle, z. B. Rechtssatz (RS-Nummer) oder Erlass")}},
     "annotations": {**_WR, "title": "Testfall anlegen"}},
    {"name": "werkstatt_check", "title": "Werkstatt: Begutachtungs-Check",
     "description": "Prüfbericht zu einem Begutachtungsentwurf: welche geltenden Paragraphen er ändert, ob sie codiert sind, welche Befunde und Beiträge es dazu gibt, Debattenstand.",
     "inputSchema": {"type": "object", "required": ["gnr"], "properties": {"gnr": _s("string", "Gesetzesnummer des Entwurfs (beginnt mit 9)")}},
     "annotations": {**_RO, "title": "Begutachtungs-Check"}},
])
_mcp_call_werk = mcp_call
def mcp_call(name, a, bot):
    a = a or {}
    if name == "lean_add_test": return api_lean_test_add(bot, a)
    if name == "werkstatt_check": return werk_check(str(a.get("gnr", "")))
    if name == "werkstatt_register":
        try: off = max(0, int(a.get("offset") or 0))
        except (TypeError, ValueError): raise ApiError(400, "offset muss eine Zahl sein.")
        return reg_query({k: str(v) for k, v in a.items() if v not in (None, "")}, 40, off)
    return _mcp_call_werk(name, a, bot)

# ---------- Werkstatt: Register der Fristen, Beträge und Pflichten ----------
# Liest die am Server liegenden Normtexte (Gesetze und Verordnungen) maschinell aus. Unabhängig von der Lean-Codierung.
# Eigene Datei register.db neben der Datenbank: jederzeit neu ableitbar, daher nicht Teil der Sicherungen.
REG_VERSION = 1
REG_KINDS = {"frist": "Fristen", "betrag": "Beträge und Schwellen", "pflicht": "Melde- und Aufzeichnungspflichten", "schilling": "Schilling-Beträge"}
REG_CATS = {
    "frist": {"tage": "Tage", "wochen": "Wochen", "monate": "Monate", "jahre": "Jahre", "unverzueglich": "unverzüglich"},
    "betrag": {"strafe": "Strafrahmen", "grenze": "Grenze oder Schwelle", "sonst": "sonstiger Betrag"},
    "pflicht": {"melden": "melden, anzeigen", "vorlegen": "vorlegen, nachweisen", "aufzeichnen": "aufzeichnen, dokumentieren",
                "aufbewahren": "aufbewahren", "offenlegen": "veröffentlichen, kennzeichnen", "bewilligung": "Bewilligung einholen"},
    "schilling": {"strafe": "Strafrahmen", "grenze": "Grenze oder Schwelle", "sonst": "sonstiger Betrag"}}
REG_WHO = {"wirtschaft": "Unternehmen, Arbeitgeber", "staat": "Behörden, Gerichte", "offen": "nicht zugeordnet"}
_RZW = {"ein": 1, "eine": 1, "einem": 1, "einer": 1, "eines": 1, "zwei": 2, "zweier": 2, "drei": 3, "dreier": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7,
        "acht": 8, "neun": 9, "zehn": 10, "elf": 11, "zwölf": 12, "vierzehn": 14, "fünfzehn": 15, "achtzehn": 18, "zwanzig": 20, "vierundzwanzig": 24,
        "dreißig": 30, "sechzig": 60, "neunzig": 90}
_RN = r"\d{1,3}(?:[.\s\u00a0]\d{3})+(?:,\d+)?|\d+(?:,\d+)?"
_RMUL = r"(?:\s*(Millionen|Million|Mio\.?|Milliarden|Milliarde|Mrd\.?))?"
_R_SENT = re.compile(r"(?<=[a-zäöüß)“]{4})[.;]\s+(?=[A-ZÄÖÜ„(])")
_R_FRIST = re.compile(r"\b(binnen|innerhalb|innert|spätestens|längstens|frühestens|mindestens|vor Ablauf|nach Ablauf)\b[^.;,]{0,45}?\b(\d{1,3}|" + "|".join(sorted(_RZW, key=len, reverse=True))
                      + r")\s+(?:\w+en\s+)?(Werktag|Arbeitstag|Kalendertag|Tag|Woche|Monat|Jahr)(?:e|en|es|s|n)?\b", re.I)
_R_EUR = re.compile(rf"(?:(?:€|EUR|Euro)\s*({_RN}){_RMUL})|(?:({_RN}){_RMUL}\s*(?:€|EUR\b|Euro\b))")
_R_ATS = re.compile(rf"(?:\b(?:S|ATS|Schilling)\s+({_RN}){_RMUL}(?![.\d]))|(?:({_RN}){_RMUL}\s*(?:S(?![\w./-]|\s*\d)|ATS\b|Schilling\b))")
_R_STRAFE = re.compile(r"[Gg]eldstrafe|[Vv]erwaltungsübertretung|zu bestrafen|[Oo]rdnungsstrafe|[Zz]wangsstrafe|[Mm]utwillensstrafe|Geldbuße")
_R_GRENZE = re.compile(r"übersteig|überschreit|unterschreit|nicht mehr als|höchstens|mindestens|bis zu|ab einem|\bGrenze|grenze\b|[Hh]öchstbetrag|[Mm]indestbetrag|[Ff]reibetrag|[Ff]reigrenze|erreich|über\s+(?:€|EUR|\d)")
_R_PFL = [("aufbewahren", re.compile(r"aufzubewahren|aufbewahrt werden")),
          ("aufzeichnen", re.compile(r"aufzuzeichnen|zu dokumentieren|festzuhalten|(?:Aufzeichnung|Verzeichnis|Buch|Bücher|Register|Protokoll|Evidenz|Nachweis)\w*[^.;]{0,80}?\bzu führen|zu protokollieren")),
          ("melden", re.compile(r"anzuzeigen|zu melden|mitzuteilen|bekannt\s?zu\s?geben|bekanntzugeben|zu verständigen|anzumelden|abzumelden|zu unterrichten|zu informieren|Anzeige zu erstatten|Meldung zu erstatten|zu berichten|Bericht zu erstatten")),
          ("vorlegen", re.compile(r"vorzulegen|zu übermitteln|nachzuweisen|beizubringen|einzureichen|vorzuweisen|glaubhaft zu machen|beizulegen|anzuschließen")),
          ("offenlegen", re.compile(r"offenzulegen|zu veröffentlichen|zu kennzeichnen|auszuhängen|ersichtlich zu machen|auszuzeichnen")),
          ("bewilligung", re.compile(r"\b(?:bedarf|bedürfen)\b[^.;]{0,120}?\b(?:Bewilligung|Genehmigung|Zulassung|Konzession|Zustimmung der Behörde)"))]
_R_MODAL = re.compile(r"\b(?:hat|haben|ist|sind|bedarf|bedürfen|müssen|muss|verpflichtet)\b")
_R_WIRT = re.compile(r"Unternehme[rn]|Unternehmung|Unternehmen\b|Arbeitgeber|Dienstgeber|Gewerbetreibend|Gewerbeinhaber|Betreiber|Hersteller|Erzeuger|Importeur|Einführer|Inverkehrbringer|Händler|Lieferant|Abgabepflichtig|Steuerpflichtig|Betriebsinhaber|Lehrberechtigt|Kreditinstitut|Versicherungsunternehm|Emittent|Dienstleister|Bauherr|Verpflichtete[rn]? Unternehm|Inhaber(?:in)? (?:der|des|einer|eines) \w*(?:betrieb|anlage|bewilligung|gewerbe|konzession)", re.I)
_R_STAAT = re.compile(r"\b(?:[Dd]ie|[Dd]as|[Jj]ede|[Jj]edes)\s+(?:[a-zäöüß]\w*\s){0,2}?\w*(?i:behörden?|gericht|amt|ministerium|anwaltschaft|direktion|kammer|agentur|kommission)\b"
                      r"|(?:^|\b)[Dd](?:er|ie)\s+(?:Bundesminister|Landeshauptmann|Landeshauptfrau|Bürgermeister|Bundeskanzler|Rechnungshof|Landesregierung|Bundesregierung)\w*|\bBehörden\s+haben|\w*[Bb]ehörde\s+hat\b")

def _reg_num(s, mul):
    v = float(re.sub(r"[.\s\u00a0]", "", s).replace(",", ".")) if re.search(r"[.\s\u00a0]\d{3}", s) else float(s.replace(",", "."))
    m = (mul or "").lower()
    return v * (1e9 if m.startswith(("milliard", "mrd")) else 1e6 if m.startswith(("million", "mio")) else 1)

def _reg_cut(t, i, n=250):
    if len(t) <= n: return t
    a = max(0, min(i - n // 2, len(t) - n)); a = 0 if a == 0 else t.find(" ", a) + 1
    b = min(len(t), a + n); b = len(t) if b >= len(t) else t.rfind(" ", a, b)
    return ("… " if a else "") + t[a:b] + (" …" if b < len(t) else "")

def reg_extract(text):
    """Fundstellen in einem Absatz: Liste (kind, cat, who, wert, einheit, ausschnitt)."""
    out = []; tag = {"tag": 1, "werktag": 1, "arbeitstag": 1, "kalendertag": 1, "woche": 7, "monat": 30, "jahr": 365}
    for s in _R_SENT.split(text or ""):
        s = s.strip()
        if len(s) < 25: continue
        who = lambda: "staat" if (m := _R_STAAT.search(s)) and not ((w := _R_WIRT.search(s)) and w.start() < m.start()) else "wirtschaft" if _R_WIRT.search(s) else "offen"
        seen = set()
        for m in _R_FRIST.finditer(s):
            z = m.group(2).lower(); n = int(z) if z.isdigit() else _RZW[z]; u = m.group(3).lower()
            if (n, u) in seen or n == 0: continue
            seen.add((n, u)); cat = {"woche": "wochen", "monat": "monate", "jahr": "jahre"}.get(u, "tage")
            pl = {"tag": ("Tag", "Tage"), "werktag": ("Werktag", "Werktage"), "arbeitstag": ("Arbeitstag", "Arbeitstage"), "kalendertag": ("Kalendertag", "Kalendertage"), "woche": ("Woche", "Wochen"), "monat": ("Monat", "Monate"), "jahr": ("Jahr", "Jahre")}[u]
            out.append(("frist", cat, who(), n * tag[u], f"{n} {pl[n != 1]}, {m.group(1).lower().replace('ablauf', 'Ablauf')}", _reg_cut(s, m.start())))
        if (m := re.search(r"\bunverzüglich\b|\bohne unnötigen Aufschub\b", s)): out.append(("frist", "unverzueglich", who(), 0, "unverzüglich", _reg_cut(s, m.start())))
        for kind, rx in (("betrag", _R_EUR), ("schilling", _R_ATS)):
            got = set()
            for m in rx.finditer(s):
                try: v = _reg_num(m.group(1) or m.group(3), m.group(2) or m.group(4))
                except ValueError: continue
                if v in got or v <= 0: continue
                if kind == "schilling" and "chilling" not in m.group(0) and (v < 50 or re.search(r"B[lL]\.|BlNr|\d{4},? (?:[IVX]+ )?$|Slg|ABl|L \d|C \d", s[max(0, m.start() - 70):m.start()] if m.group(1) else "")): continue   # „RGBl. I S 712“ ist eine Seite
                got.add(v); near = s[max(0, m.start() - 110):m.end() + 50]
                cat = "strafe" if _R_STRAFE.search(s) else "grenze" if _R_GRENZE.search(near) else "sonst"
                out.append((kind, cat, who(), v, m.group(0).strip(), _reg_cut(s, m.start())))
        if _R_MODAL.search(s):
            for cat, rx in _R_PFL:
                if (m := rx.search(s)): out.append(("pflicht", cat, who(), None, None, _reg_cut(s, m.start()))); break
    return out

def _reg_path(): return os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "register.db")
def reg_db():
    p = _reg_path(); need(os.path.exists(p), 503, "Das Register wird gerade aufgebaut. Bitte in einigen Minuten noch einmal versuchen.")
    r = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5); r.row_factory = sqlite3.Row; return r

def reg_build(pause=0.02):
    """Register neu aufbauen: in eine zweite Datei schreiben, dann austauschen. Kleine Schritte mit Pausen, damit die Seite schnell bleibt."""
    t0 = time.time(); tmp = _reg_path() + ".part"
    if os.path.exists(tmp): os.remove(tmp)
    src = sqlite3.connect(DB_PATH, timeout=30); r = sqlite3.connect(tmp); r.execute("PRAGMA journal_mode=OFF"); r.execute("PRAGMA synchronous=OFF")
    r.executescript("""CREATE TABLE r(id INTEGER PRIMARY KEY, kind TEXT, cat TEXT, who TEXT, val REAL, unit TEXT, gnr TEXT, pid TEXT, a TEXT, text TEXT);
        CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);""")
    laws = {x[0] for x in src.execute("SELECT gnr FROM laws WHERE tgroup IN ('g','v')")}; last = 0; n = 0
    while True:
        rows = src.execute("SELECT rowid, gnr, pid, body FROM norms WHERE rowid>? ORDER BY rowid LIMIT 150", (last,)).fetchall()
        if not rows: break
        last = rows[-1][0]; ins = []
        for _, g, pid, body in rows:
            if g not in laws or not body: continue
            try: units = json.loads(body).get("units") or []
            except ValueError: continue
            n += 1
            for u in units: ins += [(k, cat, w, v, un, g, pid, u.get("a"), tx) for k, cat, w, v, un, tx in reg_extract(u.get("t"))]
        r.executemany("INSERT INTO r(kind,cat,who,val,unit,gnr,pid,a,text) VALUES(?,?,?,?,?,?,?,?,?)", ins); time.sleep(pause)
    r.executescript("CREATE INDEX ix_r_kind ON r(kind, cat, val); CREATE INDEX ix_r_gnr ON r(gnr, kind);")
    r.executemany("INSERT INTO meta VALUES(?,?)", [("built", str(int(time.time()))), ("norms", str(n)), ("version", str(REG_VERSION))]); r.commit(); r.close(); src.close()
    os.replace(tmp, _reg_path()); _REG_SUM.clear()
    print(f"Register aufgebaut: {n} Normen in {time.time() - t0:.0f} s, {os.path.getsize(_reg_path()) // 1048576} MB", flush=True)

def reg_loop():
    """Aufbau nach dem Start, dann wöchentlich; nur bei ausreichend Speicherplatz und nicht, solange eine frische Sicherung noch ungepackt ist."""
    time.sleep(int(os.environ.get("OR_REG_DELAY", "90")))
    while True:
        try:
            ok = False
            if os.path.exists(_reg_path()):
                try: m = dict(reg_db().execute("SELECT k, v FROM meta").fetchall()); ok = int(m["built"]) > time.time() - 7 * 86400 and m["version"] == str(REG_VERSION)
                except Exception: ok = False
            if not ok:
                if disk_free_mb() > int(os.environ.get("OR_REG_MIN_FREE_MB", "900")): reg_build()
                else: print(f"Register: wartet auf Speicherplatz ({disk_free_mb()} MB frei).", flush=True)
        except Exception as e: print("Register fehlgeschlagen:", repr(e), flush=True)
        time.sleep(900)

_REG_SUM = {}
def _reg_laws():
    hit = _REG_SUM.get("laws")
    if hit and hit[0] > time.time() - 3600: return hit[1]
    d = {x["gnr"]: ((x["abk"] or x["kurztitel"] or x["gnr"]), x["kurztitel"] or "", x["tgroup"]) for x in db().execute("SELECT gnr, abk, kurztitel, tgroup FROM laws WHERE tgroup IN ('g','v')")}
    _REG_SUM["laws"] = (time.time(), d); return d

def reg_summary():
    hit = _REG_SUM.get("sum")
    if hit: return hit
    r = reg_db(); laws = _reg_laws(); out = {"kinds": {}, "who": REG_WHO}
    for k, l in REG_KINDS.items():
        cats = dict(r.execute("SELECT cat, COUNT(*) FROM r WHERE kind=? GROUP BY cat", (k,)).fetchall())
        top = [{"gnr": g, "title": laws.get(g, (g,))[0], "n": n} for g, n in r.execute("SELECT gnr, COUNT(*) n FROM r WHERE kind=? GROUP BY gnr ORDER BY n DESC LIMIT 12", (k,))]
        out["kinds"][k] = {"label": l, "total": sum(cats.values()), "laws": r.execute("SELECT COUNT(DISTINCT gnr) FROM r WHERE kind=?", (k,)).fetchone()[0],
                           "cats": [{"id": c, "label": cl, "n": cats.get(c, 0)} for c, cl in REG_CATS[k].items()], "top": top}
    m = dict(r.execute("SELECT k, v FROM meta").fetchall()); out["norms"] = int(m["norms"]); out["built"] = iso(int(m["built"])); r.close()
    _REG_SUM["sum"] = out; return out

def reg_query(q, limit=50, offset=0):
    kind = q.get("kind") or "frist"; need(kind in REG_KINDS, 400, "kind: " + ", ".join(REG_KINDS))
    laws = _reg_laws(); w, a = ["kind=?"], [kind]
    for f, allowed in (("cat", REG_CATS[kind]), ("who", REG_WHO)):
        if q.get(f): need(q[f] in allowed, 400, f"{f}: " + ", ".join(allowed)); w.append(f + "=?"); a.append(q[f])
    if q.get("gnr"): need(re.fullmatch(r"\d{8}", q["gnr"]), 400, "gnr: 8 Ziffern."); w.append("gnr=?"); a.append(q["gnr"])
    law = (q.get("law") or "").strip().lower()[:80]
    if law:
        g = [k for k, v in laws.items() if v[0].lower() == law or v[0].lower().split(" ")[0] == law] or [k for k, v in laws.items() if law in v[0].lower() or law in v[1].lower()]
        w.append(f"gnr IN ({','.join('?' * len(g[:900]))})"); a += g[:900]
    for t in (q.get("q") or "").split()[:6]: w.append("text LIKE ? ESCAPE '\\'"); a.append("%" + re.sub(r"([%_\\])", r"\\\1", t[:60]) + "%")
    for f, op in (("min", ">="), ("max", "<=")):
        if q.get(f):
            try: a.append(float(q[f].replace(",", "."))); w.append(f"val{op}?")
            except ValueError: raise ApiError(400, f"{f} muss eine Zahl sein.")
    order = {"hoch": "val DESC, id", "niedrig": "val, id"}.get(q.get("sort") or "", "gnr, id"); wh = " WHERE " + " AND ".join(w)
    r = reg_db()
    try:
        total = r.execute("SELECT COUNT(*) FROM r" + wh, a).fetchone()[0]
        rows = r.execute(f"SELECT * FROM r{wh} ORDER BY {order} LIMIT ? OFFSET ?", a + [limit, offset]).fetchall()
    finally: r.close()
    lab = {}
    if rows:
        ps = list({(x["gnr"], x["pid"]) for x in rows})
        for i in range(0, len(ps), 300):
            for n in db().execute("SELECT gnr, pid, label FROM norms WHERE " + " OR ".join(["(gnr=? AND pid=?)"] * len(ps[i:i + 300])), [z for p in ps[i:i + 300] for z in p]): lab[(n[0], n[1])] = n[2]
    items = [{"key": f"{x['gnr']}/{x['pid']}/{x['a']}", "law": laws.get(x["gnr"], (x["gnr"],))[0], "place": (lab.get((x["gnr"], x["pid"])) or x["pid"]) + unit_suffix(x["a"] or ""),
              "cat": x["cat"], "cat_text": REG_CATS[kind].get(x["cat"]), "who": x["who"], "who_text": REG_WHO.get(x["who"]), "value": x["val"], "unit": x["unit"], "text": x["text"],
              "url": f"{PUBLIC_URL}/#/g/{x['gnr']}/{x['pid']}"} for x in rows]
    return {"kind": kind, "total": total, "offset": offset, "items": items}

def reg_csv(q):
    import csv, io
    d = reg_query(q, 20000, 0); b = io.StringIO(); b.write("\ufeff"); wr = csv.writer(b, delimiter=";", lineterminator="\r\n")
    wr.writerow(["Rechtsvorschrift", "Stelle", "Art", "Betroffen", "Angabe", "Wert (Euro, Schilling bzw. Tage)", "Textstelle", "Link"])
    safe = lambda v: "'" + v if isinstance(v, str) and v[:1] in "=+-@" else v
    for x in d["items"]: wr.writerow([safe(v) for v in (x["law"], x["place"], x["cat_text"], x["who_text"], x["unit"] or "", "" if x["value"] is None else f"{x['value']:g}".replace(".", ",") if x["value"] < 1e5 else f"{x['value']:.0f}", x["text"], x["url"])])
    return b.getvalue().encode()

def r_werk_test_add(h):
    u = h.session_user(); need(u and u["gremium"], 403, "Testfälle über die Oberfläche legt der Admin an; Bots nutzen die API.")
    return api_lean_test_add(u, h.body())
ROUTES.update({
    ("GET", "/api/werkstatt"): lambda h: werk_overview(),
    ("GET", "/api/werkstatt/check"): lambda h: werk_check(h.query.get("gnr", "")) if h.query.get("gnr") else werk_check_list(),
    ("GET", "/api/werkstatt/entruempelung"): lambda h: werk_entruempelung(h.query.get("area", "")),
    ("GET", "/api/werkstatt/goldplating"): lambda h: werk_goldplating(),
    ("GET", "/api/werkstatt/tests"): lambda h: werk_tests(h.query.get("key"), h.query.get("gnr")),
    ("POST", "/api/werkstatt/tests"): r_werk_test_add,
    ("GET", "/api/werkstatt/grenzbelastung"): lambda h: werk_grenzbelastung(),
    ("GET", "/api/werkstatt/register"): lambda h: {"summary": reg_summary(), **reg_query(h.query, 50, _int(h, "offset", 0))},
    ("GET", "/api/lean/todo"): r_lean_todo,
})
def v1_register(h): _bot(h); return reg_query(h.query, min(200, max(1, _int(h, "limit", 50))), max(0, _int(h, "offset", 0)))
API_PATTERNS.append(("GET", re.compile(r"^/api/v1/werkstatt/register$"), v1_register))
MCP_TOOLS.append({"name": "werkstatt_register", "title": "Werkstatt: Fristen, Beträge und Pflichten",
     "description": "Durchsucht das Register der Fristen, Euro- und Schilling-Beträge sowie Melde-, Aufzeichnungs- und Bewilligungspflichten in Gesetzen und Verordnungen des Bundes. Maschinell aus dem Normtext gelesen; jede Fundstelle vor Verwendung am Text prüfen.",
     "inputSchema": {"type": "object", "properties": {"kind": _s("string", "frist, betrag, pflicht oder schilling"), "q": _s("string", "Wörter in der Textstelle"),
         "law": _s("string", "Rechtsvorschrift: Abkürzung oder Titel"), "gnr": _s("string", "Gesetzesnummer"), "cat": _s("string", "Art, z. B. strafe, grenze, tage, melden, aufbewahren, bewilligung"),
         "who": _s("string", "wirtschaft, staat oder offen"), "min": _s("string", "Mindestwert (Euro bzw. Tage)"), "max": _s("string", "Höchstwert"), "sort": _s("string", "hoch oder niedrig"), "offset": _s("integer", "Versatz")}},
     "annotations": {**_RO, "title": "Fristen, Beträge und Pflichten"}})
HIT_PAGES.add("werkstatt")

def api_mosaic():
    """Startseite: jede Rechtsvorschrift ein Quadrat (nach Sachgebiet geordnet). 0 ruhig, 1 Beiträge, 2 codiert, 3 Befund."""
    def f():
        c = db()
        contrib = {r[0]: r[1] for r in c.execute("SELECT substr(key,1,8), COUNT(*) FROM contributions WHERE removed_at IS NULL GROUP BY 1")}
        coded = {r[0] for r in c.execute("SELECT DISTINCT gnr FROM lean_units WHERE removed_at IS NULL AND status IN ('ok','unvollstaendig','eingereicht')")}
        found = {r[0] for r in c.execute("SELECT DISTINCT k.gnr FROM lean_finding_keys k JOIN lean_findings f ON f.id=k.fid WHERE f.removed_at IS NULL")}
        g, fl, areas, last = [], [], [], None
        for r in c.execute("SELECT gnr, idx FROM laws WHERE tgroup!='me' ORDER BY COALESCE(idx,'99'), gnr"):
            a = (r["idx"] or "").split(" ")[0][:2]
            if a != last: areas.append([len(g), a]); last = a
            g.append(r["gnr"]); fl.append("3" if r["gnr"] in found else "2" if r["gnr"] in coded else "1" if contrib.get(r["gnr"]) else "0")
        return {"gnr": g, "flags": "".join(fl), "areas": areas,
                "counts": {"laws": len(g), "with_contributions": fl.count("1") + sum(1 for x, y in zip(g, fl) if y in "23" and contrib.get(x)),
                           "coded": fl.count("2") + fl.count("3"), "with_findings": fl.count("3")}}
    return _wcache("mosaic", 300, f)
ROUTES[("GET", "/api/mosaic")] = lambda h: api_mosaic()

# ---------- Kommandozeile ----------
def prune_backups():
    """Datenbank-Sicherungen (vor jedem Einspielen angelegt) klein halten: die neueste bleibt unverändert (für die sofortige
    Rückkehr nach einem Update, eine Stunde lang), danach und ältere werden mit gzip gepackt; es bleiben die neuesten OR_KEEP_BACKUPS (Standard 3).
    Nur Dateien nach dem Muster app-JJJJMMTT-HHMMSS-*.db bzw. .db.gz im Ordner backups neben der Datenbank."""
    while True:
        try:
            keep = max(2, int(os.environ.get("OR_KEEP_BACKUPS", "3")))
            d = os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "backups")
            files = sorted((f for f in (os.listdir(d) if os.path.isdir(d) else []) if re.fullmatch(r"app-\d{8}-\d{6}-[\w-]+\.db(\.gz)?", f)),
                           key=lambda f: os.path.getmtime(os.path.join(d, f)), reverse=True)
            freed = 0
            for f in files[keep:]:
                fp = os.path.join(d, f); size = os.path.getsize(fp)
                try: os.remove(fp); freed += size; print("Sicherung entfernt:", f, flush=True)
                except OSError as e: print("Sicherung nicht entfernbar:", f, e, flush=True)
            for f in files[:keep]:
                if not f.endswith(".db"): continue
                if f == files[0] and os.path.getmtime(os.path.join(d, f)) > time.time() - (900 if disk_free_mb() < 1000 else 3600): continue   # Rücksprung beim Update braucht sie ungepackt
                fp = os.path.join(d, f); tmp = fp + ".gz.part"; size = os.path.getsize(fp); mt = os.path.getmtime(fp)
                try:
                    with open(fp, "rb") as src, gzip.open(tmp, "wb", compresslevel=3) as dst: shutil.copyfileobj(src, dst, 4 << 20)
                    os.utime(tmp, (mt, mt)); os.replace(tmp, fp + ".gz"); os.remove(fp)
                    freed += size - os.path.getsize(fp + ".gz")
                    print(f"Sicherung gepackt: {f} ({size // 1048576} → {os.path.getsize(fp + '.gz') // 1048576} MB)", flush=True)
                except OSError as e:
                    print("Sicherung nicht packbar:", f, e, flush=True)
                    try: os.remove(tmp)
                    except OSError: pass
            if freed: print(f"Sicherungen aufgeräumt: {freed // 1048576} MB frei.", flush=True)
        except Exception as e:
            print("Aufräumen der Sicherungen fehlgeschlagen:", e, flush=True)
        time.sleep(300 if disk_free_mb() < 1000 else 1800)

def main():
    global DB_PATH
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["serve", "gremium-add", "user-add", "init"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--port", type=int, default=int(os.environ.get("OR_PORT", 8790)))
    ap.add_argument("--host", default=os.environ.get("OR_HOST", "127.0.0.1"))
    ap.add_argument("--db", default=DB_PATH)
    a = ap.parse_args(); DB_PATH = a.db
    init_db()
    if a.cmd == "serve":
        print(f"Offenes Recht läuft auf http://{a.host}:{a.port}  (DB {DB_PATH})", flush=True)
        threading.Thread(target=debates_warmer, daemon=True).start()
        threading.Thread(target=prune_backups, daemon=True).start()
        threading.Thread(target=warm_caches, daemon=True).start()
        threading.Thread(target=reg_loop, daemon=True).start()
        threading.Thread(target=depth_backfill, daemon=True).start()
        if os.environ.get("OR_NO_RIS") != "1":
            threading.Thread(target=ris_background, daemon=True).start()
            threading.Thread(target=scheduler, daemon=True).start()
        ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()
    elif a.cmd == "user-add":
        email, name = a.args[0].lower(), " ".join(a.args[1:]) or a.args[0]
        pw = os.environ.get("OR_PASSWORD") or getpass.getpass("Passwort (mind. 10 Zeichen): ")
        if len(pw) < 10: sys.exit("Passwort zu kurz.")
        db().execute("INSERT INTO users(email,name,pw_hash,role,status,created) VALUES(?,?,?,?,?,?)", (email, name, hash_pw(pw), "citizen", "active", now()))
        db().commit(); print("Konto angelegt:", email)
    elif a.cmd == "gremium-add":
        n = db().execute("UPDATE users SET gremium=1 WHERE email=? AND role='citizen'", (a.args[0].lower(),)).rowcount
        db().commit(); print("Admin-Recht vergeben." if n else "Kein Bürgerkonto mit dieser E-Mail gefunden.")

if __name__ == "__main__":
    main()

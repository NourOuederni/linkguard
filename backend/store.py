"""SQLite storage.

observations : every reading that was scored (inputs, prediction, optional true label) -> future training data
events       : lightweight usage events (UI actions, uploads, API request timings) -> live dashboard
"""
import json, os, sqlite3, threading, time, zlib
from pathlib import Path
import numpy as np

DB_PATH = Path(os.getenv("LINKGUARD_DB", Path(__file__).parent / "linkguard.db"))
_lock = threading.Lock()
_db = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS observations(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, request_id TEXT, session_id TEXT,
  source TEXT, tag TEXT, model TEXT, model_version TEXT, label TEXT, p_nlos REAL, range_m REAL,
  features TEXT, cir BLOB, user_label TEXT, label_source TEXT, label_ts REAL, trained_in TEXT);
CREATE INDEX IF NOT EXISTS ix_obs_ts ON observations(ts);
CREATE INDEX IF NOT EXISTS ix_obs_label ON observations(user_label);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, session_id TEXT, name TEXT, detail TEXT);
CREATE INDEX IF NOT EXISTS ix_ev_ts ON events(ts);
"""


def init():
    global _db
    if _db is None:
        _db = sqlite3.connect(DB_PATH, check_same_thread=False)
        _db.row_factory = sqlite3.Row
        _db.executescript(SCHEMA); _db.commit()
    return _db


def pack_cir(cir):
    return None if cir is None else zlib.compress(np.asarray(cir, dtype=np.float32).tobytes())


def unpack_cir(blob):
    return None if blob is None else np.frombuffer(zlib.decompress(blob), dtype=np.float32)


_COLS = "ts,request_id,session_id,source,tag,model,model_version,label,p_nlos,range_m,features,cir,user_label,label_source,label_ts"


def _row(o):
    return (o.get("ts", time.time()), o.get("request_id"), o.get("session_id"), o["source"], o.get("tag"), o["model"],
            o.get("model_version"), o["label"], o["p_nlos"], o["range_m"], json.dumps(o["features"]), pack_cir(o.get("cir")),
            o.get("user_label"), o.get("label_source"), time.time() if o.get("user_label") else None)


def add_observation(**o):
    with _lock:
        cur = _db.execute(f"INSERT INTO observations({_COLS}) VALUES({','.join('?' * 15)})", _row(o)); _db.commit()
        return cur.lastrowid


def add_observations(rows):
    with _lock:
        _db.executemany(f"INSERT INTO observations({_COLS}) VALUES({','.join('?' * 15)})", [_row(r) for r in rows]); _db.commit()


def set_feedback(obs_id, true_label, source="feedback"):
    with _lock:
        r = _db.execute("SELECT id,label,model,model_version FROM observations WHERE id=?", (obs_id,)).fetchone()
        if not r: return None
        _db.execute("UPDATE observations SET user_label=?,label_source=?,label_ts=?,trained_in=NULL WHERE id=?",
                    (true_label, source, time.time(), obs_id)); _db.commit()
        return dict(r)


def add_event(session_id, name, detail=None):
    with _lock:
        _db.execute("INSERT INTO events(ts,session_id,name,detail) VALUES(?,?,?,?)",
                    (time.time(), session_id, name, json.dumps(detail or {}))); _db.commit()


def recent(limit=15):
    with _lock:
        cur = _db.execute("SELECT id,ts,source,label,p_nlos,model,range_m,tag,user_label FROM observations ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        tot, nl = _db.execute("SELECT COUNT(*), COALESCE(SUM(label='NLOS'),0) FROM observations").fetchone()
    return dict(total=tot, nlos=int(nl), los=tot - int(nl), recent=[dict(r) for r in cur])


def clear_unlabeled():
    """Labelled observations are training data, so they are kept."""
    with _lock:
        n = _db.execute("DELETE FROM observations WHERE user_label IS NULL").rowcount; _db.commit()
        kept = _db.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
    return dict(deleted=n, kept_labeled=kept)


def obs_stats():
    with _lock:
        q = lambda s, *a: _db.execute(s, a).fetchone()[0]
        return dict(total=q("SELECT COUNT(*) FROM observations"),
                    labeled=q("SELECT COUNT(*) FROM observations WHERE user_label IS NOT NULL"),
                    labeled_new=q("SELECT COUNT(*) FROM observations WHERE user_label IS NOT NULL AND trained_in IS NULL"),
                    labeled_with_pulse=q("SELECT COUNT(*) FROM observations WHERE user_label IS NOT NULL AND cir IS NOT NULL"),
                    from_feedback=q("SELECT COUNT(*) FROM observations WHERE label_source='feedback'"),
                    from_files=q("SELECT COUNT(*) FROM observations WHERE label_source='file'"),
                    model_was_wrong=q("SELECT COUNT(*) FROM observations WHERE user_label IS NOT NULL AND user_label<>label"))


def labeled_rows(only_new=False, with_cir=True):
    sql = "SELECT id,ts,source,model_version,label,user_label,label_source,features" + (",cir" if with_cir else "") + \
          " FROM observations WHERE user_label IS NOT NULL" + (" AND trained_in IS NULL" if only_new else "") + " ORDER BY id"
    with _lock:
        return [dict(r) for r in _db.execute(sql).fetchall()]


def mark_trained(ids, version):
    with _lock:
        _db.executemany("UPDATE observations SET trained_in=? WHERE id=?", [(version, i) for i in ids]); _db.commit()


def analytics(minutes=60):
    minutes = max(5, min(int(minutes), 7 * 24 * 60))
    now = time.time(); bucket = max(60, int(minutes * 60 / 30)); start = int((now - minutes * 60) // bucket) * bucket
    with _lock:
        obs = _db.execute("SELECT id,ts,label,model,source,session_id,range_m,tag FROM observations WHERE ts>=?", (start,)).fetchall()
        ev = _db.execute("SELECT ts,session_id,name,detail FROM events WHERE ts>=?", (start,)).fetchall()
        fb = _db.execute("SELECT label,user_label FROM observations WHERE label_source='feedback' AND label_ts>=?", (start,)).fetchall()
    tl = {b: dict(t=b, clear=0, blocked=0) for b in range(start, int(now) + bucket, bucket)}
    for o in obs:
        b = tl.get(int(o["ts"] // bucket) * bucket)
        if b: b["blocked" if o["label"] == "NLOS" else "clear"] += 1
    count = lambda rows, k: {v: sum(1 for r in rows if r[k] == v) for v in sorted({r[k] for r in rows if r[k]})}
    usage, views, lat, errors, reqs, activity, uploads = {}, {}, [], 0, 0, [], 0
    for e in ev:
        d = json.loads(e["detail"] or "{}")
        if e["name"] == "api_request":
            reqs += 1; errors += d.get("status", 200) >= 500
            if d.get("path", "").startswith("/api/predict"): lat.append(d.get("ms", 0))
        elif e["name"] == "view_open":
            views[d.get("view", "?")] = views.get(d.get("view", "?"), 0) + 1
        else:
            usage[e["name"]] = usage.get(e["name"], 0) + 1
            if e["name"] == "batch_upload": uploads += 1
    names = {"example_loaded": "Loaded an example reading", "pulse_pasted": "Attached a pulse", "pulse_removed": "Removed the pulse",
             "csv_downloaded": "Downloaded batch results", "batch_upload": "Uploaded a CSV", "form_reset": "Reset the form",
             "feedback_given": "Gave feedback on a verdict", "kibana_opened": "Opened Kibana"}
    for e in ev:
        if e["name"] in names:
            d = json.loads(e["detail"] or "{}")
            extra = f": {d['n']} readings, {d['blocked']} blocked" if e["name"] == "batch_upload" and "n" in d else ""
            activity.append((e["ts"], names[e["name"]] + extra))
        elif e["name"] == "view_open":
            v = json.loads(e["detail"] or "{}").get("view", "")
            activity.append((e["ts"], "Opened " + {"check": "Check a link", "batch": "Batch upload", "history": "History", "live": "the Live dashboard", "model": "The model"}.get(v, "a page")))
    for o in obs:
        if o["source"] == "single":
            activity.append((o["ts"], f"Checked a link: {'blocked' if o['label'] == 'NLOS' else 'clear'} at {o['range_m']:.2f} m"))
    activity.sort(reverse=True)
    n_bl = sum(1 for o in obs if o["label"] == "NLOS"); n = len(obs)
    sessions = {o["session_id"] for o in obs if o["session_id"]} | {e["session_id"] for e in ev if e["session_id"]}
    p = (lambda q: round(float(np.percentile(lat, q)), 1)) if lat else (lambda q: None)
    return dict(window_minutes=minutes, bucket_seconds=bucket, generated_at=now,
                totals=dict(checks=n, clear=n - n_bl, blocked=n_bl, blocked_share=round(n_bl / n, 3) if n else None, sessions=len(sessions),
                            uploads=uploads, feedback=len(fb), feedback_correct=sum(1 for f in fb if f["label"] == f["user_label"])),
                timeline=list(tl.values()), models=count(obs, "model"), sources=count(obs, "source"), usage=usage, views=views,
                latency=dict(requests=reqs, errors=int(errors), p50=p(50), p95=p(95), avg=round(float(np.mean(lat)), 1) if lat else None),
                activity=[dict(ts=t, text=x) for t, x in activity[:14]])

"""One-time (idempotent) Elasticsearch + Kibana setup for LinkGuard.

  python elastic/setup.py                 # wait for ES+Kibana, create the index template, import the dashboard
  python elastic/setup.py --backfill      # additionally load backend/logs/events*.ndjson (events logged while ES was down)

Env / flags: ES_URL (http://localhost:9200)  KIBANA_URL (http://localhost:5601)  ES_USER / ES_PASSWORD / ES_API_KEY
"""
import argparse, glob, json, os, sys, time
from pathlib import Path
import requests

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "backend"))
from events import TEMPLATE, INDEX            # noqa: E402  (single source of truth for the mapping)

ap = argparse.ArgumentParser()
ap.add_argument("--es", default=os.getenv("ES_URL", "http://localhost:9200")); ap.add_argument("--kibana", default=os.getenv("KIBANA_URL", "http://localhost:5601"))
ap.add_argument("--timeout", type=int, default=300); ap.add_argument("--backfill", action="store_true"); ap.add_argument("--no-dashboard", action="store_true")
a = ap.parse_args(); ES, KB = a.es.rstrip("/"), a.kibana.rstrip("/")
sess = requests.Session()
if os.getenv("ES_API_KEY"): sess.headers["Authorization"] = "ApiKey " + os.environ["ES_API_KEY"]
elif os.getenv("ES_USER"): sess.auth = (os.environ["ES_USER"], os.getenv("ES_PASSWORD", ""))
if os.getenv("ES_VERIFY_CERTS", "true").lower() == "false": sess.verify = False


def wait(name, fn):
    end = time.time() + a.timeout
    while time.time() < end:
        try:
            if fn(): print(f"[ok] {name} is ready"); return
        except requests.RequestException: pass
        print(f"... waiting for {name}"); time.sleep(3)
    sys.exit(f"[fail] {name} not reachable after {a.timeout}s")


wait("Elasticsearch", lambda: sess.get(ES + "/", timeout=5).ok)
r = sess.put(f"{ES}/_index_template/{INDEX}", json=TEMPLATE, timeout=15); r.raise_for_status(); print("[ok] index template", INDEX)

if a.backfill:
    files = sorted(glob.glob(str(HERE.parent / "backend" / "logs" / "events.ndjson*")), reverse=True)   # oldest rotation first
    total = 0
    for fn in files:
        lines = [l for l in open(fn, encoding="utf-8") if l.strip()]
        for i in range(0, len(lines), 500):
            body = "".join(json.dumps({"index": {"_index": INDEX}}) + "\n" + l.strip() + "\n" for l in lines[i:i + 500])
            res = sess.post(ES + "/_bulk", data=body, headers={"Content-Type": "application/x-ndjson"}, timeout=60).json()
            total += len(lines[i:i + 500]) - sum(1 for it in res.get("items", []) if it["index"].get("error"))
    print(f"[ok] backfilled {total} events from {len(files)} file(s) (events already shipped live will appear twice)")

if not a.no_dashboard:
    wait("Kibana", lambda: sess.get(KB + "/api/status", timeout=5).json().get("status", {}).get("overall", {}).get("level") == "available")
    with open(HERE / "kibana_objects.ndjson", "rb") as f:
        r = sess.post(f"{KB}/api/saved_objects/_import?overwrite=true", headers={"kbn-xsrf": "true"}, files={"file": ("kibana_objects.ndjson", f)}, timeout=60)
    res = r.json()
    if r.ok and res.get("success"):
        print(f"[ok] imported {res.get('successCount')} Kibana objects")
        print(f"\nOpen the dashboard: {KB}/app/dashboards#/view/linkguard-dashboard")
    else:
        print("[fail] dashboard import:", json.dumps(res, indent=1)[:1500])
        print("The data view is the important part: create it by hand (Stack Management > Data views > 'linkguard-events*', time field @timestamp) and build charts in Discover/Lens.")
        sys.exit(1)

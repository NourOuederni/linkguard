"""Business events: written to events.ndjson and (optionally) shipped to Elasticsearch.

Enable Elasticsearch by setting ES_URL (e.g. http://localhost:9200). Optional: ES_USER / ES_PASSWORD, ES_API_KEY,
ES_INDEX (default linkguard-events), ES_VERIFY_CERTS=false, ES_CA_CERT=/path/ca.pem.
If Elasticsearch is down the app keeps working: events are retried, and always remain in logs/events.ndjson
(re-load them later with  python elastic/setup.py --backfill).
"""
import base64, contextvars, json, logging, os, queue, ssl, threading, time, urllib.error, urllib.request
from datetime import datetime, timezone

log = logging.getLogger("linkguard.es")
ev_log = logging.getLogger("linkguard.events")
request_id_var = contextvars.ContextVar("request_id", default=None)
session_var = contextvars.ContextVar("session_id", default=None)

ES_URL = os.getenv("ES_URL", "").rstrip("/")
INDEX = os.getenv("ES_INDEX", "linkguard-events")
SERVICE = {"service": "linkguard-api", "env": os.getenv("LINKGUARD_ENV", "dev")}

TEMPLATE = {
    "index_patterns": [INDEX + "*"], "priority": 200,
    "template": {
        "settings": {"number_of_shards": 1, "number_of_replicas": 0},
        "mappings": {
            "dynamic_templates": [{"strings_as_keywords": {"match_mapping_type": "string", "mapping": {"type": "keyword", "ignore_above": 512}}}],
            "properties": {
                "@timestamp": {"type": "date"},
                "p_nlos": {"type": "float"}, "confidence": {"type": "float"}, "range_m": {"type": "float"},
                "latency_ms": {"type": "float"}, "status": {"type": "integer"}, "is_nlos": {"type": "integer"},
                "n": {"type": "integer"}, "n_nlos": {"type": "integer"}, "n_los": {"type": "integer"},
                "has_cir": {"type": "boolean"}, "model_was_correct": {"type": "boolean"},
                "features": {"type": "object", "dynamic": True}}}}}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def build_doc(event_type, **fields):
    doc = {"@timestamp": _now(), "event_type": event_type, **SERVICE,
           "request_id": request_id_var.get(), "session_id": session_var.get(), **fields}
    return {k: v for k, v in doc.items() if v is not None}


class Shipper(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="es-shipper")
        self.q = queue.Queue(maxsize=10000)
        self.shipped = self.failed = self.dropped = 0
        self.connected = False; self.last_error = None
        self.template_ok = False; self._pending = []; self._attempts = 0; self._next_try = 0.0
        self.ctx = None
        if ES_URL.startswith("https"):
            self.ctx = ssl.create_default_context(cafile=os.getenv("ES_CA_CERT") or None)
            if os.getenv("ES_VERIFY_CERTS", "true").lower() == "false":
                self.ctx.check_hostname = False; self.ctx.verify_mode = ssl.CERT_NONE

    def enqueue(self, doc):
        try: self.q.put_nowait(doc)
        except queue.Full: self.dropped += 1

    def _req(self, method, path, body=None, ctype="application/json"):
        h = {"Content-Type": ctype}
        if os.getenv("ES_API_KEY"): h["Authorization"] = "ApiKey " + os.environ["ES_API_KEY"]
        elif os.getenv("ES_USER"):
            h["Authorization"] = "Basic " + base64.b64encode(f"{os.environ['ES_USER']}:{os.getenv('ES_PASSWORD', '')}".encode()).decode()
        r = urllib.request.Request(ES_URL + path, data=body, method=method, headers=h)
        with urllib.request.urlopen(r, timeout=10, context=self.ctx) as resp:
            return json.loads(resp.read() or b"{}")

    def put_template(self):
        try:
            self._req("PUT", f"/_index_template/{INDEX}", json.dumps(TEMPLATE).encode())
            return True
        except Exception as e:
            self.last_error = f"template: {e}"; return False

    def _send(self, docs):
        lines = []
        for d in docs:
            lines.append(json.dumps({"index": {"_index": INDEX}})); lines.append(json.dumps(d, default=str))
        res = self._req("POST", "/_bulk", ("\n".join(lines) + "\n").encode(), "application/x-ndjson")
        bad = sum(1 for it in res.get("items", []) if it.get("index", {}).get("error"))
        if bad:
            self.last_error = next((it["index"]["error"] for it in res["items"] if it.get("index", {}).get("error")), None)
            log.warning("elasticsearch rejected %d of %d events: %s", bad, len(docs), self.last_error)
        self.shipped += len(docs) - bad; self.failed += bad

    def run(self):
        while True:
            batch = self._pending
            if not batch:
                try: batch = [self.q.get(timeout=1)]
                except queue.Empty: continue
                end = time.time() + 1.0
                while len(batch) < 200 and time.time() < end:
                    try: batch.append(self.q.get(timeout=max(0.0, end - time.time())))
                    except queue.Empty: break
            if time.time() < self._next_try:
                self._pending = batch; time.sleep(0.5); continue
            try:
                if not self.template_ok: self.template_ok = self.put_template()
                self._send(batch); self._pending = []; self._attempts = 0
                if not self.connected: log.info("connected to Elasticsearch at %s (index %s)", ES_URL, INDEX)
                self.connected = True
            except Exception as e:
                self.connected = False; self.last_error = str(e); self._attempts += 1
                if self._attempts >= 6:                      # give up on this batch (still in events.ndjson)
                    self.failed += len(batch); self._pending = []; self._attempts = 0
                    log.error("dropping %d events after repeated Elasticsearch errors: %s", len(batch), e)
                else:
                    self._pending = batch; self._next_try = time.time() + min(30, 2 ** self._attempts)
                    log.warning("elasticsearch unavailable (%s); retry %d", e, self._attempts)

    def status(self):
        return dict(enabled=True, url=ES_URL, index=INDEX, connected=self.connected, queued=self.q.qsize() + len(self._pending),
                    shipped=self.shipped, failed=self.failed, dropped=self.dropped, last_error=self.last_error)


SHIPPER = None


def start():
    global SHIPPER
    if ES_URL and SHIPPER is None:
        SHIPPER = Shipper(); SHIPPER.start()
        log.info("Elasticsearch shipping enabled -> %s / %s", ES_URL, INDEX)
    elif not ES_URL:
        log.info("Elasticsearch shipping disabled (set ES_URL to enable); events go to logs/events.ndjson only")


def emit(event_type, **fields):
    doc = build_doc(event_type, **fields)
    ev_log.info(json.dumps(doc, default=str))
    if SHIPPER: SHIPPER.enqueue(doc)
    return doc


def es_status():
    return SHIPPER.status() if SHIPPER else dict(enabled=False)

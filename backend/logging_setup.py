"""Structured (JSON) application logging.

* console  : human readable by default, JSON if LOG_FORMAT=json (good for containers)
* app.log  : JSON lines, rotating (5 x 5 MB)      -> backend/logs/app.log
* events.ndjson : one business event per line, rotating -> the same documents that are shipped to Elasticsearch
"""
import json, logging, logging.handlers, os, sys
from datetime import datetime, timezone
from pathlib import Path

LOG_DIR = Path(os.getenv("LINKGUARD_LOG_DIR", Path(__file__).parent / "logs"))


class JsonFormatter(logging.Formatter):
    def format(self, r):
        d = {"@timestamp": datetime.fromtimestamp(r.created, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
             "level": r.levelname, "logger": r.name, "message": r.getMessage()}
        d.update(getattr(r, "fields", None) or {})
        if r.exc_info:
            d["exception"] = self.formatException(r.exc_info)
        return json.dumps(d, default=str)


def setup():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    app = logging.getLogger("linkguard")
    app.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    app.handlers.clear(); app.propagate = False

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(JsonFormatter() if os.getenv("LOG_FORMAT") == "json"
                         else logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S"))
    f = logging.handlers.RotatingFileHandler(LOG_DIR / "app.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    f.setFormatter(JsonFormatter())
    app.addHandler(console); app.addHandler(f)

    ev = logging.getLogger("linkguard.events")           # raw event documents, nothing else
    ev.setLevel(logging.INFO); ev.handlers.clear(); ev.propagate = False
    h = logging.handlers.RotatingFileHandler(LOG_DIR / "events.ndjson", maxBytes=20_000_000, backupCount=5, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(message)s")); ev.addHandler(h)
    return app

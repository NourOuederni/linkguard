"""LinkGuard API – serves the UWB LOS/NLOS classifier, collects observations, logs events, serves the UI.
Run:  uvicorn app:app --port 8000      (from the backend/ folder)"""
import hashlib, io, json, logging, os, time, uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Literal, Optional
import joblib, numpy as np, pandas as pd
from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
import events, logging_setup, store
from events import emit, request_id_var, session_var
from features import *

HERE = Path(__file__).parent
ART = Path(os.getenv("LINKGUARD_ARTIFACTS", HERE / "artifacts"))
MAX_BATCH = 5000
MAX_LOGGED_ROWS = 2000      # rows of one upload kept as observations
MAX_ES_ROWS = 500           # rows of one upload shipped to Elasticsearch as individual events
UI_EVENTS = {"view_open", "example_loaded", "pulse_pasted", "pulse_removed", "csv_downloaded", "form_reset", "feedback_given", "kibana_opened"}
NOISY = {"/api/analytics", "/api/health", "/api/events", "/api/history", "/api/observations/stats", "/api/config"}
SALT = os.getenv("LINKGUARD_SALT", "linkguard")
log = logging.getLogger("linkguard.api")


class State:
    models = meta = examples = None
    version = "v1"

    def load(self):
        reg_file = ART / "registry.json"
        reg = json.load(open(reg_file)) if reg_file.exists() else {"active": "v1", "versions": {"v1": {"path": "."}}}
        d = ART / reg["versions"][reg["active"]]["path"]
        if not (d / "models.joblib").exists():
            raise SystemExit("No trained model found. Run `python train.py <data_dir>` first.")
        self.models = joblib.load(d / "models.joblib"); self.meta = json.load(open(d / "meta.json"))
        self.examples = json.load(open(ART / "examples.json")); self.version = reg["active"]; self.registry = reg
        log.info("loaded model %s (%s)", self.version, self.meta["trained_at"])


S = State()


@asynccontextmanager
async def lifespan(app):
    logging_setup.setup(); store.init(); events.start(); S.load()
    emit("startup", model_version=S.version, es_enabled=bool(events.ES_URL))
    yield


app = FastAPI(title="LinkGuard – UWB LOS/NLOS API", version="2.0", lifespan=lifespan,
              description="Tells you whether a UWB ranging measurement came from a clear (LOS) or blocked (NLOS) radio path.")


def _ua(ua: str):
    fam = next((n for k, n in (("Edg", "Edge"), ("Chrome", "Chrome"), ("Firefox", "Firefox"), ("Safari", "Safari"), ("curl", "curl"),
                               ("python", "python"), ("PostmanRuntime", "Postman")) if k.lower() in ua.lower()), "other")
    return fam, ("mobile" if "mobile" in ua.lower() else "desktop")


@app.middleware("http")
async def observe(request: Request, call_next):
    path = request.url.path
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    sid = (request.headers.get("x-session-id") or "")[:40] or None
    t1, t2 = request_id_var.set(rid), session_var.set(sid)
    t0 = time.perf_counter(); status = 500
    try:
        resp = await call_next(request); status = resp.status_code
        resp.headers["X-Request-ID"] = rid
        return resp
    except Exception:
        log.exception("unhandled error on %s %s", request.method, path, extra={"fields": {"request_id": rid}})
        return JSONResponse({"detail": "Internal server error", "request_id": rid}, status_code=500, headers={"X-Request-ID": rid})
    finally:
        ms = round((time.perf_counter() - t0) * 1000, 1)
        if path.startswith("/api/") and path not in NOISY:
            fam, dev = _ua(request.headers.get("user-agent", ""))
            ip = hashlib.sha256((SALT + (request.client.host if request.client else "")).encode()).hexdigest()[:12]
            log.info("%s %s -> %s in %sms", request.method, path, status, ms, extra={"fields": dict(request_id=rid, session_id=sid, status=status, latency_ms=ms)})
            emit("api_request", path=path, method=request.method, status=status, status_class=f"{status // 100}xx", latency_ms=ms, browser=fam, device=dev, client=ip)
            store.add_event(sid, "api_request", dict(path=path, status=status, ms=ms))
        request_id_var.reset(t1); session_var.reset(t2)


class Measurement(BaseModel):
    RANGE: float = Field(..., ge=0, description="Measured distance in metres")
    FP_IDX: float = Field(..., description="First-path index reported by the DW1000")
    FP_AMP1: float; FP_AMP2: float; FP_AMP3: float
    STDEV_NOISE: float; CIR_PWR: float = Field(..., gt=0); MAX_NOISE: float
    RXPACC: float = Field(..., gt=0, description="Accumulated preamble symbols")
    FRAME_LEN: float = 39; PREAM_LEN: float = 1024
    cir: Optional[List[float]] = Field(None, description=f"Optional raw CIR, {N_CIR} samples. Enables the more accurate 'full' model.")
    tag: Optional[str] = Field(None, description="Free label, e.g. anchor or tag id")


class Feedback(BaseModel):
    observation_id: int
    true_label: Literal["LOS", "NLOS"]


class UiEvent(BaseModel):
    name: str
    detail: Optional[dict] = None


def _verdict(p):
    conf = max(p, 1 - p)
    return dict(label="NLOS" if p >= .5 else "LOS", p_nlos=round(float(p), 4), confidence=round(float(conf), 4),
                certainty="high" if conf >= .9 else "medium" if conf >= .75 else "low")


def _signals(row):
    out = []
    labels = {"RANGE": "Range", "FP_AMP1": "First-path amplitude", "FP_AMP2": "Second amplitude", "CIR_PWR": "Total CIR power",
              "RXPACC": "Preamble accumulation", "STDEV_NOISE": "Noise std-dev", "MAX_NOISE": "Max noise", "fp_over_pwr": "First-path / total power"}
    for c, lab in labels.items():
        los, nlos = S.meta["reference"][c]["0"], S.meta["reference"][c]["1"]
        v = float(row[c]); spread = max(los[2] - los[0], nlos[2] - nlos[0], 1e-9)
        d_l, d_n = abs(v - los[1]), abs(v - nlos[1])
        out.append(dict(name=lab, value=round(v, 3), typical_los=round(los[1], 3), typical_nlos=round(nlos[1], 3),
                        leans="NLOS" if d_n < d_l else "LOS", strength=round(min(abs(d_l - d_n) / spread, 1.0), 2)))
    return sorted(out, key=lambda s: -s["strength"])[:5]


def _predict_df(df: pd.DataFrame, cir: Optional[np.ndarray]):
    name = "full" if cir is not None else "scalar"
    X = full_features(df, cir) if cir is not None else scalar_features(df)
    return name, X, S.models[name].predict_proba(X)[:, 1]


def _pred_event(source, oid, name, v, rng_m, has_cir, tag, feats):
    emit("prediction", source=source, observation_id=oid, model=name, model_version=S.version, label=v["label"], is_nlos=int(v["label"] == "NLOS"),
         p_nlos=v["p_nlos"], confidence=v["confidence"], certainty=v["certainty"], range_m=rng_m, has_cir=has_cir, tag=tag, features=feats)


@app.get("/api/health")
def health():
    return dict(status="ok", model_version=S.version, models=list(S.models), trained_at=S.meta["trained_at"], elasticsearch=events.es_status())


@app.get("/api/config")
def config():
    kb = os.getenv("KIBANA_URL", "").rstrip("/")
    return dict(kibana_url=kb, kibana_dashboard=f"{kb}/app/dashboards#/view/linkguard-dashboard" if kb else "",
                elasticsearch=events.es_status(), model_version=S.version)


@app.get("/api/model")
def model_info():
    m = S.meta
    return {k: m[k] for k in ("trained_at", "dataset", "rows", "algorithm", "metrics", "importances", "range_hist")} | dict(
        version=S.version, versions=list(S.registry["versions"]), parent=m.get("parent"), observations_used=m.get("observations_used", 0),
        required_fields=SCALAR_FIELDS, cir_length=N_CIR, max_batch=MAX_BATCH)


@app.get("/api/examples")
def examples(n: int = Query(8, ge=1, le=24)):
    return S.examples[:n]


@app.post("/api/predict")
def predict(m: Measurement):
    d = m.model_dump(); cir = d.pop("cir"); tag = d.pop("tag")
    if cir is not None and len(cir) != N_CIR:
        raise HTTPException(422, f"cir must have exactly {N_CIR} samples (got {len(cir)})")
    df = pd.DataFrame([d])
    name, X, p = _predict_df(df, np.array([cir], dtype=np.float32) if cir else None)
    v = _verdict(p[0]); sig = _signals(X.iloc[0])
    pulse = aligned_window(np.array([cir]), df["RXPACC"], df["FP_IDX"])[0].round(3).tolist() if cir else None
    oid = store.add_observation(request_id=request_id_var.get(), session_id=session_var.get(), source="single", tag=tag, model=name,
                                model_version=S.version, label=v["label"], p_nlos=v["p_nlos"], range_m=m.RANGE, features=d, cir=cir)
    _pred_event("single", oid, name, v, m.RANGE, cir is not None, tag, d)
    return dict(**v, model=name, model_version=S.version, observation_id=oid, signals=sig, pulse=pulse,
                advice="Treat this range with suspicion – the direct path looks blocked, so the distance is probably over-estimated."
                if v["label"] == "NLOS" else "The direct path looks clear – this range can be trusted for positioning.")


@app.post("/api/feedback")
def feedback(f: Feedback):
    """The user tells us the true path type of an earlier reading -> becomes a labelled training example."""
    row = store.set_feedback(f.observation_id, f.true_label)
    if not row: raise HTTPException(404, "Unknown observation_id")
    ok = row["label"] == f.true_label
    emit("feedback", observation_id=f.observation_id, predicted=row["label"], true_label=f.true_label, model_was_correct=ok,
         model=row["model"], model_version=row["model_version"])
    store.add_event(session_var.get(), "feedback_given", dict(correct=ok))
    return dict(ok=True, model_was_correct=ok, labeled_total=store.obs_stats()["labeled"])


@app.post("/api/predict/batch")
async def predict_batch(file: UploadFile = File(...)):
    """CSV with the 11 scalar columns (see /api/model). Add CIR0..CIR1015 to use the pulse too.
    An optional NLOS column (0/1) is treated as the true label and stored as labelled training data."""
    try:
        df = pd.read_csv(io.BytesIO(await file.read()))
    except Exception as e:
        raise HTTPException(400, f"Could not read CSV: {e}")
    missing = [c for c in SCALAR_FIELDS if c not in df.columns and c not in ("FRAME_LEN", "PREAM_LEN")]
    if missing: raise HTTPException(422, f"Missing columns: {', '.join(missing)}")
    if "FRAME_LEN" not in df: df["FRAME_LEN"] = 39
    if "PREAM_LEN" not in df: df["PREAM_LEN"] = 1024
    if len(df) == 0 or len(df) > MAX_BATCH: raise HTTPException(422, f"File must have between 1 and {MAX_BATCH} rows (got {len(df)})")
    df = df.dropna(subset=SCALAR_FIELDS).reset_index(drop=True)
    cir_cols = [f"CIR{i}" for i in range(N_CIR)]
    cir = df[cir_cols].to_numpy(dtype=np.float32) if all(c in df.columns for c in cir_cols) else None
    name, X, p = _predict_df(df, cir)
    labels = np.where(p >= .5, "NLOS", "LOS")
    rows = [dict(row=i + 1, range=float(df.RANGE[i]), label=str(labels[i]), p_nlos=round(float(p[i]), 4),
                 confidence=round(float(max(p[i], 1 - p[i])), 4)) for i in range(len(df))]
    out = dict(model=name, model_version=S.version, n=len(rows), n_los=int((labels == "LOS").sum()), n_nlos=int((labels == "NLOS").sum()),
               mean_range=round(float(df.RANGE.mean()), 3), results=rows)
    truth = None
    if "NLOS" in df.columns:
        t = pd.to_numeric(df["NLOS"], errors="coerce"); truth = np.where(t == 1, "NLOS", np.where(t == 0, "LOS", None))
        ok = [i for i in range(len(df)) if truth[i]]
        if ok: out["accuracy_vs_file_labels"] = round(float(np.mean([labels[i] == truth[i] for i in ok])), 4)
    sid, rid, fname = session_var.get(), request_id_var.get(), file.filename
    obs = []
    for i in range(min(len(df), MAX_LOGGED_ROWS)):
        feats = {c: float(df.at[i, c]) for c in SCALAR_FIELDS}
        obs.append(dict(request_id=rid, session_id=sid, source="batch", tag=fname, model=name, model_version=S.version, label=str(labels[i]),
                        p_nlos=float(p[i]), range_m=feats["RANGE"], features=feats, cir=cir[i] if cir is not None else None,
                        user_label=truth[i] if truth is not None and truth[i] else None, label_source="file" if truth is not None and truth[i] else None))
    store.add_observations(obs)
    for i in range(min(len(df), MAX_ES_ROWS)):
        _pred_event("batch", None, name, _verdict(p[i]), obs[i]["range_m"], cir is not None, fname, obs[i]["features"])
    emit("batch", n=out["n"], n_los=out["n_los"], n_nlos=out["n_nlos"], model=name, model_version=S.version, mean_range=out["mean_range"],
         has_cir=cir is not None, has_labels=truth is not None, tag=fname, accuracy_vs_file_labels=out.get("accuracy_vs_file_labels"))
    store.add_event(sid, "batch_upload", dict(n=out["n"], blocked=out["n_nlos"]))
    return out


@app.post("/api/events", status_code=202)
def ui_event(e: UiEvent):
    """Usage telemetry from the web UI (what features people use)."""
    if e.name not in UI_EVENTS: raise HTTPException(422, "unknown event name")
    detail = {k: str(v)[:60] for k, v in (e.detail or {}).items()}
    store.add_event(session_var.get(), e.name, detail)
    emit("ui", ui_event=e.name, **({"ui_view": detail["view"]} if "view" in detail else {}))
    return dict(accepted=True)


@app.get("/api/analytics")
def analytics(minutes: int = Query(60, ge=5, le=10080)):
    return store.analytics(minutes)


@app.get("/api/history")
def history(limit: int = Query(15, ge=1, le=200)):
    return store.recent(limit)


@app.delete("/api/history")
def clear_history():
    emit("history_cleared"); return store.clear_unlabeled()


@app.get("/api/observations/stats")
def obs_stats():
    return store.obs_stats()


@app.get("/api/observations/export")
def obs_export():
    """Labelled observations as CSV (the data used for retraining)."""
    rows = store.labeled_rows(with_cir=False)
    recs = [dict(id=r["id"], ts=r["ts"], source=r["source"], model_version=r["model_version"], predicted=r["label"], true_label=r["user_label"],
                 label_source=r["label_source"], **json.loads(r["features"])) for r in rows]
    return Response(pd.DataFrame(recs).to_csv(index=False), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=linkguard_labeled_observations.csv"})


@app.post("/api/admin/reload")
def reload_model(request: Request):
    """Activate a model version promoted by retrain.py without restarting. Needs ADMIN_TOKEN (header X-Admin-Token),
    or – if no token is configured – a request from localhost."""
    tok = os.getenv("ADMIN_TOKEN")
    if tok and request.headers.get("x-admin-token") != tok: raise HTTPException(403, "bad admin token")
    if not tok and (not request.client or request.client.host not in ("127.0.0.1", "::1")): raise HTTPException(403, "set ADMIN_TOKEN to enable remote reload")
    old = S.version; S.load(); emit("model_reload", previous=old, model_version=S.version)
    return dict(previous=old, active=S.version)


FRONT = HERE.parent / "frontend"
if FRONT.exists():
    app.mount("/assets", StaticFiles(directory=FRONT), name="assets")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(FRONT / "index.html", headers={"Cache-Control": "no-cache"})

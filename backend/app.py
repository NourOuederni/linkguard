"""LinkGuard API – serves the UWB LOS/NLOS classifier and the web UI.
Run:  uvicorn app:app --port 8000      (from the backend/ folder)"""
import io, json, sqlite3, time
from pathlib import Path
from typing import List, Optional
import numpy as np, pandas as pd, joblib
from fastapi import FastAPI, File, HTTPException, UploadFile, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from features import *

HERE = Path(__file__).parent
ART = HERE / "artifacts"
if not (ART / "models.joblib").exists():
    raise SystemExit("No trained model found. Run `python train.py <data_dir>` first.")
MODELS = joblib.load(ART / "models.joblib")
META = json.load(open(ART / "meta.json"))
EXAMPLES = json.load(open(ART / "examples.json"))
MAX_BATCH = 5000

# ---------- tiny SQLite history ----------
DB = sqlite3.connect(HERE / "history.db", check_same_thread=False)
DB.execute("""CREATE TABLE IF NOT EXISTS predictions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, source TEXT, label TEXT, p_nlos REAL,
  model TEXT, range_m REAL, tag TEXT)""")
DB.commit()

app = FastAPI(title="LinkGuard – UWB LOS/NLOS API", version="1.0",
              description="Tells you whether a UWB ranging measurement came from a clear (LOS) or blocked (NLOS) radio path.")


class Measurement(BaseModel):
    RANGE: float = Field(..., ge=0, description="Measured distance in metres")
    FP_IDX: float = Field(..., description="First-path index reported by the DW1000")
    FP_AMP1: float; FP_AMP2: float; FP_AMP3: float
    STDEV_NOISE: float; CIR_PWR: float = Field(..., gt=0); MAX_NOISE: float
    RXPACC: float = Field(..., gt=0, description="Accumulated preamble symbols")
    FRAME_LEN: float = 39; PREAM_LEN: float = 1024
    cir: Optional[List[float]] = Field(None, description=f"Optional raw CIR, {N_CIR} samples. Enables the more accurate 'full' model.")
    tag: Optional[str] = Field(None, description="Free label, e.g. anchor or tag id")


def _verdict(p):
    conf = max(p, 1 - p)
    return dict(label="NLOS" if p >= .5 else "LOS", p_nlos=round(float(p), 4), confidence=round(float(conf), 4),
                certainty="high" if conf >= .9 else "medium" if conf >= .75 else "low")


def _signals(row):
    """Compare key readings against the typical LOS / NLOS value (medians from the training data)."""
    out = []
    labels = {"RANGE": "Range", "FP_AMP1": "First-path amplitude", "FP_AMP2": "Second amplitude", "CIR_PWR": "Total CIR power",
              "RXPACC": "Preamble accumulation", "STDEV_NOISE": "Noise std-dev", "MAX_NOISE": "Max noise", "fp_over_pwr": "First-path / total power"}
    for c, lab in labels.items():
        los, nlos = META["reference"][c]["0"], META["reference"][c]["1"]
        v = float(row[c]); spread = max(los[2] - los[0], nlos[2] - nlos[0], 1e-9)
        d_l, d_n = abs(v - los[1]), abs(v - nlos[1])
        lean = "NLOS" if d_n < d_l else "LOS"
        strength = round(min(abs(d_l - d_n) / spread, 1.0), 2)
        out.append(dict(name=lab, value=round(v, 3), typical_los=round(los[1], 3), typical_nlos=round(nlos[1], 3), leans=lean, strength=strength))
    return sorted(out, key=lambda s: -s["strength"])[:5]


def _predict_df(df: pd.DataFrame, cir: Optional[np.ndarray]):
    if cir is not None:
        X = full_features(df, cir); name = "full"
    else:
        X = scalar_features(df); name = "scalar"
    return name, X, MODELS[name].predict_proba(X)[:, 1]


def _log(rows):
    DB.executemany("INSERT INTO predictions(ts,source,label,p_nlos,model,range_m,tag) VALUES(?,?,?,?,?,?,?)", rows); DB.commit()


@app.get("/api/health")
def health():
    return dict(status="ok", models=list(MODELS), trained_at=META["trained_at"])


@app.get("/api/model")
def model_info():
    return {k: META[k] for k in ("trained_at", "dataset", "rows", "algorithm", "metrics", "importances", "range_hist")} | dict(
        required_fields=SCALAR_FIELDS, cir_length=N_CIR, max_batch=MAX_BATCH)


@app.get("/api/examples")
def examples(n: int = Query(8, ge=1, le=len(EXAMPLES))):
    return EXAMPLES[:n]


@app.post("/api/predict")
def predict(m: Measurement):
    d = m.model_dump(); cir = d.pop("cir"); tag = d.pop("tag")
    if cir is not None and len(cir) != N_CIR:
        raise HTTPException(422, f"cir must have exactly {N_CIR} samples (got {len(cir)})")
    df = pd.DataFrame([d])
    name, X, p = _predict_df(df, np.array([cir], dtype=np.float32) if cir else None)
    v = _verdict(p[0]); sig = _signals(X.iloc[0])
    pulse = aligned_window(np.array([cir]), df["RXPACC"], df["FP_IDX"])[0].round(3).tolist() if cir else None
    _log([(time.time(), "single", v["label"], v["p_nlos"], name, m.RANGE, tag)])
    return dict(**v, model=name, signals=sig, pulse=pulse,
                advice="Treat this range with suspicion – the direct path looks blocked, so the distance is probably over-estimated."
                if v["label"] == "NLOS" else "The direct path looks clear – this range can be trusted for positioning.")


@app.post("/api/predict/batch")
async def predict_batch(file: UploadFile = File(...)):
    """CSV with the 11 scalar columns (see /api/model). Add CIR0..CIR1015 columns to use the pulse as well.
    Dataset files from the public release work as-is."""
    try:
        df = pd.read_csv(io.BytesIO(await file.read()))
    except Exception as e:
        raise HTTPException(400, f"Could not read CSV: {e}")
    missing = [c for c in SCALAR_FIELDS if c not in df.columns and c not in ("FRAME_LEN", "PREAM_LEN")]
    if missing:
        raise HTTPException(422, f"Missing columns: {', '.join(missing)}")
    if "FRAME_LEN" not in df: df["FRAME_LEN"] = 39
    if "PREAM_LEN" not in df: df["PREAM_LEN"] = 1024
    if len(df) == 0 or len(df) > MAX_BATCH:
        raise HTTPException(422, f"File must have between 1 and {MAX_BATCH} rows (got {len(df)})")
    df = df.dropna(subset=SCALAR_FIELDS).reset_index(drop=True)
    cir_cols = [f"CIR{i}" for i in range(N_CIR)]
    cir = df[cir_cols].to_numpy(dtype=np.float32) if all(c in df.columns for c in cir_cols) else None
    name, X, p = _predict_df(df, cir)
    labels = np.where(p >= .5, "NLOS", "LOS")
    rows = [dict(row=i + 1, range=float(df.RANGE[i]), label=str(labels[i]), p_nlos=round(float(p[i]), 4),
                 confidence=round(float(max(p[i], 1 - p[i])), 4)) for i in range(len(df))]
    out = dict(model=name, n=len(rows), n_los=int((labels == "LOS").sum()), n_nlos=int((labels == "NLOS").sum()),
               mean_range=round(float(df.RANGE.mean()), 3), results=rows)
    if "NLOS" in df.columns:
        truth = df["NLOS"].astype(int).to_numpy(); out["accuracy_vs_file_labels"] = round(float(((p >= .5).astype(int) == truth).mean()), 4)
    _log([(time.time(), "batch", r["label"], r["p_nlos"], name, r["range"], file.filename) for r in rows[:500]])
    return out


@app.get("/api/history")
def history(limit: int = Query(15, ge=1, le=200)):
    cur = DB.execute("SELECT ts,source,label,p_nlos,model,range_m,tag FROM predictions ORDER BY id DESC LIMIT ?", (limit,))
    recent = [dict(ts=r[0], source=r[1], label=r[2], p_nlos=r[3], model=r[4], range=r[5], tag=r[6]) for r in cur]
    tot, nl = DB.execute("SELECT COUNT(*), COALESCE(SUM(label='NLOS'),0) FROM predictions").fetchone()
    return dict(total=tot, nlos=int(nl), los=tot - int(nl), recent=recent)


@app.delete("/api/history")
def clear_history():
    DB.execute("DELETE FROM predictions"); DB.commit(); return dict(cleared=True)


FRONT = HERE.parent / "frontend"
if FRONT.exists():
    app.mount("/assets", StaticFiles(directory=FRONT), name="assets")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(FRONT / "index.html")

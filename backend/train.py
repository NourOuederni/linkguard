"""Train the LOS/NLOS models and write artefacts to backend/artifacts/.
Usage:  python train.py [path/to/data_dir]     (folder with uwb_dataset_part*.csv)"""
import sys, glob, json, time
from pathlib import Path
import numpy as np, pandas as pd, joblib
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import train_test_split
from sklearn.metrics import accuracy_score, f1_score, roc_auc_score, confusion_matrix
from features import *

HERE = Path(__file__).parent
ART = HERE / "artifacts"; ART.mkdir(exist_ok=True)
data_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent / "data"
SEED = 1

files = sorted(glob.glob(str(data_dir / "uwb_dataset_part*.csv")))
assert files, f"no uwb_dataset_part*.csv in {data_dir}"
print("loading", len(files), "files ...")
df = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
cir_cols = [f"CIR{i}" for i in range(N_CIR)]
y = df["NLOS"].astype(int).to_numpy()
cir = df[cir_cols].to_numpy(dtype=np.float32)
X_scalar = scalar_features(df)
X_full = full_features(df, cir)
print("rows:", len(df))

idx_tr, idx_te = train_test_split(np.arange(len(df)), test_size=0.2, stratify=y, random_state=SEED)
metrics, models, importances = {}, {}, {}
for name, X in (("scalar", X_scalar), ("full", X_full)):
    mk = lambda: RandomForestClassifier(n_estimators=300, min_samples_leaf=2, n_jobs=-1, random_state=SEED)
    t0 = time.time(); m = mk().fit(X.iloc[idx_tr], y[idx_tr])
    p = m.predict_proba(X.iloc[idx_te])[:, 1]; pred = (p >= .5).astype(int)
    tn, fp, fn, tp = confusion_matrix(y[idx_te], pred).ravel()
    metrics[name] = dict(accuracy=accuracy_score(y[idx_te], pred), f1=f1_score(y[idx_te], pred),
                         roc_auc=roc_auc_score(y[idx_te], p), nlos_recall=tp / (tp + fn),
                         nlos_precision=tp / (tp + fp), los_recall=tn / (tn + fp),
                         confusion=dict(tn=int(tn), fp=int(fp), fn=int(fn), tp=int(tp)),
                         n_train=int(len(idx_tr)), n_test=int(len(idx_te)))
    print(name, {k: round(v, 4) for k, v in metrics[name].items() if isinstance(v, float)}, f"{time.time()-t0:.0f}s")
    final = mk().fit(X, y)                       # ship the model refit on all rows
    models[name] = final
    importances[name] = dict(sorted(zip(X.columns, map(float, final.feature_importances_)), key=lambda kv: -kv[1]))

joblib.dump(models, ART / "models.joblib", compress=3)

# per-class medians of the key features: used by the API to explain a verdict
key = ["RANGE", "FP_AMP1", "FP_AMP2", "CIR_PWR", "RXPACC", "STDEV_NOISE", "MAX_NOISE", "fp_over_pwr"]
ref = {c: {str(k): [float(v) for v in X_scalar.loc[y == k, c].quantile([.25, .5, .75])] for k in (0, 1)} for c in key}

# range histogram per class for the dashboard
bins = np.arange(0, 16.5, 0.5)
hist = {str(k): np.histogram(df.loc[y == k, "RANGE"], bins=bins)[0].tolist() for k in (0, 1)}

# real example measurements (from the hold-out set) for the "try an example" buttons
rng = np.random.default_rng(SEED); ex = []
for k in (0, 1):
    for i in rng.choice(idx_te[y[idx_te] == k], 6, replace=False):
        row = df.iloc[i]
        ex.append(dict(truth="NLOS" if k else "LOS", **{c: float(row[c]) for c in SCALAR_FIELDS},
                       cir=[float(v) for v in cir[i]]))
rng.shuffle(ex)
meta = dict(trained_at=time.strftime("%Y-%m-%d %H:%M"), dataset="UWB LOS/NLOS Data Set (Bregar, JSI SensorLab, CC-BY-4.0)",
            rows=int(len(df)), algorithm="Random Forest (300 trees)", metrics=metrics,
            importances={k: dict(list(v.items())[:12]) for k, v in importances.items()},
            reference=ref, range_hist=dict(bins=bins[:-1].tolist(), **hist))
json.dump(meta, open(ART / "meta.json", "w"), indent=1)
json.dump(ex, open(ART / "examples.json", "w"))
print("saved to", ART)

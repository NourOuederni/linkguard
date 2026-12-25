"""Retrain LinkGuard from the original dataset PLUS the labelled observations collected in production.

  python retrain.py --data path/to/uwb_dataset_folder            # train a candidate, compare with the active model, save as a new version
  python retrain.py --data ... --promote                          # ...and activate it if it is not worse (then reload the running API)

Where do labels come from?  (1) users pressing "Yes / No, it was ..." under a verdict,
                            (2) uploaded CSVs that contain an NLOS (0/1) column.
Safety: the candidate (original data + user data) is compared with a baseline trained the same way WITHOUT user data.
It is only promoted if it is not worse on the ORIGINAL held-out test set and on a held-out slice of the user data
("field test"). (The shipped model is refit on all rows, so it cannot be scored fairly on those sets.) Use --force to override. Old versions are kept for rollback
(edit artifacts/registry.json -> "active", then POST /api/admin/reload).
"""
import argparse, glob, json, os, sys, time, urllib.request
from pathlib import Path
import joblib, numpy as np, pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score, roc_auc_score
from sklearn.model_selection import train_test_split
import store
from features import *

HERE = Path(__file__).parent
ART = Path(os.getenv("LINKGUARD_ARTIFACTS", HERE / "artifacts"))
SEED = 1

ap = argparse.ArgumentParser()
ap.add_argument("--data", required=True, help="folder with the original uwb_dataset_part*.csv files")
ap.add_argument("--min-new", type=int, default=30, help="need at least this many NEW labelled observations")
ap.add_argument("--obs-weight", type=float, default=1.0, help="sample weight of a user observation vs a dataset row")
ap.add_argument("--trees", type=int, default=300)
ap.add_argument("--promote", action="store_true"); ap.add_argument("--force", action="store_true")
ap.add_argument("--reload-url", default="http://localhost:8000/api/admin/reload")
a = ap.parse_args()

store.init()
new_rows = store.labeled_rows(only_new=True, with_cir=False)
all_rows = store.labeled_rows(only_new=False, with_cir=True)
print(f"labelled observations: {len(all_rows)} total, {len(new_rows)} new since the last promoted training")
if len(new_rows) < a.min_new and not a.force:
    sys.exit(f"Not enough new labelled data (need {a.min_new}). Collect more feedback, or lower --min-new.")

reg_file = ART / "registry.json"
reg = json.load(open(reg_file)) if reg_file.exists() else {"active": "v1", "versions": {"v1": {"path": "."}}}
cur_dir = ART / reg["versions"][reg["active"]]["path"]
cur_models = joblib.load(cur_dir / "models.joblib"); cur_meta = json.load(open(cur_dir / "meta.json"))
nxt = "v%d" % (max(int(v[1:]) for v in reg["versions"]) + 1)
print(f"active model: {reg['active']}  ->  candidate: {nxt}")

# ---- original data (same split as train.py, so hold-out numbers are comparable across versions)
files = sorted(glob.glob(str(Path(a.data) / "uwb_dataset_part*.csv"))); assert files, "no uwb_dataset_part*.csv found"
print("loading original dataset ...")
df = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
y = df["NLOS"].astype(int).to_numpy()
cir = df[[f"CIR{i}" for i in range(N_CIR)]].to_numpy(dtype=np.float32)
Xs, Xf = scalar_features(df), full_features(df, cir)
idx_tr, idx_te = train_test_split(np.arange(len(df)), test_size=0.2, stratify=y, random_state=SEED)

# ---- user observations
recs, seen = [], set()
for r in all_rows:
    f = json.loads(r["features"]); key = (tuple(sorted(f.items())), r["user_label"])
    if key in seen: continue                       # drop exact duplicates (same reading submitted twice)
    seen.add(key); recs.append(dict(id=r["id"], y=int(r["user_label"] == "NLOS"), cir=store.unpack_cir(r["cir"]), **f))
od = pd.DataFrame(recs); oy = od["y"].to_numpy(); has_cir = np.array([c is not None for c in od["cir"]])
print(f"user observations after de-duplication: {len(od)} ({has_cir.sum()} with pulse), blocked share {oy.mean():.0%}")
oXs = scalar_features(od)
oXf = full_features(od[has_cir].reset_index(drop=True), np.vstack(od.loc[has_cir, "cir"].to_list())) if has_cir.any() else None
ocir_pos = np.where(has_cir)[0]                    # row index in `od` for each row of oXf

field = len(od) >= 50
if field:
    strat = oy if min(np.bincount(oy, minlength=2)) >= 2 else None
    o_tr, o_te = train_test_split(np.arange(len(od)), test_size=0.2, stratify=strat, random_state=SEED)
else:
    o_tr, o_te = np.arange(len(od)), np.array([], dtype=int)
    print("fewer than 50 user observations: skipping the field test (all of them are used for training)")


def fit(X, yy, w):
    return RandomForestClassifier(n_estimators=a.trees, min_samples_leaf=2, n_jobs=-1, random_state=SEED).fit(X, yy, sample_weight=w)


def stack(name, rows_o):
    """Training matrices: original train rows + the chosen user rows (rows_o indexes od)."""
    if name == "scalar":
        X = pd.concat([Xs.iloc[idx_tr], oXs.iloc[rows_o]]); yy = np.r_[y[idx_tr], oy[rows_o]]; n_o = len(rows_o)
    else:
        sel = [i for i, p in enumerate(ocir_pos) if p in set(rows_o)]
        X = pd.concat([Xf.iloc[idx_tr]] + ([oXf.iloc[sel]] if sel else [])); yy = np.r_[y[idx_tr], oy[ocir_pos[sel]] if sel else []]; n_o = len(sel)
    return X, yy.astype(int), np.r_[np.ones(len(idx_tr)), np.full(n_o, a.obs_weight)]


def report(model, X, yy):
    p = model.predict_proba(X)[:, 1]; pr = (p >= .5).astype(int); tn, fp, fn, tp = confusion_matrix(yy, pr, labels=[0, 1]).ravel()
    return dict(accuracy=accuracy_score(yy, pr), f1=f1_score(yy, pr), roc_auc=roc_auc_score(yy, p) if len(set(yy)) > 1 else float("nan"),
                nlos_recall=tp / max(tp + fn, 1), nlos_precision=tp / max(tp + fp, 1), los_recall=tn / max(tn + fp, 1),
                confusion=dict(tn=int(tn), fp=int(fp), fn=int(fn), tp=int(tp)))


def field_set(name):
    if not field: return None
    if name == "scalar": return oXs.iloc[o_te], oy[o_te]
    sel = [i for i, p in enumerate(ocir_pos) if p in set(o_te)]
    return (oXf.iloc[sel], oy[ocir_pos[sel]]) if len(sel) >= 10 else None


# ---- 1) candidate trained on train-split only -> honest comparison with the active model
rows, verdict_ok, cand_metrics = [], True, {}
for name, Xb in (("scalar", Xs), ("full", Xf)):
    t0 = time.time(); X, yy, w = stack(name, o_tr); cand = fit(X, yy, w)
    Xr, yr, wr = stack(name, np.array([], dtype=int)); ref = fit(Xr, yr, wr)          # baseline: same recipe, no user data
    base_c, base_o = report(cand, Xb.iloc[idx_te], y[idx_te]), report(ref, Xb.iloc[idx_te], y[idx_te])
    cand_metrics[name] = dict(**base_c, n_train=int(len(yy)), n_test=int(len(idx_te)))
    fs = field_set(name); fc = fo = None
    if fs is not None: fc, fo = report(cand, *fs)["accuracy"], report(ref, *fs)["accuracy"]
    rows.append((name, base_o["accuracy"], base_c["accuracy"], fo, fc, len(fs[1]) if fs else 0))
    verdict_ok &= base_c["accuracy"] >= base_o["accuracy"] - 0.01 and (fc is None or fc >= fo - max(0.02, 1 / len(fs[1])))
    print(f"  trained {name} candidate on {len(yy)} rows in {time.time() - t0:.0f}s")

fmt = lambda v: "   –  " if v is None else f"{v:6.1%}"
print("\n                 original hold-out          user-data field test      (baseline = no user data)")
print("model    baseline -> candidate      baseline -> candidate   (n)")
for n, bo, bc, fo, fc, nf in rows: print(f"{n:<8} {fmt(bo)} -> {fmt(bc)}       {fmt(fo)} -> {fmt(fc)}   ({nf})")
print("\nstored hold-out accuracy of the active model (%s): %s" % (reg["active"], ", ".join(f"{k} {v['accuracy']:.1%}" for k, v in cur_meta["metrics"].items())))
print("rule: candidate may not lose >1 point on the original hold-out nor clearly lose on the field test ->", "PASS" if verdict_ok else "FAIL")

# ---- 2) final models: refit on everything (original data + all user observations)
print("\nrefitting final models on all data ...")
final, imps = {}, {}
for name, Xb in (("scalar", Xs), ("full", Xf)):
    allr = np.arange(len(od)); Xo = oXs if name == "scalar" else oXf; yo = oy if name == "scalar" else oy[ocir_pos]
    X = pd.concat([Xb, Xo]); yy = np.r_[y, yo]; w = np.r_[np.ones(len(Xb)), np.full(len(yo), a.obs_weight)]
    final[name] = fit(X, yy, w); imps[name] = dict(sorted(zip(X.columns, map(float, final[name].feature_importances_)), key=lambda kv: -kv[1]))

out = ART / "versions" / nxt; out.mkdir(parents=True, exist_ok=True)
joblib.dump(final, out / "models.joblib", compress=3)
meta = dict(cur_meta, version=nxt, parent=reg["active"], trained_at=time.strftime("%Y-%m-%d %H:%M"), rows=int(len(df) + len(od)),
            observations_used=int(len(od)), metrics=cand_metrics, importances={k: dict(list(v.items())[:12]) for k, v in imps.items()},
            promotion_check=dict(passed=bool(verdict_ok), obs_weight=a.obs_weight))
json.dump(meta, open(out / "meta.json", "w"), indent=1)
print(f"saved candidate {nxt} -> {out}")

if a.promote and (verdict_ok or a.force):
    reg["versions"][nxt] = dict(path=f"versions/{nxt}", parent=reg["active"], created=meta["trained_at"], observations_used=int(len(od)))
    prev, reg["active"] = reg["active"], nxt
    json.dump(reg, open(reg_file, "w"), indent=1)
    store.mark_trained([r["id"] for r in all_rows], nxt)
    print(f"PROMOTED: active model is now {nxt} (was {prev}). To roll back set \"active\" back in {reg_file}.")
    try:
        hdr = {"X-Admin-Token": os.environ["ADMIN_TOKEN"]} if os.getenv("ADMIN_TOKEN") else {}
        print("API reloaded:", urllib.request.urlopen(urllib.request.Request(a.reload_url, method="POST", headers=hdr), timeout=30).read().decode())
    except Exception as e:
        print(f"(could not reload the running API automatically: {e}. Restart it, or POST {a.reload_url})")
elif a.promote:
    print("NOT promoted: the candidate did not pass the safety check (use --force to override).")
else:
    print(f"Candidate NOT activated. Re-run with --promote to activate it.")

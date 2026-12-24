# LinkGuard – UWB LOS / NLOS checker

A small web app around the Random-Forest model from your notebook. A user pastes one UWB ranging reading
(or uploads a log) and learns whether the radio path was **clear (LOS)** or **blocked (NLOS)** – i.e. whether the distance can be trusted.

```
frontend/   index.html, style.css, app.js   – dashboard UI (no build step)
backend/    app.py       FastAPI server + REST API (also serves the frontend)
            features.py  feature engineering shared by training and serving
            train.py     trains the models -> backend/artifacts/
            artifacts/   trained models, metrics, example readings (already included)
```

## Run it
```bash
pip install -r requirements.txt
cd backend
uvicorn app:app --port 8000
# open http://localhost:8000      (interactive API docs: http://localhost:8000/docs)
```
Re-train (optional): download the 7 CSV files of the *UWB LOS/NLOS Data Set* into a folder and run
`python train.py path/to/folder`.

## What the user can do
| Screen | Purpose |
|---|---|
| Check a link | Enter one reading (or load a real example) -> verdict, probability, the signals that tipped it, the received pulse |
| Batch upload | CSV of readings -> per-row verdicts, share of blocked links, CSV download |
| History | Log of every check (SQLite, `backend/history.db`) |
| The model | Held-out metrics, confusion matrix, feature importance |

## API
| Method & path | Description |
|---|---|
| `GET /api/health` | liveness |
| `GET /api/model` | metrics, importances, required fields |
| `GET /api/examples?n=8` | real readings with recorded labels |
| `POST /api/predict` | JSON body with the 11 fields (`RANGE, FP_IDX, FP_AMP1-3, STDEV_NOISE, CIR_PWR, MAX_NOISE, RXPACC, FRAME_LEN, PREAM_LEN`), optional `cir` (1016 floats) and `tag` |
| `POST /api/predict/batch` | multipart CSV upload (`file`) |
| `GET/DELETE /api/history` | recent checks / clear |

```bash
curl -X POST localhost:8000/api/predict -H 'content-type: application/json' -d '{
 "RANGE":4.1,"FP_IDX":726,"FP_AMP1":2105,"FP_AMP2":2858,"FP_AMP3":2858,
 "STDEV_NOISE":88,"CIR_PWR":1238,"MAX_NOISE":1303,"RXPACC":1024}'
```

## Two models
* **quick** (no pulse): 12 scalar features -> 91.6 % hold-out accuracy
* **pulse** (send `cir`): + 8 pulse-shape features -> 92.4 % accuracy, AUC 0.976

Both are scikit-learn Random Forests (300 trees); metrics come from a stratified 80/20 split, the shipped models are refit on all 42 000 rows.

## Known limits
* Honest generalisation is lower than the hold-out figure: in your notebook, training on short range and testing on > 4 m dropped accuracy by ~7.5 points.
* Trained on one hardware (DW1000) and one set of rooms – expect lower accuracy on other devices or environments.
* "What tipped the decision" compares readings with typical clear/blocked medians; it is an explanation aid, not the model's exact reasoning.

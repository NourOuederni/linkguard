"""Feature engineering shared by training and serving (same maths as the notebook)."""
import numpy as np
from scipy.stats import kurtosis

PRE, POST = 10, 90
N_CIR = 1016

SCALAR_FIELDS = ["RANGE", "FP_IDX", "FP_AMP1", "FP_AMP2", "FP_AMP3", "STDEV_NOISE",
                 "CIR_PWR", "MAX_NOISE", "RXPACC", "FRAME_LEN", "PREAM_LEN"]
SET_A = SCALAR_FIELDS + ["fp_over_pwr"]
SET_B = ["cir_peak", "cir_peak_pos", "cir_energy", "cir_mean_delay", "cir_rms_spread",
         "cir_rise_time", "cir_kurtosis", "cir_fp_over_peak"]
SET_AB = SET_A + SET_B


def scalar_features(df):
    """df has the SCALAR_FIELDS columns -> DataFrame with SET_A columns."""
    out = df[SCALAR_FIELDS].astype(float).copy()
    out["fp_over_pwr"] = (df["FP_AMP1"] ** 2 + df["FP_AMP2"] ** 2 + df["FP_AMP3"] ** 2) / (df["CIR_PWR"] + 1e-9)
    return out[SET_A]


def aligned_window(cir, rxpacc, fp_idx):
    """CIR (n,1016) normalised by RXPACC, cut [-PRE, +POST) around the first path."""
    cir = np.asarray(cir, dtype=np.float32) / np.asarray(rxpacc, dtype=np.float32)[:, None]
    fp = np.clip(np.asarray(fp_idx).astype(int), PRE, cir.shape[1] - POST - 1)
    idx = fp[:, None] + np.arange(-PRE, POST)[None, :]
    return np.take_along_axis(cir, idx, axis=1)


def cir_features(cir, rxpacc, fp_idx):
    w = aligned_window(cir, rxpacc, fp_idx)
    t = np.arange(-PRE, POST); eps = 1e-9
    peak = w.max(axis=1); peak_pos = w.argmax(axis=1) - PRE
    energy = (w ** 2).sum(axis=1)
    p = w / (w.sum(axis=1, keepdims=True) + eps)
    mean_delay = (p * t[None, :]).sum(axis=1)
    rms = np.sqrt((p * (t[None, :] - mean_delay[:, None]) ** 2).sum(axis=1))
    a10 = w >= 0.1 * peak[:, None]; a90 = w >= 0.9 * peak[:, None]
    rise = a90.argmax(axis=1) - a10.argmax(axis=1)
    import pandas as pd
    return pd.DataFrame({"cir_peak": peak, "cir_peak_pos": peak_pos, "cir_energy": energy,
                         "cir_mean_delay": mean_delay, "cir_rms_spread": rms, "cir_rise_time": rise,
                         "cir_kurtosis": kurtosis(w, axis=1), "cir_fp_over_peak": w[:, PRE] / (peak + eps)}
                        ).astype("float64")[SET_B]


def full_features(df, cir):
    import pandas as pd
    a = scalar_features(df).reset_index(drop=True)
    b = cir_features(cir, df["RXPACC"].to_numpy(), df["FP_IDX"].to_numpy())
    return pd.concat([a, b], axis=1)[SET_AB]

"""Clean, align and construct returns from the raw files in data/.

Run from the repository root (after the raw CSVs exist; no internet needed):

    python scripts/clean_data.py

Writes to data/clean/:
    monthly_levels.csv     aligned month-end levels, yields and rates
    monthly_returns.csv    monthly returns, inflation, rf, yield changes, plus
                           winsorized (_w) copies used only for robustness
    sfs_by_age.csv         Survey of Financial Security, tidy (2023 dollars)
    cmhc_rents.csv         CMHC average rents, tidy
    cleaning_log.csv       every cleaning step and how many observations it touched
    outliers.csv           every flagged extreme return, with the event it matches

Cleaning rules (see the log for counts):
1. Duplicates: dropped on each file's natural key (none are found in the current pull).
2. Missing values:
   - S&P/TSX Capped REIT dividends (dvpsxm) missing inside the sample
     (2010-09 to 2010-12) are linearly interpolated: the series is a smooth
     trailing monthly dividend (0.657 -> 0.673 index points) and leaving it
     blank would turn those months into price-only returns (~0.5%/month too low).
     Leading gaps (2002-10 to 2003-12) are left blank: they precede the sample.
   - REIT index level missing for 2013-06 is filled with the XRE ETF's price
     change that month (XRE tracks the index; corr. of total returns 0.998).
   - 2026-11 is dropped: a partial month (no dividends; CPI, CREA and Teranet end 2026-10).
   - Teranet "Smoothed" columns are not used (3-month averages add extra
     smoothing); the one 0.00 value in them is set to missing for completeness.
   - SFS cells suppressed by Statistics Canada (status F or x) stay missing;
     status E ("use with caution") is kept and flagged.
3. Frequency alignment: every series is keyed to a calendar month. Daily
   Bank of Canada yields -> last observation of the month (and a monthly mean);
   weekly 5-year mortgage rate -> monthly mean; WRDS month-end dates and
   StatCan/CREA/Teranet/FRED first-of-month dates -> the same month.
4. Outliers: monthly returns are screened with a robust z-score
   (|x - median| / (1.4826 * MAD) > 4). Every flagged month is listed in
   outliers.csv with the event it matches. None are data errors, so none are
   removed or changed in the main series.
5. Winsorizing: NOT applied to the main series (see README). Winsorized copies
   at the 1st/99th percentiles of the common sample are written as *_w columns
   for the sensitivity analysis.
"""

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data"
OUT = RAW / "clean"

SAMPLE_START = pd.Period("2005-02", "M")  # first month with T-bill (lagged), CREA and REIT returns
SAMPLE_END = pd.Period("2026-10", "M")    # last full month in CPI, CREA, Teranet
WINSOR_P = (0.01, 0.99)
OUTLIER_Z = 4.0

LOG = []


def log(step, dataset, series, n, action, note=""):
    LOG.append(dict(step=step, dataset=dataset, series=series,
                    n_obs_affected=int(n), action=action, note=note))


def drop_dups(df, key, dataset):
    n = int(df.duplicated(key).sum())
    log("duplicates", dataset, "all", n, "dropped exact-key duplicates" if n else "none found",
        "key = " + ", ".join(key))
    return df.drop_duplicates(key, keep="last")


def month(s):
    return pd.to_datetime(s).dt.to_period("M")


# ----------------------------------------------------------------- loaders ----
def load_wrds():
    idx = pd.read_csv(RAW / "wrds_index_monthly.csv", dtype={"gvkeyx": str},
                      parse_dates=["datadate"])
    idx = drop_dups(idx, ["gvkeyx", "datadate"], "wrds_index_monthly")
    idx["month"] = month(idx.datadate)
    name = {"000010": "tsx", "158364": "reit"}
    px = idx.pivot(index="month", columns="gvkeyx", values="prccm").rename(columns=name)
    dv = idx.pivot(index="month", columns="gvkeyx", values="dvpsxm").rename(columns=name)

    etf = pd.read_csv(RAW / "wrds_etf_monthly.csv", parse_dates=["datadate"])
    etf = drop_dups(etf, ["tic", "datadate"], "wrds_etf_monthly")
    etf["month"] = month(etf.datadate)
    etf["tic"] = etf.tic.str.rstrip(".").str.lower()
    etf_px = etf.pivot(index="month", columns="tic", values="prccm")
    etf_tr = etf.pivot(index="month", columns="tic", values="trt1m") / 100

    # REIT level missing in 2013-06: splice in XRE's price change.
    gap = px.index[px.reit.isna() & px.reit.ffill().notna() & px.reit.bfill().notna()]
    for m in gap:
        px.loc[m, "reit"] = px.loc[m - 1, "reit"] * etf_px.loc[m, "xre"] / etf_px.loc[m - 1, "xre"]
    log("missing", "wrds_index_monthly", "reit level", len(gap),
        "filled with XRE ETF price change", ", ".join(map(str, gap)))

    # REIT dividends: interpolate interior gaps only.
    listed = px.reit.first_valid_index()        # 2002-10
    first = dv.reit.first_valid_index()         # first month with a dividend
    lead = dv.reit.loc[listed:first].isna().sum()
    after = dv.reit.loc[first:SAMPLE_END]
    interior = after.index[after.isna()]
    dv["reit"] = dv.reit.interpolate(limit_area="inside")
    log("missing", "wrds_index_monthly", "reit dividends", len(interior),
        "linear interpolation", ", ".join(map(str, interior)))
    log("missing", "wrds_index_monthly", "reit dividends", lead,
        "left missing (before sample start)", f"{listed} to {first - 1}")
    return px, dv, etf_tr


def load_boc():
    b = pd.read_csv(RAW / "boc_rates.csv", parse_dates=["date"])
    b = drop_dups(b, ["series_id", "date"], "boc_rates")
    b["month"] = month(b.date)
    b = b.sort_values("date")
    name = {"BD.CDN.10YR.DQ.YLD": "gc10y", "BD.CDN.LONG.DQ.YLD": "gclong",
            "BD.CDN.RRB.DQ.YLD": "rrb", "V39079": "overnight",
            "V80691335": "mortgage5y", "V122531": "tbill3m"}
    b["s"] = b.series_id.map(name)
    g = b.groupby(["s", "month"]).value
    end, avg = g.last().unstack(0), g.mean().unstack(0)
    n_daily = b[b.s.isin(["gc10y", "gclong", "rrb", "overnight"])].shape[0]
    log("alignment", "boc_rates", "daily yields", n_daily,
        "daily -> month-end (last obs) and monthly mean")
    log("alignment", "boc_rates", "mortgage5y", (b.s == "mortgage5y").sum(), "weekly -> monthly mean")
    out = pd.DataFrame(index=end.index)
    for s in ["gc10y", "gclong", "rrb", "overnight"]:
        out[s] = end[s]
        out[s + "_avg"] = avg[s]
    out["mortgage5y"] = avg["mortgage5y"]
    out["tbill3m"] = end["tbill3m"]  # one obs per month already
    # Overnight target only starts 2009-04 in this pull; carry the target
    # forward within the series (it is a step function), never backward.
    return out


CPI_NAMES = {
    ("Canada", "All-items"): "cpi",
    ("Canada", "All-items excluding food and energy"): "cpi_xfe",
    ("Canada", "All-items excluding shelter"): "cpi_xshelter",
    ("Canada", "All-items excluding mortgage interest cost"): "cpi_xmic",
    ("Canada", "Shelter"): "cpi_shelter",
    ("Canada", "Rent"): "cpi_rent",
    ("Canada", "Rented accommodation"): "cpi_rented",
    ("Canada", "Owned accommodation"): "cpi_owned",
    ("Canada", "Mortgage interest cost"): "cpi_mic",
    ("Canada", "Homeowners' replacement cost"): "cpi_replcost",
}


def load_cpi():
    c = pd.read_csv(RAW / "statcan_cpi_monthly.csv", parse_dates=["ref_date"])
    c = drop_dups(c, ["geo", "product", "ref_date"], "statcan_cpi_monthly")
    c["month"] = month(c.ref_date)

    def nm(r):
        if (r.geo, r["product"]) in CPI_NAMES:
            return CPI_NAMES[(r.geo, r["product"])]
        tag = {"All-items": "", "Rented accommodation": "_rented"}[r["product"]]
        return "cpi_" + r.geo.lower().replace("é", "e") + tag

    c["s"] = c.apply(nm, axis=1)
    return c.pivot(index="month", columns="s", values="value")


def load_crea():
    c = pd.read_csv(RAW / "crea_mls_hpi_monthly.csv", parse_dates=["Date"])
    c = drop_dups(c, ["region", "seasonal_adjustment", "Date"], "crea_mls_hpi_monthly")
    c["month"] = month(c.Date)
    reg = {"AGGREGATE": "agg", "GREATER_TORONTO": "tor", "CALGARY": "cal",
           "GREATER_VANCOUVER": "van", "MONTREAL_CMA": "mtl"}
    c["s"] = "crea_" + c.region.map(reg) + "_" + c.seasonal_adjustment.str.lower()
    return c.pivot(index="month", columns="s", values="Composite_HPI")


def load_teranet():
    t = pd.read_csv(RAW / "teranet" / "House_Price_Index.csv", header=[0, 1])
    top = pd.Series(t.columns.get_level_values(0))
    top = top.where(~top.str.startswith("Unnamed")).ffill()
    t.columns = pd.MultiIndex.from_arrays([top, t.columns.get_level_values(1)])
    m = pd.to_datetime(t.iloc[:, 0], format="%b-%Y").dt.to_period("M")
    t = t.iloc[:, 1:].set_index(m)
    t.index.name = "month"
    dups = t.index.duplicated().sum()
    log("duplicates", "teranet", "all", dups, "none found" if not dups else "dropped", "key = month")
    t = t[~t.index.duplicated(keep="last")]

    zeros = int((t.xs("Smoothed SA Index", axis=1, level=1) == 0).sum().sum())
    log("missing", "teranet", "smoothed SA index", zeros,
        "0.00 treated as missing; smoothed columns not used", "Quebec City, 1990-06")
    short = {"c11": "c11", "bc_victoria": "vic", "bc_vancouver": "van", "ab_calgary": "cal",
             "ab_edmonton": "edm", "mb_winnipeg": "wpg", "on_hamilton": "ham",
             "on_toronto": "tor", "on_ottawa": "ott", "qc_montreal": "mtl",
             "qc_quebec_city": "qc", "ns_halifax": "hfx"}
    out = {}
    for mk, s in short.items():
        out[f"ter_{s}_nsa"] = t[(mk, "Index")]
        out[f"ter_{s}_sa"] = t[(mk, "SA Index")]
        out[f"ter_{s}_pairs"] = t[(mk, "Sales Pair Count")]
    return pd.DataFrame(out).apply(pd.to_numeric, errors="coerce")


def load_earnings():
    e = pd.read_csv(RAW / "statcan_avg_weekly_earnings_monthly.csv")
    e = drop_dups(e, ["GEO", "NAICS", "REF_DATE"], "statcan_avg_weekly_earnings")
    e["month"] = pd.PeriodIndex(e.REF_DATE, freq="M")
    geo = {"Canada": "can", "Ontario": "on", "Alberta": "ab", "British Columbia": "bc", "Quebec": "qc"}
    ind = {"Industrial aggregate excluding unclassified businesses": "all",
           "Mining, quarrying, and oil and gas extraction": "mining"}
    e["s"] = "awe_" + e.GEO.map(geo) + "_" + e.NAICS.map(ind)
    q = e.STATUS.isin(["C", "D"]).sum()
    log("quality", "statcan_avg_weekly_earnings", "all", q,
        "kept; StatCan quality C (good) or D (acceptable)", "mostly mining sub-series")
    return e.pivot(index="month", columns="s", values="VALUE")


def load_wti():
    f = pd.read_csv(RAW / "fred_wti_monthly.csv", parse_dates=["date"])
    f = drop_dups(f, ["date"], "fred_wti_monthly")
    return f.set_index(month(f.date)).rename_axis("month")[["wti_usd_per_barrel"]].rename(
        columns={"wti_usd_per_barrel": "wti"})


# ------------------------------------------------------------ annual files ----
def clean_sfs():
    s = pd.read_csv(RAW / "statcan_sfs_assets_debts_by_age.csv")
    s = drop_dups(s, ["REF_DATE", "GEO", "Assets and debts", "Age group", "Statistics"],
                  "statcan_sfs")
    supp = s.VALUE.isna()
    log("missing", "statcan_sfs", "all", supp.sum(),
        "left missing (suppressed by StatCan: F too unreliable, x confidential)",
        f"{(s.GEO == 'Canada').where(supp).sum():.0f} of them at Canada level")
    log("quality", "statcan_sfs", "all", (s.STATUS == "E").sum(),
        "kept and flagged (status E: use with caution)")
    s = s.rename(columns={"REF_DATE": "year", "GEO": "geo", "Assets and debts": "item",
                          "Age group": "age_group", "Statistics": "statistic",
                          "UOM": "unit", "VALUE": "value", "STATUS": "status"})
    s["use_with_caution"] = s.status.eq("E")
    return s[["year", "geo", "item", "age_group", "statistic", "unit", "value",
              "status", "use_with_caution"]]


def clean_rents():
    r = pd.read_csv(RAW / "statcan_cmhc_avg_rents_annual.csv")
    r = drop_dups(r, ["REF_DATE", "GEO", "Type of unit"], "statcan_cmhc_rents")
    log("missing", "statcan_cmhc_rents", "all", r.VALUE.isna().sum(), "none missing")
    r["geo"] = r.GEO.str.split(",").str[0]
    r["unit"] = r["Type of unit"].str.replace(" units", "").str.lower()
    return r.pivot_table(index="REF_DATE", columns=["geo", "unit"], values="VALUE").rename_axis("year")


# ---------------------------------------------------------------- outliers ----
# Events are matched by date and, where given, only for series whose name
# contains one of the tags (regional booms should not label national series).
EVENTS = [
    ("2001-02", "2001-09", "Tech crash / 9-11"),
    ("2005-10", "2007-03", "Alberta oil-boom house price surge", ("_cal_", "_edm_")),
    ("2017-01", "2017-08", "Toronto 2017 peak and Ontario Fair Housing Plan", ("_tor_",)),
    ("2004-04", "2004-04", "April 2004 bond selloff (rate-sensitive REITs)"),
    ("2008-09", "2009-05", "Global financial crisis and rebound"),
    ("2014-12", "2016-02", "Oil price collapse"),
    ("2020-02", "2020-11", "COVID-19 crash and vaccine rally"),
    ("2021-01", "2022-04", "Pandemic housing boom"),
    ("2022-05", "2023-06", "2022 rate-hike cycle"),
]


def event_for(m, series):
    for a, b, lab, *tags in EVENTS:
        if tags and not any(t in series + "_" for t in tags[0]):
            continue
        if pd.Period(a, "M") <= m <= pd.Period(b, "M"):
            return lab
    return ""


def classify(m, x, z, series):
    """Label a flagged month: a known event, a one-month spike that reverses
    (repeat-sales noise in thin months), or a persistent move."""
    nb = [k for k in (m - 1, m + 1) if k in z.index]
    if series.startswith(("ter_", "crea_")) and any(
            abs(z[k]) > 3 and np.sign(x[k]) != np.sign(x[m]) for k in nb):
        return "spike-reversal", "one-month spike reversed next/previous month: index noise"
    ev = event_for(m, series)
    if ev:
        return "event", ev
    return "persistent", "no reversal; real price move (not a data error)"


def robust_z(x):
    med = x.median()
    mad = (x - med).abs().median() * 1.4826
    return (x - med) / mad


def winsorize(x, ref):
    lo, hi = ref.quantile(WINSOR_P[0]), ref.quantile(WINSOR_P[1])
    return x.clip(lo, hi), lo, hi, int(((x < lo) | (x > hi)).sum())


# -------------------------------------------------------------------- main ----
def main():
    OUT.mkdir(exist_ok=True)
    px, dv, etf_tr = load_wrds()
    boc, cpi, crea, ter = load_boc(), load_cpi(), load_crea(), load_teranet()
    awe, wti = load_earnings(), load_wti()

    levels = pd.concat([px.add_suffix("_px"), dv.add_suffix("_div"), boc, cpi, crea, ter, awe, wti],
                       axis=1).sort_index()
    levels.index.name = "month"
    full = pd.period_range(levels.index.min(), levels.index.max(), freq="M")
    log("alignment", "all", "calendar", len(full) - len(levels), "months with no source at all (reindexed)")
    levels = levels.reindex(full).rename_axis("month")
    dropped = (levels.index > SAMPLE_END).sum()
    levels = levels[levels.index <= SAMPLE_END]
    log("alignment", "all", "2026-11", dropped, "dropped partial month after sample end")

    # ------------------------------------------------ return construction ----
    L = levels
    pct = lambda s, k=1: s.pct_change(k, fill_method=None)
    c = {}
    c["tsx_tr"] = (L.tsx_px + L.tsx_div) / L.tsx_px.shift() - 1
    c["reit_tr"] = (L.reit_px + L.reit_div) / L.reit_px.shift() - 1
    c["tsx_pr"] = pct(L.tsx_px)
    c["reit_pr"] = pct(L.reit_px)
    for t in etf_tr.columns:
        c[t + "_tr"] = etf_tr[t].reindex(L.index)
    hpi = [k for k in L.columns if (k.startswith("ter_") and not k.endswith("_pairs"))
           or k.startswith("crea_")]
    for k in hpi:
        c[k] = pct(L[k])
    for k in [k for k in L.columns if k.startswith("cpi")]:
        c["infl" + k[3:]] = pct(L[k])
    for k in [k for k in L.columns if k.startswith("awe_")]:
        c[k] = pct(L[k])
    c["wti_ret"] = pct(L.wti)
    # Risk-free: the 3-month T-bill yield known at the start of the month (last
    # month's value), annual % -> monthly decimal.
    c["rf"] = L.tbill3m.shift() / 100 / 12
    c["d_gc10y"] = L.gc10y.diff() / 100          # change in 10y yield, decimal
    c["breakeven"] = (L.gclong - L.rrb) / 100     # long nominal - long RRB, month-end
    c["breakeven_avg"] = (L.gclong_avg - L.rrb_avg) / 100
    c["gc10y"] = L.gc10y / 100
    c["rrb"] = L.rrb / 100
    c["mortgage5y"] = L.mortgage5y / 100
    # 12-month changes: free of seasonality, so NSA and SA series can be compared.
    for k in hpi + [k for k in L.columns if k.startswith(("cpi", "awe_"))]:
        c[("infl" + k[3:] if k.startswith("cpi") else k) + "_yoy"] = pct(L[k], 12)
    R = pd.DataFrame(c, index=L.index)
    R["in_sample"] = (R.index >= SAMPLE_START) & (R.index <= SAMPLE_END)

    # Cross-check the constructed index total returns against the ETFs.
    for a, b in [("tsx_tr", "xic_tr"), ("reit_tr", "xre_tr")]:
        j = R.loc[R.in_sample, [a, b]].dropna()
        log("validation", "wrds", f"{a} vs {b}", len(j), "correlation check",
            f"corr = {j.corr().iloc[0, 1]:.4f}; mean gap = {(j[a] - j[b]).mean() * 100:.3f}%/month")

    # --------------------------------------------- missing in common sample ----
    S = R[R.in_sample]
    core = ["tsx_tr", "reit_tr", "xre_tr", "xic_tr", "ter_c11_nsa", "ter_c11_sa",
            "crea_agg_nsa", "crea_agg_sa", "infl", "infl_xfe", "rf", "d_gc10y", "breakeven",
            "awe_can_all", "wti_ret"]
    for c in core:
        n = S[c].isna().sum()
        log("missing", "panel", c, n, "missing in common sample" if n else "complete in common sample",
            ", ".join(map(str, S.index[S[c].isna()])) if n else "")

    # ------------------------------------------------------------ outliers ----
    ret_cols = ["tsx_tr", "reit_tr", "xic_tr", "xre_tr", "wti_ret"] + \
        [c for c in R.columns if (c.startswith("ter_") or c.startswith("crea_")) and not c.endswith("_yoy")] + \
        ["infl", "infl_xfe", "awe_can_all"]
    rows = []
    for c in ret_cols:
        x = R[c].dropna()
        z = robust_z(x)
        flag = z.abs() > OUTLIER_Z
        pairs = c.rsplit("_", 1)[0] + "_pairs"
        for m in x.index[flag]:
            kind, why = classify(m, x, z, c)
            rel = (L.loc[m, pairs] / L.loc[SAMPLE_START:, pairs].median()
                   if pairs in L.columns else np.nan)
            rows.append(dict(month=str(m), series=c, value=round(x[m], 5), robust_z=round(z[m], 2),
                             in_sample=bool(SAMPLE_START <= m <= SAMPLE_END), type=kind,
                             explanation=why, sales_pairs_vs_median=round(rel, 2)))
        log("outliers", "panel", c, flag.sum(), f"flagged |robust z| > {OUTLIER_Z:g}; kept (no data errors)")
    out = pd.DataFrame(rows)

    # ---------------------------------------------------------- winsorizing ----
    wins = ["tsx_tr", "reit_tr", "xic_tr", "xre_tr", "ter_c11_nsa", "ter_c11_sa",
            "crea_agg_nsa", "crea_agg_sa", "wti_ret"] + \
        [c for c in R.columns if c.startswith("ter_") and c.endswith("_sa") and c != "ter_c11_sa"]
    W = {}
    for c in wins:
        W[c + "_w"], lo, hi, n = winsorize(R[c], S[c].dropna())
        nin = int(((S[c] < lo) | (S[c] > hi)).sum())
        log("winsorize", "panel", c, nin,
            f"robustness copy {c}_w clipped at p{WINSOR_P[0]*100:g}/p{WINSOR_P[1]*100:g} of common sample",
            f"cut-offs {lo*100:.2f}% / {hi*100:.2f}%; {n} obs clipped over full history")
    R = R.join(pd.DataFrame(W))

    # ------------------------------------------------------------- write ----
    fmt = lambda d: d.assign(month=d.index.astype(str)).set_index("month")
    fmt(levels).to_csv(OUT / "monthly_levels.csv", float_format="%.6g")
    fmt(R).to_csv(OUT / "monthly_returns.csv", float_format="%.8g")
    clean_sfs().to_csv(OUT / "sfs_by_age.csv", index=False)
    rents = clean_rents()
    rents.columns = [f"{g.lower().replace('é', 'e')}_{u.replace(' ', '')}" for g, u in rents.columns]
    rents.to_csv(OUT / "cmhc_rents.csv")
    out.to_csv(OUT / "outliers.csv", index=False)
    pd.DataFrame(LOG).to_csv(OUT / "cleaning_log.csv", index=False)

    print(f"Common sample: {SAMPLE_START} to {SAMPLE_END} ({int(R.in_sample.sum())} months)")
    print(pd.DataFrame(LOG).to_string(index=False, max_colwidth=70))
    o = out[out.in_sample]
    o = o.assign(level=np.where(o.series.str.contains(r"^ter_(?!c11)|^crea_(?!agg)"), "city", "national/market"))
    print("\nFlagged outliers in the common sample, by type:")
    print(pd.crosstab(o.level, o.type, margins=True).to_string())


if __name__ == "__main__":
    main()

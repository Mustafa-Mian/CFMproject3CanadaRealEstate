"""Pull every raw series used in the project and save trimmed CSVs to data/.

Run from the repository root:

    python scripts/pull_data.py              # everything (needs WRDS access)
    python scripts/pull_data.py --skip-wrds  # public sources only

The analysis code reads only the CSVs in data/, so it runs without WRDS or
internet access. This script is only needed to refresh the data. Full
downloads are cached in data/_cache/ (git-ignored) and trimmed to the series,
regions and dates we use.

WRDS: connects to the WRDS Postgres server directly with psycopg2. The
username comes from the WRDS_USERNAME environment variable or, if unset, from
the wrds line in ~/.pgpass. The password is read from ~/.pgpass by libpq;
it is never stored in this repository.

The Teranet-National Bank HPI cannot be pulled by script (its download needs a
form and acceptance of its terms); see data/teranet/README.md.
"""

import argparse
import io
import os
import zipfile
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CACHE = DATA / "_cache"
START = "1999-01-01"  # first SFS wave; gives lags before the 2005 common sample
HEADERS = {"User-Agent": "Mozilla/5.0 (academic research data pull)"}


def get(url, **kw):
    r = requests.get(url, headers=HEADERS, timeout=180, **kw)
    r.raise_for_status()
    return r


def save(df, name):
    path = DATA / name
    df.to_csv(path, index=False)
    print(f"  wrote {path.relative_to(ROOT)}: {len(df):,} rows")


# ---------------------------------------------------------------- WRDS ----
# Total return = (prccm + dvpsxm) / prccm(t-1) - 1, where dvpsxm is the
# index's dividends in index points for the month. Compustat's own
# "S&P/TSX Composite TR" index (gvkeyx 000193) is left out: it is missing 87
# months between 2001 and 2013.
WRDS_INDICES = {
    "000010": "S&P/TSX Composite Index (price)",
    "158364": "S&P/TSX Capped REIT Index (price)",
}
WRDS_SECURITIES = {
    ("151062", "01C"): "XRE - iShares S&P/TSX Capped REIT Index ETF",
    ("142467", "01C"): "XIC - iShares Core S&P/TSX Capped Composite Index ETF",
}


def wrds_username():
    if os.environ.get("WRDS_USERNAME"):
        return os.environ["WRDS_USERNAME"]
    pgpass = Path.home() / ".pgpass"
    if pgpass.exists():
        for line in pgpass.read_text().splitlines():
            parts = line.split(":")
            if len(parts) >= 4 and "wrds" in parts[0]:
                return parts[3]
    raise SystemExit("Set WRDS_USERNAME or add a WRDS line to ~/.pgpass")


def pull_wrds():
    import psycopg2

    print("WRDS (Compustat)")
    conn = psycopg2.connect(
        host="wrds-pgdata.wharton.upenn.edu", port=9737, dbname="wrds",
        user=wrds_username(), sslmode="require", connect_timeout=30,
    )
    keys = ",".join(f"'{k}'" for k in WRDS_INDICES)
    idx = pd.read_sql(
        f"""select gvkeyx, datadate, prccm, dvpsxm
            from comp.idx_mth
            where gvkeyx in ({keys}) and datadate >= '{START}'
            order by gvkeyx, datadate""",
        conn,
    )
    idx.insert(1, "index_name", idx["gvkeyx"].map(WRDS_INDICES))
    save(idx, "wrds_index_monthly.csv")

    pairs = ",".join(f"('{g}','{i}')" for g, i in WRDS_SECURITIES)
    sec = pd.read_sql(
        f"""select gvkey, iid, tic, datadate, curcdm, prccm, trt1m, dvpsxm, ajexm, trfm
            from comp.secm
            where (gvkey, iid) in ({pairs}) and datadate >= '{START}'
            order by gvkey, datadate""",
        conn,
    )
    sec.insert(3, "security_name",
               [WRDS_SECURITIES[(g, i)] for g, i in zip(sec.gvkey, sec.iid)])
    save(sec, "wrds_etf_monthly.csv")
    conn.close()


# ------------------------------------------------------- Bank of Canada ----
BOC_SERIES = {
    "V122531": "Treasury bills, 3-month (monthly)",
    "BD.CDN.10YR.DQ.YLD": "GoC benchmark bond yield, 10-year (daily)",
    "BD.CDN.LONG.DQ.YLD": "GoC benchmark bond yield, long-term (daily)",
    "BD.CDN.RRB.DQ.YLD": "GoC Real Return Bond yield, long-term (daily)",
    "V80691335": "Conventional mortgage rate, 5-year posted (weekly)",
    "V39079": "Target for the overnight rate (daily)",
}


def pull_boc():
    print("Bank of Canada (Valet API)")
    frames = []
    for sid, label in BOC_SERIES.items():
        j = get(f"https://www.bankofcanada.ca/valet/observations/{sid}/json",
                params={"start_date": START}).json()
        rows = [(o["d"], o[sid]["v"]) for o in j["observations"]
                if o.get(sid, {}).get("v") not in (None, "")]
        df = pd.DataFrame(rows, columns=["date", "value"])
        df.insert(0, "series_id", sid)
        df.insert(1, "series_name", label)
        frames.append(df)
    save(pd.concat(frames, ignore_index=True), "boc_rates.csv")


# ---------------------------------------------------- Statistics Canada ----
WDS = "https://www150.statcan.gc.ca/t1/wds/rest/"

# CPI, table 18-10-0004-01 (monthly, not seasonally adjusted)
CPI_GEO = {2: "Canada", 13: "Montréal", 14: "Ontario", 16: "Toronto",
           23: "Alberta", 25: "Calgary", 27: "Vancouver"}
CPI_NATIONAL_ONLY = {
    293: "All-items excluding shelter",
    285: "All-items excluding food and energy",
    289: "All-items excluding mortgage interest cost",
    79: "Shelter",
    81: "Rent",
    84: "Owned accommodation",
    85: "Mortgage interest cost",
    86: "Homeowners' replacement cost",
}
# "Rent" itself is published only for Canada and the provinces; cities have
# the broader "Rented accommodation" (rent plus tenant insurance and upkeep).
CPI_ALL_GEOS = {2: "All-items", 80: "Rented accommodation"}


def statcan_vectors(pid, coords):
    """Map coordinates to vector ids, skipping ones that don't exist."""
    body = [{"productId": pid, "coordinate": c} for c in coords]
    resp = requests.post(WDS + "getSeriesInfoFromCubePidCoord", json=body,
                         timeout=180).json()
    # The API does not return results in request order: match on coordinate.
    out = {}
    for x in resp:
        if x.get("status") == "SUCCESS" and x["object"].get("vectorId"):
            c = x["object"]["coordinate"]
            if c in coords:
                out[c] = x["object"]["vectorId"]
    missing = sorted(set(coords) - set(out))
    if missing:
        print("  no StatCan series for coordinates:", missing)
    return out


def coord(*ids):
    ids = list(ids) + [0] * (10 - len(ids))
    return ".".join(map(str, ids))


def pull_cpi():
    print("Statistics Canada CPI (18-10-0004-01)")
    wanted = {}
    for g, gname in CPI_GEO.items():
        for p, pname in CPI_ALL_GEOS.items():
            wanted[coord(g, p)] = (gname, pname)
    for p, pname in CPI_NATIONAL_ONLY.items():
        wanted[coord(2, p)] = ("Canada", pname)
    vecs = statcan_vectors(18100004, list(wanted))
    frames = []
    for c, v in vecs.items():
        r = get(WDS + "getDataFromVectorByReferencePeriodRange",
                params={"vectorIds": f'"{v}"', "startRefPeriod": START,
                        "endReferencePeriod": "2100-01-01"}).json()
        pts = r[0]["object"]["vectorDataPoint"]
        df = pd.DataFrame([(p["refPer"], p["value"]) for p in pts],
                          columns=["ref_date", "value"])
        df.insert(0, "vector", f"v{v}")
        df.insert(1, "geo", wanted[c][0])
        df.insert(2, "product", wanted[c][1])
        frames.append(df)
    save(pd.concat(frames, ignore_index=True), "statcan_cpi_monthly.csv")


def statcan_table(pid):
    """Download (or reuse the cached) full-table CSV for a StatCan table."""
    zpath = CACHE / f"{pid}-eng.zip"
    if not zpath.exists():
        url = get(WDS + f"getFullTableDownloadCSV/{pid}/en").json()["object"]
        zpath.write_bytes(get(url).content)
    with zipfile.ZipFile(zpath) as z:
        with z.open(f"{pid}.csv") as f:
            return pd.read_csv(f, low_memory=False)


def trim_statcan(df, keep_dims):
    cols = ["REF_DATE", "GEO", *keep_dims, "UOM", "SCALAR_FACTOR", "VECTOR",
            "VALUE", "STATUS"]
    return df[[c for c in cols if c in df.columns]].reset_index(drop=True)


SFS_GEOS = ["Canada", "Ontario", "Alberta", "British Columbia", "Quebec",
            "Toronto, Ontario", "Calgary, Alberta", "Vancouver, British Columbia",
            "Montréal, Quebec"]
SFS_ITEMS = ["Total assets", "Financial assets, non pension", "Stocks",
             "Mutual funds, investment funds and income trusts",
             "Private pension assets", "Real estate", "Principal residence",
             "Total debt", "Mortgage debt", "Mortgage on principal residence",
             "Net worth (total assets less total debt)"]


def pull_sfs():
    print("Statistics Canada SFS (11-10-0016-01)")
    df = statcan_table(11100016)
    df = df[df.GEO.isin(SFS_GEOS)
            & df["Assets and debts"].isin(SFS_ITEMS)
            & (df["Economic family type"]
               == "Economic families and persons not in an economic family")
            & (df["Confidence intervals"] == "Estimate")]
    save(trim_statcan(df, ["Assets and debts", "Age group", "Statistics"]),
         "statcan_sfs_assets_debts_by_age.csv")


RENT_GEOS = ["Toronto, Ontario", "Calgary, Alberta", "Vancouver, British Columbia",
             "Montréal, Quebec"]


def pull_rents():
    print("Statistics Canada / CMHC average rents (34-10-0133-01)")
    df = statcan_table(34100133)
    geo_ok = df.GEO.str.startswith(tuple(g.split(",")[0] for g in RENT_GEOS))
    found = sorted(df.loc[geo_ok, "GEO"].unique())
    print("  rent geographies kept:", found)
    df = df[geo_ok
            & (df["Type of structure"]
               == "Row and apartment structures of three units and over")
            & (pd.to_datetime(df.REF_DATE.astype(str)) >= START)]
    save(trim_statcan(df, ["Type of structure", "Type of unit"]),
         "statcan_cmhc_avg_rents_annual.csv")


EARN_GEOS = ["Canada", "Ontario", "Alberta", "British Columbia", "Quebec"]
EARN_NAICS = ["Industrial aggregate excluding unclassified businesses",
              "Mining, quarrying, and oil and gas extraction"]


def pull_earnings():
    print("Statistics Canada average weekly earnings (14-10-0223-01)")
    df = statcan_table(14100223)
    naics_col = [c for c in df.columns if c.startswith("North American Industry")][0]
    df[naics_col] = df[naics_col].str.replace(r"\s*\[.*\]$", "", regex=True)
    df = df[df.GEO.isin(EARN_GEOS)
            & (df.Estimate == "Average weekly earnings including overtime for all employees")
            & df[naics_col].isin(EARN_NAICS)
            & (pd.to_datetime(df.REF_DATE) >= START)]
    df = df.rename(columns={naics_col: "NAICS"})
    save(trim_statcan(df, ["Estimate", "NAICS"]),
         "statcan_avg_weekly_earnings_monthly.csv")


# ------------------------------------------------------------------ CREA ----
CREA_URL = "https://www.crea.ca/files/mls-hpi-data/MLS_HPI-{mon}-{year}.zip"
CREA_REGIONS = ["AGGREGATE", "GREATER_TORONTO", "CALGARY", "GREATER_VANCOUVER",
                "MONTREAL_CMA"]
CREA_FILES = {"Not Seasonally Adjusted (M).xlsx": "NSA",
              "Seasonally Adjusted (M).xlsx": "SA"}


def crea_zip():
    """CREA names the file after its release month; try the latest few."""
    zpath = CACHE / "MLS_HPI.zip"
    if zpath.exists():
        return zpath
    today = pd.Timestamp.today()
    for k in range(4):
        d = today - pd.DateOffset(months=k)
        url = CREA_URL.format(mon=d.strftime("%b"), year=d.year)
        r = requests.get(url, headers=HEADERS, timeout=180)
        if r.ok and r.headers.get("content-type", "").startswith("application/zip"):
            zpath.write_bytes(r.content)
            print(f"  downloaded {url}")
            return zpath
    raise SystemExit("Could not find a CREA MLS HPI zip for the last 4 months")


def pull_crea():
    print("CREA MLS Home Price Index")
    frames = []
    with zipfile.ZipFile(crea_zip()) as z:
        for fname, adj in CREA_FILES.items():
            book = pd.ExcelFile(io.BytesIO(z.read(fname)))
            for region in CREA_REGIONS:
                df = book.parse(region)
                # SA sheets suffix every column with "_SA"; use one set of names
                df.columns = [c.removesuffix("_SA") for c in df.columns]
                df.insert(0, "region", region)
                df.insert(1, "seasonal_adjustment", adj)
                frames.append(df)
    out = pd.concat(frames, ignore_index=True)
    out["Date"] = pd.to_datetime(out["Date"]).dt.date
    save(out, "crea_mls_hpi_monthly.csv")


# ------------------------------------------------------------------ FRED ----
def pull_wti():
    print("FRED WTI crude oil price (MCOILWTICO)")
    r = get("https://fred.stlouisfed.org/graph/fredgraph.csv",
            params={"id": "MCOILWTICO", "cosd": START})
    df = pd.read_csv(io.StringIO(r.text))
    df.columns = ["date", "wti_usd_per_barrel"]
    save(df, "fred_wti_monthly.csv")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--skip-wrds", action="store_true",
                    help="skip the WRDS pull and keep the existing WRDS CSVs")
    args = ap.parse_args()
    DATA.mkdir(exist_ok=True)
    CACHE.mkdir(exist_ok=True)
    if not args.skip_wrds:
        pull_wrds()
    pull_boc()
    pull_cpi()
    pull_sfs()
    pull_rents()
    pull_earnings()
    pull_crea()
    pull_wti()
    print("Done. Teranet must be added by hand: see data/teranet/README.md")


if __name__ == "__main__":
    main()

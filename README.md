# CFM 301 Project 6: The Canadian Real Estate Market

**Question:** Has the 2022 rate shock changed whether owning beats renting for a young Canadian household?

**Audience:** first-time buyers aged 25–35, and the policymakers who shape their choices (CMHC, Department of Finance).

## Setup

- Python 3.12.4
- Packages: `pip install -r requirements.txt`

## Data

All data used by the analysis is in `data/` (sources and notes: [data/README.md](data/README.md)).
The analysis reads only those files, so it needs no WRDS login or internet connection.

To refresh the data (not needed to reproduce results), run from the repository root:

```bash
python scripts/pull_data.py              # needs WRDS access via ~/.pgpass
python scripts/pull_data.py --skip-wrds  # public sources only
```

The Teranet–National Bank index must be added by hand: see [data/teranet/README.md](data/teranet/README.md).

## Run order

1. `python scripts/clean_data.py`: cleans and aligns the raw files and builds returns. Writes `data/clean/` (see [data/README.md](data/README.md#cleaning)).
2. Analysis (to come) reads only `data/clean/`.

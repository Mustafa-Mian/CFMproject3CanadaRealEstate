# Data

Every file here except `teranet/` is written by `scripts/pull_data.py` (pulled 2026-12-01).
Files hold the raw values as published, trimmed only to the series, regions and dates we use
(from January 1999). All cleaning, alignment and return construction happen in the analysis
code, not here.

| File | Source | Series | Frequency | Coverage |
|---|---|---|---|---|
| `wrds_index_monthly.csv` | WRDS, Compustat `comp.idx_mth` | S&P/TSX Composite (gvkeyx 000010) and S&P/TSX Capped REIT (158364): month-end level `prccm` and month's dividends in index points `dvpsxm` | Monthly | TSX 1999-01 → 2026-11; REIT 2002-10 → 2026-11 |
| `wrds_etf_monthly.csv` | WRDS, Compustat `comp.secm` | XRE (iShares S&P/TSX Capped REIT ETF) and XIC (iShares Core S&P/TSX Capped Composite ETF): price, `trt1m` = monthly total return in % | Monthly | XRE 2002-10 →, XIC 2001-02 → 2026-11 |
| `boc_rates.csv` | Bank of Canada Valet API | 3-month T-bill (V122531); GoC 10-year and long-term benchmark yields; long-term Real Return Bond yield; 5-year conventional mortgage rate (V80691335); overnight rate target | Daily / weekly / monthly (see `series_name`) | T-bill 2005-01 →; yields 2001-01 → 2026-11 |
| `statcan_cpi_monthly.csv` | Statistics Canada 18-10-0004-01 | CPI, not seasonally adjusted (2002=100): Canada all-items, ex-shelter, ex-food-and-energy, ex-mortgage-interest, shelter components, rent; all-items and rented accommodation for Toronto, Calgary, Vancouver, Montréal, Ontario, Alberta | Monthly | 1999-01 → 2026-10 |
| `statcan_sfs_assets_debts_by_age.csv` | Statistics Canada 11-10-0016-01, Survey of Financial Security | Principal residence, mortgage, real estate, financial assets, net worth by age group; % holding, median and mean for holders, totals. All family units, point estimates | Survey years 1999, 2005, 2012, 2016, 2019, 2023 | Canada, 4 provinces, Toronto, Calgary, Vancouver, Montréal |
| `statcan_cmhc_avg_rents_annual.csv` | Statistics Canada 34-10-0133-01 (CMHC Rental Market Survey) | Average rent by unit size, row and apartment structures of 3+ units | Annual (October survey) | 1999 → 2025; Toronto, Calgary, Vancouver, Montréal |
| `statcan_avg_weekly_earnings_monthly.csv` | Statistics Canada 14-10-0223-01 (SEPH) | Average weekly earnings incl. overtime: all industries, and mining/oil and gas | Monthly, **seasonally adjusted** | 2001-01 → 2026-09; Canada, ON, AB, BC, QC |
| `crea_mls_hpi_monthly.csv` | CREA MLS Home Price Index (public zip) | HPI (Jan 2005 = 100) and benchmark price ($) by property type | Monthly, NSA and SA versions | 2005-01 → 2026-10; national aggregate, Greater Toronto, Calgary, Greater Vancouver, Montréal CMA |
| `fred_wti_monthly.csv` | FRED, MCOILWTICO | WTI crude oil spot price, US$/barrel | Monthly | 1999-01 → 2026-10 |
| `teranet/House_Price_Index.csv` | Teranet–National Bank HPI (downloaded by hand; see `teranet/README.md`) | Repeat-sales index (Jun 2005 = 100), NSA and SA, plus sales-pair counts: C11 composite and 11 cities | Monthly | C11 1999-02 → 2026-10; cities from 1990 or 1998–99 |

## Things to handle in the analysis

- **TSX and REIT total returns.** Build them as `(prccm + dvpsxm) / prccm(t-1) − 1`. Checked against the ETFs: correlation 0.995 with XIC's and 0.997 with XRE's total return. Compustat's own S&P/TSX Composite TR index (gvkeyx 000193) is left out because it is missing 87 months between 2001 and 2013.
- **Seasonal adjustment.** CPI is not seasonally adjusted; earnings are seasonally adjusted; CREA comes in both. Use year-over-year changes or state which version each series uses.
- **Daily and weekly rates.** Convert Bank of Canada series to month-end (or monthly average) before aligning. The T-bill series is already monthly.
- **Break-even inflation.** Long-term nominal yield minus long-term RRB yield (matching maturities). No new RRBs since 2022, so the RRB yield comes from thinly traded existing bonds.
- **Mortgage rate is a posted rate.** Chartered banks' posted 5-year rate is above what most borrowers actually pay.
- **Rent levels.** CMHC rents cover existing purpose-built rentals and run below what a new tenant pays; CPI rent also lags market rents. Both make renting look cheaper.
- **SFS age groups.** The oldest group is "65 years and older", so 65–74 and 75+ cannot be separated. Some cells are suppressed (blank `VALUE` with a `STATUS` flag).
- **City CPI.** Statistics Canada publishes "Rent" only for Canada and the provinces; cities have "Rented accommodation".

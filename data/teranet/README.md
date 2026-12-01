# Teranet–National Bank House Price Index (added by hand)

The Teranet download needs a form (email address and acceptance of the terms of use), so it
cannot be pulled by script.

1. Go to https://housepriceindex.ca/index-history/
2. Fill in the form, accept the terms, and download the Composite 11 (C11) history file.
3. Save the file in this folder unchanged, and write its file name and download date below.

| File | Downloaded | By |
|---|---|---|
| `House_Price_Index.csv` | 2026-12-01 | Mustafa-Mian |

## What's in the file

- Two header rows: market name (spans 5 columns), then `Index`, `SA Index`, `Smoothed Index`,
  `Smoothed SA Index`, `Sales Pair Count`. Dates are `Mon-YYYY`.
- C11 composite plus 11 cities, June 2005 = 100. C11 starts Feb 1999; Toronto, Hamilton, Ottawa
  start Jun 1998; Calgary Jan 1999, Edmonton Feb 1999; the rest Jun 1990. Ends Oct 2026, no gaps.
- Use `Index` (or `SA Index`), not the `Smoothed` columns: those are 3-month averages and add
  extra smoothing on top of the repeat-sales method.
- One bad value: Québec City `Smoothed SA Index` for Jun 1990 is 0.00 (treat as missing).

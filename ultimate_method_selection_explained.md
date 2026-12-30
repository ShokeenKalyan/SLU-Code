# Ultimate Method Selection — R and Python Explained

This document explains the method selection logic step by step.
After computing 4 actuarial ultimates (DFM, BF, CC, LR) for every exposure year,
the system must **pick one method per year** as the "Selected Ultimate."

---

## Table of Contents

1. [The Big Picture](#1-the-big-picture)
2. [Step 0 — Check Which Methods Are Valid](#2-step-0--check-which-methods-are-valid)
3. [Step 1 — Call the Selection Function (Main File)](#3-step-1--call-the-selection-function-main-file)
4. [Step 2 — Filter to Recent Years](#4-step-2--filter-to-recent-years)
5. [Step 3 — Compute Average DFM ULR (Outlier Filter)](#5-step-3--compute-average-dfm-ulr-outlier-filter)
6. [Step 4 — Rule-Based Selections (Pass 1)](#6-step-4--rule-based-selections-pass-1)
7. [Step 5 — Hindsight RMSE Simulation (Pass 2)](#7-step-5--hindsight-rmse-simulation-pass-2)
8. [Step 6 — Pick the Best Method per Year](#8-step-6--pick-the-best-method-per-year)
9. [Step 7 — DFM Consistency Override](#9-step-7--dfm-consistency-override)
10. [Step 8 — Merge Back and Look Up Values](#10-step-8--merge-back-and-look-up-values)
11. [Step 9 — Build summary_CoU_df (Main File)](#11-step-9--build-summary_cou_df-main-file)
12. [Quick Reference — R Line to Python Line](#12-quick-reference--r-line-to-python-line)

---

## 1. The Big Picture

We have 4 actuarial methods that each produce an "Ultimate" loss estimate per exposure year:

| Method | Full Name | What It Does |
|--------|-----------|-------------|
| **DFM** | Development Factor Method (Chain Ladder) | Projects losses using historical development patterns |
| **BF**  | Bornhuetter-Ferguson | Blends actual losses with an expected loss ratio |
| **CC**  | Cape Cod | Like BF but uses a data-driven loss ratio |
| **LR**  | Loss Ratio | Simply applies a loss ratio to premium |

**The question:** For each exposure year, which method gives the most reliable estimate?

**The approach:** Use a mix of **simple rules** (for extreme years) and **hindsight testing** (for middle years).

**Simple rules cover obvious cases:**
- Very mature years (almost fully developed) → DFM is best because actual data is nearly complete
- Current year (barely any data) → LR is best because we rely on external assumptions
- Very immature years → LR again, for the same reason

**Hindsight testing covers everything else:**
- For each remaining year, pretend we're back in time
- Calculate what DFM, BF, and CC would have predicted
- Compare those predictions to what actually happened
- The method with the smallest error (RMSE) wins

---

## 2. Step 0 — Check Which Methods Are Valid

Before selecting methods, we first check if each method has valid inputs.
Not all methods can always be used — some need external assumptions from Vena.

### R Code (MBR_method_selection_by_exposure_year_cc_change.R, lines 1-12)

```r
get_valid_methods = function(df, inputs_vena){
  # Check if BF has a valid current-year loss ratio
  cy_lr = ifelse(
    inputs_vena$BF_IELR[inputs_vena$exp_year == analysis_year] == 0,
    inputs_vena$Financial_Budget_LR[inputs_vena$exp_year == analysis_year],
    inputs_vena$BF_IELR[inputs_vena$exp_year == analysis_year]
  )
  if(cy_lr == 0) df$BF = 0

  # Check if CC has any non-zero exposure weights
  if(sum(inputs_vena$CC_Exp_weight) == 0) df$CC = 0

  return(df)
}
```

**What it does, line by line:**

| Line | What It Does |
|------|-------------|
| `cy_lr = ifelse(BF_IELR == 0, Financial_Budget_LR, BF_IELR)` | For the current analysis year, get the loss ratio. If the actuary-entered BF_IELR is 0, fall back to the Financial Budget LR. |
| `if(cy_lr == 0) df$BF = 0` | If neither loss ratio exists (both are 0), disable the BF method. BF needs a loss ratio to work — without one, it can't blend expected losses with actual. |
| `if(sum(CC_Exp_weight) == 0) df$CC = 0` | If all Cape Cod exposure weights are zero, disable CC. CC needs weights to compute its data-driven loss ratio. |

**Key point:** DFM and LR are always available. BF and CC might be turned off.

### Python Equivalent (method_selection.py, lines 27-72)

```python
def get_valid_methods(df_methods, vena_inputs, config):
    result = dict(df_methods)
    analysis_year = config["analysis_year"]

    # BF check: need a non-zero current-year loss ratio
    cy_mask = vena_inputs["exp_year"] == analysis_year
    cy_bf_ielr = vena_inputs.loc[cy_mask, "BF_IELR"].values
    cy_budget_lr = vena_inputs.loc[cy_mask, "Financial_Budget_LR"].values

    if len(cy_bf_ielr) > 0:
        cy_lr = cy_budget_lr[0] if cy_bf_ielr[0] == 0 else cy_bf_ielr[0]
    else:
        cy_lr = 0.0

    if cy_lr == 0:
        result["BF"] = 0

    # CC check: need at least one non-zero weight
    if vena_inputs["CC_Exp_weight"].sum() == 0:
        result["CC"] = 0

    return result
```

**Same logic, Python style:** Instead of R's `ifelse()`, Python uses a regular `if/else`.
Instead of R's `inputs_vena$BF_IELR[inputs_vena$exp_year == analysis_year]`,
Python uses `.loc[mask, column].values` to get the same filtered value.

### R Calling Code (SLU_main_code.R, lines 1307-1318)

```r
ultimate_methods_to_use = data.frame(LR=1, BF=1, CC=1, DFM=1)
ultimate_methods_to_use = get_valid_methods(ultimate_methods_to_use, inputs_vena)
```

Starts with all methods enabled (1 = on), then `get_valid_methods` turns off any that lack valid inputs.

---

## 3. Step 1 — Call the Selection Function (Main File)

### R (SLU_main_code.R, lines 1322-1327)

```r
selected_ultimate_list = fn_select_ultimate_by_exp_year(
  ultimates_df          = ultimates_df,
  best_iter_result_list = best_iter_res_df,
  ultimate_methods_to_use = ultimate_methods_to_use,
  actuals_cum           = actuals_cum,
  max_non_zero_inc_year = max_non_zero_inc_year
)

exp_year_selected_ultimate_df      = selected_ultimate_list[['selections_df']]
exp_year_selected_ultimate_rmse_df = selected_ultimate_list[['exp_year_simulate_rmse_df']]
exp_year_selected_ultimate_working_df = selected_ultimate_list[['exp_year_simulate_data_df']]
```

**What it does:**
- Calls the selection function with all the data it needs
- Gets back 3 results:
  1. `selections_df` — the final answer: which method was selected per year
  2. `exp_year_simulate_rmse_df` — the RMSE scores (for diagnostics)
  3. `exp_year_simulate_data_df` — the simulation working data (for diagnostics)

### Python Equivalent

In Python, this call happens in `main.py` and calls `method_selection.select_method_by_exposure_year()`.
The inputs are equivalent but organized slightly differently (Python passes `config` dict instead of individual variables).

---

## 4. Step 2 — Filter to Recent Years

We only care about recent years for method selection. Very old years are unreliable.

### R (fn_select_ultimate_by_exp_year, lines 20-25)

```r
ultimates_all_years_df = ultimates_df      # Save a copy (need it later)

# Keep only recent 12 years (or years_capped window)
ultimates_df = filter(ultimates_df,
  exp_year > max(max_non_zero_inc_year - 12, analysis_year - years_capped))

# Keep only years at least 50% developed
ultimates_df = filter(ultimates_df, Cum_Percentages >= 0.5)
```

**What it does:**
- **Line 20:** Save the full table — we need it later to look up ultimate values for ALL years
- **Line 24:** Keep only years within 12 years of the most recent non-zero incurred year (but no older than `years_capped`). Example: if `max_non_zero_inc_year` = 2024 and `years_capped` = 14, keep years after max(2012, 2010) = 2012.
- **Line 25:** Remove years where losses are less than 50% developed. These are too immature for reliable comparison.

### Python (method_selection.py, lines 154-164)

```python
ultimates_all_years_df = ultimates_df.copy()

max_non_zero_inc_year = ultimates_df.loc[
    ultimates_df["Gross_Incurred"] != 0, "exp_year"
].max()

year_cutoff = max(max_non_zero_inc_year - 12, analysis_year - years_capped)
ultimates_df = ultimates_df[ultimates_df["exp_year"] > year_cutoff].copy()
ultimates_df = ultimates_df[ultimates_df["Cum_Percentages"] >= 0.5].copy()
```

**Same logic.** Python computes `max_non_zero_inc_year` itself (R passes it as a parameter).

---

## 5. Step 3 — Compute Average DFM ULR (Outlier Filter)

Before running the RMSE simulation, we identify "outlier" years whose loss ratios are unusually high or low. These outliers would distort the RMSE comparison.

### R (lines 29-41)

```r
# Step 3a: Calculate the average DFM Ultimate Loss Ratio
exp_year_include_rmse_df = ultimates_df
exp_year_include_rmse_df = mutate(exp_year_include_rmse_df,
  DFM_ULR = ifelse(Premium == 0, 0, DFM_Ultimate / Premium))
exp_year_include_rmse_df = filter(exp_year_include_rmse_df, Cum_Percentages >= 0.5)
exp_year_include_rmse_df = filter(exp_year_include_rmse_df, Gross_Incurred != 0)

if(nrow(exp_year_include_rmse_df) > 0){
  avg_dfm_ulr = ifelse(
    sum(exp_year_include_rmse_df$Premium) == 0, 0,
    sum(exp_year_include_rmse_df$DFM_Ultimate) / sum(exp_year_include_rmse_df$Premium)
  )
} else avg_dfm_ulr = 0

# Step 3b: Flag each year as "reasonable" or "outlier"
ultimates_df = mutate(ultimates_df,
  DFM_ULR = ifelse(Premium == 0, 0, DFM_Ultimate / Premium))
ultimates_df = mutate(ultimates_df,
  exp_year_to_include_rmse_calc = ifelse(
    DFM_ULR <= 1.5 * avg_dfm_ulr & DFM_ULR >= 0.5 * avg_dfm_ulr,
    'Y', 'N'
  ))
```

**What it does, step by step:**

1. **Calculate DFM_ULR per year:** `DFM_Ultimate / Premium` = the loss ratio implied by the DFM method
2. **Filter out:** years with 0 incurred (no data) or <50% developed (unreliable)
3. **Average it:** `avg_dfm_ulr` = sum of all DFM Ultimates / sum of all Premiums
4. **Flag outliers:** A year is "reasonable" (Y) if its DFM_ULR is between 50% and 150% of the average. Otherwise it's an outlier (N).

**Why?** If one year has an abnormally high or low loss ratio, including it in the RMSE calculation would unfairly penalize certain methods.

### Python (lines 166-192)

```python
rmse_filter = ultimates_df[
    (ultimates_df["Cum_Percentages"] >= 0.5) &
    (ultimates_df["Gross_Incurred"] != 0)
].copy()

if len(rmse_filter) > 0:
    total_premium = rmse_filter["Premium"].sum()
    avg_dfm_ulr = (rmse_filter["DFM_Ultimate"].sum() / total_premium
                   if total_premium != 0 else 0.0)
else:
    avg_dfm_ulr = 0.0

ultimates_df["DFM_ULR"] = np.where(
    ultimates_df["Premium"] != 0,
    ultimates_df["DFM_Ultimate"] / ultimates_df["Premium"],
    0.0
)
ultimates_df["exp_year_to_include_rmse_calc"] = np.where(
    (ultimates_df["DFM_ULR"] <= 1.5 * avg_dfm_ulr) &
    (ultimates_df["DFM_ULR"] >= 0.5 * avg_dfm_ulr),
    "Y", "N"
)
```

**Identical logic.** Python uses `np.where()` where R uses `ifelse()`.

---

## 6. Step 4 — Rule-Based Selections (Pass 1)

For extreme years, we don't need simulation — simple rules are enough.

### R (lines 45-51)

```r
selections_df = best_iter_result_list

# Rule 1: >= 85% developed → DFM
selections_df = mutate(selections_df,
  selectedMethod = ifelse(Cum_Percentages >= 0.85, 'DFM_Ultimate', NA))

# Rule 2: Old years (outside lookback window) → DFM
selections_df = mutate(selections_df,
  selectedMethod = ifelse(
    exp_year <= max(max_non_zero_inc_year - 11, analysis_year - years_capped + 1),
    'DFM_Ultimate', selectedMethod))

# Rule 3: Current analysis year → LR
selections_df = mutate(selections_df,
  selectedMethod = ifelse(exp_year == analysis_year, 'LR_Ultimate', selectedMethod))

# Rule 4: <= 40% developed → LR
selections_df = mutate(selections_df,
  selectedMethod = ifelse(Cum_Percentages <= 0.40, 'LR_Ultimate', selectedMethod))
```

**What each rule means:**

| Rule | Condition | Method | Why |
|------|-----------|--------|-----|
| 1 | >= 85% developed | DFM | Losses are almost fully developed — actual data is reliable, just project it forward |
| 2 | Very old year | DFM | Old years are fully developed, DFM is the safest choice |
| 3 | Current year | LR | Almost no actual data yet — use the assumed loss ratio |
| 4 | <= 40% developed | LR | Too little data for DFM/BF/CC to be meaningful |

**Important:** Rules are applied in order. If Rule 1 already set a method, Rules 2-4 won't overwrite it (the `ifelse` checks for `NA` or existing value).

Years that don't match any rule → left as `NA` → go to Pass 2 (simulation).

### Python (lines 197-229)

```python
selections_df = best_iter_result.copy()

# Rule 1
selections_df["selectedMethod"] = np.where(
    selections_df["Cum_Percentages"] >= 0.85,
    "DFM_Ultimate", None
)

# Rule 2
old_year_cutoff = max(max_non_zero_inc_year - 11, analysis_year - years_capped + 1)
selections_df["selectedMethod"] = np.where(
    (selections_df["exp_year"] <= old_year_cutoff) & selections_df["selectedMethod"].isna(),
    "DFM_Ultimate",
    selections_df["selectedMethod"]
)

# Rule 3
selections_df["selectedMethod"] = np.where(
    (selections_df["exp_year"] == analysis_year) & selections_df["selectedMethod"].isna(),
    "LR_Ultimate",
    selections_df["selectedMethod"]
)

# Rule 4
selections_df["selectedMethod"] = np.where(
    (selections_df["Cum_Percentages"] <= 0.40) & selections_df["selectedMethod"].isna(),
    "LR_Ultimate",
    selections_df["selectedMethod"]
)
```

**Same 4 rules.** Python explicitly checks `.isna()` to avoid overwriting earlier rules.

---

## 7. Step 5 — Hindsight RMSE Simulation (Pass 2)

This is the core algorithm. For each unassigned year, we ask:
"If we pretended this year was at an earlier stage of development, which method would have predicted most accurately?"

### The Idea (In Plain English)

Imagine Year 2020 is currently at 70% developed. We want to know: should we use DFM, BF, or CC?

**Hindsight test:**
1. Look at older years (2011-2019) that are **more developed** than 2020
2. For each older year, we know the **actual final DFM Ultimate** (because they're mature)
3. Now pretend: "What if each of those older years was only 70% developed?"
4. Get the actual cumulative incurred at the 70% development point
5. Calculate what each method (DFM, BF, CC) would have estimated as the ultimate
6. Compare each method's estimate to the actual DFM Ultimate
7. The method with the smallest error (RMSE) across all older years wins

### R (lines 53-97)

```r
exp_year_simulate_df = filter(selections_df, is.na(selectedMethod))

if(nrow(exp_year_simulate_df) > 0 &
   !all(ultimates_df$exp_year_to_include_rmse_calc == "N")){

  exp_year_simulate_data_df = data.frame()

  for(i in 1:nrow(exp_year_simulate_df)){

    # Get the development month for this unassigned year
    dev_month = as.integer(
      exp_year_dev_len[exp_year == exp_year_simulate_df$exp_year[i], ][2])

    # Get all OLDER years from the filtered ultimates window
    data_df = filter(ultimates_df, exp_year < exp_year_simulate_df$exp_year[i])

    # Tag each row with the simulated year and its Cum_Percentages
    data_df$exp_year_simulated = exp_year_simulate_df$exp_year[i]
    data_df$Cum_Percentages    = exp_year_simulate_df$Cum_Percentages[i]

    # Get actual cumulative incurred at that development month
    actuals_data_df = filter(actuals_cum, dev_len == dev_month)

    # Join to get what each older year's actual incurred was at that dev point
    data_df = left_join(data_df,
      select(actuals_data_df,
        c(exp_year,
          max_dev_len = dev_len,
          Cumulative_Gross_Incurred_as_at_max_dev_len = Cumulative_Gross_Incurred)),
      by = 'exp_year')

    # What would each method have predicted?
    data_df = mutate(data_df,
      DFM_Ultimate_as_at_max_dev_len =
        ifelse(Cum_Percentages != 0,
               Cumulative_Gross_Incurred_as_at_max_dev_len / Cum_Percentages, 0),
      BF_Ultimate_as_at_max_dev_len =
        Cumulative_Gross_Incurred_as_at_max_dev_len +
        (1 - Cum_Percentages) * Premium * BF_IELR_MBR,
      CC_Ultimate_as_at_max_dev_len =
        Cumulative_Gross_Incurred_as_at_max_dev_len +
        (1 - Cum_Percentages) * Premium * CC_Detrended_LR_MBR
    )

    exp_year_simulate_data_df = rbind(exp_year_simulate_data_df, data_df)
  }
```

**Line by line:**

| Line | What It Does |
|------|-------------|
| `filter(selections_df, is.na(selectedMethod))` | Get all years that rules didn't assign a method to |
| `for(i in 1:nrow(...))` | Loop through each unassigned year |
| `dev_month = ...` | Get the development month (e.g., 84 = 7 years of development) for the simulated year |
| `filter(ultimates_df, exp_year < ...)` | Get all older years to use as "test data" |
| `data_df$Cum_Percentages = ...` | Overwrite with the simulated year's Cum_Percentages (pretend older years are at this maturity) |
| `filter(actuals_cum, dev_len == dev_month)` | Get actual incurred at the simulated development point for each older year |
| `left_join(...)` | Attach the actual incurred at that dev point to each older year |
| `DFM_Ultimate_as_at_max_dev_len` | **DFM prediction:** Actual incurred / Cum_Percentages (project forward proportionally) |
| `BF_Ultimate_as_at_max_dev_len` | **BF prediction:** Actual incurred + (unreported %) x Premium x Expected LR |
| `CC_Ultimate_as_at_max_dev_len` | **CC prediction:** Same formula but using Cape Cod's data-driven LR |

Then RMSE is computed:

```r
# Filter out outlier years if any reasonable years exist
if(any(exp_year_simulate_data_df$exp_year_to_include_rmse_calc == 'Y')){
  exp_year_simulate_data_df = filter(exp_year_simulate_data_df,
    exp_year_to_include_rmse_calc == 'Y')
}

# Calculate RMSE per simulated year
exp_year_simulate_rmse_df = exp_year_simulate_data_df %>%
  group_by(res_year, res_qtr, val_flag, profile_id, exp_year_simulated) %>%
  summarise(
    DFM_RMSE = rmse(DFM_Ultimate, DFM_Ultimate_as_at_max_dev_len),
    BF_RMSE  = rmse(DFM_Ultimate, BF_Ultimate_as_at_max_dev_len),
    CC_RMSE  = rmse(DFM_Ultimate, CC_Ultimate_as_at_max_dev_len)
  )
```

**Key insight:** The "actual" in the RMSE is always `DFM_Ultimate` (the mature year's true DFM value).
Each method's RMSE tells us: "How wrong would this method have been if it had to estimate from that dev point?"

### Python (lines 234-298)

```python
unassigned_mask = selections_df["selectedMethod"].isna()
exp_year_simulate_df = selections_df[unassigned_mask].copy()

if len(exp_year_simulate_df) > 0 and not all_outlier_excluded:

    frames = []

    for _, sim_row in exp_year_simulate_df.iterrows():
        sim_year    = sim_row["exp_year"]
        sim_cum_pct = sim_row["Cum_Percentages"]

        # Get development month for this year
        dev_len_row = exp_year_dev_len[exp_year_dev_len["exp_year"] == sim_year]
        dev_month = int(dev_len_row.iloc[0, 1])

        # Older years as test data
        data_df = ultimates_df[ultimates_df["exp_year"] < sim_year].copy()
        data_df["exp_year_simulated"] = sim_year
        data_df["Cum_Percentages"]    = sim_cum_pct

        # Actual incurred at that dev point
        actuals_at_dev = actuals_cum[actuals_cum["dev_len"] == dev_month].copy()
        actuals_at_dev = actuals_at_dev.rename(columns={...})
        data_df = data_df.merge(actuals_at_dev[...], on="exp_year", how="left")

        # What would each method have predicted?
        data_df["DFM_Ultimate_as_at_max_dev_len"] = np.where(
            sim_cum_pct != 0,
            data_df["Cumulative_Gross_Incurred_as_at_max_dev_len"] / sim_cum_pct,
            0.0
        )
        data_df["BF_Ultimate_as_at_max_dev_len"] = (
            data_df["Cumulative_Gross_Incurred_as_at_max_dev_len"]
            + (1 - sim_cum_pct) * data_df["Premium"] * data_df["BF_IELR_MBR"]
        )
        data_df["CC_Ultimate_as_at_max_dev_len"] = (
            data_df["Cumulative_Gross_Incurred_as_at_max_dev_len"]
            + (1 - sim_cum_pct) * data_df["Premium"] * data_df["CC_Detrended_LR_MBR"]
        )

        frames.append(data_df)

    exp_year_simulate_data_df = pd.concat(frames, ignore_index=True)
```

**Identical logic.** Python uses `iterrows()` instead of a `for` loop with index `i`.
Python collects results in a list (`frames`) and uses `pd.concat()` where R uses `rbind()`.

---

## 8. Step 6 — Pick the Best Method per Year

### R (lines 105-144)

This section is the most complex part of the R code. It:

1. Determines which RMSE columns to consider (based on `ultimate_methods_to_use`)
2. Finds the minimum RMSE per year
3. Maps the minimum RMSE back to the method name

```r
# Which columns to consider? (Remove disabled methods)
ult_method_colnames = if(all(ultimate_methods_to_use == c(1,1,1,1))) c('DFM_RMSE','BF_RMSE','CC_RMSE')
                 else if(all(ultimate_methods_to_use == c(1,0,1,1))) c('DFM_RMSE','CC_RMSE')
                 else if(all(ultimate_methods_to_use == c(1,1,0,1))) c('DFM_RMSE','BF_RMSE')
                 else c('DFM_RMSE','DFM_RMSE')

# Remove disabled method columns
method_to_remove = setdiff(all_method_list, ult_method_colnames)
if(length(method_to_remove) >= 1){
  exp_year_simulate_rmse_df = select(exp_year_simulate_rmse_df, -c(method_to_remove))
}

# Find the minimum RMSE per year
# col_length tells us how many columns we have
col_length = length(colnames(exp_year_simulate_rmse_df))

# Complex nested ifelse:
# If Cum_Pct >= 0.50 and multiple columns: min across all RMSE columns (from col 7 onward)
# If Cum_Pct >= 0.50 and only one column: use DFM_RMSE
# If Cum_Pct < 0.50 and multiple columns: min across non-DFM columns (from col 8 onward)
# If Cum_Pct < 0.50 and only one non-DFM column: use that column
# Otherwise: DFM_RMSE
exp_year_simulate_rmse_df = mutate(exp_year_simulate_rmse_df,
  selectedMethodUltimate = ifelse(Cum_Percentages >= 0.50 & col_length > 7,
    apply(data.frame(exp_year_simulate_rmse_df[,(7:col_length)]), 1, min),
    ifelse(Cum_Percentages >= 0.50 & col_length == 7, DFM_RMSE,
      ifelse(Cum_Percentages < 0.5 & col_length > 8,
        apply(data.frame(exp_year_simulate_rmse_df[,(8:col_length)]), 1, min),
        ifelse(Cum_Percentages < 0.5 & col_length == 8,
          exp_year_simulate_rmse_df[,8], DFM_RMSE)))))
```

**In plain English:**
- For years **>= 50% developed:** Consider ALL available methods (DFM, BF, CC). Pick the one with the lowest RMSE.
- For years **< 50% developed:** Exclude DFM (not reliable at low maturities). Pick from BF and CC only.
- **If only one method is available:** Use that one (usually DFM).

```r
# Map the minimum RMSE value back to the column name
exp_year_simulate_rmse_df = exp_year_simulate_rmse_df %>%
  mutate(across(ends_with("_RMSE"),
    ~ case_when(.x == selectedMethodUltimate ~ cur_column()),
    .names = "{.col}_selectedMethod")) %>%
  unite(selectedMethod, ends_with("_selectedMethod"), na.rm = TRUE, sep = ", ")

# If there's a tie (multiple methods with same RMSE), pick the first one (DFM wins ties)
exp_year_simulate_rmse_df = exp_year_simulate_rmse_df %>%
  rowwise() %>%
  mutate(selectedMethod = ifelse(
    length(as.list(strsplit(selectedMethod, ',')[[1]])) != 1,
    as.list(strsplit(selectedMethod, ',')[[1]])[[1]],
    selectedMethod))
```

**The R trick:** It finds which column(s) match the minimum value, creates a string of matching column names. If there's a tie (e.g., "DFM_RMSE, BF_RMSE"), it picks the first one — which is DFM since it comes first alphabetically and in column order.

### Python (lines 331-365)

```python
# Which methods are available?
available_rmse_cols = ["DFM_RMSE"]
if methods_to_use.get("BF", 1) == 1:
    available_rmse_cols.append("BF_RMSE")
if methods_to_use.get("CC", 1) == 1:
    available_rmse_cols.append("CC_RMSE")

# Pick method per year
def _pick_method(row):
    cum_pct = row.get("Cum_Percentages", 0)

    if cum_pct >= 0.50:
        cols = available_rmse_cols         # All methods
    else:
        cols = [c for c in available_rmse_cols if c != "DFM_RMSE"]  # Exclude DFM

    if not cols:
        return "DFM_RMSE"

    # Find column with minimum RMSE
    min_val = None
    min_col = cols[0]  # DFM wins ties (it's first)
    for c in cols:
        val = row.get(c, np.inf)
        if min_val is None or val < min_val:
            min_val = val
            min_col = c
    return min_col

exp_year_simulate_rmse_df["selectedMethod"] = (
    exp_year_simulate_rmse_df.apply(_pick_method, axis=1)
)
```

**Same logic, much cleaner.** Python loops through RMSE columns and finds the minimum directly. The first column (`DFM_RMSE`) wins ties because `< min_val` (strict less than) means equal values don't replace the current winner.

---

## 9. Step 7 — DFM Consistency Override

### R (lines 150-153)

```r
if(any(exp_year_simulate_rmse_df$selectedMethod == "DFM_RMSE")){
  exp_year_oldest_dfm_index = which.max(
    as.integer(exp_year_simulate_rmse_df$selectedMethod == "DFM_RMSE"))
  exp_year_simulate_rmse_df$selectedMethod[1:exp_year_oldest_dfm_index] = "DFM_RMSE"
}
```

**What this does:**

If DFM is selected for ANY year in the simulation group, then ALL older years must also use DFM.

**Why?** If a year is mature enough that DFM works best, then older years (which are even more mature) should also use DFM. This prevents inconsistency like:

| Year | Before Override | After Override |
|------|----------------|---------------|
| 2015 | BF | **DFM** (overridden) |
| 2016 | CC | **DFM** (overridden) |
| 2017 | DFM | DFM |
| 2018 | BF | BF (unchanged) |

The logic finds the **first (oldest) year** where DFM is selected and forces all years from the beginning up to that year to DFM.

### Python (lines 367-376)

```python
if (exp_year_simulate_rmse_df["selectedMethod"] == "DFM_RMSE").any():
    first_dfm_idx = (
        exp_year_simulate_rmse_df["selectedMethod"] == "DFM_RMSE"
    ).idxmax()
    exp_year_simulate_rmse_df.loc[:first_dfm_idx, "selectedMethod"] = "DFM_RMSE"
```

**Same logic.** `idxmax()` finds the first `True` value (oldest DFM year).
`.loc[:first_dfm_idx]` overrides all rows from the start up to that index.

---

## 10. Step 8 — Merge Back and Look Up Values

### R (lines 157-193)

```r
# Rename RMSE names to Ultimate names
exp_year_simulate_rmse_df = mutate(exp_year_simulate_rmse_df,
  selectedMethod = replace(selectedMethod, selectedMethod == 'DFM_RMSE', 'DFM_Ultimate'),
  selectedMethod = replace(selectedMethod, selectedMethod == 'BF_RMSE',  'BF_Ultimate'),
  selectedMethod = replace(selectedMethod, selectedMethod == 'CC_RMSE',  'CC_Ultimate')
)

# Join simulation results back to the main selections table
selections_df = left_join(selections_df,
  select(exp_year_simulate_rmse_df,
    c(exp_year_simulated, selectedMethod_simulated = selectedMethod)),
  by = c('exp_year' = 'exp_year_simulated')
)

# Fill in: where rules didn't assign a method, use the simulated one
selections_df = mutate(selections_df,
  selectedMethod = ifelse(is.na(selectedMethod), selectedMethod_simulated, selectedMethod))

# Fallback: if any year is STILL NA (e.g., all outliers excluded), use DFM
selections_df = mutate(selections_df,
  selectedMethod = ifelse(is.na(selectedMethod), 'DFM_Ultimate', selectedMethod))

# Look up the actual ultimate value for the selected method
selections_df$SelectedUltimate = 0
for(i in 1:nrow(selections_df)){
  selections_df$SelectedUltimate[i] =
    ultimates_all_years_df[i, as.character(selections_df$selectedMethod[i])]
}
```

**What it does:**

1. **Rename:** Change "DFM_RMSE" → "DFM_Ultimate", "BF_RMSE" → "BF_Ultimate", etc.
2. **Merge:** Join simulation results back to `selections_df` so each year now has its method
3. **Fill gaps:** If rules assigned a method, keep it. If not, use the simulation result.
4. **Final fallback:** If any year is still unassigned (can happen if all years were outliers), default to DFM.
5. **Look up value:** For each year, go to `ultimates_all_years_df` and get the value from the column matching the selected method name.

**Example of the lookup:**
If `selectedMethod = "BF_Ultimate"` for year 2020, then `SelectedUltimate = ultimates_all_years_df[row, "BF_Ultimate"]`

### Python (lines 378-429)

```python
# Rename
method_name_map = {
    "DFM_RMSE": "DFM_Ultimate",
    "BF_RMSE":  "BF_Ultimate",
    "CC_RMSE":  "CC_Ultimate",
}
exp_year_simulate_rmse_df["selectedMethod"] = (
    exp_year_simulate_rmse_df["selectedMethod"].map(method_name_map)
)

# Merge simulation results back
sim_merge = exp_year_simulate_rmse_df[
    ["exp_year_simulated", "selectedMethod"]
].rename(columns={"exp_year_simulated": "exp_year",
                   "selectedMethod": "selectedMethod_simulated"})
selections_df = selections_df.merge(sim_merge, on="exp_year", how="left")

# Fill gaps
selections_df["selectedMethod"] = np.where(
    selections_df["selectedMethod"].isna(),
    selections_df.get("selectedMethod_simulated"),
    selections_df["selectedMethod"]
)

# Final fallback
selections_df["selectedMethod"] = selections_df["selectedMethod"].fillna("DFM_Ultimate")

# Look up the actual ultimate value
selections_df["SelectedUltimate"] = 0.0
for idx in selections_df.index:
    method  = selections_df.loc[idx, "selectedMethod"]
    exp_yr  = selections_df.loc[idx, "exp_year"]
    match   = ultimates_all_years_df[ultimates_all_years_df["exp_year"] == exp_yr]
    if len(match) > 0 and method in match.columns:
        selections_df.loc[idx, "SelectedUltimate"] = match.iloc[0][method]
```

**Same logic.** Python uses `.map()` for renaming instead of R's `replace()`.
The value lookup loop works the same way — for each row, find the matching year in the full table and get the column value.

---

## 11. Step 9 — Build summary_CoU_df (Main File)

After getting back the selection results, the main R code builds a summary table.

### R (SLU_main_code.R, lines 1329-1332)

```r
summary_CoU_df = select(best_iter_res_df,
  c(res_year, res_qtr, val_flag, profile_id, exp_year,
    Gross_Incurred, Cum_Percentages, Ultimate))

summary_CoU_df = left_join(summary_CoU_df,
  select(exp_year_selected_ultimate_df, c(exp_year, selectedMethod, SelectedUltimate)),
  by = 'exp_year')

summary_CoU_df = mutate(summary_CoU_df,
  SelectedUltimate = ifelse(
    selectedMethod == 'LR_Ultimate' & SelectedUltimate == 0,
    Gross_Incurred,
    SelectedUltimate))
```

**What it does:**

1. **Start with** the best iteration result (exp_year, Gross_Incurred, Cum_Percentages, DFM Ultimate)
2. **Join** the selected method and its ultimate value
3. **Safety check:** If LR method was selected but the LR Ultimate is 0 (missing assumption), use Gross_Incurred as a fallback. This prevents reporting a 0 ultimate.

---

## 12. Quick Reference — R Line to Python Line

| Step | R Location | Python Location |
|------|-----------|----------------|
| Check valid methods | `get_valid_methods()` (R file lines 1-12) | `method_selection.get_valid_methods()` (lines 27-72) |
| Call valid methods | Main R lines 1307-1309 | `main.py` |
| Call selection function | Main R line 1322 | `main.py` |
| Save full copy | R fn line 20 | Python line 154 |
| Filter recent years | R fn lines 24-25 | Python lines 158-164 |
| Average DFM ULR | R fn lines 29-37 | Python lines 166-180 |
| Outlier flag | R fn lines 40-41 | Python lines 183-192 |
| Rule 1 (>= 85% → DFM) | R fn line 48 | Python lines 200-203 |
| Rule 2 (old → DFM) | R fn line 49 | Python lines 206-213 |
| Rule 3 (current → LR) | R fn line 50 | Python lines 216-221 |
| Rule 4 (<= 40% → LR) | R fn line 51 | Python lines 224-229 |
| Simulation loop | R fn lines 60-87 | Python lines 249-298 |
| RMSE calculation | R fn lines 93-97 | Python lines 307-320 |
| Available methods filter | R fn lines 105-120 | Python lines 332-337 |
| Pick min RMSE | R fn lines 128-132 | Python lines 341-365 |
| DFM override | R fn lines 150-153 | Python lines 367-376 |
| Rename to Ultimate names | R fn lines 157-161 | Python lines 379-386 |
| Merge back | R fn lines 167-175 | Python lines 389-406 |
| Fallback to DFM | R fn lines 175, 184-186 | Python line 409 |
| Look up value | R fn lines 190-193 | Python lines 416-423 |
| summary_CoU_df | Main R lines 1329-1332 | `main.py` |

---

## Summary of the Full Flow

```
START
  │
  ▼
Check which methods are valid (get_valid_methods)
  │  → Disable BF if no loss ratio
  │  → Disable CC if no exposure weights
  ▼
Filter to recent 12 years, >= 50% developed
  │
  ▼
Compute average DFM ULR → flag outlier years
  │
  ▼
PASS 1: Rules
  │  → >= 85% developed?  → DFM
  │  → Old year?          → DFM
  │  → Current year?      → LR
  │  → <= 40% developed?  → LR
  │  → Otherwise?         → Go to Pass 2
  ▼
PASS 2: Hindsight RMSE Simulation
  │  For each unassigned year:
  │    1. Get older years as test data
  │    2. Get actual incurred at that dev point
  │    3. Compute DFM/BF/CC predictions
  │    4. RMSE = √(mean(actual - predicted)²)
  │    5. Pick method with lowest RMSE
  ▼
DFM Consistency Override
  │  → If DFM selected anywhere, all older years → DFM
  ▼
Merge simulation results into selections
  │
  ▼
Fallback: any remaining NA → DFM
  │
  ▼
Look up SelectedUltimate value from full table
  │
  ▼
Build summary_CoU_df (main file)
  │  → Join selected method + ultimate to best iteration
  │  → Safety: if LR selected but value is 0, use Gross_Incurred
  │
  ▼
END
```

---

## Method Selection — Full Flow in 10 Phases

This section explains the entire method selection process as a numbered sequence of phases, with concrete examples.

---

### Phase 0: Check Which Methods Are Valid

Before anything, check if BF and CC have valid inputs from Vena:

```
Start:  DFM=ON, BF=ON, CC=ON, LR=ON

Check 1: Does the current year have a loss ratio (BF_IELR or Financial_Budget_LR)?
  → If both are 0 → turn BF OFF

Check 2: Do any years have non-zero CC_Exp_weight?
  → If all are 0 → turn CC OFF

Result example: DFM=ON, BF=ON, CC=OFF, LR=ON
```

DFM and LR are always available. BF and CC can be turned off.

---

### Phase 1: Filter the Data

Before selecting methods, narrow down which years to consider:

```
Full table: all exposure years (e.g., 2001-2026)
                    ↓
Filter 1: Keep only recent 12 years (business mix changes over time)
                    ↓
Filter 2: Keep only years with Cum_Percentages >= 50% (too immature = unreliable)
                    ↓
Filtered table: e.g., 2014-2025 (used for RMSE simulation)
```

The **full table** is saved separately — needed later to look up the final ultimate values.

---

### Phase 2: Flag Outlier Years for RMSE

Some years have abnormal loss ratios that would distort the RMSE comparison:

```
Step 1: Compute DFM_ULR per year = DFM_Ultimate / Premium
Step 2: Compute avg_dfm_ulr = sum(DFM_Ultimate) / sum(Premium)  across all filtered years
Step 3: Flag each year:
        If DFM_ULR is between 0.5× and 1.5× of avg_dfm_ulr → "Y" (include)
        Otherwise → "N" (outlier, exclude from RMSE)
```

If a year is flagged "N", it won't be used as test data in the RMSE simulation.

---

### Phase 3: Rule-Based Selections (Pass 1)

Apply 4 simple rules in order. Each rule only fills years that are still unassigned (NA):

```
Year 2014: Cum_Pct = 0.99  → Rule 1: >= 85%     → DFM ✓
Year 2015: Cum_Pct = 0.97  → Rule 1: >= 85%     → DFM ✓
Year 2016: Cum_Pct = 0.95  → Rule 1: >= 85%     → DFM ✓
...
Year 2023: Cum_Pct = 0.90  → Rule 1: >= 85%     → DFM ✓
Year 2024: Cum_Pct = 0.87  → Rule 1: >= 85%     → DFM ✓
Year 2025: Cum_Pct = 0.796 → Rule 1: < 85%      → NA (not assigned)
                             Rule 2: old year?    → NO  → still NA
                             Rule 3: current yr?  → NO  → still NA
                             Rule 4: <= 40%?      → NO  → still NA
Year 2026: Cum_Pct = 0.35  → Rule 1: < 85%      → NA
                             Rule 3: current yr?  → YES → LR ✓
```

| Rule | Condition | Assigns | Why |
|------|-----------|---------|-----|
| 1 | Cum_Pct >= 85% | DFM | Almost fully developed — actual data is reliable |
| 2 | Very old year (outside lookback) | DFM | Old years are fully developed |
| 3 | Current analysis year | LR | Barely any data — rely on assumed loss ratio |
| 4 | Cum_Pct <= 40% | LR | Too little data for DFM/BF/CC |

**After rules:** Years still NA go to Pass 2 (simulation). In our example, only 2025 is NA.

---

### Phase 4: Hindsight RMSE Simulation (Pass 2)

For each unassigned year, ask: "Which method would have been most accurate historically?"

**Example for year 2025 (Cum_Pct = 0.796):**

```
Step 1: Get 2025's development month (e.g., dev_len = 84)

Step 2: Get all OLDER years from the filtered table
        → 2014, 2015, 2016, ..., 2024

Step 3: For each older year, get what their actual incurred was at dev_len=84
        (from actuals_cum table)

        Example: Year 2020 had Actual_Incurred_at_84 = $500,000

Step 4: Pretend each older year is at 2025's maturity (79.6%).
        What would each method have estimated?

        DFM prediction = Actual_at_84 / 0.796
                       = 500,000 / 0.796 = $628,141

        BF prediction  = Actual_at_84 + (1 - 0.796) × Premium × BF_IELR_MBR
                       = 500,000 + 0.204 × 1,000,000 × 0.65 = $632,600

        CC prediction  = Actual_at_84 + (1 - 0.796) × Premium × CC_Detrended_LR_MBR
                       = 500,000 + 0.204 × 1,000,000 × 0.60 = $622,400

Step 5: Compare each prediction to the ACTUAL DFM Ultimate
        (what we now know the year truly developed to)

        Year 2020 actual DFM_Ultimate = $635,000

        DFM error = |635,000 - 628,141| = 6,859
        BF error  = |635,000 - 632,600| = 2,400  ← closest
        CC error  = |635,000 - 622,400| = 12,600

Step 6: Do this for ALL older years, then compute RMSE:

        RMSE = √(mean of squared errors across all older years)

        DFM_RMSE = 10,972
        BF_RMSE  = 10,470  ← lowest
        CC_RMSE  = 10,536
```

**Important:** If any older years were flagged as outliers ("N"), they are excluded from this RMSE calculation. If Python and R exclude different years, the RMSE values will differ.

---

### Phase 5: Pick the Winner per Simulated Year

For each simulated year, the `_pick_method` function runs:

```
If Cum_Pct >= 50%:
    Consider ALL available methods (DFM, BF, CC)
If Cum_Pct < 50%:
    Exclude DFM, consider only BF and CC

Then: pick the method with the LOWEST RMSE

Tie-breaking: DFM wins ties (it's first in the list)
```

For 2025 (Cum_Pct = 0.796 >= 0.50):
```
Consider: DFM=10972, BF=10470, CC=10536
Minimum:  BF (10470)
Winner:   BF_RMSE
```

---

### Phase 6: DFM Consistency Override

After picking methods for all simulated years, enforce consistency:

```
Rule: If DFM is selected for ANY year, all OLDER simulated years must also be DFM.
```

Why? If a newer year is mature enough for DFM to work best, older years (even more mature) should also use DFM.

```
Before:  2022=BF, 2023=CC, 2024=DFM, 2025=BF
                              ↑ first DFM
After:   2022=DFM, 2023=DFM, 2024=DFM, 2025=BF
         ↑ overridden  ↑ overridden
```

**Key edge case:** If 2025 is the ONLY simulated year, and `_pick_method` returns DFM for it, the override has no older years to change — but 2025 itself stays DFM. This is likely where the bug is in our AERO_Airlines case.

---

### Phase 7: Rename and Merge Back

```
Rename:  "DFM_RMSE" → "DFM_Ultimate"
         "BF_RMSE"  → "BF_Ultimate"
         "CC_RMSE"  → "CC_Ultimate"

Merge simulation results back into the main selections table.
Fill only where rules left NA.
```

---

### Phase 8: Fallback

Any year still without a method (e.g., simulation had no data) → DFM_Ultimate.

---

### Phase 9: Look Up the Ultimate Value

For each year, go to the full ultimates table and get the dollar value from the selected method's column:

```
Year 2025, selectedMethod = "BF_Ultimate"
→ Look up ultimates_all_years_df[exp_year==2025]["BF_Ultimate"] = $1,250,000
→ SelectedUltimate = $1,250,000
```

---

### Phase 10: Summary CoU Safety Check

```
If selectedMethod = "LR_Ultimate" AND SelectedUltimate = 0:
    → Use Gross_Incurred instead (prevents reporting $0)
```

This is the last step before returning the final results.

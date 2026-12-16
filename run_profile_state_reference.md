# run_profile() — State Dictionary Reference

A quick-reference checklist of **every variable, DataFrame, and dictionary**
created inside `run_profile()` in `main.py` and stored in the `state` dict.

Use this when debugging or tracing data through the pipeline.

---

## Table of Contents

1. [State Initialization](#1-state-initialization)
2. [Step 1 — SML and Overrides](#2-step-1--sml-and-overrides)
3. [Step 2 — Triangle](#3-step-2--triangle)
4. [Step 3 — Outlier Detection](#4-step-3--outlier-detection)
5. [Step 4 — Volume-Weighted Averages](#5-step-4--volume-weighted-averages)
6. [Step 5 — Best-N Selection and LDF DataFrames](#6-step-5--best-n-selection-and-ldf-dataframes)
7. [Step 6 — Curve Fitting](#7-step-6--curve-fitting)
8. [Step 7 — Factor Indexes](#8-step-7--factor-indexes)
9. [Step 8 — Iteration Algorithm](#9-step-8--iteration-algorithm)
10. [Step 9 — Tail Factor](#10-step-9--tail-factor)
11. [Step 10 — Actuarial Method Ultimates](#11-step-10--actuarial-method-ultimates)
12. [Step 11 — Method Selection](#12-step-11--method-selection)
13. [Step 12 — Ceded / Reinsurance](#13-step-12--ceded--reinsurance)
14. [Step 13 — Interpolation](#14-step-13--interpolation)
15. [Final State Keys](#15-final-state-keys)
16. [Local Variables (not in state)](#16-local-variables-not-in-state)
17. [Export Mapping — state key to output table](#17-export-mapping--state-key-to-output-table)

---

## 1. State Initialization

**Line 111-114**

| Key | Type | What It Contains |
|-----|------|-----------------|
| `state["profile_id"]` | `str` | The profile being processed (e.g., `"CompanyA_GL_Occ_Inc"`) |
| `state["start_time"]` | `float` | Timestamp when processing started (used to compute elapsed time) |

---

## 2. Step 1 — SML and Overrides

**Lines 122-136**

| Key | Type | What It Contains |
|-----|------|-----------------|
| `state["sml_flag"]` | `str` | `"S"`, `"M"`, or `"L"` — Short, Medium, or Long-tailed classification for this profile. Determines lookback windows, dev period spacing, and many thresholds. |
| `state["overrides"]` | `dict` | Vena manual overrides for this profile. Has sub-keys: |
| `state["overrides"]["vectors"]` | `DataFrame` | Per-exposure-year assumptions from Vena (Premium, BF_IELR, PAI, LTI, CC_Exp_weight, Financial_Budget_LR, etc.). One row per exp_year. R equivalent: `inputs_vena`. |
| `state["overrides"]["methods"]` | `DataFrame` or `dict` | Method availability flags from Vena. R equivalent: `inputs_vena_method_names`. |
| `state["overrides"]["ldf"]` | `DataFrame` | LDF overrides from Vena (if actuary manually set any LDFs). |
| `state["years_analyzed"]` | `int` | Number of lookback years for this SML type (e.g., S/M=25, L=25). |
| `state["vw_periods"]` | `list[int]` | Candidate N-values for volume-weighted averages (e.g., `[3, 5, 7, 10]`). |

---

## 3. Step 2 — Triangle

**Lines 147-155**

| Key | Type | What It Contains |
|-----|------|-----------------|
| `state["triangle"]` | `dict` | Everything about this profile's loss development triangle. Sub-keys below: |
| `state["triangle"]["triangle_cum"]` | `DataFrame` | The cumulative loss triangle. Rows = exposure years, columns = development periods, values = cumulative incurred losses. |
| `state["triangle"]["actuals_cum_profile"]` | `DataFrame` | Long-format cumulative actuals for this profile. Columns: `exp_year`, `dev_len`, `Cumulative_Gross_Incurred`. |
| `state["triangle"]["actuals_cl_profile"]` | `DataFrame` | Chain-ladder format actuals. Used for factor index calculations. |
| `state["triangle"]["exp_year_dev_len"]` | `DataFrame` | Maps each `exp_year` to its max `dev_len` (how many development periods it has). Two columns: `exp_year`, `dev_len`. |
| `state["triangle"]["inc_by_ay"]` | `DataFrame` | Incurred losses by accident year. Columns: `exp_year`, `Gross_Incurred`. One row per exposure year. |
| `state["triangle"]["cumulative_df"]` | `DataFrame` | Long-format version of the triangle used for diagnostics export. |
| `state["age_to_age"]` | `DataFrame` or `dict` | Age-to-age development factors computed from the cumulative triangle. Each factor = how much losses grew from one dev period to the next. |

**Added later in Step 8 (line 541):**

| Key | Type | What It Contains |
|-----|------|-----------------|
| `state["triangle"]["all_origin"]` | `DataFrame` | RMSE check data from the best iteration — the actual vs predicted values per exposure year used to score the iteration. R equivalent: `all_origin_df`. |

---

## 4. Step 3 — Outlier Detection

**Lines 165-170**

| Key | Type | What It Contains |
|-----|------|-----------------|
| `state["outliers"]` | `dict` | Outlier detection results. Sub-keys below: |
| `state["outliers"]["actuals_cum"]` | `DataFrame` | The cumulative actuals with an outlier flag column added. Used downstream by VW averages to exclude flagged points. |
| `state["outliers"]["outlier_detection_last_dev_period_index"]` | `int` | The last development period that had enough data points for outlier detection (data-driven, not formula-based). Example: `26`. |
| `state["outliers"]["outlier_flags"]` | `DataFrame` | Which specific (exp_year, dev_len) cells were flagged as outliers. |

---

## 5. Step 4 — Volume-Weighted Averages

**Lines 177-183**

| Key | Type | What It Contains |
|-----|------|-----------------|
| `state["vw_averages"]` | `dict` or `list` | VW average LDFs computed for each candidate N-period (e.g., best-3, best-5, best-7, best-10). Each entry has LDFs, CDFs, and percent-developed. |

---

## 6. Step 5 — Best-N Selection and LDF DataFrames

**Lines 190-255**

| Key | Type | What It Contains |
|-----|------|-----------------|
| `state["best_n_result"]` | `dict` | Result of scoring all VW averages by weighted RMSE and picking the best N. Contains `best_n`, `selected_ldfs`, and RMSE scores. |
| `state["initial_ldfs"]` | `list[float]` or `ndarray` | The LDFs selected from the best-N VW average. These are the **starting point** before iteration. One value per development period. Example: `[1.45, 1.22, 1.10, ...]` |
| `state["initial_cdfs"]` | `list[float]` or `ndarray` | CDFs (cumulative development factors) computed from `initial_ldfs`. Each CDF = product of remaining LDFs. |
| `state["initial_cum_pct"]` | `list[float]` or `ndarray` | Percent developed = 1/CDF. Shows what fraction of ultimate losses have emerged. Example: `[0.55, 0.68, 0.82, ...]` |
| `state["ldf_df"]` | `DataFrame` | Long-format LDF table (with outlier removal). Columns: `res_year`, `res_qtr`, `val_flag`, `profile_id`, `dev_len`, `Incr_Factors`, `Cum_Factors`, `Cum_Percentages`, `SML_flag`, `best_n`, etc. One row per development period. Exported to SQL. |
| `state["ldf_df_wo_outliers"]` | `DataFrame` | Same structure as `ldf_df` but computed **without** outlier removal. Used for diagnostics — lets actuaries compare with vs without outlier removal. |

**Local variables (not stored in state):**

| Variable | Type | What It Contains |
|----------|------|-----------------|
| `ldfs_wo` | `ndarray` | LDFs without outlier removal |
| `cdfs_wo` | `ndarray` | CDFs without outlier removal |
| `cum_pct_wo` | `ndarray` | Percent developed without outlier removal |
| `best_n` | `int` | The winning N value (e.g., 5) |
| `ldf_common` | `dict` | Shared metadata for building LDF DataFrames |

---

## 7. Step 6 — Curve Fitting

**Lines 263-271**

| Key | Type | What It Contains |
|-----|------|-----------------|
| `state["curves"]` | `dict` | Parametric curve fit results. Sub-keys below: |
| `state["curves"]["curve_values"]` | `DataFrame` | Fitted LDF values from each curve (Exponential, Weibull, Power, IPC). Columns: `dev_period_index`, `Exponential`, `Weibull`, `Power`, `IPC`. One row per development period. |
| `state["curves"]["r_squared"]` | `DataFrame` | R-squared goodness-of-fit for each curve. Columns: `Distribution`, `R_Squared`. Sorted best to worst. Used to pick which curve to substitute during iteration. |
| `state["curves"]["influential_points"]` | `DataFrame` | Data points that had outsized influence on the curve fits (Cook's distance). For diagnostics. |

---

## 8. Step 7 — Factor Indexes

**Lines 284-327**

| Key | Type | What It Contains |
|-----|------|-----------------|
| `state["outlier_last_dev_period_index_df"]` | `DataFrame` | 1-row DataFrame tracking the data-driven last dev period index from outlier detection. Columns: `res_year`, `res_qtr`, `profile_id`, `outlier_detection_last_dev_period_index`. Exported to SQL. |
| `state["factor_one_idx"]` | `dict` or `DataFrame` | Index where LDFs become consistently 1.0 (development effectively stops). Key sub-value: `end_index` (R's `index_cons_1`). Also contains metadata columns for export as `index_cons_1_df` and `mbr_indexes_df`. |
| `state["factor_lt_one_idx"]` | `int` | Index of first dev period where consecutive LDFs are below 1.0 (unusual negative development). 0 if none found. |
| `state["prop_lt_one"]` | `float` | Proportion of LDFs below 1.0 between start and `index_cons_1`. Example: `0.15` = 15% of factors are sub-1.0. |
| `state["default_last_lt_one"]` | `dict` | Contains `default_last_index` (where large incremental % changes occur) and `incr_pct_change_grt_than_threshold` (bool flag). |

**Local variables (not stored in state):**

| Variable | Type | What It Contains |
|----------|------|-----------------|
| `last_dev_period_index` | `int` | Fixed formula-based last dev period index from `config.py`. Still used for `get_factor_one_index()`. |
| `outlier_last_dev_period_index` | `int` | Data-driven value from outlier detection. Used for tail factor. |

---

## 9. Step 8 — Iteration Algorithm

**Lines 330-568** — This is the largest step.

### Stored in state:

| Key | Type | What It Contains |
|-----|------|-----------------|
| `state["iterations"]` | `list[dict]` | All iterations (converged + non-converged). Each dict has `ldfs`, `converged`, `violations`, etc. |
| `state["converged_iterations"]` | `list[dict]` | Only the converged iterations. |
| `state["non_converged_iterations"]` | `list[dict]` | Only the non-converged iterations. |
| `state["iterations_df"]` | `DataFrame` | Multi-row DataFrame of ALL iterations (every iteration × every dev period). Matches R's `iterations_df_dump` format. Columns: iteration fields + dev period LDFs. |
| `state["all_branches"]` | `list[dict]` | The raw branch objects after post-processing (best_rsq_replace applied, values after index_cons_1 set to 1, first branch forced converged). |
| `state["iterations_df_row_count"]` | `DataFrame` | 1-row DataFrame with `profile_id` and `row_count` (how many rows in `iterations_df`). For diagnostics. |
| `state["best_iteration"]` | `dict` | The winning iteration's full results. Sub-keys below: |
| `state["best_iteration"]["best_index"]` | `int` | Index of the best iteration in the converged list (0 = Initial Selection). |
| `state["best_iteration"]["rmse"]` | `float` | The best iteration's weighted RMSE score. |
| `state["best_iteration"]["best_weighted_rmse"]` | `float` | Same as rmse (kept for compatibility). |
| `state["best_iteration"]["rmse_details"]` | `DataFrame` | One row per converged iteration with its weighted RMSE score. Columns: `res_year`, `res_qtr`, `val_flag`, `profile_id`, `converged_iteration_num`, `weighted_rmse`. Exported as `iteration_weighted_rmse_df`. |
| `state["best_iteration"]["ldfs_df"]` | `DataFrame` | The best iteration's LDF/CDF/Cum_Percentages table. Columns: `dev_len`, `Incr_Factors`, `Cum_Factors`, `Cum_Percentages`. One row per dev period. This gets the tail factor applied in Step 9. Exported as `best_iteration_factors_df`. |
| `state["best_iteration"]["ldfs"]` | `list[float]` | The best iteration's raw LDF array. |
| `state["best_iteration"]["best_result"]` | `dict` | Full RMSE check results for the best iteration (factors_df, rmse_check, etc.). |
| `state["best_iteration"]["all_rmse_scores"]` | `list[float]` | Weighted RMSE score for every converged iteration. |
| `state["selected_ldfs"]` | `list[float]` | Shortcut to `state["best_iteration"]["ldfs"]`. The final selected LDFs (after iteration, before tail). |
| `state["iterations_summary_table_df"]` | `DataFrame` | 1-row summary: `res_year`, `res_qtr`, `val_flag`, `profile_id`, `Converged_iterations`, `Non_Converged_iterations`, `Initial_Selection_selected` ("Y"/"N"), `min_weighted_rmse`. |

### Local variables (not stored in state):

| Variable | Type | What It Contains |
|----------|------|-----------------|
| `default_first_index` | `int` | Starting dev period for iteration (R-style 1-based, usually 1) |
| `default_last_index` | `int` | Ending dev period for iteration (adjusted for less-than-one factors) |
| `index_cons_1` | `int` | Dev period where factors become consistently 1.0 |
| `include_lt1` | `bool` | Whether less-than-one factors should be included in iteration |
| `index_less_than_one_factors` | `int` | Dev period where less-than-one factors start |
| `iter_last_index` | `int` | Final iteration last index after 4-case branching |
| `brs_start`, `brs_end` | `int` | Start/end of best_rsq_replace zone (gap between iteration and index_cons_1) |
| `py_first_index`, `py_last_index` | `int` | 0-based Python versions of the iteration range |
| `converged_ldf_arrays` | `list[list]` | LDF arrays extracted from converged branches for scoring |
| `best_idx` | `int` | Index of winning iteration (0 = Initial Selection) |
| `best_ldfs` | `list[float]` | The winning iteration's LDF array |
| `rmse_scores` | `list[float]` | All converged iterations' RMSE scores |
| `rmse_details` | `DataFrame` | Built locally, then stored in `state["best_iteration"]["rmse_details"]` |
| `max_non_zero_inc_year` | `int` | Most recent year with non-zero incurred for this profile |
| `n_converged` | `int` | Count of converged iterations |
| `n_non_converged` | `int` | Count of non-converged iterations |
| `initial_selection_selected` | `str` | `"Y"` if best iteration is the initial selection (index 0) |
| `best_weighted_rmse` | `float` | The best iteration's weighted RMSE |

---

## 10. Step 9 — Tail Factor

**Lines 574-614**

| Key | Type | What It Contains |
|-----|------|-----------------|
| `state["tail_factor"]` | `float` | The tail factor value. A small factor (e.g., `1.005`) accounting for development beyond the triangle. Applied at the `index_cons_1` position. Capped to >= 1.0. |
| `state["tail_factor_df"]` | `DataFrame` | 1-row DataFrame for export. Columns: `res_year`, `res_qtr`, `val_flag`, `profile_id`, `tail_factor`. |
| `state["selected_cdfs"]` | `list[float]` | CDFs recomputed from `selected_ldfs` after tail factor is applied to `ldfs_df`. |
| `state["cum_percentages"]` | `list[float]` | Percent developed recomputed after tail factor. |

**Side effect:** `state["best_iteration"]["ldfs_df"]` is **modified in place** — the tail factor replaces the Incr_Factor at `index_cons_1`, and Cum_Factors/Cum_Percentages are recomputed.

---

## 11. Step 10 — Actuarial Method Ultimates

**Lines 623-632**

| Key | Type | What It Contains |
|-----|------|-----------------|
| `state["ultimates"]` | `DataFrame` | All 4 method ultimates for every exposure year. Columns include: `exp_year`, `dev_len`, `Cum_Percentages`, `Gross_Incurred`, `Premium`, `BF_IELR`, `BF_IELR_MBR`, `PAI`, `LTI`, `CC_Exp_weight`, `CC_Detrended_LR_MBR`, `Financial_Budget_LR`, `DFM_Ultimate`, `BF_Ultimate`, `CC_Ultimate`, `LR_Ultimate`, plus Vena assumption columns. One row per exposure year. |

**Local variables:**

| Variable | Type | What It Contains |
|----------|------|-----------------|
| `overrides` | `dict` | Shortcut to `state["overrides"]` (or empty dict) |
| `methods_config` | `dict` | Copy of settings with `sml_flag` added |

---

## 12. Step 11 — Method Selection

**Lines 640-646**

| Key | Type | What It Contains |
|-----|------|-----------------|
| `state["method_selection"]` | `dict` | Method selection results. Sub-keys below: |
| `state["method_selection"]["selections_df"]` | `DataFrame` | The final answer: one row per exposure year with `selectedMethod` (e.g., `"DFM_Ultimate"`) and `SelectedUltimate` (the dollar value). |
| `state["method_selection"]["rmse_by_year"]` | `DataFrame` | RMSE scores per simulated year. Columns: `exp_year_simulated`, `DFM_RMSE`, `BF_RMSE`, `CC_RMSE`, `selectedMethod`. For diagnostics — shows why each method was chosen. Exported as `exp_year_selected_ultimate_rmse_df`. |
| `state["method_selection"]["working"]` | `DataFrame` | Full simulation working data — the older-year predictions used to compute RMSE. For diagnostics. Exported as `exp_year_selected_ultimate_working_df`. |
| `state["method_selection"]["methods_to_use"]` | `dict` or `DataFrame` | Which methods were valid for this profile (e.g., `{DFM: 1, BF: 1, CC: 0, LR: 1}`). Exported as `ultimate_methods_to_use_df`. |
| `state["method_selection"]["summary_cou"]` | `DataFrame` | Summary Change of Ultimate table. Columns: `res_year`, `res_qtr`, `val_flag`, `profile_id`, `exp_year`, `Gross_Incurred`, `Cum_Percentages`, `Ultimate`, `selectedMethod`, `SelectedUltimate`. Exported as `summary_CoU_modified_df`. |

---

## 13. Step 12 — Ceded / Reinsurance

**Lines 656-663**

| Key | Type | What It Contains |
|-----|------|-----------------|
| `state["ceded_results"]` | `dict` or `None` | Ceded (reinsurance) calculations. Only populated when `Ri_type_run == "Both"`. Contains net/ceded ultimate splits. `None` if profile is Gross-only. |

---

## 14. Step 13 — Interpolation

**Lines 671-681** — Only for Long-tailed profiles (`sml_flag == "L"`).

| Key | Type | What It Contains |
|-----|------|-----------------|
| `state["quarterly"]` | `list[float]` or `ndarray` | Quarterly percent-developed values interpolated from annual using cubic splines. Only exists for `sml_flag == "L"`. |

---

## 15. Final State Keys

**Lines 686-688**

| Key | Type | What It Contains |
|-----|------|-----------------|
| `state["elapsed_seconds"]` | `float` | How long this profile took to process |
| `state["success"]` | `bool` | `True` if all steps completed without error |
| `state["error"]` | `str` | Error message (only if `success == False`) |
| `state["traceback"]` | `str` | Full stack trace (only if `success == False`) |

---

## 16. Local Variables (not in state)

These are created inside `run_profile()` but NOT stored in `state`.
They are used as intermediate calculations or passed as function arguments.

| Variable | Line(s) | Type | What It Contains |
|----------|---------|------|-----------------|
| `sml_mapping` | 122 | `DataFrame` | All profiles' SML flags (from pre-processing) |
| `sml_row` | 123 | `DataFrame` | Filtered to this profile's SML row |
| `last_dev_period_index` | 284 | `int` | Fixed formula from `config.py` (used for factor indexes, NOT for tail) |
| `outlier_last_dev_period_index` | 289 | `int` | Data-driven value from outlier detection (used for tail factor) |
| `end_index` | 310 | `int` | Shortcut for `state["factor_one_idx"]["end_index"]` |
| `default_first_index` | 337 | `int` | Starting dev period for iteration (usually 1) |
| `default_last_index_original` | 338 | `int` | Original ending dev period from config (before adjustment) |
| `index_cons_1` | 339 | `int` | Copied from `state["factor_one_idx"]["end_index"]` |
| `consecutive_lt1_idx` | 346 | `int` | From `state["factor_lt_one_idx"]` |
| `prop_lt1` | 347 | `float` | From `state["prop_lt_one"]` |
| `incr_pct_flag` | 348 | `bool` | From `state["default_last_lt_one"]` |
| `incr_pct_idx` | 349 | `int` | From `state["default_last_lt_one"]` |
| `include_lt1` | 351 | `bool` | Whether to include less-than-one factors |
| `index_less_than_one_factors` | 358 | `int` | Computed from `consecutive_lt1_idx` and `incr_pct_idx` |
| `default_last_index` | 366 | `int` | Adjusted ending dev period |
| `brs_start`, `brs_end` | 372-373 | `int` | Best-rsq-replace zone boundaries |
| `iter_last_index` | 378+ | `int` | Final iteration end (from 4-case branching) |
| `py_first_index`, `py_last_index` | 401-402 | `int` | 0-based Python iteration range |
| `iteration_ldfs` | 408-411 | `list` | Trimmed LDFs fed into iteration |
| `iteration_result` | 414 | `dict` | Raw output from `iteration.run_iteration()` |
| `all_branches` | 433 | `list[dict]` | Also stored as `state["all_branches"]` |
| `converged_ldf_arrays` | 483 | `list[list]` | LDF arrays from converged branches |
| `dev_lens` | 488 | `list` | Development period column names from triangle |
| `max_non_zero_inc_year` | 492 | `int` | Most recent year with non-zero incurred |
| `best_iter_raw` | 500 | `dict` | Raw output of `select_best_iteration()` |
| `rmse_scores` | 516 | `list` | All RMSE scores |
| `rmse_details` | 517 | `DataFrame` | Built locally, then nested inside `state["best_iteration"]` |
| `best_result` | 526 | `dict` | The best iteration's detail dict |
| `ldfs_df` | 527, 592 | `DataFrame` | Best iteration factors (modified with tail) |
| `best_idx` | 530 | `int` | Winning iteration index |
| `best_ldfs` | 531 | `list` | Winning iteration's LDFs |
| `overrides` | 623 | `dict` | Shortcut to `state["overrides"]` |
| `methods_config` | 624 | `dict` | Settings + sml_flag merged |
| `ri_type_run` | 656 | `str` | "Gross" or "Both" |

---

## 17. Export Mapping — state key to output table

This table shows how `combine_profile_results()` (line 710) maps state keys to the final output table names used by `data_writer`.

| Output Table Name | State Key | Sub-Key | Description |
|-------------------|-----------|---------|-------------|
| `age_to_age_outliers_df` | `outliers` | *(top-level)* | Outlier detection flags |
| `actuals_cum_df` | `triangle` | `cumulative_df` | Long-format cumulative triangle |
| `influential_points_df` | `curves` | `influential_points` | Cook's distance influential points |
| `curve_fit_df` | `curves` | `curve_values` | Parametric curve fitted values |
| `r_sq_data_df` | `curves` | `r_squared` | R-squared per curve |
| `dev_prop_inc_df` | `cum_percentages` | *(top-level)* | Percent developed (after tail) |
| `index_cons_1_df` | `factor_one_idx` | *(top-level)* | Factor-one index details |
| `iteration_weighted_rmse_df` | `best_iteration` | `rmse_details` | RMSE per converged iteration |
| `all_origin_df` | `triangle` | `all_origin` | RMSE check actuals vs predicted |
| `ultimates_calculated_modified_df` | `ultimates` | *(top-level)* | All 4 method ultimates |
| `ultimate_methods_to_use_df` | `method_selection` | `methods_to_use` | Valid methods flags |
| `best_iteration_factors_df` | `best_iteration` | `ldfs_df` | Best iteration LDF/CDF/CumPct (with tail) |
| `exp_year_selected_ultimate_rmse_df` | `method_selection` | `rmse_by_year` | RMSE per simulated year |
| `exp_year_selected_ultimate_working_df` | `method_selection` | `working` | Simulation working data |
| `summary_CoU_modified_df` | `method_selection` | `summary_cou` | Summary CoU table |
| `mbr_indexes_df` | `factor_one_idx` | *(top-level)* | All factor indexes for the profile |
| `tail_factors_df` | `tail_factor_df` | *(top-level)* | Tail factor value |
| `best_iter_final` | `selected_ldfs` | *(top-level)* | Final selected LDFs |
| `weighted_avg_ldf_df` | `ldf_df` | *(top-level)* | VW average LDFs (with outlier removal) |
| `weighted_avg_ldf_wo_outliers_df` | `ldf_df_wo_outliers` | *(top-level)* | VW average LDFs (without outlier removal) |
| `iterations_summary_table_df` | `iterations_summary_table_df` | *(top-level)* | 1-row iteration summary |
| `iterations_df_row_count` | `iterations_df_row_count` | *(top-level)* | Row count of iterations_df |
| `outlier_last_dev_period_index_df` | `outlier_last_dev_period_index_df` | *(top-level)* | Data-driven last dev period index |

"""
main.py — MBR/SLU Pipeline Orchestrator

R equivalent: SLU_main_code.R (the run_mbr() function and the parallel dispatch loop)

This is the file you run. It:
  1. Loads configuration
  2. Reads all data from SQL
  3. Transforms Vena overrides
  4. Loops over each insurance profile
  5. Runs the full actuarial pipeline for each profile
  6. Exports results to SQL, Excel, and Vena CSV

How to run:
  - On Databricks: Open this notebook and click "Run All"
  - For debugging: Run cells one at a time, or call run_single_profile()

How data flows:
  - Each profile gets a "state" dictionary that carries all intermediate results
  - Each pipeline step reads from state, does its work, and adds its results to state
  - This replaces the R code's global variables (<<- operator)
"""

import time
import traceback
import pandas as pd

# ── Import all helper modules ────────────────────────────────────────────────
# This is the Python equivalent of R's source() calls.
# Each import makes that file's functions available as module.function()

import config
import data_reader
import data_writer
import vena_transform
import triangles
import weighted_average
import curve_fit
import iteration
import rmse
import actuarial_methods
import method_selection
import factors
import ceded
import interpolation
import cot
import helpers


# =============================================================================
# SECTION 1: ALL-PROFILES PRE-PROCESSING (R Chunks 1–4)
# =============================================================================

def prepare_all_profiles(raw_data, settings):
    """
    Pre-process data for ALL profiles before the per-profile loop.

    R equivalent: Chunks 1–4 of SLU_main_code.R (lines 1–584).
    In R, this runs once and creates shared DataFrames (actuals_cum, actuals_yy,
    paid_yq_cum, etc.) that every profile's run_mbr() then filters from.

    This step:
      1. Transforms raw SQL data (incurred, paid, Vena vectors)
      2. Joins with profile_mapping to keep only active profiles
      3. Builds the all-profiles triangles (grid, fill, cumulative, YY)
      4. Classifies profiles as Short/Medium/Long-tailed (SML)
      5. Filters out profiles with <5 years of non-zero data
      6. Computes max non-zero incurred year per profile

    Args:
        raw_data (dict): Output of data_reader.load_all_data()
        settings (dict): Configuration from config.load_config()

    Returns:
        dict: All pre-processed data needed by run_profile()
    """
    return triangles.prepare_all_profiles_triangles(
        raw_data, vena_transform, settings
    )


# =============================================================================
# SECTION 2: PIPELINE FOR A SINGLE PROFILE
# =============================================================================

def run_profile(profile_id, all_profiles_data, vena_data, settings):
    """
    Run the full MBR pipeline for one insurance profile.

    R equivalent: run_mbr(profile_id_analyzed) in SLU_main_code.R (lines 587-1571)

    This is the heart of the system. It takes one profile through every step:
    triangle building → outliers → VW averages → curve fitting → iteration →
    factors → actuarial methods → method selection → ceded → interpolation.

    Args:
        profile_id (str): The profile identifier (e.g., "CompanyA_GL_Occ_Inc")
        all_profiles_data (dict): Pre-built data from prepare_all_profiles()
            Contains actuals_cum, actuals_yy, actuals_cl, exp_year_dev_len,
            max_non_zero_inc_year, sml_mapping — shared across all profiles.
        vena_data (dict): Transformed Vena override data (shared across profiles)
        settings (dict): Configuration from config.load_config()

    Returns:
        dict: The "state" dictionary containing all results for this profile,
              or None if the profile failed (error is logged).
    """

    # The state dictionary carries ALL data for this profile through the pipeline.
    # Each step reads what it needs and adds its results.
    # This replaces the ~50-80 global variables the R code uses via <<-.
    state = {
        "profile_id": profile_id,
        "start_time": time.time(),
    }

    try:
        # ── Step 1: Get this profile's SML and settings ──────────────────
        # R equivalent: Lines 588-648 of SLU_main_code.R
        # Looks up the SML flag and max_non_zero_inc_year from the
        # pre-computed all-profiles data (instead of recomputing).

        sml_mapping = all_profiles_data["sml_mapping"]
        sml_row = sml_mapping[sml_mapping["profile_id"] == profile_id]
        state["sml_flag"] = sml_row["SML_flag"].values[0] if len(sml_row) > 0 else "M"

        state["overrides"] = vena_transform.get_profile_overrides(
            profile_id, vena_data
        )

        # Get SML-specific settings (lookback years, VW period candidates, etc.)
        state["years_analyzed"] = config.get_years_analyzed_for_sml(
            settings, state["sml_flag"]
        )
        state["vw_periods"] = config.get_vw_periods_for_sml(
            settings, state["sml_flag"]
        )

        print(f"  [{profile_id}] SML={state['sml_flag']}, "
              f"years_analyzed={state['years_analyzed']}")


        # ── Step 2: Build loss development triangle ──────────────────────
        # R equivalent: Lines 603-720 of SLU_main_code.R
        # Filters the pre-built all-profiles triangle to just this profile.
        # In R: actuals_cum = filter(actuals_cum, profile_id == profile_id_analyzed)

        state["triangle"] = triangles.build_triangle_for_profile(
            all_profiles_data, profile_id, "Gross", state["sml_flag"], settings
        )

        # Compute age-to-age factors from the cumulative triangle
        state["age_to_age"] = triangles.compute_age_to_age_factors(
            state["triangle"]["actuals_cum_profile"],
            state["triangle"]["exp_year_dev_len"]
        )

        print(f"  [{profile_id}] Triangle built: "
              f"{state['triangle']['triangle_cum'].shape}")


        # ── Step 3: Detect outliers ──────────────────────────────────────
        # R equivalent: fn_get_age_to_age_outliers() call in SLU_main_code.R
        # Uses adjusted boxplot with medcouple to flag extreme LDFs.

        state["outliers"] = triangles.detect_outliers(
            state["triangle"]["actuals_cum_profile"],
            state["triangle"]["exp_year_dev_len"],
            state["sml_flag"],
            settings
        )


        # ── Step 4: Compute volume-weighted averages ─────────────────────
        # R equivalent: Lines ~740-780 of SLU_main_code.R
        # Computes VW average LDFs for multiple best-N windows.

        state["vw_averages"] = weighted_average.compute_all_vw_averages(
            state["triangle"]["triangle_cum"],
            state["outliers"]["actuals_cum"],
            settings["n_period_candidates"],
            settings["years_analyzed"],
            settings["analysis_qtr"],
        )


        # ── Step 5: Score VW averages and pick best-N ────────────────────
        # R equivalent: calc_VW_Averages_weighted_RMSE() call
        # Uses weighted RMSE to determine which N gives the best fit.

        state["best_n_result"] = rmse.select_best_n(
            state["vw_averages"], state["triangle"], settings
        )
        state["initial_ldfs"] = state["best_n_result"]["selected_ldfs"]

        # Compute CDF chain and percent-developed from selected LDFs
        state["initial_cdfs"] = weighted_average.compute_cdf_chain(
            state["initial_ldfs"]
        )
        state["initial_cum_pct"] = weighted_average.compute_percent_developed(
            state["initial_cdfs"]
        )

        print(f"  [{profile_id}] Best-N selected: n={state['best_n_result'].get('best_n')}")


        # ── Step 5b: Compute without-outlier-removal VW averages ────────
        # R equivalent: Lines 797 of SLU_main_code.R
        # R computes a second set of VW averages using the SAME best_n
        # but with remove_outliers_flag='N' (all points included).

        best_n = state["best_n_result"]["best_n"]

        ldfs_wo = weighted_average.compute_weighted_average(
            state["triangle"]["triangle_cum"],
            state["outliers"]["actuals_cum"],
            best_n,
            state["years_analyzed"],
            settings["analysis_qtr"],
            remove_outliers=False,
        )
        cdfs_wo = weighted_average.compute_cdf_chain(ldfs_wo)
        cum_pct_wo = weighted_average.compute_percent_developed(cdfs_wo)


        # ── Step 5c: Build LDF dataframes ───────────────────────────────
        # R equivalent: ldf_df construction (lines 817-828) + fn_avg_ldf_transform()
        # (lines 1827-1870 of SLU_main_code.R)
        # Builds two long-format dataframes:
        #   ldf_df            — with outlier removal (the primary/selected version)
        #   ldf_df_wo_outliers — without outlier removal

        ldf_common = dict(
            best_n=best_n,
            sml_flag=state["sml_flag"],
            years_analyzed=state["years_analyzed"],
            analysis_qtr=settings["analysis_qtr"],
            analysis_year=settings["analysis_year"],
            analysis_val_flag=settings["analysis_val_flag"],
            profile_id=profile_id,
            ri_type="Gross",
        )

        state["ldf_df"] = weighted_average.build_ldf_dataframe(
            ldfs=state["initial_ldfs"],
            cdfs=state["initial_cdfs"],
            cum_pct=state["initial_cum_pct"],
            **ldf_common,
        )

        state["ldf_df_wo_outliers"] = weighted_average.build_ldf_dataframe(
            ldfs=ldfs_wo,
            cdfs=cdfs_wo,
            cum_pct=cum_pct_wo,
            **ldf_common,
        )


        # ── Step 6: Fit parametric curves ────────────────────────────────
        # R equivalent: exponentialfunc(), weibullfunc(), powerfunc(), IPCfunc()
        # R equivalent combined tables: lines 851, 868, 871-890 of SLU_main_code.R
        # Returns 3 flat DataFrames: curve_values, r_squared, influential_points

        state["curves"] = curve_fit.fit_all_curves(
            state["initial_ldfs"],
            state["sml_flag"],
            state["years_analyzed"],
            settings["analysis_qtr"],
            analysis_year=settings["analysis_year"],
            analysis_val_flag=settings["analysis_val_flag"],
            profile_id=profile_id,
        )

        if not state["curves"]["r_squared"].empty:
            best_rsq = state["curves"]["r_squared"].iloc[0]
            print(f"  [{profile_id}] Curves fit — best: {best_rsq['Distribution']}, "
                  f"R²={best_rsq['R_Squared']:.4f}")


        # ── Step 7: Compute factor indexes ───────────────────────────────
        # R equivalent: fn_get_end_triangle_index(), fn_get_less_than_one_factors_index()
        # These indexes tell the iteration algorithm where development ends
        # and where anomalous sub-1.0 factors appear.

        last_dev_period_index = config.get_last_dev_period_index(
            settings, state["sml_flag"]
        )

        # R: outlier_detection_last_dev_period_index from fn_get_age_to_age_outliers()
        outlier_last_dev_period_index = state["outliers"]["outlier_detection_last_dev_period_index"]

        state["outlier_last_dev_period_index_df"] = pd.DataFrame([{
            "res_year": settings["analysis_year"],
            "res_qtr": settings["analysis_qtr"],
            "profile_id": profile_id,
            "outlier_detection_last_dev_period_index": outlier_last_dev_period_index,
        }])

        state["factor_one_idx"] = factors.get_factor_one_index(
            profile_id=profile_id,
            sml_flag=state["sml_flag"],
            actuals_df=state["triangle"]["actuals_cl_profile"],
            last_dev_period_index=last_dev_period_index,
            factor_1_index_threshold=settings["factor_1_index_threshold"],
            consecutive_less_than_one_num=settings["consecutive_less_than_one_num"],
            analysis_year=settings["analysis_year"],
            analysis_qtr=settings["analysis_qtr"],
            analysis_val_flag=settings["analysis_val_flag"],
        )

        end_index = state["factor_one_idx"]["end_index"]

        state["factor_lt_one_idx"] = factors.get_factor_less_than_one_index(
            ldfs=state["initial_ldfs"],
            consecutive_less_than_one_num=settings["consecutive_less_than_one_num"],
            index_cons_1=end_index,
        )

        state["prop_lt_one"] = factors.get_proportion_less_than_one(
            ldfs=state["initial_ldfs"],
            index_cons_1=end_index,
        )

        state["default_last_lt_one"] = factors.get_default_last_index_less_than_one(
            ldfs=state["initial_ldfs"],
            index_cons_1=end_index,
            incr_pct_change_threshold=settings["incr_pct_change_threshold"],
        )


        # ── Step 8: Run iteration algorithm ──────────────────────────────
        # R equivalent: validate_iteration() + best_rsq_replace()
        # THE CORE OF MBR. Finds the optimal LDF sequence by exploring a
        # tree of curve-fit substitutions, pruned by constraints.

        # --- Determine iteration last_index using R's 4-case logic ---
        # R lines 946-1013 of SLU_main_code.R
        default_first_index = settings.get("default_first_index", 1)
        default_last_index_original = settings.get("default_last_index", 20)
        index_cons_1 = state["factor_one_idx"]["end_index"]

        # Clamp index_cons_1 (R line 928-930)
        if index_cons_1 < default_first_index:
            index_cons_1 = default_first_index + 1

        # Check if less-than-one factors should be included (R line 950)
        consecutive_lt1_idx = state["factor_lt_one_idx"]
        prop_lt1 = state["prop_lt_one"]
        incr_pct_flag = state["default_last_lt_one"]["incr_pct_change_grt_than_threshold"]
        incr_pct_idx = state["default_last_lt_one"]["default_last_index"]

        include_lt1 = (
            (consecutive_lt1_idx > 0 and consecutive_lt1_idx < index_cons_1)
            or prop_lt1 >= settings.get("prop_less_than_one_factors_threshold", 0.4)
            or incr_pct_flag
        )

        # Compute index_less_than_one_factors (R lines 955-959)
        index_less_than_one_factors = 0
        if include_lt1:
            if consecutive_lt1_idx != 0:
                index_less_than_one_factors = min(consecutive_lt1_idx, incr_pct_idx)
            else:
                index_less_than_one_factors = incr_pct_idx

        # Adjust default_last_index (R lines 962, 967)
        default_last_index = default_last_index_original
        if include_lt1:
            default_last_index = min(default_last_index, index_less_than_one_factors - 1)
        default_last_index = max(default_first_index, default_last_index)

        # 4-case branching (R lines 975-1013)
        brs_start = -1  # best_rsq_replace start (set below if needed)
        brs_end = -1     # best_rsq_replace end

        if not include_lt1:
            if index_cons_1 > default_last_index_original:
                # Case A: iteration 1→default_last_index_original, brs fills gap
                iter_last_index = default_last_index_original
                brs_start = default_last_index_original + 1
                brs_end = index_cons_1 - 1
            else:
                # Case B: iteration 1→index_cons_1-1, no brs
                iter_last_index = index_cons_1 - 1
        else:
            if index_less_than_one_factors > default_last_index_original:
                # Case C: iteration 1→default_last_index_original, brs fills gap
                iter_last_index = default_last_index_original
                brs_start = default_last_index_original + 1
                brs_end = index_less_than_one_factors - 1
            else:
                # Case D: iteration 1→adjusted default_last_index, no brs
                iter_last_index = default_last_index

        print(f"  [{profile_id}] Iteration range: {default_first_index}→{iter_last_index}, "
              f"index_cons_1={index_cons_1}, include_lt1={include_lt1}, "
              f"brs_range={'none' if brs_start > brs_end else f'{brs_start}→{brs_end}'}")

        # Convert from R's 1-based indexes to Python's 0-based indexes.
        # All variables above (default_first_index, iter_last_index, etc.)
        # are R-style 1-based. Python arrays are 0-based, so subtract 1.
        py_first_index = default_first_index - 1
        py_last_index = iter_last_index - 1

        # Trim LDFs for iteration — R lines 909-915
        # L-tailed uses yearly data so x has years_analyzed (25) values.
        # S/M-tailed uses quarterly so x has 4*years_analyzed-(4-analysis_qtr) (99) values.
        if state["sml_flag"] == "L":
            iteration_ldfs = state["initial_ldfs"][:settings["years_analyzed"]]
        else:
            n_dev = 4 * settings["years_analyzed"] - (4 - settings["analysis_qtr"])
            iteration_ldfs = state["initial_ldfs"][:n_dev]

        _debug_prof = profile_id if profile_id == "LWSP_NA_Direct" else None
        iteration_result = iteration.run_iteration(
            initial_ldfs=iteration_ldfs,
            curve_fits=state["curves"]["curve_values"],
            r_squared=state["curves"]["r_squared"],
            first_index=py_first_index,
            last_index=py_last_index,
            config=settings,
            debug_profile=_debug_prof,
        )

        # Store all iterations (converged + non-converged) for dump matching R
        state["iterations"] = iteration_result["all_iterations"]
        state["converged_iterations"] = iteration_result["converged"]
        state["non_converged_iterations"] = iteration_result["non_converged"]

        # --- Post-processing all_branches to match R's iterations_df ---
        # R line 1069: apply best_rsq_replace to all branches
        # R lines 1089-1096: set values after index_cons_1 to 1
        # R line 1109: force first entry's Convergence to 1
        all_branches = iteration_result["all_branches"]

        # Apply best_rsq_replace if there is a tail zone gap to fill
        # brs_start/brs_end are R-style 1-based; convert to 0-based for Python
        # NOTE: R's start:end goes backward when start > end (e.g. 21:20 = c(21,20)).
        # This happens when brs_start = brs_end + 1 (off by exactly 1).
        # In that case R still replaces both positions, so Python must too.
        if brs_start > 0 and brs_end > 0 and brs_start <= brs_end + 1:
            py_brs_start = brs_start - 1
            py_brs_end = brs_end - 1
            for branch in all_branches:
                iteration.best_rsq_replace(
                    branch,
                    start_index=py_brs_start,
                    end_index=py_brs_end,
                    curve_fits=state["curves"]["curve_values"],
                    r_squared=state["curves"]["r_squared"],
                )

        # R line 1109: Force first entry's Convergence to 1.
        # This MUST happen AFTER best_rsq_replace so that best_rsq_replace
        # skips the initial entry (which has Convergence=0 and violations).
        # R does: iterations_list_final[[1]]$Convergence = 1 at line 1109.
        if all_branches:
            all_branches[0]["converged"] = True

        # R lines 1089-1096: set values from index_cons_1 onwards to 1
        # index_cons_1 is R-style 1-based; convert to 0-based for Python
        n_ldfs = len(state["initial_ldfs"])
        py_index_cons_1 = index_cons_1 - 1
        if py_index_cons_1 < n_ldfs:
            for branch in all_branches:
                for i in range(py_index_cons_1, len(branch["ldfs"])):
                    branch["ldfs"][i] = 1

        # Expand to multi-row DataFrame matching R's iterations_df
        state["iterations_df"] = iteration.expand_iterations_to_df(all_branches)
        state["all_branches"] = all_branches

        print(f"  [{profile_id}] iterations_df: {len(state['iterations_df'])} rows "
              f"({len(all_branches)} iterations × {n_ldfs} dev periods)")

        state["iterations_df_row_count"] = pd.DataFrame([{
            "profile_id": profile_id,
            "row_count": len(state["iterations_df"]),
        }])

        # Score all converged iterations by weighted RMSE and pick the best.
        # select_best_iteration expects a list of LDF arrays (not dicts),
        # so extract just the "ldfs" from each converged dict.
        converged_ldf_arrays = [
            branch["ldfs"] for branch in all_branches if branch["converged"]
        ]

        # dev_lens = the development period lengths from the triangle columns
        dev_lens = state["triangle"]["triangle_cum"].columns.tolist()

        # max_non_zero_inc_year for this profile
        max_non_zero_inc_ay = all_profiles_data.get("max_non_zero_inc_year", pd.DataFrame())
        max_non_zero_inc_year = max_non_zero_inc_ay.loc[
            max_non_zero_inc_ay["profile_id"] == profile_id, "max_non_zero_inc_year"
        ]
        if not max_non_zero_inc_year.empty:
            max_non_zero_inc_year = max_non_zero_inc_year.iloc[0]
        else:
            max_non_zero_inc_year = settings["analysis_year"]

        best_iter_raw = rmse.select_best_iteration(
            converged_iterations=converged_ldf_arrays,
            dev_lens=dev_lens,
            inc_by_ay=state["triangle"]["inc_by_ay"],
            actuals_cum=state["triangle"]["actuals_cum_profile"],
            exp_year_dev_len=state["triangle"]["exp_year_dev_len"],
            profile_id=profile_id,
            sml_flag=state["sml_flag"],
            max_non_zero_inc_year=max_non_zero_inc_year,
            config=settings,
            r_squared=state["curves"]["r_squared"],
        )

        # Build the two output DataFrames that R writes to SQL:
        #   iteration_weighted_rmse_df — one RMSE score per converged iteration
        #   best_iteration_factors_df  — LDF/CDF/Cum_Pct table of the winner
        rmse_scores = best_iter_raw["all_rmse_scores"]
        rmse_details = pd.DataFrame({
            "res_year": settings["analysis_year"],
            "res_qtr": settings["analysis_qtr"],
            "val_flag": settings["analysis_val_flag"],
            "profile_id": profile_id,
            "converged_iteration_num": range(1, len(rmse_scores) + 1),
            "weighted_rmse": rmse_scores,
        })

        best_result = best_iter_raw.get("best_result") or {}
        ldfs_df = best_result.get("factors_df", pd.DataFrame())

        # Get the best iteration's LDF array
        best_idx = best_iter_raw["best_index"]
        best_ldfs = converged_ldf_arrays[best_idx] if best_idx >= 0 else state["initial_ldfs"]

        state["best_iteration"] = {
            **best_iter_raw,
            "rmse_details": rmse_details,
            "ldfs_df": ldfs_df,
            "ldfs": best_ldfs,
        }

        # R line 1189: all_origin_df = best_iter_result_list[[1]]$rmse_check
        state["triangle"]["all_origin"] = best_result.get("rmse_check", pd.DataFrame())

        # The selected LDFs from the best iteration
        state["selected_ldfs"] = state["best_iteration"]["ldfs"]

        print(f"  [{profile_id}] Iteration: "
              f"{len(state['converged_iterations'])} converged, "
              f"{len(state['non_converged_iterations'])} non-converged, "
              f"best RMSE={state['best_iteration'].get('rmse', 0):.6f}")

        # R lines 1117-1181: Build iterations_summary_table_df
        # R counts from iterations_df (built from all_branches), not separate lists.
        # Each branch in all_branches has converged=True/False.
        n_converged = sum(1 for b in all_branches if b["converged"]) or None
        n_non_converged = sum(1 for b in all_branches if not b["converged"]) or None
        initial_selection_selected = "Y" if best_idx == 0 else "N"
        best_weighted_rmse = best_iter_raw["best_weighted_rmse"]

        state["iterations_summary_table_df"] = pd.DataFrame([{
            "res_year": settings["analysis_year"],
            "res_qtr": settings["analysis_qtr"],
            "val_flag": settings["analysis_val_flag"],
            "profile_id": profile_id,
            "Converged_iterations": n_converged,
            "Non_Converged_iterations": n_non_converged,
            "Initial_Selection_selected": initial_selection_selected,
            "min_weighted_rmse": best_weighted_rmse,
        }])

        # ── Step 9: Compute tail factor ──────────────────────────────────
        # R equivalent: fn_tail_factor_experience_method()
        # Extrapolates loss development beyond the observed triangle.

        state["tail_factor"] = factors.compute_tail_factor_experience(
            initial_selected_incr_ldfs=state["initial_ldfs"],
            factor_1_index=state["factor_one_idx"]["end_index"],
            outlier_detection_last_dev_period_index=outlier_last_dev_period_index,
            include_less_than_one_factors=include_lt1,
        )

        # R line 1245: tail_factor_df — 1-row DataFrame for export
        state["tail_factor_df"] = pd.DataFrame([{
            "res_year": settings["analysis_year"],
            "res_qtr": settings["analysis_qtr"],
            "val_flag": settings["analysis_val_flag"],
            "profile_id": profile_id,
            "tail_factor": state["tail_factor"],
        }])

        # R lines 1256-1258: Apply tail factor to best_iteration_factors_df.
        # Replace Incr_Factor at the tail dev_len, then recompute CDF chain.
        ldfs_df = state["best_iteration"]["ldfs_df"]
        if not ldfs_df.empty:
            index_cons_1 = state["factor_one_idx"]["end_index"]
            dev_lens_sorted = sorted(
                state["triangle"]["actuals_cum_profile"]["dev_len"].unique()
            )
            if index_cons_1 <= len(dev_lens_sorted):
                factor_1_dev_month = dev_lens_sorted[index_cons_1 - 1]
                ldfs_df = ldfs_df.copy()
                ldfs_df.loc[
                    ldfs_df["dev_len"] == factor_1_dev_month, "Incr_Factors"
                ] = state["tail_factor"]
                ldfs_df["Cum_Factors"] = ldfs_df["Incr_Factors"].cumprod()
                ldfs_df["Cum_Percentages"] = 1.0 / ldfs_df["Cum_Factors"]
                state["best_iteration"]["ldfs_df"] = ldfs_df

        # Recompute CDFs and percent-developed incorporating the tail
        state["selected_cdfs"] = weighted_average.compute_cdf_chain(
            state["selected_ldfs"]
        )
        state["cum_percentages"] = weighted_average.compute_percent_developed(
            state["selected_cdfs"]
        )

        print(f"  [{profile_id}] Tail factor: {state['tail_factor']:.6f}")


        # ── Step 10: Compute actuarial method ultimates ──────────────────
        # R equivalent: calc_BF_Inc_Loss(), calc_cc_IELR(), calc_LR_Ultimate()
        # Computes ultimate loss estimates using all 4 methods (DFM, BF, CC, LR).

        overrides = state.get("overrides") or {}
        methods_config = {**settings, "sml_flag": state["sml_flag"]}
        state["ultimates"] = actuarial_methods.compute_all_ultimates(
            ldfs_df=state["best_iteration"]["ldfs_df"],
            exp_year_dev_len=state["triangle"]["exp_year_dev_len"],
            inc_by_ay=state["triangle"]["inc_by_ay"],
            vena_vectors=overrides.get("vectors"),
            vena_methods=overrides.get("methods"),
            config=methods_config,
        )


        # ── Step 11: Select best method per exposure year ────────────────
        # R equivalent: fn_select_ultimate_by_exp_year()
        # Picks the best method per exposure year using rules + RMSE simulation.
        # Vena overrides take final precedence.

        # R line 1308-1309: Check which methods have valid Vena assumptions.
        # state["overrides"] is R's inputs_vena — the Vena assumption table.
        # state["overrides"]["vectors"] is the per-exposure-year assumptions
        # (Premium, BF_IELR, CC_Exp_weight, etc.). We pass it to get_valid_methods()
        # to check: does BF have a non-zero loss ratio? does CC have non-zero weights?
        # If overrides is None (no Vena data), fall back to an empty DataFrame.
        overrides_for_valid = (state.get("overrides") or {}).get("vectors", pd.DataFrame())

        # Start with all 4 methods enabled (1=on), then disable any that
        # lack valid inputs. Result example: {"DFM":1, "BF":1, "CC":0, "LR":1}
        ultimate_methods_to_use = method_selection.get_valid_methods(
            {"DFM": 1, "BF": 1, "CC": 1, "LR": 1},
            overrides_for_valid,
            settings,
        )

        # R line 1322: Select the best method per exposure year
        state["method_selection"] = method_selection.select_method_by_exposure_year(
            ultimates_df=state["ultimates"],
            best_iter_result=state["ultimates"],
            ultimate_methods_to_use=ultimate_methods_to_use,
            actuals_cum=state["triangle"]["actuals_cum_profile"],
            config={
                **settings,
                "exp_year_dev_len": state["triangle"]["exp_year_dev_len"],
                "profile_id": profile_id,
                "actuals_cl_all": all_profiles_data["actuals_cl"],
            },
        )

        print(f"  [{profile_id}] Methods selected for "
              f"{len(state['method_selection'])} exposure years")


        # ── Step 12: Ceded / reinsurance calculations ────────────────────
        # R equivalent: Ceded section of SLU_main_code.R
        # Splits gross losses into retained and reinsurer portions.

        ri_type_run = state["profile_data"].get("Ri_type_run", "Gross")

        if ri_type_run == "Both":
            state["ceded_results"] = ceded.compute_ceded_ultimates(
                state, state["profile_data"], settings
            )
        else:
            state["ceded_results"] = None


        # ── Step 13: Interpolation (long-tailed profiles only) ───────────
        # R equivalent: calc_interpolation() + func_convert_after_first_one()
        # Converts annual development patterns to quarterly using cubic splines.
        # Only applies to Long-tailed profiles (SML = "L").

        if state["sml_flag"] == "L":
            state["quarterly"] = interpolation.interpolate_profile(
                state["cum_percentages"],
                profile_id,
                settings
            )
            print(f"  [{profile_id}] Interpolated to quarterly: "
                  f"{len(state['quarterly'])} periods")


        # ── Step 13b: Completion of Triangle (CoT) ─────────────────────────
        # R equivalent: Lines 1761-1813 of SLU_main_code.R
        # Calculates how IBNR spreads across future development periods.
        # Uses the original (non-interpolated) factors from best iteration.

        state["cot_combined"] = cot.compute_cot(state, settings)

        if not state["cot_combined"].empty:
            print(f"  [{profile_id}] CoT computed: "
                  f"{len(state['cot_combined'])} future cells")


        # ── Step 14: Build best_iter_final for this profile ───────────────
        # R lines 2001-2007: For S/M profiles use original Cum_Percentages,
        # for L profiles use the interpolated quarterly Cum_Percentages.
        ldfs_df = state["best_iteration"]["ldfs_df"]
        if state["sml_flag"] == "L" and state.get("quarterly") is not None:
            quarterly = state["quarterly"]
            if isinstance(quarterly, pd.DataFrame) and not quarterly.empty:
                bif = quarterly[["dev_len", "Cum_Percentages"]].copy()
            else:
                bif = ldfs_df[["dev_len", "Cum_Percentages"]].copy()
        else:
            bif = ldfs_df[["dev_len", "Cum_Percentages"]].copy()

        bif["profile_id"] = profile_id
        bif["res_year"] = settings["analysis_year"]
        bif["res_qtr"] = settings["analysis_qtr"]
        bif["val_flag"] = settings["analysis_val_flag"]
        state["best_iter_final"] = bif[["res_year", "res_qtr", "val_flag",
                                         "profile_id", "dev_len", "Cum_Percentages"]]


        # ── Done ─────────────────────────────────────────────────────────

        state["elapsed_seconds"] = time.time() - state["start_time"]
        state["success"] = True

        print(f"  [{profile_id}] DONE in {state['elapsed_seconds']:.1f}s")

        return state

    except Exception as e:
        # R equivalent: tryCatch in final_run_MBR()
        # If any step fails, log the error and return None.
        # Other profiles continue processing (one failure doesn't crash the batch).
        state["success"] = False
        state["error"] = str(e)
        state["traceback"] = traceback.format_exc()
        state["elapsed_seconds"] = time.time() - state["start_time"]

        print(f"  [{profile_id}] FAILED: {e}")
        return state


# =============================================================================
# SECTION 2: COMBINE PER-PROFILE RESULTS INTO EXPORT-READY FORMAT
# =============================================================================

def combine_profile_results(successful_results):
    """
    Stack per-profile DataFrames into combined DataFrames for export.

    R equivalent: The bind_rows() / rbindlist() block after parLapply in
    SLU_main_code.R (lines 1880-2030). Each profile returns a list of
    DataFrames, and this function concatenates them row-wise.

    Args:
        successful_results: list of state dicts from run_profile() (successful only).

    Returns:
        dict: Combined DataFrames keyed by data_writer result_key names.
    """
    combined = {}

    # Map: (output result_key used by data_writer) → (state dict key, sub-key or None)
    # When sub-key is None, the state key itself is a DataFrame.
    # When sub-key is set, state[key] is a dict and we extract state[key][sub_key].
    keys_to_stack = [
        ("age_to_age_outliers_df",                  "outliers",          None),
        ("actuals_cum_df",                          "triangle",          "cumulative_df"),
        ("influential_points_df",                   "curves",            "influential_points"),
        ("curve_fit_df",                            "curves",            "curve_values"),
        ("r_sq_data_df",                            "curves",            "r_squared"),
        ("dev_prop_inc_df",                         "cum_percentages",   None),
        ("index_cons_1_df",                         "factor_one_idx",    None),
        ("iteration_weighted_rmse_df",              "best_iteration",    "rmse_details"),
        ("all_origin_df",                           "triangle",          "all_origin"),
        ("ultimates_calculated_modified_df",        "ultimates",         None),
        ("ultimate_methods_to_use_df",              "method_selection",  "methods_to_use"),
        ("best_iteration_factors_df",               "best_iteration",    "ldfs_df"),
        ("exp_year_selected_ultimate_rmse_df",      "method_selection",  "rmse_by_year"),
        ("exp_year_selected_ultimate_working_df",   "method_selection",  "working"),
        ("summary_CoU_modified_df",                 "method_selection",  "summary_cou"),
        ("mbr_indexes_df",                          "factor_one_idx",    None),
        ("tail_factors_df",                         "tail_factor_df",    None),
        ("best_iter_final",                         "best_iter_final",   None),
        ("weighted_avg_ldf_df",                     "ldf_df",            None),
        ("weighted_avg_ldf_wo_outliers_df",         "ldf_df_wo_outliers", None),
        ("iterations_summary_table_df",             "iterations_summary_table_df", None),
        ("iterations_df_row_count",                 "iterations_df_row_count",     None),
        ("outlier_last_dev_period_index_df",        "outlier_last_dev_period_index_df", None),
        ("cot_combined_df",                         "cot_combined",      None),
    ]

    for result_key, state_key, sub_key in keys_to_stack:
        dfs = []
        for state in successful_results:
            val = state.get(state_key)
            if val is None:
                continue

            if sub_key is not None and isinstance(val, dict):
                df = val.get(sub_key)
            elif isinstance(val, pd.DataFrame):
                df = val
            else:
                continue

            if isinstance(df, pd.DataFrame) and len(df) > 0:
                if "profile_id" not in df.columns:
                    df = df.copy()
                    df["profile_id"] = state["profile_id"]
                dfs.append(df)

        if dfs:
            combined[result_key] = pd.concat(dfs, ignore_index=True)

    return combined


# =============================================================================
# SECTION 3: MAIN EXECUTION (runs when you click "Run All")
# =============================================================================

def run_pipeline():
    """
    Main entry point. Runs the full MBR pipeline for all profiles.

    R equivalent: The top-level execution section of SLU_main_code.R
    (lines 1572-3924 — profile loop, parallel dispatch, export).
    """

    pipeline_start = time.time()
    print("=" * 60)
    print("MBR/SLU Pipeline — Starting")
    print("=" * 60)


    # ── Step 1: Load configuration ───────────────────────────────────────
    print("\n[1/7] Loading configuration...")
    settings = config.load_config()
    print(f"  Evaluation: {settings['analysis_year']}Q{settings['analysis_qtr']}")


    # ── Step 2: Load data from SQL ───────────────────────────────────────
    print("\n[2/7] Loading data from SQL...")
    raw_data = data_reader.load_all_data(settings)
    print(f"  Loaded {len(raw_data)} data tables")


    # ── Step 3: Pre-process ALL profiles (R Chunks 1–4) ──────────────────
    # This matches R's approach: build triangles, SML, and filtering for ALL
    # profiles once, then each profile just filters from the shared data.
    print("\n[3/7] Pre-processing all profiles (triangles, SML, filtering)...")
    all_profiles_data = prepare_all_profiles(raw_data, settings)
    profile_list = all_profiles_data["profile_list"]
    print(f"  All-profiles triangles built")
    print(f"  {len(profile_list)} profiles passed data-sufficiency filter (>=5 non-zero years)")


    # ── Step 4: Write all-profiles diagnostic tables to SQL ──────────────
    # R writes these shared DataFrames BEFORE the per-profile loop.
    # They contain the complete triangle for ALL profiles in one table.
    print("\n[4/7] Writing all-profiles diagnostic tables...")
    try:
        data_writer.write_to_sql(
            {"actuals_cum_df": all_profiles_data["actuals_cum_df"],
             "paid_yq_cum_df": all_profiles_data["paid_yq_cum_df"]},
            settings
        )
        print(f"  All-profiles diagnostic tables written")
    except Exception as e:
        print(f"  WARNING: Diagnostic table write failed ({e}). Continuing.")


    # ── Step 5: Transform Vena overrides ─────────────────────────────────
    print("\n[5/7] Processing Vena overrides...")
    try:
        vena_data = vena_transform.process_vena_data(settings)
        print(f"  Vena data processed successfully")
    except Exception as e:
        print(f"  WARNING: Vena transform failed ({e}). Continuing without overrides.")
        vena_data = {}


    # ── Step 6: Process each profile ─────────────────────────────────────
    # Using a simple for-loop for now (Mode 1: In-Memory).
    # For production, this can be replaced with Spark parallel execution.
    #
    # R equivalent: parLapply(clust, profiles_list, final_run_MBR)

    print(f"\n[6/7] Processing profiles...")
    all_results = []
    success_count = 0
    fail_count = 0

    for i, profile_id in enumerate(profile_list):
        print(f"\n--- Profile {i+1}/{len(profile_list)}: {profile_id} ---")

        result = run_profile(profile_id, all_profiles_data, vena_data, settings)

        if result and result.get("success"):
            success_count += 1
        else:
            fail_count += 1

        all_results.append(result)

        # Optional: save checkpoint after each profile (when Delta access is available)
        if settings.get("use_delta_checkpoints") and result and result.get("success"):
            data_writer.save_checkpoint(result, profile_id, settings)


    # ── Step 7: Combine and export results ─────────────────────────────
    print(f"\n[7/7] Exporting results...")

    # Filter to successful results only
    successful_results = [r for r in all_results if r and r.get("success")]

    if successful_results:
        # Combine per-profile state dicts into one dict of DataFrames
        # keyed by the names data_writer expects (matching OUTPUT_TABLE_MAP).
        # R equivalent: bind_rows() / rbindlist() after parLapply
        combined = combine_profile_results(successful_results)
        settings["profiles_list"] = [r["profile_id"] for r in successful_results]

        try:
            data_writer.write_to_sql(combined, settings)
            print(f"  SQL export complete")
        except Exception as e:
            print(f"  SQL export failed: {e}")

        try:
            data_writer.write_to_excel(combined, settings)
            print(f"  Excel export complete")
        except Exception as e:
            print(f"  Excel export failed: {e}")

        try:
            data_writer.write_to_vena_csv(combined, settings)
            print(f"  Vena CSV export complete")
        except Exception as e:
            print(f"  Vena CSV export failed: {e}")


    # ── Summary ──────────────────────────────────────────────────────────

    elapsed = time.time() - pipeline_start
    print("\n" + "=" * 60)
    print(f"MBR/SLU Pipeline — Complete")
    print(f"  Total time:  {elapsed:.1f}s ({elapsed/60:.1f} minutes)")
    print(f"  Succeeded:   {success_count}/{len(profile_list)}")
    print(f"  Failed:      {fail_count}/{len(profile_list)}")
    print("=" * 60)

    # Log failed profiles for investigation
    if fail_count > 0:
        print("\nFailed profiles:")
        for r in all_results:
            if r and not r.get("success"):
                print(f"  - {r['profile_id']}: {r.get('error', 'unknown')}")

    return all_results


# =============================================================================
# SECTION 4: SINGLE-PROFILE DEBUG MODE
# =============================================================================

def run_single_profile(profile_id, settings=None):
    """
    Run the pipeline for a single profile. Useful for debugging.

    Usage (in a Databricks notebook cell):
        result = run_single_profile("MyCompany_GL_Occ_Inc")

    After running, you can inspect any intermediate result:
        result["triangle"]           # the loss triangle
        result["outliers"]           # which LDFs were flagged
        result["selected_ldfs"]      # the final selected LDFs
        result["ultimates"]          # all 4 method ultimates
        result["method_selection"]   # which method was picked per year
    """

    if settings is None:
        settings = config.load_config()

    print(f"Loading data for single profile: {profile_id}")
    raw_data = data_reader.load_all_data(settings)

    # Run the all-profiles pre-processing (same as full pipeline)
    print("Pre-processing all profiles...")
    all_profiles_data = prepare_all_profiles(raw_data, settings)

    try:
        vena_data = vena_transform.process_vena_data(settings)
    except Exception:
        vena_data = {}

    result = run_profile(profile_id, all_profiles_data, vena_data, settings)
    return result


# =============================================================================
# SECTION 5: RUN
# =============================================================================

# When you click "Run All" in Databricks, this section executes.
# Comment it out if you want to import this file without running the pipeline.

if __name__ == "__main__":
    # Full pipeline
    results = run_pipeline()

    # Or for debugging, run a single profile:
    # result = run_single_profile("YourCompany_LOB_Coverage_ClaimType")

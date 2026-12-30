"""
cot.py — Completion of Triangle (CoT) calculation for a single profile.

R source: SLU_main_code.R, lines 1761-1813

CoT fills the lower triangle — the future/projected cells where losses have
not yet emerged.  For each future (exp_year, dev_len) cell it calculates
how much of the total IBNR will show up in that specific period.

This is called inside run_profile() after the interpolation step so that
all required inputs (summary_cou, best_iteration factors, sml_flag) are
already available in state.
"""

import numpy as np
import pandas as pd


def compute_cot(state, settings):
    """
    Build the Completion-of-Triangle DataFrame for one profile.

    Steps (mirrors R lines 1761-1813):
      1. Build the lower triangle grid (future cells where dev_len > max_dev_len).
      2. Join summary_cou to get Gross_Incurred and SelectedUltimate per exp_year.
      3. Compute IBNR = SelectedUltimate - Gross_Incurred.
      4. Join Cum_Percentages at three points: max_dev_len (diagonal),
         current dev_len, and previous dev_len.
      5. Compute ibnr_runoff = ibnr * (dev_pct - prev_dev_pct) / (1 - max_dev_pct).
      6. For L-tailed profiles use annual step (12) instead of quarterly step (3).

    Parameters
    ----------
    state : dict
        The run_profile state dict.  Must contain:
          - state["triangle"]["exp_year_dev_len"]  (DataFrame: exp_year, max_dev_len)
          - state["triangle"]["triangle_cum"]      (pivot table — columns are dev_lens)
          - state["method_selection"]["summary_cou"] (DataFrame with Gross_Incurred,
            SelectedUltimate per exp_year)
          - state["best_iteration"]["ldfs_df"]     (DataFrame with dev_len, Cum_Percentages)
          - state["sml_flag"]                      ("S", "M", or "L")
          - state["profile_data"]["profile_id"]
    settings : dict
        Pipeline settings (needs analysis_year, analysis_qtr, analysis_val_flag).

    Returns
    -------
    pd.DataFrame
        One row per future (exp_year, dev_len) cell with columns:
        res_year, res_qtr, val_flag, profile_id, exp_year, Ri_type,
        dev_len, Gross_Incurred, max_dev_len, lower_tri_cmbn,
        Gross_Incurred_summary, SelectedUltimate, ibnr,
        max_dev_len_Cum_Percentages, dev_len_Cum_Percentages,
        previous_dev_len, previous_dev_len_Cum_Percentages, ibnr_runoff.
    """

    profile_id = state["profile_data"]["profile_id"]
    sml_flag = state["sml_flag"]
    exp_year_dev_len = state["triangle"]["exp_year_dev_len"]
    ldfs_df = state["best_iteration"]["ldfs_df"]
    summary_cou = state["method_selection"]["summary_cou"]

    # ------------------------------------------------------------------
    # Step 1: Build the lower-triangle grid (future cells)
    # R: cot_df = filter(all_cmbn_tri, lower_tri_cmbn == 1)
    # ------------------------------------------------------------------
    all_dev_lens = sorted(state["triangle"]["triangle_cum"].columns.tolist())
    lower_rows = []
    for _, row in exp_year_dev_len.iterrows():
        ey = row["exp_year"]
        mdl = row["max_dev_len"]
        for dl in all_dev_lens:
            if dl > mdl:
                lower_rows.append({
                    "profile_id": profile_id,
                    "exp_year": ey,
                    "dev_len": dl,
                    "Ri_type": "Gross",
                    "Gross_Incurred": 0.0,
                    "max_dev_len": mdl,
                    "lower_tri_cmbn": 1,
                })

    if not lower_rows:
        return pd.DataFrame()

    cot_df = pd.DataFrame(lower_rows)

    cot_df["res_year"] = settings["analysis_year"]
    cot_df["res_qtr"] = settings["analysis_qtr"]
    cot_df["val_flag"] = settings["analysis_val_flag"]

    # ------------------------------------------------------------------
    # Step 2: Join summary_cou to get actual incurred and selected ultimate
    # R: left_join(summary_CoU_df, by = c('profile_id','exp_year','Ri_type'))
    # ------------------------------------------------------------------
    cou_cols = summary_cou[["exp_year", "Gross_Incurred", "SelectedUltimate"]].copy()
    cou_cols = cou_cols.rename(columns={"Gross_Incurred": "Gross_Incurred_summary"})
    cot_df = cot_df.merge(cou_cols, on="exp_year", how="left")

    # ------------------------------------------------------------------
    # Step 3: IBNR = SelectedUltimate - Gross_Incurred (at diagonal)
    # R: cot_df$ibnr = cot_df$SelectedUltimate - cot_df$Gross_Incurred_summary
    # ------------------------------------------------------------------
    cot_df["ibnr"] = cot_df["SelectedUltimate"] - cot_df["Gross_Incurred_summary"]

    # ------------------------------------------------------------------
    # Step 4: Join Cum_Percentages at three development points
    # ------------------------------------------------------------------
    factors = ldfs_df[["dev_len", "Cum_Percentages"]].copy()

    # 4a. Cum_Percentages at the diagonal (max_dev_len)
    cot_df = cot_df.merge(
        factors.rename(columns={"Cum_Percentages": "max_dev_len_Cum_Percentages"}),
        left_on="max_dev_len", right_on="dev_len",
        how="left", suffixes=("", "_diag"),
    )
    cot_df.drop(columns=["dev_len_diag"], errors="ignore", inplace=True)

    # 4b. Cum_Percentages at the current dev_len
    cot_df = cot_df.merge(
        factors.rename(columns={"Cum_Percentages": "dev_len_Cum_Percentages"}),
        on="dev_len", how="left",
    )

    # 4c. Previous dev_len (quarterly step = 3)
    step = 3
    cot_df["previous_dev_len"] = cot_df["dev_len"] - step
    cot_df = cot_df.merge(
        factors.rename(columns={
            "dev_len": "previous_dev_len",
            "Cum_Percentages": "previous_dev_len_Cum_Percentages",
        }),
        on="previous_dev_len", how="left",
    )

    # ------------------------------------------------------------------
    # Step 5: Compute ibnr_runoff
    # R: ibnr * (dev_pct - prev_pct) / (1 - max_pct)
    # ------------------------------------------------------------------
    denominator = 1 - cot_df["max_dev_len_Cum_Percentages"]
    numerator = (cot_df["dev_len_Cum_Percentages"]
                 - cot_df["previous_dev_len_Cum_Percentages"])
    cot_df["ibnr_runoff"] = np.where(
        denominator != 0,
        cot_df["ibnr"] * numerator / denominator,
        0.0,
    )

    # ------------------------------------------------------------------
    # Step 6: For L-tailed profiles, recalculate with annual step (12)
    # R lines 1791-1809: cot_yy_df re-does the calculation with dev_len-12
    # ------------------------------------------------------------------
    if sml_flag == "L":
        cot_df["previous_dev_len"] = cot_df["dev_len"] - 12
        cot_df.drop(columns=["previous_dev_len_Cum_Percentages"], inplace=True)
        cot_df = cot_df.merge(
            factors.rename(columns={
                "dev_len": "previous_dev_len",
                "Cum_Percentages": "previous_dev_len_Cum_Percentages",
            }),
            on="previous_dev_len", how="left",
        )
        denominator = 1 - cot_df["max_dev_len_Cum_Percentages"]
        numerator = (cot_df["dev_len_Cum_Percentages"]
                     - cot_df["previous_dev_len_Cum_Percentages"])
        cot_df["ibnr_runoff"] = np.where(
            denominator != 0,
            cot_df["ibnr"] * numerator / denominator,
            0.0,
        )
        cot_df = cot_df[cot_df["dev_len_Cum_Percentages"].notna()]

    # ------------------------------------------------------------------
    # Select final columns (same order as R)
    # ------------------------------------------------------------------
    output_cols = [
        "res_year", "res_qtr", "val_flag", "profile_id", "exp_year",
        "Ri_type", "dev_len", "Gross_Incurred", "max_dev_len",
        "lower_tri_cmbn", "Gross_Incurred_summary", "SelectedUltimate",
        "ibnr", "max_dev_len_Cum_Percentages", "dev_len_Cum_Percentages",
        "previous_dev_len", "previous_dev_len_Cum_Percentages",
        "ibnr_runoff",
    ]
    available = [c for c in output_cols if c in cot_df.columns]
    return cot_df[available].reset_index(drop=True)

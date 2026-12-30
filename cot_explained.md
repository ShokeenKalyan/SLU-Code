# Completion of Triangle (CoT) — Explained

## What is CoT?

In actuarial reserving, your data forms a **triangle shape**:

- **Upper triangle** (observable): Historical loss data you already have.
- **Lower triangle** (projected): Future periods where losses haven't emerged yet.

**CoT fills the lower triangle.** It calculates how the total remaining IBNR (Incurred But Not Reported losses) will spread across each future development period.

---

## Real-World Analogy

Imagine you know a water tank will eventually fill to 100 liters (the ultimate). Right now it has 60 liters (actual incurred). That means 40 liters are still coming (IBNR). CoT tells you how much of those 40 liters will arrive in each future month, based on the historical filling pattern.

---

## Key Inputs

| Input | What It Is | Where In Python |
|-------|-----------|-----------------|
| Lower triangle grid | Future (exp_year, dev_len) cells where dev_len > max_dev_len | Built from `exp_year_dev_len` and `triangle_cum` columns |
| `summary_cou` | Actual `Gross_Incurred` and `SelectedUltimate` per exp_year | `state["method_selection"]["summary_cou"]` |
| `ldfs_df` | Development factors with `Cum_Percentages` at each dev_len | `state["best_iteration"]["ldfs_df"]` |
| `sml_flag` | Whether the profile is Short, Medium, or Long-tailed | `state["sml_flag"]` |

---

## Step-by-Step Logic

### Step 1 — Build the future grid

Take all (exp_year, dev_len) combinations where `dev_len > max_dev_len` for that year. These are the cells we need to fill.

**Example:** If exp_year 2024 has max_dev_len = 6 (meaning we've observed up to 6 months), then dev_len 9, 12, 15, ... are future cells.

### Step 2 — Get actual incurred and selected ultimate

Join `summary_cou` to bring in:
- `Gross_Incurred_summary` — total loss reported so far
- `SelectedUltimate` — the final projected loss amount

### Step 3 — Calculate total IBNR

```
IBNR = SelectedUltimate - Gross_Incurred_summary
```

This is the total remaining loss yet to emerge for each exposure year.

### Step 4 — Get development percentages at three points

For each future cell, look up `Cum_Percentages` from the best iteration factors at:

1. **max_dev_len** — how far developed we are today (the "diagonal")
2. **dev_len** — how far developed we'll be at this future period
3. **previous_dev_len** — how far developed we were one step earlier

The step size depends on the profile type:
- **S/M profiles** (Short/Medium): step = 3 months (quarterly)
- **L profiles** (Long): step = 12 months (annual)

### Step 5 — Allocate IBNR to each future period (the key formula)

```
ibnr_runoff = IBNR × (dev_pct - prev_dev_pct) / (1 - max_dev_pct)
```

**What this means:**
- `(dev_pct - prev_dev_pct)` = how much development happens in this one period
- `(1 - max_dev_pct)` = total remaining development from the diagonal to ultimate
- The ratio tells us what fraction of the remaining IBNR belongs to this period
- Multiply by IBNR to get the dollar amount

**Example:**
- IBNR = $40,000
- At the diagonal, 60% developed (max_dev_pct = 0.60)
- At dev_len 9, 72% developed (dev_pct = 0.72)
- At dev_len 6 (previous), 60% developed (prev_dev_pct = 0.60)
- ibnr_runoff = 40,000 × (0.72 - 0.60) / (1 - 0.60) = 40,000 × 0.12 / 0.40 = **$12,000**

### Step 6 — L-tailed profiles use annual spacing

For Long-tailed profiles, the development pattern is annual (12-month steps) instead of quarterly (3-month steps). So `previous_dev_len = dev_len - 12` instead of `dev_len - 3`.

---

## Output

The result is a DataFrame with one row per future cell:

| Column | Description |
|--------|-------------|
| `profile_id` | Which insurance profile |
| `exp_year` | The exposure (accident) year |
| `dev_len` | Development month (future period) |
| `max_dev_len` | Last observed development month for this year |
| `ibnr` | Total remaining IBNR for this year |
| `ibnr_runoff` | Portion of IBNR allocated to this specific period |
| `Gross_Incurred_summary` | Total losses reported so far |
| `SelectedUltimate` | Final projected loss |

---

## Where It Fits in the Pipeline

```
run_profile()
  ├── Step 1-12: Triangle, curves, iterations, methods, ceded ...
  ├── Step 13:   Interpolation (L-tailed only)
  ├── Step 13b:  ★ CoT — Completion of Triangle ★   <-- HERE
  ├── Step 14:   Build best_iter_final
  └── Done
```

## R vs Python Mapping

| R (SLU_main_code.R) | Python |
|---------------------|--------|
| Lines 1761-1813 (post-loop) | `cot.py` → `compute_cot()` (per-profile inside run_profile) |
| `cot_df` | Built inside `compute_cot()` |
| `cot_yy_df` | Handled by the `if sml_flag == "L"` branch |
| `cot_combined_df` | `state["cot_combined"]` |
| `anti_join + rbind` to merge S/M and L | Not needed — per-profile already uses correct step size |

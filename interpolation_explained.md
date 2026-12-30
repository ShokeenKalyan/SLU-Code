# Interpolation — Annual to Quarterly Conversion Explained

## Why Do We Need Interpolation?

Long-tailed (L) profiles use **annual** (Year-Year) triangles because annual data is more stable — there are fewer noise spikes when you look at yearly totals instead of quarterly.

But the downstream financial reporting and CoT calculations need **quarterly** granularity. Interpolation bridges this gap by converting annual cumulative development percentages into quarterly values.

---

## Real-World Analogy

Imagine you have a thermometer that only records the temperature at noon each day. But you need to know the temperature at 6am, 9am, 3pm, and 6pm too. You can't just draw straight lines between the daily readings — temperature curves smoothly. A **cubic spline** draws a smooth curve through your known points and reads off the in-between values.

That's exactly what this code does with development percentages.

---

## Key Inputs

| Input | What It Is | Where In Python |
|-------|-----------|-----------------|
| `cum_percentages_df` | Annual Cum_Percentages (e.g., at dev_len 12, 24, 36...) | `state["cum_percentages"]` |
| `profile_id` | Which profile we're processing | `state["profile_data"]["profile_id"]` |
| `analysis_qtr` | The valuation quarter (1, 2, 3, or 4) | `settings["analysis_qtr"]` |
| `years_analyzed` | How many years of data we have | `settings["years_analyzed"]` |

---

## Step-by-Step Logic

### Step 1 — Set up the spline knots (known points)

The annual Cum_Percentages are our **knots** — the known points the spline must pass through.

We always add a starting point of `(0, 0.0)` — at development month 0, nothing is developed.

**Q3 quarter** gets special treatment (two splines):
- First spline: Covers the initial ramp-up (months 0-9)
- Second spline: Covers the main development (months 9-297)

**Other quarters** (Q1, Q2, Q4) use a single spline:
- Knots at months 0, 3, 15, 27, 39, ... (every 12 months after the first)

### Step 2 — Build the cubic spline

A **natural cubic spline** is fitted through the knots. "Natural" means the curve doesn't artificially bend at the endpoints — it relaxes smoothly to zero curvature.

### Step 3 — Evaluate at every month

The spline is evaluated at every single month (1, 2, 3, 4, 5, ...) to get a continuous curve.

### Step 4 — Filter to quarterly dev periods only

From the monthly values, keep only the quarterly ones: dev_len = 3, 6, 9, 12, 15, 18, ...

The maximum dev_len depends on `years_analyzed` and `analysis_qtr`:
```
max_dev = 3 × 4 × years_analyzed - 3 × (4 - analysis_qtr)
```

### Step 5 — Clamp after first 1.0

Cubic splines can **overshoot** — the interpolated value might go above 1.0 (more than 100% developed) and dip back. This is a mathematical artifact.

The clamping step ensures:
- Once Cum_Percentages hits 1.0, it stays at 1.0 for all later dev periods
- Values below 0.0 (another spline artifact) are set to 0.0

---

## The Convenience Wrapper

Instead of calling two functions separately, Python uses `interpolate_profile()`:

```python
# This one function does both steps:
state["quarterly"] = interpolation.interpolate_profile(
    state["cum_percentages"],   # Annual percentages
    profile_id,                  # Which profile
    settings                     # Has analysis_qtr, years_analyzed
)
```

Internally it calls:
1. `annual_to_quarterly()` — the spline interpolation
2. `clamp_after_first_one()` — the clamping fix

---

## Output

A DataFrame with quarterly dev periods:

| Column | Description |
|--------|-------------|
| `dev_len` | Development month (3, 6, 9, 12, 15, ...) |
| `Cum_Percentages` | Interpolated cumulative development percentage |
| `profile_id` | Which profile this belongs to |

---

## Where It Fits in the Pipeline

```
run_profile()
  ├── Step 1-12: Triangle, curves, iterations, methods, ceded ...
  ├── Step 13:   ★ Interpolation (L-tailed only) ★   <-- HERE
  ├── Step 13b:  CoT — Completion of Triangle
  ├── Step 14:   Build best_iter_final (uses interpolated values for L)
  └── Done
```

The interpolated quarterly Cum_Percentages are used in two places:
1. **Step 14 (best_iter_final)**: L-tailed profiles export the quarterly values
2. **CoT (Step 13b)**: Uses the original annual factors (not the interpolated ones)

---

## R vs Python Mapping

| R Function | Python Function | File |
|-----------|----------------|------|
| `calc_interpolation()` | `annual_to_quarterly()` | `interpolation.py` |
| `func_convert_after_first_one()` | `clamp_after_first_one()` | `interpolation.py` |
| Both called separately | `interpolate_profile()` (wrapper) | `interpolation.py` |

---

## Edge Cases

- **Empty pattern**: If no annual percentages exist, returns an empty DataFrame
- **Q3 vs other quarters**: Q3 uses two splines for better accuracy in early months
- **Spline overshoot/undershoot**: Handled by the clamping step
- **Only L-tailed profiles**: S and M profiles skip interpolation entirely — they already use quarterly data

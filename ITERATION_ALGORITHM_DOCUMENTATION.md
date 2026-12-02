# Iteration Algorithm — Complete Documentation

## Table of Contents

1. [What is the Iteration Algorithm?](#1-what-is-the-iteration-algorithm)
2. [The Big Picture — End to End Flow](#2-the-big-picture--end-to-end-flow)
3. [Step-by-Step Flow in main.py](#3-step-by-step-flow-in-mainpy)
4. [Step-by-Step Flow in iteration.py](#4-step-by-step-flow-in-iterationpy)
5. [Helper Functions in iteration.py](#5-helper-functions-in-iterationpy)
6. [Post-Processing in main.py](#6-post-processing-in-mainpy)
7. [R to Python Mapping (Line by Line)](#7-r-to-python-mapping-line-by-line)
8. [Key Differences Between R and Python](#8-key-differences-between-r-and-python)
9. [Known Issues](#9-known-issues)

---

## 1. What is the Iteration Algorithm?

The iteration algorithm is the **core engine** of the MBR (Machine Based Reserves) system. Its job is to find the best set of Loss Development Factors (LDFs) for each insurance profile.

### What are LDFs?

LDFs are numbers (usually between 1.0 and 2.0) that predict how much more money an insurance claim will cost as it ages. For example, an LDF of 1.05 means "claims at this development stage will grow by 5% more."

### Why do we need an algorithm?

The initial LDFs (computed from volume-weighted averages of historical data) may violate two actuarial rules:

- **Rule 1 — Minimum Value**: Every LDF must be >= 0.99 (claims shouldn't shrink by more than 1%)
- **Rule 2 — Monotonically Decreasing**: Each LDF must be <= the previous LDF (development slows down over time, so LDF at dev_qtr 5 should be <= LDF at dev_qtr 4)

If any LDF violates these rules, the algorithm tries to "fix" it by substituting that LDF with a value from one of four fitted parametric curves:

1. **Exponential Decay**
2. **Inverse Power**
3. **Power**
4. **Weibull**

The algorithm explores many possible combinations of substitutions (like a tree of possibilities) and finds all valid sequences. Later, the best one is picked by weighted RMSE.

---

## 2. The Big Picture — End to End Flow

Here is the complete flow from start to finish:

```
main.py: Prepare inputs for iteration
    |
    ├── 1. Compute index boundaries (first_index, last_index, index_cons_1)
    ├── 2. Determine 4-case branching (which range to iterate, which range to fill with best R²)
    ├── 3. Trim initial LDFs based on SML flag (L-tailed: 25 values, S/M-tailed: 99 values)
    |
    └── 4. Call iteration.run_iteration()
            |
            ├── Phase 1: Try with top 2 curves (by R²)
            |       └── Call validate_iteration() with 2 curves
            |
            ├── If Phase 1 found 0 converged iterations:
            |       Phase 2: Retry with all 4 curves
            |       └── Call validate_iteration() with 4 curves
            |
            └── Add initial LDFs as fallback converged iteration (always)
    |
    ├── 5. Apply best_rsq_replace() to fill tail zone (if applicable)
    ├── 6. Force first entry's Convergence = 1
    ├── 7. Set LDF values from index_cons_1 onwards to 1
    ├── 8. Expand iterations to DataFrame (iterations_df)
    └── 9. Score converged iterations by weighted RMSE and pick the best
```

---

## 3. Step-by-Step Flow in main.py

### Step 3a: Compute Index Boundaries

**Location**: main.py lines 325-329

**R equivalent**: SLU_main_code.R lines 920-930

```
default_first_index = 1               (config setting, usually 1)
default_last_index_original = 20       (config setting, usually 20)
index_cons_1 = end_index from factor_one_idx calculation
```

`index_cons_1` is the development quarter where LDFs become 1.0 (claims are fully developed). Everything from this index onwards is set to 1 after the iteration.

If `index_cons_1 < default_first_index`, it is clamped to `default_first_index + 1`.

**R line 928-930**:
```r
if(index_cons_1 < default_first_index){
  index_cons_1 = default_first_index + 1
}
```

**Python line 332-333**:
```python
if index_cons_1 < default_first_index:
    index_cons_1 = default_first_index + 1
```

### Step 3b: Check if Less-Than-One Factors Should Be Included

**Location**: main.py lines 336-345

**R equivalent**: SLU_main_code.R lines 936-959

The algorithm checks three conditions to decide if LDFs below 1.0 should be allowed:

1. `consecutive_lt1_idx > 0` AND `consecutive_lt1_idx < index_cons_1` — there is a run of consecutive LDFs below 1.0
2. `prop_lt1 >= 0.4` — more than 40% of LDFs are below 1.0
3. `incr_pct_flag` — incremental percentage change exceeds threshold

If ANY of these is true, `include_lt1 = True`.

If `include_lt1` is True, compute `index_less_than_one_factors`:
- If `consecutive_lt1_idx != 0`: take the minimum of `consecutive_lt1_idx` and `incr_pct_idx`
- Else: use `incr_pct_idx`

**R lines 950-959**:
```r
if((consecutive_less_than_one_index>0 & consecutive_less_than_one_index<index_cons_1) |
    prop_less_than_one_factors>=prop_less_than_one_factors_threshold |
    incr_pct_change_grt_than_threshold){
  include_less_than_one_factors = TRUE
  if(consecutive_less_than_one_index != 0){
    index_less_than_one_factors = min(consecutive_less_than_one_index, incr_pct_change_grt_than_threshold_index)
  } else{
    index_less_than_one_factors = incr_pct_change_grt_than_threshold_index
  }
}
```

**Python lines 341-353**:
```python
include_lt1 = (
    (consecutive_lt1_idx > 0 and consecutive_lt1_idx < index_cons_1)
    or prop_lt1 >= settings.get("prop_less_than_one_factors_threshold", 0.4)
    or incr_pct_flag
)
index_less_than_one_factors = 0
if include_lt1:
    if consecutive_lt1_idx != 0:
        index_less_than_one_factors = min(consecutive_lt1_idx, incr_pct_idx)
    else:
        index_less_than_one_factors = incr_pct_idx
```

### Step 3c: Adjust default_last_index

**Location**: main.py lines 356-359

**R equivalent**: SLU_main_code.R lines 962, 967

```python
default_last_index = default_last_index_original        # start from original (20)
if include_lt1:
    default_last_index = min(default_last_index, index_less_than_one_factors - 1)
default_last_index = max(default_first_index, default_last_index)   # never go below first_index
```

### Step 3d: 4-Case Branching Logic

**Location**: main.py lines 361-382

**R equivalent**: SLU_main_code.R lines 975-1013

This determines two things:
- **iter_last_index**: the rightmost index the iteration algorithm is allowed to modify
- **brs_start / brs_end**: the range where `best_rsq_replace()` fills in curve values AFTER iteration

There are 4 cases:

#### Case A: `include_lt1 = False` AND `index_cons_1 > default_last_index_original`
- Iteration runs from `first_index` to `default_last_index_original` (e.g., 1 to 20)
- best_rsq_replace fills from `default_last_index_original + 1` to `index_cons_1 - 1` (e.g., 21 to 45)
- R line 978-979

#### Case B: `include_lt1 = False` AND `index_cons_1 <= default_last_index_original`
- Iteration runs from `first_index` to `index_cons_1 - 1` (e.g., 1 to 15)
- No best_rsq_replace needed (iteration covers everything up to where LDFs become 1)
- R line 986

#### Case C: `include_lt1 = True` AND `index_less_than_one_factors > default_last_index_original`
- Iteration runs from `first_index` to `default_last_index_original` (e.g., 1 to 20)
- best_rsq_replace fills from `default_last_index_original + 1` to `index_less_than_one_factors - 1`
- R line 999-1000

#### Case D: `include_lt1 = True` AND `index_less_than_one_factors <= default_last_index_original`
- Iteration runs from `first_index` to adjusted `default_last_index`
- No best_rsq_replace needed
- R line 1008

```
Python code (main.py lines 365-382):

if not include_lt1:
    if index_cons_1 > default_last_index_original:    # Case A
        iter_last_index = default_last_index_original
        brs_start = default_last_index_original + 1
        brs_end = index_cons_1 - 1
    else:                                              # Case B
        iter_last_index = index_cons_1 - 1
else:
    if index_less_than_one_factors > default_last_index_original:  # Case C
        iter_last_index = default_last_index_original
        brs_start = default_last_index_original + 1
        brs_end = index_less_than_one_factors - 1
    else:                                              # Case D
        iter_last_index = default_last_index
```

### Step 3e: Index Conversion (1-based to 0-based)

**Location**: main.py lines 388-392

All index variables above are computed in R's 1-based style. Before passing to Python functions, subtract 1:

```python
py_first_index = default_first_index - 1    # R's 1 → Python's 0
py_last_index = iter_last_index - 1          # R's 20 → Python's 19
```

### Step 3f: Trim LDFs Based on SML Flag

**Location**: main.py lines 394-401

**R equivalent**: SLU_main_code.R lines 909-915

R uses different length LDF arrays depending on the profile's tail type:

- **L-tailed (Long-tailed)**: Uses yearly data. The LDF array has `years_analyzed` values (25).
  - R: `x = data$Initial_Selection` (all 25 values from yearly curve fit)
- **S-tailed or M-tailed (Short/Medium-tailed)**: Uses quarterly data. The LDF array has `4 * years_analyzed - (4 - analysis_qtr)` values (99).
  - R: `x = data$Initial_Selection[1:(4*years_analyzed-(4-analysis_qtr))]`

In Python, `initial_ldfs` always comes from VW averages and may have 99 values regardless of tail type. We trim to match R:

```python
if state["sml_flag"] == "L":
    iteration_ldfs = state["initial_ldfs"][:settings["years_analyzed"]]     # 25 values
else:
    n_dev = 4 * settings["years_analyzed"] - (4 - settings["analysis_qtr"])
    iteration_ldfs = state["initial_ldfs"][:n_dev]                          # 99 values
```

### Step 3g: Call the Iteration Algorithm

**Location**: main.py lines 403-412

```python
iteration_result = iteration.run_iteration(
    initial_ldfs=iteration_ldfs,          # the trimmed LDF array
    curve_fits=state["curves"]["curve_values"],  # DataFrame with 4 curve columns
    r_squared=state["curves"]["r_squared"],       # R² scores sorted best-first
    first_index=py_first_index,           # 0-based start of modifiable range
    last_index=py_last_index,             # 0-based end of modifiable range
    config=settings,
    debug_profile=_debug_prof,            # set for specific profile to enable debug prints
)
```

---

## 4. Step-by-Step Flow in iteration.py

### Function 1: run_iteration()

**Location**: iteration.py lines 131-225

**R equivalent**: SLU_main_code.R lines 970-1086 (the phase 1/phase 2 logic)

This is the main entry point. It implements the **two-phase curve strategy**.

#### Phase 1: Try with top 2 curves

```python
top_2_curves = all_curves_ranked[:2]   # e.g., ["Inverse_Power", "Exponential_Decay"]
converged_phase1, non_converged_phase1, all_branches_phase1, total_count_1 = validate_iteration(
    initial_ldfs, curve_fits, curves_to_use=top_2_curves, first_index, last_index, config
)
```

R equivalent (line 971):
```r
iter_algo_curves_to_use = as.vector(r_sq_data$Distribution[1:profile_iter_algo_curves_use_num[profile_id_analyzed]])
# profile_iter_algo_curves_use_num defaults to 2
```

#### Phase 2: If Phase 1 found 0 converged iterations, retry with all 4 curves

```python
if len(converged_phase1) == 0:
    converged_phase2, ..., = validate_iteration(
        initial_ldfs, curve_fits, curves_to_use=all_curves_ranked, ...
    )
```

R equivalent (lines 1029-1039):
```r
if(profile_iteration_converged[profile_id_analyzed]==FALSE){
    function_counter[profile_id_analyzed] <<- 0           # reset counter
    iterations_list[...] <<- list(list())                  # reset results
    profile_iter_algo_curves_use_num[profile_id_analyzed] <<- 4   # use all 4 curves
    iter_algo_curves_to_use = as.vector(r_sq_data$Distribution[1:4])
    # ... then calls validate_iteration() again with same 4-case logic
}
```

#### Add Initial Selection as Fallback

After both phases, the initial VW selection is ALWAYS added as a converged iteration (even if it has violations). This is the fallback "best we have" option.

```python
initial_entry = {
    "ldfs": list(initial_ldfs),
    "level": 0,
    "gen_from_dist": "Initial",
    "call_count": 0,
    "converged": True,
}
converged.insert(0, initial_entry)    # insert at position 0 (first in list)
```

R equivalent (line 1109):
```r
iterations_list_final[[1]]$Convergence = 1
# R's first entry is always the initial selection; setting Convergence=1 force-converges it
```

#### Return Value

```python
return {
    "all_iterations": converged + non_converged,     # all branches combined
    "all_branches": all_branches,                     # all branches from the winning phase
    "converged": converged,                           # only converged branches
    "non_converged": non_converged,                   # only non-converged branches
    "total_count": total_count,                       # total branches explored
}
```

### Function 2: validate_iteration()

**Location**: iteration.py lines 263-448

**R equivalent**: validate_iteration() in MBR_iteration_algorithm_0.99_modified.R lines 73-215

This is the **core tree-search algorithm**. R uses recursion; Python uses an explicit stack. Both explore the same tree in the same order (depth-first).

#### Data Structure: IterationState

Each item on the stack represents one "branch" of the search tree:

```python
@dataclass
class IterationState:
    ldfs: list              # current LDF sequence (modified from initial by substitutions)
    replaced: set           # which indexes have been replaced on THIS branch
    position: int           # where to start scanning for violations
    level: int              # tree depth (0=initial, 1=one replacement, 2=two, etc.)
    gen_from_dist: str      # which curve generated this branch ("Initial", "Inverse_Power", etc.)
```

R equivalent: These are the function parameters `x, l, d, c, t`:
- `x` → `ldfs` (the LDF array)
- `l` → `level` (tree depth)
- `d` → `gen_from_dist` (generating distribution name)
- `c` → `call_count` (assigned from iteration_count, not stored in state)
- `t` → `replaced` (index_replacement_tracker — which positions have been replaced)

#### Initialization

```python
root = IterationState(
    ldfs=list(initial_ldfs),
    replaced=set(),           # nothing replaced yet
    position=first_index,
    level=0,
    gen_from_dist="Initial",
)
stack = [root]                # start with just the root
iteration_count = 0
```

R equivalent: The first call to `validate_iteration(x, 0, 'InitialSelection', ...)`.

#### Main Loop

```python
while stack and iteration_count <= max_iterations:
    current = stack.pop()          # take the most recent branch (depth-first)
    iteration_count += 1
```

R equivalent: Each recursive call to `validate_iteration()`. The check `function_counter > iteration_num_threshold` (R line 76) is equivalent to `iteration_count <= max_iterations` (Python line 304).

**Boundary condition**: R checks `>` (greater than) BEFORE incrementing. Python checks `<=` (less than or equal) AFTER popping. Both allow exactly `max_iterations` branches to be explored. If the threshold is 11000, both R and Python explore up to 11000 branches.

#### Step 1: Save Every Branch

```python
all_branches.append({
    "ldfs": list(current.ldfs),
    "level": current.level,
    "gen_from_dist": current.gen_from_dist,
    "call_count": iteration_count,
    "converged": False,              # default to not converged
})
```

R equivalent (line 85):
```r
iterations_list[[profile_id_analyzed]][[c]] <<- as.data.frame(
    cbind.data.frame(Iteration_Values=x, Level=l, Gen_From_Dist=d,
                     Func_Call_Count=function_counter[profile_id_analyzed], Convergence=0))
```

Both R and Python save EVERY branch at the start with `Convergence=0`. If the branch later converges, the convergence flag is updated.

#### Step 2: Scan for Violations

```python
violation_index = _find_violation(current.ldfs, first_index, last_index, min_ldf)
```

If `violation_index` is `None`, no violation was found — the sequence is valid (converged). If a violation is found, we try to fix it.

#### Step 3: If No Violation → Converged

```python
if violation_index is None:
    all_branches[branch_idx]["converged"] = True
    converged.append({...})
    continue     # move to next branch on the stack
```

R equivalent (lines 209-212):
```r
if(j==0){
    print("Algorithm converged")
    iterations_list[[profile_id_analyzed]][[c]][5] <<- 1   # set Convergence column to 1
}
```

#### Step 4: If Violation Found → Find Replaceable Index

```python
replaceable_index = _find_replaceable_index(
    ldfs=current.ldfs, curve_fits=curve_fits, curves_to_use=curves_to_use,
    violation_index=violation_index, first_index=first_index,
    already_replaced=current.replaced,
)
```

If `replaceable_index` is `None`, no fix is possible — this branch is a dead end (non-converged).

#### Step 5: If Dead End → Non-Converged

```python
if replaceable_index is None:
    non_converged.append({...})
    continue     # abandon this branch
```

R equivalent (lines 128-131, 204):
```r
print('Value cannot be replaced from curve fits. Algorithm did not converge.')
k=0
break
# After the if(j==1) block, the function just returns — dead end
```

#### Step 6: Create New Branches for Each Eligible Curve

```python
eligible_curves = _get_eligible_curves(
    ldfs=current.ldfs, curve_fits=curve_fits, curves_to_use=curves_to_use,
    index=replaceable_index, first_index=first_index,
)

for curve_name in reversed(eligible_curves):
    new_ldfs = list(current.ldfs)
    new_ldfs[replaceable_index] = curve_fits[curve_name].iloc[replaceable_index]
    new_replaced = current.replaced | {replaceable_index}

    new_state = IterationState(
        ldfs=new_ldfs,
        replaced=new_replaced,
        position=replaceable_index,
        level=current.level + 1,
        gen_from_dist=curve_name,
    )
    stack.append(new_state)
```

**Why `reversed()`?** The stack is LIFO (last in, first out). R processes curves in forward order: ED → IP → P → W (because each `if` block makes a recursive call immediately). To get the same order with a stack, we push in REVERSE order so that ED ends up on top and is popped first.

R equivalent (lines 140-168):
```r
# R checks each curve one by one, in fixed order
if(Exponential_Decay eligible){
    x_ED = x; x_ED[k] = data$Exponential_Decay[k]
    validate_iteration(x_ED, l+1, 'ExponentialDecay', ...)    # recursive call
}
if(Inverse_Power eligible){
    x_IP = x; x_IP[k] = data$Inverse_Power[k]
    validate_iteration(x_IP, l+1, 'InversePower', ...)         # recursive call
}
if(Power eligible){
    x_P = x; x_P[k] = data$Power[k]
    validate_iteration(x_P, l+1, 'Power', ...)                 # recursive call
}
if(Weibull eligible){
    x_W = x; x_W[k] = data$Weibull[k]
    validate_iteration(x_W, l+1, 'Weibull', ...)               # recursive call
}
```

#### Iteration Cap

```python
if iteration_count > max_iterations and stack:
    logger.warning("Iteration cap reached (%d). %d branches remain unexplored.", ...)
```

R equivalent (line 76-78):
```r
if(function_counter[profile_id_analyzed] > iteration_num_threshold){
    profile_run_success_flag[profile_id_analyzed] <<- 0
    return(0)
}
```

Both stop exploring when the counter exceeds 11000.

---

## 5. Helper Functions in iteration.py

### _find_violation()

**Location**: iteration.py lines 601-629

**R equivalent**: MBR_iteration_algorithm_0.99_modified.R lines 88-99

Scans the LDF sequence from `first_index` to `last_index` looking for the first violation.

```python
for i in range(first_index, min(last_index + 1, len(ldfs))):
    if i == first_index:
        # At the very first index: only check minimum value
        if ldfs[i] < min_ldf:        # min_ldf = 0.99
            return i
    else:
        # At subsequent indexes: check minimum AND monotonicity
        if ldfs[i] < min_ldf or ldfs[i] > ldfs[i - 1]:
            return i
return None     # no violation found
```

R equivalent:
```r
for(i in first_index:last_index){
    if(i == first_index)
        j = ifelse(x[i] < 0.99, 1, 0)
    else
        j = ifelse(x[i] < 0.99 | x[i] > x[i-1], 1, 0)
    if(j == 1) break
}
```

**Two rules checked**:
- Rule 1: `ldfs[i] < 0.99` → LDF too small
- Rule 2: `ldfs[i] > ldfs[i-1]` → LDF is increasing (violates monotonicity)

Returns the index of the first violation, or None if no violation found.

### _find_replaceable_index()

**Location**: iteration.py lines 632-668

**R equivalent**: MBR_iteration_algorithm_0.99_modified.R lines 106-133

Walks **backwards** from the violation index to find a position where a curve fit can help.

```python
for k in range(violation_index, first_index - 1, -1):
    if k in already_replaced:
        return None                     # hit an already-replaced index → dead end
    eligible = _get_eligible_curves(ldfs, curve_fits, curves_to_use, k, first_index)
    if len(eligible) > 0:
        return k                        # found a fixable position
return None                             # nothing fixable → dead end
```

R equivalent:
```r
for(k in i:first_index){
    if(t[k]==0 & k>first_index){
        if(any curve eligible at k) break           # found fixable position
        else next                                     # keep going backwards
    } else if(t[k]==0 & k==first_index){
        if(any curve eligible at k) break
        else next
    } else {                                          # t[k]==1, already replaced
        k=0; break                                    # dead end
    }
}
```

**How it works**:
1. Start at the violation index
2. Walk backwards towards first_index
3. At each position, check if:
   - The position has NOT been replaced before (`k not in already_replaced`)
   - At least one curve provides a valid replacement value
4. If both conditions met → return this position
5. If we hit an already-replaced position → dead end (return None)
6. If we reach first_index with no eligible curve → dead end (return None)

### _get_eligible_curves()

**Location**: iteration.py lines 671-722

**R equivalent**: MBR_iteration_algorithm_0.99_modified.R lines 108-113 (for k > first_index) and lines 118-122 (for k == first_index)

Checks which curves can provide a valid replacement at a specific index.

```python
r_fixed_order = ["Exponential_Decay", "Inverse_Power", "Power", "Weibull"]

for curve_name in r_fixed_order:
    if curve_name not in curves_to_use:        # only check allowed curves
        continue
    curve_value = curve_fits[curve_name].iloc[index]

    if curve_value < 1.0:                      # must be >= 1.0
        continue

    if index == first_index:                   # at first_index: no predecessor check
        eligible.append(curve_name)
    elif curve_value < ldfs[index - 1]:        # must be < previous LDF (monotonicity)
        eligible.append(curve_name)
```

**Two conditions for a curve to be eligible**:
1. `curve_value >= 1.0` — the replacement must be a valid development factor
2. If not at first_index: `curve_value < ldfs[index - 1]` — the replacement must preserve the non-increasing rule (must be less than the LDF at the previous position)

**Curve check order is ALWAYS**: ED → IP → P → W, regardless of R² ranking. The `curves_to_use` list only controls WHICH curves are allowed, not the order they are checked.

R equivalent:
```r
# For k > first_index:
if(data$Exponential_Decay[k] >= 1 & data$Exponential_Decay[k] < x[k-1]) → eligible
if(data$Inverse_Power[k] >= 1 & data$Inverse_Power[k] < x[k-1]) → eligible
if(data$Power[k] >= 1 & data$Power[k] < x[k-1]) → eligible
if(data$Weibull[k] >= 1 & data$Weibull[k] < x[k-1]) → eligible

# For k == first_index (no predecessor check):
if(data$Exponential_Decay[k] >= 1) → eligible
if(data$Inverse_Power[k] >= 1) → eligible
# ... etc.
```

### best_rsq_replace()

**Location**: iteration.py lines 471-531

**R equivalent**: MBR_iteration_algorithm_0.99_modified.R lines 10-52

After the iteration algorithm handles the core range (first_index to iter_last_index), there may be a "tail zone" between iter_last_index+1 and index_cons_1-1 that still needs LDF values. This function fills that zone.

```python
def best_rsq_replace(iteration, start_index, end_index, curve_fits, r_squared):
    # Only process converged iterations
    if not iteration.get("converged", False):
        return iteration

    # Save original values before modification
    iteration["ldfs_original"] = list(ldfs)

    # Check which curves are eligible (curve value at start < last iteration value)
    last_algo_value = ldfs[start_index - 1]
    eligible = []
    for _, row in r_squared.iterrows():
        dist_name = row["Distribution"]
        if curve_fits[dist_name].iloc[start_index] < last_algo_value:
            eligible.append(dist_name)

    # If no curve eligible, force-use the best R² curve
    if len(eligible) == 0:
        eligible = [r_squared["Distribution"].iloc[0]]

    # Replace tail zone with the best eligible curve
    chosen_curve = eligible[0]      # highest R² among eligible
    for idx in range(start_index, end_index + 1):
        ldfs[idx] = curve_fits[chosen_curve].iloc[idx]
```

R equivalent:
```r
best_rsq_replace = function(iteration, start_index, end_index, data, r_sq_data){
    if(unique(iteration$Convergence) == 1){
        # Check each curve: if curve value at start_index < iteration value at start_index-1
        if(data[,Distribution][start_index] < iteration$Iteration_Values[start_index-1])
            replaceable = 1

        # If none replaceable, force best R²
        if(sum(replaceable) == 0) replaceable[1] = 1

        # Replace using first replaceable curve (best R²)
        iteration$Iteration_Values[start_index:end_index] = data[,Distribution][start_index:end_index]
    }
    return(iteration)
}
```

### expand_iterations_to_df()

**Location**: iteration.py lines 550-593

**R equivalent**: SLU_main_code.R line 1102 — `iterations_df <- dplyr::bind_rows(iterations_list_final)`

Converts the compact Python iteration dicts into a multi-row DataFrame matching R's format.

Each iteration dict has:
- `ldfs`: list of N values (e.g., 99 values for S/M-tailed)
- scalar metadata: Level, Gen_From_Dist, Func_Call_Count, Convergence

This function creates N rows per iteration, repeating the metadata on every row:

```python
for iter_dict in iterations_list:
    for val in ldfs:
        row = {
            "Iteration_Values": val,
            "Level": level,
            "Gen_From_Dist": gen_from_dist,
            "Func_Call_Count": call_count,
            "Convergence": convergence,
        }
        rows.append(row)
```

After building the DataFrame, it adds the **dev_qtr** column:

```python
n_dev = len(iterations_list[0]["ldfs"])     # number of dev periods per iteration
row_nums = range(1, len(df) + 1)
df["dev_qtr"] = [n_dev if r % n_dev == 0 else r % n_dev for r in row_nums]
```

This creates a cycling counter: 1, 2, 3, ..., 99, 1, 2, 3, ..., 99, etc.

R equivalent (SLU_main_code.R lines 1131):
```r
iterations_df_dump = mutate(iterations_df_dump,
    dev_qtr = ifelse(as.integer(row.names(iterations_df_dump)) %% last_dev_month == 0,
                     last_dev_month,
                     as.integer(row.names(iterations_df_dump)) %% last_dev_month))
```

---

## 6. Post-Processing in main.py

After `run_iteration()` returns, main.py applies three post-processing steps to `all_branches`:

### Step 6a: Apply best_rsq_replace to Fill Tail Zone

**Location**: main.py lines 427-437

**R equivalent**: SLU_main_code.R lines 979, 1000 (the `lapply(..., best_rsq_replace, ...)` calls)

Only applies when `brs_start <= brs_end` (Cases A and C from the 4-case branching).

```python
if brs_start <= brs_end and brs_start > 0:
    py_brs_start = brs_start - 1     # convert to 0-based
    py_brs_end = brs_end - 1
    for branch in all_branches:
        iteration.best_rsq_replace(branch, py_brs_start, py_brs_end, curve_fits, r_squared)
```

### Step 6b: Force First Entry's Convergence to 1

**Location**: main.py lines 443-444

**R equivalent**: SLU_main_code.R line 1109

The first entry in all_branches is always the initial VW selection. R unconditionally sets its Convergence to 1 (even if it has violations). Python does the same.

```python
if all_branches:
    all_branches[0]["converged"] = True
```

```r
iterations_list_final[[1]]$Convergence = 1
```

### Step 6c: Set LDF Values from index_cons_1 Onwards to 1

**Location**: main.py lines 446-453

**R equivalent**: SLU_main_code.R lines 1089-1097

Everything from `index_cons_1` onwards represents "fully developed" claims. LDFs there should be 1.0 (no more development).

```python
py_index_cons_1 = index_cons_1 - 1      # convert to 0-based
if py_index_cons_1 < n_ldfs:
    for branch in all_branches:
        for i in range(py_index_cons_1, len(branch["ldfs"])):
            branch["ldfs"][i] = 1
```

```r
if(index_cons_1 < length(x)){
    iterations_list_final = lapply(iterations_list_final,
        function(iter_df){
            iter_df$Iteration_Values[index_cons_1:length(x)] = 1
            return(iter_df)
        })
}
```

---

## 7. R to Python Mapping (Line by Line)

### SLU_main_code.R → main.py

| R Code | R Lines | Python Code | Python Lines | Description |
|--------|---------|-------------|--------------|-------------|
| `x = data$Initial_Selection` (L-tailed) | 909-911 | `iteration_ldfs = state["initial_ldfs"][:settings["years_analyzed"]]` | 397-398 | Trim LDFs for L-tailed (25 values) |
| `x = data$Initial_Selection[1:99]` (S/M) | 914 | `iteration_ldfs = state["initial_ldfs"][:n_dev]` | 400-401 | Trim LDFs for S/M-tailed (99 values) |
| `index_cons_1_list = fn_get_end_triangle_index(...)` | 921 | `state["factor_one_idx"] = factors.get_factor_one_index(...)` | 288-298 | Compute factor-one index |
| `if(index_cons_1<default_first_index)` | 928-930 | `if index_cons_1 < default_first_index:` | 332-333 | Clamp index_cons_1 |
| `include_less_than_one_factors = FALSE/TRUE` | 936-959 | `include_lt1 = (...)` | 341-353 | Check if sub-1.0 factors included |
| `default_last_index = ...` | 962, 967 | `default_last_index = ...` | 356-359 | Adjust last index |
| 4-case `if/else` branching | 975-1013 | `if not include_lt1: ...` | 365-382 | Determine iteration range and brs range |
| `validate_iteration(x,0,'InitialSelection',...)` | 978/986/999/1008 | `iteration.run_iteration(...)` | 404-412 | Call iteration algorithm |
| `iterations_list_final = lapply(...,best_rsq_replace,...)` | 979/1000 | `iteration.best_rsq_replace(branch, ...)` | 430-437 | Fill tail zone |
| `iterations_list_final[[1]]$Convergence = 1` | 1109 | `all_branches[0]["converged"] = True` | 443-444 | Force-converge initial selection |
| `iter_df$Iteration_Values[index_cons_1:length(x)] = 1` | 1089-1097 | `branch["ldfs"][i] = 1` | 450-453 | Set tail to 1 |
| `iterations_df <- dplyr::bind_rows(iterations_list_final)` | 1102, 1111 | `iteration.expand_iterations_to_df(all_branches)` | 456 | Stack iterations into DataFrame |
| `iterations_df_dump = mutate(iterations_df_dump, dev_qtr=...)` | 1131 | `df["dev_qtr"] = [...]` in expand_iterations_to_df | 588-591 | Add dev_qtr column |
| `converged_list = iterations_list_final[converged_indexes]` | 1146-1147 | `converged_ldf_arrays = [... for ... in state["converged_iterations"]]` | 470-472 | Filter converged iterations |
| `weighted_rmse_list = lapply(converged_list, calc_weighted_RMSE, ...)` | 1150 | `rmse.select_best_iteration(...)` | 482-492 | Score by RMSE |
| `iter_min_weighted_rmse = which.min(...)` | 1167 | `best_idx = best_iter_raw["best_index"]` | 511 | Pick best iteration |
| `iterations_summary_table_df` creation | 1117-1127, 1175, 1181 | `state["iterations_summary_table_df"] = ...` | 525-540 | Summary DataFrame |

### MBR_iteration_algorithm_0.99_modified.R → iteration.py

| R Code | R Lines | Python Code | Python Lines | Description |
|--------|---------|-------------|--------------|-------------|
| `function(x,l,d,c,t,first_index,last_index,data,...)` | 73 | `def validate_iteration(initial_ldfs, curve_fits, curves_to_use, ...)` | 263 | Function signature |
| `if(function_counter>iteration_num_threshold)` | 76 | `while stack and iteration_count <= max_iterations:` | 304 | Iteration cap check |
| `function_counter <<- function_counter+1` | 81 | `iteration_count += 1` | 307 | Increment counter |
| `iterations_list[[profile_id]][[c]] <<- ...Convergence=0` | 85 | `all_branches.append({... "converged": False})` | 312-318 | Save every branch |
| `for(i in first_index:last_index)` scan for violation | 89-99 | `_find_violation(current.ldfs, first_index, last_index, min_ldf)` | 323-325 | Find first violation |
| `j = ifelse(x[i]<0.99, 1, 0)` | 93 | `if ldfs[i] < min_ldf: return i` | 622-623 | Check min LDF at first_index |
| `j = ifelse(x[i]<0.99 \| x[i]>x[i-1], 1, 0)` | 95 | `if ldfs[i] < min_ldf or ldfs[i] > ldfs[i-1]: return i` | 626-627 | Check min LDF + monotonicity |
| `for(k in i:first_index)` backwards search | 106-133 | `_find_replaceable_index(...)` | 655-668 | Walk backwards to find fixable index |
| `if(t[k]==0 & k>first_index)` | 108 | `if k in already_replaced: return None` | 657-661 | Check if already replaced |
| Curve eligibility checks (ED, IP, P, W) | 110-113, 141-168 | `_get_eligible_curves(...)` | 671-722 | Check which curves are valid |
| `data$Exponential_Decay[k]>=1 & data$Exponential_Decay[k]<x[k-1]` | 110, 141 | `curve_value >= 1.0` and `curve_value < ldfs[index-1]` | 710, 719 | Eligibility conditions |
| `x_Exponential_Decay[k] = data$Exponential_Decay[k]` | 143 | `new_ldfs[replaceable_index] = curve_fits[curve_name].iloc[replaceable_index]` | 423 | Substitute curve value |
| `validate_iteration(x_ED, l+1, ...)` recursive call | 146 | `stack.append(new_state)` | 435 | Push new branch onto stack |
| `if(j==0) iterations_list[[...]][[c]][5] <<- 1` | 209-212 | `all_branches[branch_idx]["converged"] = True` | 352 | Mark branch as converged |
| `best_rsq_replace()` function | 10-52 | `best_rsq_replace()` function | 471-531 | Fill tail zone with best R² curve |

---

## 8. Key Differences Between R and Python

### 8.1 Recursion vs Stack

| Aspect | R | Python |
|--------|---|--------|
| Method | Deep recursion (function calls itself) | Explicit stack with while loop |
| Depth limit | No practical limit in R | No limit (stack is a Python list) |
| Exploration order | Depth-first (ED subtree first, then IP, etc.) | Depth-first (push in reversed order so ED pops first) |
| Global state | Uses `<<-` to modify global `iterations_list` | Uses local lists (converged, non_converged, all_branches) |

### 8.2 Index Numbering

| Aspect | R | Python |
|--------|---|--------|
| Array indexing | 1-based (`x[1]` is first element) | 0-based (`ldfs[0]` is first element) |
| Conversion | N/A | `py_index = r_index - 1` |
| first_index | Usually 1 | Usually 0 |
| last_index | Usually 20 | Usually 19 |

### 8.3 Replacement Tracker

| Aspect | R | Python |
|--------|---|--------|
| Data structure | Numeric vector `t` (0=not replaced, 1=replaced) | Python set `replaced` (contains replaced indexes) |
| Pass by value | R copies `t` automatically on each recursive call | Python uses immutable set union: `new_replaced = current.replaced \| {k}` |
| Check | `t[k]==0` means not replaced | `k in already_replaced` means replaced |

### 8.4 Function Counter

| Aspect | R | Python |
|--------|---|--------|
| Variable | `function_counter[profile_id_analyzed]` (global) | `iteration_count` (local to validate_iteration) |
| Increment | `function_counter <<- function_counter + 1` (before saving) | `iteration_count += 1` (after popping) |
| Threshold | `> iteration_num_threshold` (checked at start of function) | `<= max_iterations` (in while loop condition) |
| Threshold value | 11000 | 11000 |

### 8.5 Phase 2 Handling

| Aspect | R | Python |
|--------|---|--------|
| Check convergence | `all(iterations_df$Convergence==0)` | `len(converged_phase1) == 0` |
| Reset on Phase 2 | Resets `function_counter`, `iterations_list`, `index_replacement_tracker` to 0 | Simply calls `validate_iteration()` again (fresh counters) |
| Curves used | Phase 1: top 2 by R², Phase 2: all 4 | Same |

---

## 9. Known Issues

### 9.1 LWSP_NA_Direct — 1 Profile Mismatch

**Status**: Unresolved. Will revisit later.

**Symptom**: For the profile LWSP_NA_Direct (S-tailed), R produces 5 iterations (2 converged, 3 non-converged) while Python produces 8 iterations (2 converged, 6 non-converged). The converged Inverse Power iteration has different values at dev_qtr 15, 16, 17.

**Root cause**: Very likely a 5th+ decimal place difference in curve fit values between R's `nls()` and Python's `scipy.optimize.curve_fit()`. The curve values match to 4 decimal places, but the eligibility check (`curve_value < ldfs[k-1]`) is a strict less-than comparison. When values are very close (within 0.0001), the 5th decimal place determines whether a curve is eligible, which sends the algorithm down a different branch.

**Impact**: Since Inverse Power is the winning iteration for this profile (confirmed from R report), the value differences at dev_qtr 15-17 will propagate to the final ultimates. This affects 1 out of 202 profiles.

### 9.2 L-Tailed LDF Trimming

**Status**: Fixed.

**Symptom**: L-tailed profiles had 99 LDF values per iteration in Python but 25 in R, inflating the row count in iterations_df.

**Fix**: Added LDF trimming before the iteration call in main.py (lines 394-401) to match R's behavior at lines 909-915. L-tailed profiles now use `years_analyzed` (25) values, S/M-tailed use `4 * years_analyzed - (4 - analysis_qtr)` (99) values.

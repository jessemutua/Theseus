# engine/compute.py
# Theseus Layer 4 — Compute
#
# Sole responsibility: receive a resolved spec from ObjectResolver and execute
# it against analytical_events in DuckDB. Returns a pandas DataFrame.
#
# This layer owns all SQL assembly and all DuckDB execution.
# Nothing above it touches DuckDB directly.
#
# DOMAIN-AGNOSTIC. No Payd-specific logic. No YAML access.
# All decisions about what is valid were made by objects.py.
# All math happens in DuckDB SQL — never in pandas.

import logging
import duckdb
import pandas as pd
from typing import Dict, Any, Tuple

logger = logging.getLogger(__name__)


# ── Public interface ───────────────────────────────────────────────────────────

def compute(conn: duckdb.DuckDBPyConnection, spec: Dict[str, Any]) -> pd.DataFrame:
    name = spec["name"]
    logger.info(f"[{name}] Starting compute.")

    if spec["needs_two_pass"]:
        sql = _build_two_pass_sql(spec)
    else:
        sql = _build_single_pass_sql(spec)

    logger.debug(f"[{name}] SQL:\n{sql}")

    try:
        df = conn.execute(sql).df()
    except Exception as e:
        logger.error(f"[{name}] Execution failed.\nSQL:\n{sql}\nError: {e}")
        raise

    if len(df) == 0:
        logger.warning(f"[{name}] Returned 0 rows.")
        return df

    logger.info(f"[{name}] {len(df):,} rows returned.")

    ref = spec.get("reference_cohort")
    if ref:
        df = _append_reference_cohort(conn, spec, df)

    output_cols = spec.get("output_columns", [])
    if output_cols:
        missing = [c for c in output_cols if c not in df.columns]
        if missing:
            logger.warning(f"[{name}] output_columns declared but missing from result: {missing}")
        present = [c for c in output_cols if c in df.columns]
        extra   = [c for c in df.columns if c not in output_cols]
        df = df[present + extra]

    _run_validation(df, spec)
    return df


# ── SQL builders ───────────────────────────────────────────────────────────────

def _build_single_pass_sql(spec: Dict) -> str:
    group_by    = spec["group_by"]
    base_filter = spec["base_filter"]

    select_parts = list(group_by)
    select_parts += [_measure_sql(m) for m in spec["measures"]]
    select_parts += [_single_pass_signal_sql(s, base_filter) for s in spec["signals"]]

    sql = (
        f"SELECT\n    {',\n    '.join(select_parts)}\n"
        f"FROM analytical_events\n"
        f"WHERE {base_filter}\n"
        f"GROUP BY {', '.join(group_by)}"
    )

    having = spec.get("having") or []
    if having:
        sql += f"\nHAVING {' AND '.join(having)}"

    sort = spec.get("sort")
    if sort:
        field = sort["field"]
        order = sort.get("order", "asc").upper()
        sql += f"\nORDER BY {field} {order} NULLS LAST"

    return sql


def _build_two_pass_sql(spec: Dict) -> str:
    grain       = spec["grain"]
    group_by    = spec["group_by"]
    base_filter = spec["base_filter"]

    all_cte_fragments = []
    signal_joins      = []

    for signal in spec["signals"]:
        if signal["pass_type"] == "two_pass":
            cte_fragment, col_name = _two_pass_signal_cte(signal, grain, base_filter)
            all_cte_fragments.append(cte_fragment)
            signal_joins.append((f"{signal['name']}_cte", signal["name"], col_name))

    main_select = list(group_by)
    main_select += [_measure_sql(m) for m in spec["measures"]]
    for signal in spec["signals"]:
        if signal["pass_type"] == "single":
            main_select.append(_single_pass_signal_sql(signal, base_filter))

    main_cte = (
        f"main AS (\n"
        f"    SELECT\n        {',\n        '.join(main_select)}\n"
        f"    FROM analytical_events\n"
        f"    WHERE {base_filter}\n"
        f"    GROUP BY {', '.join(group_by)}"
    )
    having = spec.get("having") or []
    if having:
        main_cte += f"\n    HAVING {' AND '.join(having)}"
    main_cte += "\n)"

    all_cte_fragments.append(main_cte)

    final_select = ["main.*"]
    join_clauses = []

    for cte_alias, signal_name, col_name in signal_joins:
        final_select.append(f"{cte_alias}.{col_name} AS {signal_name}")
        join_clauses.append(
            f"LEFT JOIN {cte_alias} ON main.{grain} = {cte_alias}.{grain}"
        )

    sql = (
        f"WITH {',\n'.join(all_cte_fragments)}\n"
        f"SELECT\n    {',\n    '.join(final_select)}\n"
        f"FROM main\n"
        + "\n".join(join_clauses)
    )

    sort = spec.get("sort")
    if sort:
        field = sort["field"]
        order = sort.get("order", "asc").upper()
        sql += f"\nWHERE {field} IS NOT NULL\nORDER BY {field} {order} NULLS LAST"

    return sql


# ── Measure SQL ────────────────────────────────────────────────────────────────

def _measure_sql(measure: Dict) -> str:
    name   = measure["name"]
    source = measure["source"]
    agg    = measure["aggregation"].upper()
    filt   = measure.get("filter")

    if measure.get("render_as"):
        return f"{measure['render_as']} AS {name}"

    if agg == "COUNT_DISTINCT":
        return f"COUNT(DISTINCT {source}) AS {name}"

    if filt:
        return f"{agg}(CASE WHEN {filt} THEN {source} END) AS {name}"

    return f"{agg}({source}) AS {name}"


# ── Single-pass signal SQL ─────────────────────────────────────────────────────

def _single_pass_signal_sql(signal: Dict, base_filter: str) -> str:
    primitive = signal["primitive"]

    if primitive == "trajectory_velocity":
        return _trajectory_velocity_sql(signal)

    if primitive == "decay_signal":
        return _decay_signal_sql(signal, base_filter)

    raise ValueError(
        f"[compute] Unknown single-pass primitive '{primitive}' "
        f"on signal '{signal['name']}'."
    )


def _trajectory_velocity_sql(signal: Dict) -> str:
    name     = signal["name"]
    field    = signal["input"]
    current  = signal["current_window"]
    previous = signal["previous_window"]
    return (
        f"COALESCE(\n"
        f"        SUM(CASE WHEN {current} THEN {field} ELSE 0 END) /\n"
        f"        NULLIF(SUM(CASE WHEN {previous} THEN {field} ELSE 0 END), 0),\n"
        f"    0.0) AS {name}"
    )


def _decay_signal_sql(signal: Dict, base_filter: str) -> str:
    name      = signal["name"]
    field     = signal["input"]
    secondary = signal.get("input_secondary") or "amount_usd"

    cutoff = (
        f"(SELECT CAST(MAX(transaction_date) AS DATE) - INTERVAL '8 weeks' "
        f"FROM analytical_events WHERE {base_filter})"
    )
    return (
        f"(\n"
        f"        AVG(CASE WHEN CAST(transaction_date AS DATE) >= {cutoff}\n"
        f"            THEN {field} / NULLIF({secondary}, 0) END)\n"
        f"        -\n"
        f"        AVG(CASE WHEN CAST(transaction_date AS DATE) < {cutoff}\n"
        f"            THEN {field} / NULLIF({secondary}, 0) END)\n"
        f"    ) AS {name}"
    )


# ── Two-pass signal CTEs ───────────────────────────────────────────────────────

def _two_pass_signal_cte(
    signal: Dict, grain: str, base_filter: str
) -> Tuple[str, str]:
    primitive = signal["primitive"]

    if primitive == "regularity_index":
        return _regularity_index_cte(signal, grain, base_filter)

    if primitive == "trend_score":
        return _trend_score_cte(signal, grain, base_filter)

    raise ValueError(
        f"[compute] Unknown two-pass primitive '{primitive}' "
        f"on signal '{signal['name']}'."
    )


def _regularity_index_cte(
    signal: Dict, grain: str, base_filter: str
) -> Tuple[str, str]:
    name      = signal["name"]
    cte_alias = f"{name}_cte"
    field     = signal["input"]
    window    = signal.get("window")

    gap_filter = base_filter
    if window:
        gap_filter = f"{base_filter} AND {window}"

    gaps_cte = (
        f"gaps AS (\n"
        f"    SELECT\n"
        f"        {grain},\n"
        f"        {field} - LAG({field}) OVER (\n"
        f"            PARTITION BY {grain} ORDER BY transaction_date\n"
        f"        ) AS gap\n"
        f"    FROM analytical_events\n"
        f"    WHERE {gap_filter}\n"
        f")"
    )

    regularity_cte = (
        f"{cte_alias} AS (\n"
        f"    SELECT\n"
        f"        {grain},\n"
        f"        CASE\n"
        f"            WHEN COUNT(gap) < 2 THEN 0.0\n"
        f"            ELSE 1.0 / (1.0 + (\n"
        f"                STDDEV(gap) / NULLIF(AVG(gap), 0)\n"
        f"            ))\n"
        f"        END AS {name}\n"
        f"    FROM gaps\n"
        f"    WHERE gap IS NOT NULL\n"
        f"    GROUP BY {grain}\n"
        f")"
    )

    return f"{gaps_cte},\n{regularity_cte}", name


def _trend_score_cte(
    signal: Dict, grain: str, base_filter: str
) -> Tuple[str, str]:
    """
    DuckDB does not permit window function calls nested inside aggregate calls.
    i.e. CORR(ROW_NUMBER() OVER (...), col) is illegal.

    Fix: compute ROW_NUMBER() in pass 1 (the weekly CTE) so that by pass 2
    it is a plain column — CORR(rn, corr_col) with no window call at all.

    DuckDB does allow window functions in the SELECT list of a grouped query
    (they run over the output rows of the GROUP BY), so this is valid:

        SELECT grain, week_start, COUNT(field) AS corr_col,
               ROW_NUMBER() OVER (PARTITION BY grain ORDER BY week_start) AS rn
        FROM analytical_events
        WHERE base_filter
        GROUP BY grain, week_start
    """
    name      = signal["name"]
    cte_alias = f"{name}_cte"
    field     = signal["input"]

    agg_p1       = (signal.get("aggregation_for_pass1") or "count").upper()
    p1_group_by  = signal.get("pass1_group_by") or [grain, "week_start"]
    corr_col     = signal.get("pass2_corr_input") or "weekly_count"
    partition_by = signal.get("pass2_partition_by") or grain
    order_by_col = signal.get("pass2_order_by") or "week_start"

    p1_group_str = ", ".join(p1_group_by)

    # Pass 1: aggregate + assign chronological row number in the same CTE.
    weekly_cte = (
        f"weekly_{name} AS (\n"
        f"    SELECT\n"
        f"        {p1_group_str},\n"
        f"        {agg_p1}({field}) AS {corr_col},\n"
        f"        ROW_NUMBER() OVER (\n"
        f"            PARTITION BY {partition_by} ORDER BY {order_by_col}\n"
        f"        ) AS rn\n"
        f"    FROM analytical_events\n"
        f"    WHERE {base_filter}\n"
        f"    GROUP BY {p1_group_str}\n"
        f")"
    )

    # Pass 2: CORR over two plain columns — no window function.
    trend_cte = (
        f"{cte_alias} AS (\n"
        f"    SELECT\n"
        f"        {grain},\n"
        f"        CORR(rn, {corr_col}) AS {name}\n"
        f"    FROM weekly_{name}\n"
        f"    GROUP BY {grain}\n"
        f")"
    )

    return f"{weekly_cte},\n{trend_cte}", name


# ── Reference cohort ───────────────────────────────────────────────────────────

def _append_reference_cohort(
    conn: duckdb.DuckDBPyConnection,
    spec: Dict,
    df: pd.DataFrame,
) -> pd.DataFrame:
    name = spec["name"]
    ref  = spec["reference_cohort"]

    benchmark_metric = ref["benchmark_metric"]
    ref_filter       = ref["filter"]
    min_tx           = ref.get("min_tx_count", 1)
    grain            = spec["grain"]
    ref_col          = f"reference_{benchmark_metric}"

    benchmark_signal = None
    for s in spec["signals"]:
        if s["name"] == benchmark_metric:
            benchmark_signal = dict(s)
            break

    if benchmark_signal is None:
        logger.warning(
            f"[{name}] reference_cohort benchmark_metric '{benchmark_metric}' "
            f"not found in signals — skipping."
        )
        return df

    cohort_signal = dict(benchmark_signal)
    cohort_signal["window"] = None  # cohort filter replaces the window

    if cohort_signal["pass_type"] == "two_pass":
        cte_fragment, col_name = _two_pass_signal_cte(cohort_signal, grain, ref_filter)
        cte_alias = f"{benchmark_metric}_cte"
        cohort_sql = (
            f"WITH {cte_fragment}\n"
            f"SELECT MEDIAN({col_name}) AS {ref_col}\n"
            f"FROM {cte_alias}\n"
            f"WHERE {grain} IN (\n"
            f"    SELECT {grain}\n"
            f"    FROM analytical_events\n"
            f"    WHERE {ref_filter}\n"
            f"    GROUP BY {grain}\n"
            f"    HAVING COUNT(transaction_id) >= {min_tx}\n"
            f")"
        )
    else:
        signal_expr = _single_pass_signal_sql(cohort_signal, ref_filter)
        cohort_sql = (
            f"SELECT MEDIAN({benchmark_metric}) AS {ref_col} FROM (\n"
            f"    SELECT {grain},\n"
            f"        {signal_expr}\n"
            f"    FROM analytical_events\n"
            f"    WHERE {ref_filter}\n"
            f"    GROUP BY {grain}\n"
            f"    HAVING COUNT(transaction_id) >= {min_tx}\n"
            f")"
        )

    logger.debug(f"[{name}] Reference cohort SQL:\n{cohort_sql}")

    try:
        ref_df  = conn.execute(cohort_sql).df()
        ref_val = ref_df[ref_col].iloc[0] if len(ref_df) > 0 else None
        df[ref_col] = ref_val
        if ref_val is not None:
            logger.info(
                f"[{name}] Reference cohort benchmark '{ref_col}' = {ref_val:.6f}"
            )
        else:
            logger.warning(
                f"[{name}] Reference cohort returned no rows — '{ref_col}' set to NULL."
            )
    except Exception as e:
        logger.warning(f"[{name}] Reference cohort query failed: {e}")

    return df


# ── Validation ─────────────────────────────────────────────────────────────────

def _run_validation(df: pd.DataFrame, spec: Dict):
    name = spec["name"]

    for rule in spec.get("validation", []):
        field = rule["field"]
        check = rule["rule"].strip().lower()
        msg   = rule.get("message", "")

        if field not in df.columns:
            logger.warning(f"[{name}] Validation: '{field}' not in output — skipping. {msg}")
            continue

        col = df[field]

        if check == "is not null":
            n = col.isna().sum()
            if n > 0:
                logger.warning(f"[{name}] VALIDATION FAIL: '{field}' has {n} null values. {msg}")
            else:
                logger.info(f"[{name}] Validation passed: '{field}' is not null.")

        elif check.startswith("between"):
            _, lo, _, hi = check.split()
            lo, hi = float(lo), float(hi)
            bad = col.dropna()
            bad = bad[(bad < lo) | (bad > hi)]
            if len(bad):
                logger.warning(
                    f"[{name}] VALIDATION FAIL: '{field}' has {len(bad)} rows "
                    f"outside [{lo}, {hi}]. Min={col.min():.4f} Max={col.max():.4f}. {msg}"
                )
            else:
                logger.info(f"[{name}] Validation passed: '{field}' in [{lo}, {hi}].")

        elif check.startswith(">="):
            threshold = float(check.split()[1])
            bad = col.dropna()[col.dropna() < threshold]
            if len(bad):
                logger.warning(
                    f"[{name}] VALIDATION FAIL: '{field}' has {len(bad)} rows "
                    f"not >= {threshold}. {msg}"
                )
            else:
                logger.info(f"[{name}] Validation passed: '{field}' >= {threshold}.")

        elif check.startswith(">"):
            threshold = float(check.split()[1])
            bad = col.dropna()[col.dropna() <= threshold]
            if len(bad):
                logger.warning(
                    f"[{name}] VALIDATION FAIL: '{field}' has {len(bad)} rows "
                    f"not > {threshold}. {msg}"
                )
            else:
                logger.info(f"[{name}] Validation passed: '{field}' > {threshold}.")

        else:
            logger.warning(
                f"[{name}] Validation: unrecognised rule '{check}' on '{field}' — skipping."
            )


# ── Entry point ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    parser = argparse.ArgumentParser(description="Theseus Compute Layer — POC runner")
    parser.add_argument("--grammar",  default="engine/fintech_analysis_definition.yaml")
    parser.add_argument("--objects",  default="engine/payd_objects.yaml")
    parser.add_argument("--db-path",  default="data/theseus.duckdb")
    parser.add_argument("--object",   dest="target", default=None)
    parser.add_argument("--show-sql", action="store_true")
    args = parser.parse_args()

    from engine.objects import ObjectResolver

    resolver = ObjectResolver(
        grammar_path=args.grammar,
        objects_path=args.objects,
    )

    conn    = duckdb.connect(args.db_path, read_only=True)
    targets = [args.target] if args.target else resolver.list_objects()

    for obj_name in targets:
        spec = resolver.resolve(obj_name)

        if args.show_sql:
            if spec["needs_two_pass"]:
                sql = _build_two_pass_sql(spec)
            else:
                sql = _build_single_pass_sql(spec)
            print(f"\n{'-' * 60}\nSQL — {obj_name}\n{'-' * 60}\n{sql}")

        try:
            df = compute(conn, spec)
            print(f"\n{'=' * 60}")
            print(f"  {obj_name}  ({len(df):,} rows)")
            print(f"{'=' * 60}")
            print(df.head(10).to_string(index=False))
        except Exception as e:
            logger.error(f"[{obj_name}] Failed: {e}")

    conn.close()
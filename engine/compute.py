# engine/compute.py
# Theseus Layer 4 — Compute
#
# Sole responsibility: receive a resolved spec from ObjectResolver and execute
# it against analytical_events in DuckDB. Returns a pandas DataFrame.
#
# CHANGES FROM v0.1.0:
#   Added datediff_from_max aggregation support in _build_single_pass_sql and
#   _build_two_pass_sql. When a measure declares aggregation: DATEDIFF_FROM_MAX,
#   the SQL is emitted at the builder level (not in _measure_sql) because it
#   requires base_filter to anchor the dataset-wide MAX correctly.
#   _measure_sql is unchanged — it handles all other aggregation types.
#
# DOMAIN-AGNOSTIC. No Payd-specific logic. No YAML access.
# All math happens in DuckDB SQL — never in pandas.

import logging
import duckdb
import pandas as pd
from typing import Dict, Any, Tuple, Optional

logger = logging.getLogger(__name__)


# ── Primitive registries ───────────────────────────────────────────────────────
# Adding a new primitive = add one entry here. Nothing else changes.

_SINGLE_PASS_BUILDERS: Dict[str, Any] = {}
_TWO_PASS_BUILDERS:    Dict[str, Any] = {}


# ── Public interface ───────────────────────────────────────────────────────────

def compute(conn: duckdb.DuckDBPyConnection, spec: Dict[str, Any]) -> pd.DataFrame:
    name = spec["name"]
    logger.info(f"[{name}] Starting compute.")

    sql = _build_two_pass_sql(spec) if spec["needs_two_pass"] else _build_single_pass_sql(spec)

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

    if spec.get("reference_cohort"):
        df = _append_reference_cohort(conn, spec, df)

    output_cols = spec.get("output_columns", [])
    if output_cols:
        missing = [c for c in output_cols if c not in df.columns]
        if missing:
            logger.warning(f"[{name}] Declared output_columns missing from result: {missing}")
        present = [c for c in output_cols if c in df.columns]
        extra   = [c for c in df.columns  if c not in output_cols]
        df = df[present + extra]

    _run_validation(df, spec)
    return df


# ── SQL builders ───────────────────────────────────────────────────────────────

def _datediff_from_max_sql(measure: Dict, base_filter: str) -> str:
    """
    Emit SQL for datediff_from_max aggregation.
    Computes days between the dataset-wide MAX of source and the per-grain MAX.
    Anchored to the same base_filter population as the main query so corridor-
    or client-filtered queries do not pick up the wrong global max.
    Called at the builder level (not inside _measure_sql) because it needs
    base_filter, which _measure_sql does not receive.
    """
    name   = measure["name"]
    source = measure["source"]
    filt   = measure.get("filter")

    inner_filter = f"{base_filter} AND {filt}" if filt else base_filter

    return (
        f"DATEDIFF('day', CAST(MAX({source}) AS DATE), "
        f"CAST((SELECT MAX({source}) FROM analytical_events WHERE {inner_filter}) AS DATE)"
        f") AS {name}"
    )


def _build_select_parts(measures: list, signals: list, group_by: list, base_filter: str) -> list:
    """
    Build the SELECT column list for a single-pass query.
    Handles datediff_from_max at this level; delegates everything else to
    _measure_sql and _single_pass_signal_sql.
    """
    parts = list(group_by)
    for m in measures:
        if m["aggregation"] == "DATEDIFF_FROM_MAX":
            parts.append(_datediff_from_max_sql(m, base_filter))
        else:
            parts.append(_measure_sql(m))
    for s in signals:
        parts.append(_single_pass_signal_sql(s, base_filter))
    return parts


def _build_single_pass_sql(spec: Dict) -> str:
    group_by    = spec["group_by"]
    base_filter = spec["base_filter"]

    select_parts = _build_select_parts(
        spec["measures"],
        spec["signals"],
        group_by,
        base_filter,
    )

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

    two_pass_names = {s["name"] for s in spec["signals"] if s["pass_type"] == "two_pass"}

    safe_having = [
        clause for clause in (spec.get("having") or [])
        if not any(name in clause for name in two_pass_names)
    ]
    if len(safe_having) != len(spec.get("having") or []):
        stripped = [h for h in (spec.get("having") or []) if h not in safe_having]
        logger.info(
            f"[{spec['name']}] Stripped HAVING clauses referencing two-pass signals "
            f"(will be applied as post-join WHERE): {stripped}"
        )

    post_join_filters = [
        clause for clause in (spec.get("having") or [])
        if any(name in clause for name in two_pass_names)
    ]

    all_cte_fragments = []
    signal_joins      = []

    for signal in spec["signals"]:
        if signal["pass_type"] == "two_pass":
            cte_fragment, col_name = _two_pass_signal_cte(signal, grain, base_filter)
            all_cte_fragments.append(cte_fragment)
            signal_joins.append((f"{signal['name']}_cte", signal["name"], col_name))

    # Main CTE: measures + single-pass signals only.
    # datediff_from_max is handled here at the builder level.
    main_select = list(group_by)
    for m in spec["measures"]:
        if m["aggregation"] == "DATEDIFF_FROM_MAX":
            main_select.append(_datediff_from_max_sql(m, base_filter))
        else:
            main_select.append(_measure_sql(m))
    for s in spec["signals"]:
        if s["pass_type"] == "single":
            main_select.append(_single_pass_signal_sql(s, base_filter))

    main_cte = (
        f"main AS (\n"
        f"    SELECT\n        {',\n        '.join(main_select)}\n"
        f"    FROM analytical_events\n"
        f"    WHERE {base_filter}\n"
        f"    GROUP BY {', '.join(group_by)}"
    )
    if safe_having:
        main_cte += f"\n    HAVING {' AND '.join(safe_having)}"
    main_cte += "\n)"

    all_cte_fragments.append(main_cte)

    final_select = ["main.*"]
    join_clauses = []

    for cte_alias, signal_name, col_name in signal_joins:
        final_select.append(f"{cte_alias}.{col_name} AS {signal_name}")
        join_clauses.append(
            f"LEFT JOIN {cte_alias} ON main.{grain} = {cte_alias}.{grain}"
        )

    inner_sql = (
        f"WITH {',\n'.join(all_cte_fragments)}\n"
        f"SELECT\n    {',\n    '.join(final_select)}\n"
        f"FROM main\n"
        + "\n".join(join_clauses)
    )

    sort = spec.get("sort")
    where_parts = [f"{f} IS NOT NULL" for f in ([sort["field"]] if sort else [])]
    where_parts += post_join_filters

    if where_parts or sort:
        where_clause = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
        order_clause = ""
        if sort:
            field = sort["field"]
            order = sort.get("order", "asc").upper()
            order_clause = f"ORDER BY {field} {order} NULLS LAST"

        sql = f"SELECT * FROM (\n{inner_sql}\n) _joined\n{where_clause}\n{order_clause}".strip()
    else:
        sql = inner_sql

    return sql


# ── Measure SQL ────────────────────────────────────────────────────────────────

def _measure_sql(measure: Dict) -> str:
    """
    Emit SQL for a single measure column.
    DATEDIFF_FROM_MAX is intentionally not handled here — it requires
    base_filter and is emitted at the builder level instead.
    """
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


# ── Single-pass signal dispatch ────────────────────────────────────────────────

def _single_pass_signal_sql(signal: Dict, base_filter: str) -> str:
    primitive = signal["primitive"]
    builder   = _SINGLE_PASS_BUILDERS.get(primitive)
    if not builder:
        raise ValueError(
            f"[compute] Unknown single-pass primitive '{primitive}' "
            f"on signal '{signal['name']}'. "
            f"Registered: {list(_SINGLE_PASS_BUILDERS)}"
        )
    return builder(signal, base_filter)


def _trajectory_velocity_sql(signal: Dict, _base_filter: str) -> str:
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


# ── Two-pass signal dispatch ───────────────────────────────────────────────────

def _two_pass_signal_cte(
    signal: Dict, grain: str, base_filter: str
) -> Tuple[str, str]:
    primitive = signal["primitive"]
    builder   = _TWO_PASS_BUILDERS.get(primitive)
    if not builder:
        raise ValueError(
            f"[compute] Unknown two-pass primitive '{primitive}' "
            f"on signal '{signal['name']}'. "
            f"Registered: {list(_TWO_PASS_BUILDERS)}"
        )
    return builder(signal, grain, base_filter)


def _regularity_index_cte(
    signal: Dict, grain: str, base_filter: str
) -> Tuple[str, str]:
    name      = signal["name"]
    cte_alias = f"{name}_cte"
    field     = signal["input"]
    window    = signal.get("window")

    gap_filter = f"{base_filter} AND {window}" if window else base_filter

    gaps_cte = (
        f"gaps_{name} AS (\n"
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
        f"    FROM gaps_{name}\n"
        f"    WHERE gap IS NOT NULL\n"
        f"    GROUP BY {grain}\n"
        f")"
    )

    return f"{gaps_cte},\n{regularity_cte}", name


def _trend_score_cte(
    signal: Dict, grain: str, base_filter: str
) -> Tuple[str, str]:
    name      = signal["name"]
    cte_alias = f"{name}_cte"
    field     = signal["input"]

    agg_p1       = (signal.get("aggregation_for_pass1") or "count").upper()
    p1_group_by  = signal.get("pass1_group_by") or [grain, "week_start"]
    corr_col     = signal.get("pass2_corr_input") or "weekly_count"
    partition_by = signal.get("pass2_partition_by") or grain
    order_by_col = signal.get("pass2_order_by") or "week_start"

    p1_group_str = ", ".join(p1_group_by)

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

    cache_key = f"_ref_cache_{name}_{benchmark_metric}"
    if cache_key in spec:
        df[ref_col] = spec[cache_key]
        logger.info(f"[{name}] Reference cohort '{ref_col}' from cache = {spec[cache_key]:.6f}")
        return df

    benchmark_signal = next(
        (dict(s) for s in spec["signals"] if s["name"] == benchmark_metric),
        None
    )

    if benchmark_signal is None:
        logger.warning(
            f"[{name}] reference_cohort benchmark '{benchmark_metric}' "
            f"not found in signals — skipping."
        )
        return df

    cohort_signal         = dict(benchmark_signal)
    cohort_signal["window"] = None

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
        spec[cache_key] = ref_val

        if ref_val is not None:
            logger.info(f"[{name}] Reference cohort '{ref_col}' = {ref_val:.6f}")
        else:
            logger.warning(f"[{name}] Reference cohort returned no rows — '{ref_col}' set to NULL.")
    except Exception as e:
        logger.warning(f"[{name}] Reference cohort query failed: {e}")

    return df


# ── Validation ─────────────────────────────────────────────────────────────────

def _run_validation(df: pd.DataFrame, spec: Dict):
    name = spec["name"]

    def _check_not_null(col, _arg, msg):
        n = col.isna().sum()
        if n > 0:
            logger.warning(f"[{name}] VALIDATION FAIL: '{col.name}' has {n} nulls. {msg}")
        else:
            logger.info(f"[{name}] Validation passed: '{col.name}' is not null.")

    def _check_between(col, arg, msg):
        lo, hi = float(arg[0]), float(arg[1])
        bad = col.dropna()
        bad = bad[(bad < lo) | (bad > hi)]
        if len(bad):
            logger.warning(
                f"[{name}] VALIDATION FAIL: '{col.name}' has {len(bad)} rows "
                f"outside [{lo}, {hi}]. {msg}"
            )
        else:
            logger.info(f"[{name}] Validation passed: '{col.name}' in [{lo}, {hi}].")

    def _check_gte(col, arg, msg):
        threshold = float(arg)
        bad = col.dropna()[col.dropna() < threshold]
        if len(bad):
            logger.warning(
                f"[{name}] VALIDATION FAIL: '{col.name}' has {len(bad)} rows "
                f"< {threshold}. {msg}"
            )
        else:
            logger.info(f"[{name}] Validation passed: '{col.name}' >= {threshold}.")

    def _check_gt(col, arg, msg):
        threshold = float(arg)
        bad = col.dropna()[col.dropna() <= threshold]
        if len(bad):
            logger.warning(
                f"[{name}] VALIDATION FAIL: '{col.name}' has {len(bad)} rows "
                f"<= {threshold}. {msg}"
            )
        else:
            logger.info(f"[{name}] Validation passed: '{col.name}' > {threshold}.")

    RULE_CHECKERS = {
        "is not null": (_check_not_null, None),
        "between":     (_check_between, None),
        ">=":          (_check_gte, None),
        ">":           (_check_gt, None),
    }

    for rule in spec.get("validation", []):
        field = rule["field"]
        check = rule["rule"].strip().lower()
        msg   = rule.get("message", "")

        if field not in df.columns:
            logger.warning(f"[{name}] Validation: '{field}' not in output — skipping. {msg}")
            continue

        col = df[field]
        matched = False

        for key, (checker, _) in RULE_CHECKERS.items():
            if check == key:
                checker(col, None, msg)
                matched = True
                break
            if check.startswith("between"):
                parts = check.split()
                checker(col, [parts[1], parts[3]], msg)
                matched = True
                break
            if check.startswith(">="):
                checker(col, check.split()[1], msg)
                matched = True
                break
            if check.startswith(">") and not check.startswith(">="):
                checker(col, check.split()[1], msg)
                matched = True
                break

        if not matched:
            logger.warning(f"[{name}] Validation: unrecognised rule '{check}' — skipping.")


# ── Primitive registries (populated after function definitions) ────────────────

_SINGLE_PASS_BUILDERS = {
    "trajectory_velocity": _trajectory_velocity_sql,
    "decay_signal":        _decay_signal_sql,
}

_TWO_PASS_BUILDERS = {
    "regularity_index": _regularity_index_cte,
    "trend_score":      _trend_score_cte,
}


# ── Entry point ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    parser = argparse.ArgumentParser(description="Theseus Compute Layer — runner")
    parser.add_argument("--primitives", default="engine/grammar/primitives.yaml")
    parser.add_argument("--concepts",   default="engine/grammar/concepts.yaml")
    parser.add_argument("--objects",    default="data/config/client/payd/objects.yaml")
    parser.add_argument("--db-path",    default="data/analytical/analytical_events.duckdb")
    parser.add_argument("--object",     dest="target", default=None)
    parser.add_argument("--show-sql",   action="store_true")
    args = parser.parse_args()

    from engine.objects import ObjectResolver

    resolver = ObjectResolver(
        primitives_path=args.primitives,
        concepts_path=args.concepts,
        objects_path=args.objects,
    )

    conn    = duckdb.connect(args.db_path, read_only=True)
    targets = [args.target] if args.target else resolver.list_objects()

    for obj_name in targets:
        spec = resolver.resolve(obj_name)

        if args.show_sql:
            sql = _build_two_pass_sql(spec) if spec["needs_two_pass"] else _build_single_pass_sql(spec)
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
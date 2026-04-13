# engine/tools.py
# Theseus Layer 5 — Tool Layer
#
# Five stateless MCP tool wrappers that expose the engine to the planning layer.
# The planning layer never touches DuckDB directly — all data access goes
# through these tools.
#
# RESULT HANDLE PATTERN:
#   query_object() writes results to DuckDB temp views and returns a handle.
#   All subsequent tools (compute_metric, signal_check, build_chart) operate
#   directly against the temp view in DuckDB — data never moves into the
#   context window. Only preview rows, stats, and Vega-Lite specs are returned.
#
#   In production, _result_store becomes Redis or a proper session store.
#   The interface (result handles) never changes — only the backend storage.
#
# SCALABILITY CONTRACT:
#   - Full DataFrames never enter the context window.
#   - Tools return: result_id + row_count + preview (≤10 rows) + stats.
#   - build_chart pulls ≤500 rows from the temp view for the spec.
#   - signal_check filters inside DuckDB before anything surfaces.

import logging
import uuid
import duckdb
import pandas as pd
from datetime import datetime
from typing import Dict, Any, List, Optional

from engine.objects import ObjectResolver
from engine.compute import compute

logger = logging.getLogger(__name__)

# ── Module-level state ────────────────────────────────────────────────────────
# In production: replace with Redis or a proper session store.
# The interface (result handles) stays identical — only the backend changes.

_result_store: Dict[str, Dict] = {}

# Module-level DuckDB connection — shared across all tool calls in a session.
# Opened lazily on first use via _get_conn().
_conn: Optional[duckdb.DuckDBPyConnection] = None
_db_path: str = "data/theseus.duckdb"
_resolver: Optional[ObjectResolver] = None
_grammar_path: str = "engine/fintech_analysis_definition.yaml"
_objects_path: str = "engine/payd_objects.yaml"


def initialise(
    db_path: str = "data/theseus.duckdb",
    grammar_path: str = "engine/fintech_analysis_definition.yaml",
    objects_path: str = "engine/payd_objects.yaml",
):
    """
    Initialise the tool layer with paths to the DuckDB database and YAML files.
    Call once at application startup before any tool is used.
    Safe to call multiple times — reinitialises on each call.
    """
    global _conn, _db_path, _resolver, _grammar_path, _objects_path, _result_store

    _db_path      = db_path
    _grammar_path = grammar_path
    _objects_path = objects_path
    _result_store = {}

    if _conn is not None:
        try:
            _conn.close()
        except Exception:
            pass

    _conn     = duckdb.connect(_db_path)
    _resolver = ObjectResolver(grammar_path=_grammar_path, objects_path=_objects_path)

    logger.info(f"[tools] Initialised. DB: {_db_path}")


def _get_conn() -> duckdb.DuckDBPyConnection:
    global _conn
    if _conn is None:
        _conn = duckdb.connect(_db_path)
    return _conn


def _get_resolver() -> ObjectResolver:
    global _resolver
    if _resolver is None:
        _resolver = ObjectResolver(
            grammar_path=_grammar_path,
            objects_path=_objects_path,
        )
    return _resolver


def _make_result_id(object_name: str) -> str:
    ts    = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    short = uuid.uuid4().hex[:6]
    return f"result_{object_name.lower()}_{ts}_{short}"


def _store_result(
    result_id: str,
    object_name: str,
    spec: Dict,
    df: pd.DataFrame,
) -> None:
    """
    Write DataFrame to a DuckDB temp view and register the handle.
    The view name is the result_id with hyphens removed (SQL-safe).
    """
    conn      = _get_conn()
    view_name = result_id.replace("-", "_")

    # Register the DataFrame as a DuckDB relation, then create a temp view.
    # This keeps the data inside DuckDB — no serialisation to disk.
    conn.register(f"_df_{view_name}", df)
    conn.execute(f"CREATE OR REPLACE TEMP VIEW {view_name} AS SELECT * FROM _df_{view_name}")

    _result_store[result_id] = {
        "view_name":   view_name,
        "object_name": object_name,
        "spec":        spec,
        "row_count":   len(df),
        "columns":     list(df.columns),
        "created_at":  datetime.utcnow().isoformat(),
    }
    logger.info(f"[tools] Stored result '{result_id}' — {len(df):,} rows, view: {view_name}")


def _require_result(result_id: str) -> Dict:
    """Retrieve a stored result entry or raise a clear error."""
    if result_id not in _result_store:
        raise KeyError(
            f"Result '{result_id}' not found. "
            f"Available: {list(_result_store.keys())}"
        )
    return _result_store[result_id]


def _df_stats(df: pd.DataFrame) -> Dict[str, Any]:
    """
    Compute summary statistics for all numeric columns in a DataFrame.
    Returns min, max, median, mean, and non-null count per column.
    """
    stats = {}
    for col in df.select_dtypes(include="number").columns:
        s = df[col].dropna()
        if len(s) == 0:
            continue
        stats[col] = {
            "min":    round(float(s.min()), 6),
            "max":    round(float(s.max()), 6),
            "median": round(float(s.median()), 6),
            "mean":   round(float(s.mean()), 6),
            "n":      int(s.count()),
        }
    return stats


def _df_preview(df: pd.DataFrame, n: int = 10) -> List[Dict]:
    """Return the first n rows as a list of dicts, with NaN replaced by None."""
    return df.head(n).where(pd.notnull(df.head(n)), other=None).to_dict(orient="records")


# ── Tool 1 — describe_schema ──────────────────────────────────────────────────

def describe_schema() -> Dict[str, Any]:
    """
    Returns all available objects, their grain, measures, and signals.
    The planning layer calls this first on every session to build its map
    of what questions are answerable and with what data.

    Returns
    -------
    dict with keys:
        objects: list of object descriptors
        primitive_types: list of available intelligence primitives
    """
    resolver = _get_resolver()
    all_specs = resolver.resolve_all()

    objects = []
    for name, spec in all_specs.items():
        objects.append({
            "name":        name,
            "description": spec["description"].strip(),
            "concept":     spec["concept"],
            "grain":       spec["grain"],
            "base_filter": spec["base_filter"],
            "measures": [
                {
                    "name":        m["name"],
                    "source":      m["source"],
                    "aggregation": m["aggregation"],
                    "filter":      m.get("filter"),
                }
                for m in spec["measures"]
            ],
            "signals": [
                {
                    "name":      s["name"],
                    "primitive": s["primitive"],
                    "pass_type": s["pass_type"],
                }
                for s in spec["signals"]
            ],
            "output_columns":   spec["output_columns"],
            "has_reference_cohort": spec["reference_cohort"] is not None,
            "sort":             spec.get("sort"),
        })

    # Expose available primitives from the grammar
    grammar    = resolver.grammar
    primitives = [
        {
            "name":        p["name"],
            "description": p.get("description", ""),
            "pass_type":   p["pass_type"],
        }
        for p in grammar.get("intelligence_primitives", [])
    ]

    logger.info(f"[describe_schema] Returned {len(objects)} objects.")
    return {
        "objects":         objects,
        "primitive_types": primitives,
    }


# ── Tool 2 — query_object ─────────────────────────────────────────────────────

def query_object(
    object_name: str,
    filters: Optional[Dict[str, Any]] = None,
    measures: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Runs the full resolver + compute pipeline for a named object.
    Writes the result to a DuckDB temp view and returns a handle.

    The full DataFrame never enters the context window — only preview
    rows (≤10) and summary statistics are returned.

    Parameters
    ----------
    object_name : str
        Name of the object to compute (e.g. 'LeakyCorridors').
    filters : dict, optional
        Additional WHERE conditions to append to the object's base_filter.
        Format: {"corridor": "EU→NG"} or {"user_day": "<= 14"}.
        These are appended with AND — they do not replace the base_filter.
    measures : list of str, optional
        Subset of output_columns to include in the preview and stats.
        Does not affect the underlying computation — all columns are stored.

    Returns
    -------
    dict with keys:
        result_id:  handle for subsequent tool calls
        object:     object name
        row_count:  total rows in result
        columns:    all column names in result
        preview:    first 10 rows as list of dicts
        stats:      per-column numeric statistics
    """
    resolver  = _get_resolver()
    spec      = resolver.resolve(object_name)

    # Append any additional filters to the base_filter
    if filters:
            where_extra, having_extra = _build_filter_clause(filters)
            if where_extra or having_extra:
                spec = dict(spec)
                if where_extra:
                    spec["base_filter"] = f"{spec['base_filter']} AND {where_extra}"
                    logger.info(f"[query_object] Appended WHERE filter: {where_extra}")
                if having_extra:
                    existing_having = list(spec.get("having") or [])
                    existing_having.append(having_extra)
                    spec["having"] = existing_having
                    logger.info(f"[query_object] Appended HAVING filter: {having_extra}")

    conn      = _get_conn()
    df        = compute(conn, spec)
    result_id = _make_result_id(object_name)

    _store_result(result_id, object_name, spec, df)

    # If caller requested a column subset, apply only to preview/stats
    if measures:
        available = [c for c in measures if c in df.columns]
        preview_df = df[available]
    else:
        preview_df = df

    return {
        "result_id":  result_id,
        "object":     object_name,
        "row_count":  len(df),
        "columns":    list(df.columns),
        "preview":    _df_preview(preview_df),
        "stats":      _df_stats(preview_df),
    }


def _build_filter_clause(filters: Dict[str, Any]) -> tuple:
    """
    Convert a filters dict into WHERE and HAVING clause fragments.

    Raw column filters (fields that exist directly in analytical_events)
    go into WHERE. Aggregate alias filters (fields that are computed
    in the SELECT like margin_usd, margin_decay_velocity) go into HAVING.

    Returns (where_fragment, having_fragment) — either may be empty string.
    """
    # These are computed aliases in the SELECT — cannot go in WHERE
    aggregate_aliases = {
        "volume_usd", "margin_usd", "tx_count", "margin_decay_velocity",
        "total_tx_count", "total_volume_usd", "weeks_with_activity",
        "activity_velocity", "growth_velocity", "regularity_score",
        "volume_early", "volume_late", "tx_count_30d",
        "reference_regularity_score",
    }

    where_parts  = []
    having_parts = []

    for field, value in filters.items():
        if isinstance(value, str) and value.strip()[0] in ("<", ">", "!"):
            expr = f"{field} {value.strip()}"
        elif isinstance(value, str):
            expr = f"{field} = '{value}'"
        elif isinstance(value, (int, float)):
            expr = f"{field} = {value}"
        else:
            logger.warning(f"[tools] Unsupported filter value type for '{field}': {type(value)}")
            continue

        if field in aggregate_aliases:
            having_parts.append(expr)
        else:
            where_parts.append(expr)

    return " AND ".join(where_parts), " AND ".join(having_parts)


# ── Tool 3 — compute_metric ───────────────────────────────────────────────────

def compute_metric(
    result_id: str,
    metric_name: str,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Runs a metric computation directly against the stored temp view in DuckDB.
    Data never leaves DuckDB — the metric is computed as a SQL expression
    over the temp view and only aggregate statistics are returned.

    Supported metric_name values:
        'median'        — median of a column. params: {column}
        'percentile'    — percentile of a column. params: {column, pct}
        'above_cohort'  — rows where column > threshold. params: {column, threshold}
        'correlation'   — Pearson corr between two columns. params: {x, y}
        'top_n'         — top N rows by column. params: {column, n, order}

    Parameters
    ----------
    result_id : str
        Handle returned by query_object.
    metric_name : str
        Name of the metric to compute.
    params : dict, optional
        Parameters for the metric computation.

    Returns
    -------
    dict with keys:
        result_id:    same handle (chainable)
        metric_name:  what was computed
        result:       the scalar or row result
        sql:          the SQL that was executed (for auditability)
    """
    entry     = _require_result(result_id)
    view_name = entry["view_name"]
    conn      = _get_conn()
    params    = params or {}

    sql, result = _run_metric_sql(conn, view_name, metric_name, params)

    logger.info(f"[compute_metric] '{metric_name}' on '{result_id}' → {result}")
    return {
        "result_id":   result_id,
        "metric_name": metric_name,
        "result":      result,
        "sql":         sql,
    }


def _run_metric_sql(
    conn: duckdb.DuckDBPyConnection,
    view_name: str,
    metric_name: str,
    params: Dict,
) -> tuple:
    """Execute a metric SQL expression against a temp view. Returns (sql, result)."""

    if metric_name == "median":
        col = params["column"]
        sql = f"SELECT MEDIAN({col}) AS result FROM {view_name}"
        val = conn.execute(sql).df().iloc[0, 0]
        return sql, round(float(val), 6) if val is not None else None

    if metric_name == "percentile":
        col = params["column"]
        pct = float(params.get("pct", 50)) / 100.0
        sql = f"SELECT QUANTILE_CONT({col}, {pct}) AS result FROM {view_name}"
        val = conn.execute(sql).df().iloc[0, 0]
        return sql, round(float(val), 6) if val is not None else None

    if metric_name == "above_cohort":
        col       = params["column"]
        threshold = params["threshold"]
        sql = (
            f"SELECT COUNT(*) AS above, COUNT(*) * 100.0 / SUM(COUNT(*)) OVER () AS pct "
            f"FROM {view_name} WHERE {col} > {threshold}"
        )
        df  = conn.execute(sql).df()
        return sql, {"count": int(df.iloc[0, 0]), "pct": round(float(df.iloc[0, 1]), 2)}

    if metric_name == "correlation":
        x   = params["x"]
        y   = params["y"]
        sql = f"SELECT CORR({x}, {y}) AS result FROM {view_name}"
        val = conn.execute(sql).df().iloc[0, 0]
        return sql, round(float(val), 6) if val is not None else None

    if metric_name == "top_n":
        col   = params["column"]
        n     = int(params.get("n", 10))
        order = params.get("order", "desc").upper()
        sql   = f"SELECT * FROM {view_name} ORDER BY {col} {order} NULLS LAST LIMIT {n}"
        df    = conn.execute(sql).df()
        return sql, df.where(pd.notnull(df), other=None).to_dict(orient="records")

    if metric_name == "share_of_total":
            col = params["column"]
            n   = int(params.get("n", 10))
            sql = f"""
                SELECT ROUND(
                    SUM(top_vol) / NULLIF(SUM(total_vol), 0) * 100, 2
                ) AS pct
                FROM (
                    SELECT {col} AS top_vol,
                        SUM({col}) OVER () AS total_vol,
                        ROW_NUMBER() OVER (ORDER BY {col} DESC NULLS LAST) AS rn
                    FROM {view_name}
                    WHERE {col} IS NOT NULL
                ) WHERE rn <= {n}
            """
            val = conn.execute(sql).df().iloc[0, 0]
            return sql, round(float(val), 2) if val is not None else None

    if metric_name == "share_of_total":
        col = params["column"]
        n   = int(params.get("n", 10))
        sql = f"""
            SELECT ROUND(
                SUM(top_vol) / NULLIF(SUM(total_vol), 0) * 100, 2
            ) AS pct
            FROM (
                SELECT {col} AS top_vol,
                       SUM({col}) OVER () AS total_vol,
                       ROW_NUMBER() OVER (ORDER BY {col} DESC NULLS LAST) AS rn
                FROM {view_name}
                WHERE {col} IS NOT NULL
            ) WHERE rn <= {n}
        """
        val = conn.execute(sql).df().iloc[0, 0]
        return sql, round(float(val), 2) if val is not None else None

    raise ValueError(
        f"[compute_metric] Unknown metric_name '{metric_name}'. "
        f"Supported: median, percentile, above_cohort, correlation, top_n, share_of_total."
    )


# ── Tool 4 — signal_check ─────────────────────────────────────────────────────

def signal_check(
    object_name: str,
    signal_name: str,
    threshold: float,
    direction: str = "below",
    min_support: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Evaluates whether a signal condition is met in the data.
    Runs query_object internally, filters in DuckDB, and returns only
    the entities that cross the threshold — never the full dataset.

    Parameters
    ----------
    object_name : str
        Object to run (e.g. 'AtRiskClient').
    signal_name : str
        Signal column to evaluate (e.g. 'activity_velocity').
    threshold : float
        The threshold value to test against.
    direction : str
        'below' → signal < threshold (default, catches declines)
        'above' → signal > threshold (catches growth or high scores)
    min_support : int, optional
        Minimum row count required to trust the signal.
        E.g. for AtRiskClient, min_support=3 means only clients with
        at least 3 weeks of data are considered.
        Maps to a secondary filter on a support column if available.

    Returns
    -------
    dict with keys:
        result_id:      handle to the full underlying result
        object:         object name
        signal:         signal name
        threshold:      the threshold used
        direction:      'below' or 'above'
        entity_count:   how many entities crossed the threshold
        total_count:    total entities in the object result
        entities:       the crossing entities as list of dicts (≤50 rows)
        magnitude_stats: min/max/median of the signal among crossing entities
    """
    # Run the full object computation
    query_result = query_object(object_name)
    result_id    = query_result["result_id"]
    entry        = _require_result(result_id)
    view_name    = entry["view_name"]
    conn         = _get_conn()
    spec         = entry["spec"]

    # Validate signal exists in output columns
    if signal_name not in query_result["columns"]:
        raise ValueError(
            f"[signal_check] Signal '{signal_name}' not in object '{object_name}' output. "
            f"Available: {query_result['columns']}"
        )

    # Build the threshold filter
    op = "<" if direction == "below" else ">"
    where_clause = f"{signal_name} {op} {threshold} AND {signal_name} IS NOT NULL"

    # Optional support filter — look for a weeks_with_activity or tx_count column
    if min_support is not None:
        support_col = _find_support_column(query_result["columns"])
        if support_col:
            where_clause += f" AND {support_col} >= {min_support}"
            logger.info(f"[signal_check] Support filter: {support_col} >= {min_support}")

    order = "ASC" if direction == "below" else "DESC"
    sql   = (
        f"SELECT * FROM {view_name} "
        f"WHERE {where_clause} "
        f"ORDER BY {signal_name} {order} NULLS LAST "
        f"LIMIT 50"
    )

    count_sql = f"SELECT COUNT(*) FROM {view_name} WHERE {where_clause}"

    entity_df    = conn.execute(sql).df()
    entity_count = conn.execute(count_sql).df().iloc[0, 0]
    total_count  = query_result["row_count"]

    # Magnitude stats on the signal column among crossing entities
    mag_stats = {}
    if len(entity_df) > 0 and signal_name in entity_df.columns:
        s = entity_df[signal_name].dropna()
        mag_stats = {
            "min":    round(float(s.min()), 6),
            "max":    round(float(s.max()), 6),
            "median": round(float(s.median()), 6),
        }

    logger.info(
        f"[signal_check] '{signal_name}' {op} {threshold} → "
        f"{entity_count}/{total_count} entities."
    )

    return {
        "result_id":      result_id,
        "object":         object_name,
        "signal":         signal_name,
        "threshold":      threshold,
        "direction":      direction,
        "entity_count":   int(entity_count),
        "total_count":    total_count,
        "entities":       entity_df.where(pd.notnull(entity_df), other=None).to_dict(orient="records"),
        "magnitude_stats": mag_stats,
    }


def _find_support_column(columns: List[str]) -> Optional[str]:
    """
    Heuristic: find a column that represents observation count,
    used as a support filter in signal_check.
    """
    candidates = ["weeks_with_activity", "tx_count_30d", "total_tx_count", "tx_count"]
    for c in candidates:
        if c in columns:
            return c
    return None


# ── Tool 5 — build_chart ──────────────────────────────────────────────────────

def build_chart(
    result_id: str,
    chart_type: str,
    x: str,
    y: str,
    color: Optional[str] = None,
    title: Optional[str] = None,
    limit: int = 500,
) -> Dict[str, Any]:
    """
    Pulls the minimal required columns from the stored temp view and
    builds a Vega-Lite spec. Never called before compute_metric.
    Data extraction is bounded to limit rows (default 500).

    Parameters
    ----------
    result_id : str
        Handle returned by query_object or signal_check.
    chart_type : str
        One of: 'bar', 'scatter', 'line', 'point'.
    x : str
        Column name for the x-axis.
    y : str
        Column name for the y-axis.
    color : str, optional
        Column name for color encoding.
    title : str, optional
        Chart title. Defaults to '{y} by {x}'.
    limit : int
        Maximum rows to extract from the view. Default 500.

    Returns
    -------
    dict with keys:
        result_id:  same handle
        vega_lite:  the Vega-Lite spec as a dict
        row_count:  how many rows were used in the chart
    """
    entry     = _require_result(result_id)
    view_name = entry["view_name"]
    conn      = _get_conn()

    # Pull only the columns needed for the chart
    cols_needed = [c for c in [x, y, color] if c is not None]
    cols_sql    = ", ".join(cols_needed)

    # Order by y descending for bar charts so the chart is pre-sorted
    order_clause = f"ORDER BY {y} DESC NULLS LAST" if chart_type == "bar" else ""
    sql = (
        f"SELECT {cols_sql} FROM {view_name} "
        f"WHERE {x} IS NOT NULL AND {y} IS NOT NULL "
        f"{order_clause} "
        f"LIMIT {limit}"
    )

    df = conn.execute(sql).df()

    if len(df) == 0:
        logger.warning(f"[build_chart] No rows returned for chart on '{result_id}'.")
        return {"result_id": result_id, "vega_lite": None, "row_count": 0}

    chart_title = title or f"{y} by {x}"
    vega_spec   = _build_vega_spec(df, chart_type, x, y, color, chart_title)

    logger.info(f"[build_chart] Built '{chart_type}' chart — {len(df)} rows.")
    return {
        "result_id":  result_id,
        "vega_lite":  vega_spec,
        "row_count":  len(df),
    }


def _build_vega_spec(
    df: pd.DataFrame,
    chart_type: str,
    x: str,
    y: str,
    color: Optional[str],
    title: str,
) -> Dict:
    """Build a Vega-Lite spec dict from a DataFrame and chart parameters."""

    # Infer Vega-Lite types
    def vl_type(col: str) -> str:
        if col not in df.columns:
            return "nominal"
        dtype = df[col].dtype
        if pd.api.types.is_numeric_dtype(dtype):
            return "quantitative"
        return "nominal"

    mark_map = {
        "bar":     {"type": "bar"},
        "scatter": {"type": "point", "filled": True},
        "line":    {"type": "line"},
        "point":   {"type": "point", "filled": True},
    }
    mark = mark_map.get(chart_type, {"type": "point"})

    encoding = {
        "x": {"field": x, "type": vl_type(x), "axis": {"labelAngle": -45}},
        "y": {"field": y, "type": vl_type(y)},
    }
    if color:
        encoding["color"] = {"field": color, "type": vl_type(color)}

    # For bar charts with nominal x, sort by y descending
    if chart_type == "bar" and vl_type(x) == "nominal":
        encoding["x"]["sort"] = "-y"

    return {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "title":   title,
        "width":   600,
        "height":  400,
        "data":    {"values": df.where(pd.notnull(df), other=None).to_dict(orient="records")},
        "mark":    mark,
        "encoding": encoding,
    }


# ── Session management ────────────────────────────────────────────────────────

def clear_results() -> Dict[str, Any]:
    """
    Drop all stored result handles and their associated temp views.
    Call at the end of a planning session to free memory.
    """
    global _result_store
    conn    = _get_conn()
    dropped = []

    for result_id, entry in _result_store.items():
        view_name = entry["view_name"]
        try:
            conn.execute(f"DROP VIEW IF EXISTS {view_name}")
            dropped.append(result_id)
        except Exception as e:
            logger.warning(f"[tools] Could not drop view '{view_name}': {e}")

    _result_store = {}
    logger.info(f"[tools] Cleared {len(dropped)} result(s).")
    return {"cleared": len(dropped), "result_ids": dropped}


def list_results() -> Dict[str, Any]:
    """
    Return metadata for all currently stored results.
    Useful for debugging the planning layer's session state.
    """
    return {
        "count": len(_result_store),
        "results": [
            {
                "result_id":   rid,
                "object":      entry["object_name"],
                "row_count":   entry["row_count"],
                "columns":     entry["columns"],
                "created_at":  entry["created_at"],
            }
            for rid, entry in _result_store.items()
        ],
    }
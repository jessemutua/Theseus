# engine/tools.py
# Theseus Layer 5 — Tool Layer
#
# CHANGES FROM v0.1.0:
#   ToolSession.__init__ now takes primitives_path and concepts_path instead
#   of grammar_path. ObjectResolver is instantiated with the split signature.
#   describe_schema() reads from self._resolver.primitives dict directly
#   instead of self._resolver.grammar — grammar attribute no longer exists.
#   Module-level initialise() updated to accept primitives_path + concepts_path.
#   grammar_path retained as a deprecated no-op kwarg to avoid hard crashes
#   from any caller not yet updated.

import logging
import uuid
import duckdb
import pandas as pd
from datetime import datetime
from typing import Dict, Any, List, Optional

from engine.objects import ObjectResolver
from engine.compute import compute

logger = logging.getLogger(__name__)


class ToolSession:

    def __init__(
        self,
        db_path:         str = "data/analytical/analytical_events.duckdb",
        primitives_path: str = "engine/grammar/primitives.yaml",
        concepts_path:   str = "engine/grammar/concepts.yaml",
        objects_path:    str = "data/config/client/payd/objects.yaml",
    ):
        self.db_path         = db_path
        self.primitives_path = primitives_path
        self.concepts_path   = concepts_path
        self.objects_path    = objects_path
        self._conn           = duckdb.connect(db_path)
        self._resolver       = ObjectResolver(
            primitives_path=primitives_path,
            concepts_path=concepts_path,
            objects_path=objects_path,
        )
        self._result_store: Dict[str, Dict] = {}
        logger.info(f"[ToolSession] Initialised. DB: {db_path}")

    def close(self):
        self.clear_results()
        try:
            self._conn.close()
        except Exception:
            pass

    # ── Internal helpers ───────────────────────────────────────────────────────

    def _make_result_id(self, object_name: str) -> str:
        ts    = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        short = uuid.uuid4().hex[:6]
        return f"result_{object_name.lower()}_{ts}_{short}"

    def _store_result(
        self,
        result_id:   str,
        object_name: str,
        spec:        Dict,
        df:          pd.DataFrame,
    ) -> None:
        view_name = result_id.replace("-", "_")
        self._conn.register(f"_df_{view_name}", df)
        self._conn.execute(
            f"CREATE OR REPLACE TEMP VIEW {view_name} AS SELECT * FROM _df_{view_name}"
        )

        sort         = spec.get("sort")
        primary_metric = sort["field"] if sort else None

        self._result_store[result_id] = {
            "view_name":      view_name,
            "object_name":    object_name,
            "spec":           spec,
            "row_count":      len(df),
            "columns":        list(df.columns),
            "primary_metric": primary_metric,
            "preview":        self._df_preview(df, n=3),
            "created_at":     datetime.utcnow().isoformat(),
        }
        logger.info(f"[tools] Stored '{result_id}' — {len(df):,} rows.")

    def _require_result(self, result_id: str) -> Dict:
        if result_id not in self._result_store:
            raise KeyError(
                f"Result '{result_id}' not found. "
                f"Available: {list(self._result_store)}"
            )
        return self._result_store[result_id]

    def _view_stats(self, view_name: str, columns: List[str]) -> Dict[str, Any]:
        """Compute summary statistics in DuckDB. Non-numeric columns skipped silently."""
        stats = {}
        for col in columns:
            try:
                sql = f"""
                    SELECT
                        MIN({col})    AS min,
                        MAX({col})    AS max,
                        MEDIAN({col}) AS median,
                        AVG({col})    AS mean,
                        COUNT({col})  AS n
                    FROM {view_name}
                    WHERE {col} IS NOT NULL
                """
                row = self._conn.execute(sql).df().iloc[0]
                if row["n"] == 0:
                    continue
                stats[col] = {
                    "min":    round(float(row["min"]),    6),
                    "max":    round(float(row["max"]),    6),
                    "median": round(float(row["median"]), 6),
                    "mean":   round(float(row["mean"]),   6),
                    "n":      int(row["n"]),
                }
            except Exception:
                continue
        return stats

    @staticmethod
    def _df_preview(df: pd.DataFrame, n: int = 10) -> List[Dict]:
        return df.head(n).where(pd.notnull(df.head(n)), other=None).to_dict(orient="records")

    @staticmethod
    def _build_filter_clause(filters: Dict[str, Any], spec: Dict) -> tuple:
        computed_cols = (
            {m["name"] for m in spec.get("measures", [])}
            | {s["name"] for s in spec.get("signals",  [])}
        )

        where_parts  = []
        having_parts = []

        for field, value in filters.items():
            if value is None:
                logger.warning(f"[tools] Skipping filter '{field}' — value is None")
                continue

            if isinstance(value, str) and value.strip()[0] in ("<", ">", "!"):
                expr = f"{field} {value.strip()}"
            elif isinstance(value, str):
                expr = f"{field} = '{value}'"
            elif isinstance(value, (int, float)):
                expr = f"{field} = {value}"
            else:
                logger.warning(
                    f"[tools] Unsupported filter value type for '{field}': {type(value)}"
                )
                continue

            if field in computed_cols:
                having_parts.append(expr)
            else:
                where_parts.append(expr)

        return " AND ".join(where_parts), " AND ".join(having_parts)

    @staticmethod
    def _find_support_column(columns: List[str]) -> Optional[str]:
        candidates = ["weeks_with_activity", "tx_count_30d", "total_tx_count", "tx_count"]
        return next((c for c in candidates if c in columns), None)

    @staticmethod
    def _coerce_str(val: Any, label: str) -> Optional[str]:
        if val is None:
            return None
        if isinstance(val, list):
            if not val:
                return None
            logger.warning(f"[tools] {label} received list {val} — using first element.")
            return str(val[0])
        return str(val)

    # ── Tool 1 — describe_schema ───────────────────────────────────────────────

    def describe_schema(self) -> Dict[str, Any]:
        all_specs = self._resolver.resolve_all()
        objects   = []

        for name, spec in all_specs.items():
            objects.append({
                "name":                 name,
                "description":          spec["description"].strip(),
                "concept":              spec["concept"],
                "grain":                spec["grain"],
                "base_filter":          spec["base_filter"],
                "measures":             [
                    {
                        "name":        m["name"],
                        "source":      m["source"],
                        "aggregation": m["aggregation"],
                        "filter":      m.get("filter"),
                    }
                    for m in spec["measures"]
                ],
                "signals":              [
                    {
                        "name":      s["name"],
                        "primitive": s["primitive"],
                        "pass_type": s["pass_type"],
                    }
                    for s in spec["signals"]
                ],
                "output_columns":       spec["output_columns"],
                "has_reference_cohort": spec["reference_cohort"] is not None,
                "sort":                 spec.get("sort"),
            })

        # Read primitives from the resolver's indexed dict — no .grammar attribute.
        primitives = [
            {
                "name":        name,
                "description": p.get("description", ""),
                "pass_type":   p["pass_type"],
            }
            for name, p in self._resolver.primitives.items()
        ]

        logger.info(f"[describe_schema] Returned {len(objects)} objects.")
        return {"objects": objects, "primitive_types": primitives}

    # ── Tool 2 — query_object ──────────────────────────────────────────────────

    def query_object(
        self,
        object_name: str,
        filters:     Optional[Dict[str, Any]] = None,
        measures:    Optional[List[str]]      = None,
    ) -> Dict[str, Any]:
        spec = self._resolver.resolve(object_name)

        if filters:
            where_extra, having_extra = self._build_filter_clause(filters, spec)
            if where_extra or having_extra:
                spec = dict(spec)
                if where_extra:
                    spec["base_filter"] = f"{spec['base_filter']} AND {where_extra}"
                    logger.info(f"[query_object] WHERE: {where_extra}")
                if having_extra:
                    existing = list(spec.get("having") or [])
                    existing.append(having_extra)
                    spec["having"] = existing
                    logger.info(f"[query_object] HAVING: {having_extra}")

        df        = compute(self._conn, spec)
        result_id = self._make_result_id(object_name)
        self._store_result(result_id, object_name, spec, df)

        view_name  = self._result_store[result_id]["view_name"]
        preview_df = (
            df[[c for c in measures if c in df.columns]]
            if measures else df
        )

        return {
            "result_id": result_id,
            "object":    object_name,
            "row_count": len(df),
            "columns":   list(df.columns),
            "preview":   self._df_preview(preview_df),
            "stats":     self._view_stats(view_name, list(df.columns)),
        }

    # ── Tool 3 — compute_metric ────────────────────────────────────────────────

    def compute_metric(
        self,
        result_id:   str,
        metric_name: str,
        params:      Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        entry     = self._require_result(result_id)
        view_name = entry["view_name"]
        params    = params or {}

        logger.info(f"[compute_metric] metric={metric_name} params={params}")
        sql, result = self._run_metric_sql(view_name, metric_name, params)
        logger.info(f"[compute_metric] '{metric_name}' → {result}")

        return {
            "result_id":   result_id,
            "metric_name": metric_name,
            "result":      result,
            "sql":         sql,
        }

    def _run_metric_sql(
        self,
        view_name:   str,
        metric_name: str,
        params:      Dict,
    ) -> tuple:
        conn = self._conn

        def _col() -> str:
            for key in ("columns", "column", "col", "field", "measure", "metric"):
                val = params.get(key)
                if val:
                    if isinstance(val, list):
                        return str(val[0])
                    return str(val)
            raise KeyError(
                f"[compute_metric] '{metric_name}' requires a column param. Got: {params}"
            )

        if metric_name == "sum":
            raw = (
                params.get("columns")
                or params.get("column")
                or params.get("col")
                or params.get("field")
            )
            if raw is None:
                raise KeyError(f"[compute_metric] 'sum' requires column/columns param. Got: {params}")
            cols = raw if isinstance(raw, list) else [raw]
            results = {}
            for col in cols:
                col = str(col)
                sql = f"SELECT SUM({col}) AS result FROM {view_name}"
                val = conn.execute(sql).df().iloc[0, 0]
                results[col] = round(float(val), 6) if val is not None else None
            if len(results) == 1:
                only = next(iter(results.values()))
                return f"SELECT SUM({cols[0]}) AS result FROM {view_name}", only
            return f"-- multi-column sum: {cols}", results

        if metric_name == "median":
            col = _col()
            sql = f"SELECT MEDIAN({col}) AS result FROM {view_name}"
            val = conn.execute(sql).df().iloc[0, 0]
            return sql, round(float(val), 6) if val is not None else None

        if metric_name == "percentile":
            col = _col()
            pct = float(params.get("pct", 50)) / 100.0
            sql = f"SELECT QUANTILE_CONT({col}, {pct}) AS result FROM {view_name}"
            val = conn.execute(sql).df().iloc[0, 0]
            return sql, round(float(val), 6) if val is not None else None

        if metric_name == "above_cohort":
            col       = _col()
            threshold = params["threshold"]
            sql = (
                f"SELECT COUNT(*) AS above, "
                f"COUNT(*) * 100.0 / SUM(COUNT(*)) OVER () AS pct "
                f"FROM {view_name} WHERE {col} > {threshold}"
            )
            df  = conn.execute(sql).df()
            return sql, {
                "count": int(df.iloc[0, 0]),
                "pct":   round(float(df.iloc[0, 1]), 2),
            }

        if metric_name == "correlation":
            x = params.get("x") or params.get("column_x") or params.get("column") or params.get("col")
            y = params.get("y") or params.get("column_y")
            if not x or not y:
                raise ValueError(
                    f"[compute_metric] 'correlation' requires x and y. Got: {params}"
                )
            sql = f"SELECT CORR({x}, {y}) AS result FROM {view_name}"
            val = conn.execute(sql).df().iloc[0, 0]
            return sql, round(float(val), 6) if val is not None else None

        if metric_name == "top_n":
            col   = _col()
            n     = int(params.get("n", 10))
            order = params.get("order", "desc").upper()
            sql   = (
                f"SELECT * FROM {view_name} "
                f"ORDER BY {col} {order} NULLS LAST LIMIT {n}"
            )
            df = conn.execute(sql).df()
            return sql, df.where(pd.notnull(df), other=None).to_dict(orient="records")

        if metric_name == "share_of_total":
            col = _col()
            n   = int(params.get("n", 10))
            sql = f"""
                SELECT ROUND(
                    SUM(top_vol) / NULLIF(SUM(total_vol), 0) * 100, 2
                ) AS pct
                FROM (
                    SELECT
                        {col} AS top_vol,
                        SUM({col}) OVER () AS total_vol,
                        ROW_NUMBER() OVER (ORDER BY {col} DESC NULLS LAST) AS rn
                    FROM {view_name}
                    WHERE {col} IS NOT NULL
                ) WHERE rn <= {n}
            """
            val = conn.execute(sql).df().iloc[0, 0]
            return sql, round(float(val), 2) if val is not None else None

        raise ValueError(
            f"[compute_metric] Unknown metric '{metric_name}'. "
            f"Supported: sum, median, percentile, above_cohort, correlation, top_n, share_of_total."
        )

    # ── Tool 4 — signal_check ──────────────────────────────────────────────────

    def signal_check(
        self,
        object_name: str,
        signal_name: str,
        threshold:   float,
        direction:   str           = "below",
        min_support: Optional[int] = None,
    ) -> Dict[str, Any]:
        query_result = self.query_object(object_name)
        result_id    = query_result["result_id"]
        entry        = self._require_result(result_id)
        view_name    = entry["view_name"]

        if signal_name not in query_result["columns"]:
            raise ValueError(
                f"[signal_check] '{signal_name}' not in '{object_name}' output. "
                f"Available: {query_result['columns']}"
            )

        op           = "<" if direction == "below" else ">"
        where_clause = f"{signal_name} {op} {threshold} AND {signal_name} IS NOT NULL"

        if min_support is not None:
            support_col = self._find_support_column(query_result["columns"])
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

        entity_df    = self._conn.execute(sql).df()
        entity_count = self._conn.execute(count_sql).df().iloc[0, 0]

        mag_stats = {}
        if len(entity_df) > 0 and signal_name in entity_df.columns:
            s = entity_df[signal_name]
            mag_stats = {
                "min":    round(float(s.min()),    6),
                "max":    round(float(s.max()),    6),
                "median": round(float(s.median()), 6),
            }

        logger.info(
            f"[signal_check] '{signal_name}' {op} {threshold} → "
            f"{entity_count}/{query_result['row_count']} entities."
        )

        return {
            "result_id":       result_id,
            "object":          object_name,
            "signal":          signal_name,
            "threshold":       threshold,
            "direction":       direction,
            "entity_count":    int(entity_count),
            "total_count":     query_result["row_count"],
            "entities":        entity_df.where(
                                   pd.notnull(entity_df), other=None
                               ).to_dict(orient="records"),
            "magnitude_stats": mag_stats,
        }

    # ── Tool 5 — build_chart ───────────────────────────────────────────────────

    def build_chart(
        self,
        result_id:  str,
        chart_type: str,
        x:          Any,
        y:          Any,
        color:      Any           = None,
        title:      Optional[str] = None,
        limit:      int           = 500,
    ) -> Dict[str, Any]:
        entry     = self._require_result(result_id)
        view_name = entry["view_name"]

        x     = self._coerce_str(x, "x")
        y     = self._coerce_str(y, "y")
        color = self._coerce_str(color, "color")

        if not x or not y:
            logger.warning(f"[build_chart] Missing x or y — skipping chart.")
            return {"result_id": result_id, "vega_lite": None, "row_count": 0}

        cols_needed  = [c for c in [x, y, color] if isinstance(c, str) and c]
        cols_sql     = ", ".join(cols_needed)
        order_clause = f"ORDER BY {y} DESC NULLS LAST" if chart_type == "bar" else ""

        sql = (
            f"SELECT {cols_sql} FROM {view_name} "
            f"WHERE {x} IS NOT NULL AND {y} IS NOT NULL "
            f"{order_clause} "
            f"LIMIT {limit}"
        )

        df = self._conn.execute(sql).df()

        if len(df) == 0:
            logger.warning(f"[build_chart] No rows for chart on '{result_id}'.")
            return {"result_id": result_id, "vega_lite": None, "row_count": 0}

        chart_title = title or f"{y} by {x}"
        vega_spec   = self._build_vega_spec(df, chart_type, x, y, color, chart_title)

        logger.info(f"[build_chart] '{chart_type}' chart — {len(df)} rows.")
        return {
            "result_id":  result_id,
            "vega_lite":  vega_spec,
            "row_count":  len(df),
        }

    @staticmethod
    def _build_vega_spec(
        df:         pd.DataFrame,
        chart_type: str,
        x:          str,
        y:          str,
        color:      Optional[str],
        title:      str,
    ) -> Dict:
        def vl_type(col: str) -> str:
            if col not in df.columns:
                return "nominal"
            return "quantitative" if pd.api.types.is_numeric_dtype(df[col].dtype) else "nominal"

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
        if chart_type == "bar" and vl_type(x) == "nominal":
            encoding["x"]["sort"] = "-y"

        return {
            "$schema":  "https://vega.github.io/schema/vega-lite/v5.json",
            "title":    title,
            "width":    600,
            "height":   400,
            "data":     {"values": df.where(pd.notnull(df), other=None).to_dict(orient="records")},
            "mark":     mark,
            "encoding": encoding,
        }

    # ── Session management ─────────────────────────────────────────────────────

    def clear_results(self) -> Dict[str, Any]:
        dropped = []
        for result_id, entry in list(self._result_store.items()):
            try:
                self._conn.execute(f"DROP VIEW IF EXISTS {entry['view_name']}")
                dropped.append(result_id)
                del self._result_store[result_id]
            except Exception as e:
                logger.warning(f"[tools] Could not drop view '{entry['view_name']}': {e}")
        logger.info(f"[tools] Cleared {len(dropped)} result(s).")
        return {"cleared": len(dropped), "result_ids": dropped}

    def list_results(self) -> Dict[str, Any]:
        return {
            "count": len(self._result_store),
            "results": [
                {
                    "result_id":      rid,
                    "object":         entry["object_name"],
                    "row_count":      entry["row_count"],
                    "columns":        entry["columns"],
                    "primary_metric": entry.get("primary_metric"),
                    "preview":        entry.get("preview", []),
                    "created_at":     entry["created_at"],
                }
                for rid, entry in self._result_store.items()
            ],
        }


# ── Backward-compatible module-level API ──────────────────────────────────────

_default_session: Optional[ToolSession] = None


def initialise(
    db_path:         str = "data/analytical/analytical_events.duckdb",
    primitives_path: str = "engine/grammar/primitives.yaml",
    concepts_path:   str = "engine/grammar/concepts.yaml",
    objects_path:    str = "data/config/client/payd/objects.yaml",
    # Deprecated — accepted but ignored so any caller not yet updated
    # does not hard-crash. Remove once all callers are updated.
    grammar_path:    Optional[str] = None,
):
    if grammar_path is not None:
        logger.warning(
            "[tools] initialise() received deprecated 'grammar_path' argument — ignored. "
            "Pass primitives_path and concepts_path instead."
        )
    global _default_session
    _default_session = ToolSession(
        db_path=db_path,
        primitives_path=primitives_path,
        concepts_path=concepts_path,
        objects_path=objects_path,
    )


def _session() -> ToolSession:
    if _default_session is None:
        raise RuntimeError(
            "[tools] Not initialised. Call tools.initialise() at startup."
        )
    return _default_session


def describe_schema()                                                                              -> Dict: return _session().describe_schema()
def query_object(object_name, filters=None, measures=None)                                        -> Dict: return _session().query_object(object_name, filters, measures)
def compute_metric(result_id, metric_name, params=None)                                           -> Dict: return _session().compute_metric(result_id, metric_name, params)
def signal_check(object_name, signal_name, threshold, direction="below", min_support=None)        -> Dict: return _session().signal_check(object_name, signal_name, threshold, direction, min_support)
def build_chart(result_id, chart_type, x, y, color=None, title=None, limit=500)                  -> Dict: return _session().build_chart(result_id, chart_type, x, y, color, title, limit)
def clear_results()                                                                                -> Dict: return _session().clear_results()
def list_results()                                                                                 -> Dict: return _session().list_results()
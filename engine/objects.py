# engine/objects.py
# Theseus Layer 3 — Object Validator and Resolver
#
# Sole responsibility: validate client object definitions against the domain
# grammar and return a resolved spec the computation layer can execute.
# No SQL. No DuckDB. No execution.

import yaml
import logging
from typing import Dict, List, Any

logger = logging.getLogger(__name__)


class GrammarViolation(Exception):
    """Raised when a client object definition violates the domain grammar."""
    pass


class ObjectResolver:

    def __init__(self, grammar_path: str, objects_path: str):
        self.grammar    = self._load_yaml(grammar_path)
        self.objects    = self._load_yaml(objects_path)

        # Index for O(1) lookup
        self.primitives: Dict[str, Dict] = {
            p["name"]: p
            for p in self.grammar.get("intelligence_primitives", [])
        }
        self.concepts: Dict[str, Dict] = self.grammar.get("concepts", {})
        self.global_checks: Dict       = self.grammar.get("global_quality_checks", {})

    # ── YAML loading ──────────────────────────────────────────────────────────

    @staticmethod
    def _load_yaml(path: str) -> Dict:
        with open(path, "r") as f:
            return yaml.safe_load(f)

    # ── Grammar enforcement ───────────────────────────────────────────────────

    def _assert_concept_exists(self, concept: str, object_name: str):
        if concept not in self.concepts:
            raise GrammarViolation(
                f"[{object_name}] Concept '{concept}' not defined in grammar. "
                f"Available: {list(self.concepts.keys())}"
            )

    def _assert_measure_valid(
        self, measure_name: str, concept: str, object_name: str
    ) -> Dict:
        """Returns the grammar measure definition if valid."""
        concept_def = self.concepts[concept]
        grammar_measures = {
            m["name"]: m for m in concept_def.get("measures", [])
        }
        if measure_name not in grammar_measures:
            raise GrammarViolation(
                f"[{object_name}] Measure '{measure_name}' not defined for "
                f"concept '{concept}'. "
                f"Available: {list(grammar_measures.keys())}"
            )
        return grammar_measures[measure_name]

    def _assert_aggregation_valid(
        self,
        aggregation: str,
        measure_name: str,
        grammar_measure: Dict,
        object_name: str,
    ):
        allowed = grammar_measure.get("allowed_aggregations", [])
        if aggregation.lower() not in [a.lower() for a in allowed]:
            raise GrammarViolation(
                f"[{object_name}] Aggregation '{aggregation}' not permitted "
                f"on measure '{measure_name}'. Allowed: {allowed}"
            )

    def _assert_primitive_valid(
        self,
        primitive_name: str,
        input_field: str,
        concept: str,
        object_name: str,
    ) -> Dict:
        """Returns the grammar primitive definition if valid."""
        # Primitive must exist in grammar
        if primitive_name not in self.primitives:
            raise GrammarViolation(
                f"[{object_name}] Primitive '{primitive_name}' not defined in "
                f"grammar. Available: {list(self.primitives.keys())}"
            )

        # Primitive must be allowed on the input measure for this concept
        concept_def      = self.concepts[concept]
        grammar_measures = {
            m["name"]: m for m in concept_def.get("measures", [])
        }

        # input_field may reference a computed measure (e.g. tx_count) —
        # in that case it won't be in grammar_measures and we skip the
        # allowed_intelligence check (two-pass primitives are self-referential)
        primitive_def = self.primitives[primitive_name]
        if primitive_def.get("pass_type") != "two_pass":
            if input_field in grammar_measures:
                allowed_intelligence = grammar_measures[input_field].get(
                    "allowed_intelligence", []
                )
                if primitive_name not in allowed_intelligence:
                    raise GrammarViolation(
                        f"[{object_name}] Primitive '{primitive_name}' not "
                        f"permitted on measure '{input_field}' for concept "
                        f"'{concept}'. Allowed: {allowed_intelligence}"
                    )

        return primitive_def

    # ── Resolution ────────────────────────────────────────────────────────────

    def _resolve_object(self, object_name: str) -> Dict:
        """
        Validate a single object definition against the grammar and return
        a fully resolved spec.

        The resolved spec contains everything the computation layer needs:
        - confirmed grain and group_by fields
        - resolved measures with validated aggregations
        - resolved intelligence signals with primitive metadata
        - pass_type flag so compute knows single vs two-pass
        - validation rules
        - global quality checks that apply to this object
        """
        obj     = self.objects[object_name]
        concept = obj["concept"]
        grain   = obj["grain"]

        # 1. Concept must exist
        self._assert_concept_exists(concept, object_name)

        # 2. Resolve GROUP BY fields
        dimensions = obj.get("dimensions", [])
        seen       = {grain}
        group_by   = [grain]
        for d in dimensions:
            if d not in seen:
                seen.add(d)
                group_by.append(d)

        # 3. Validate and resolve measures
        resolved_measures = []
        for m in obj.get("measures", []):
            grammar_measure = self._assert_measure_valid(
                m["source"], concept, object_name
            )
            self._assert_aggregation_valid(
                m["aggregation"], m["source"], grammar_measure, object_name
            )
            resolved_measures.append({
                "name":        m["name"],
                "source":      m["source"],
                "aggregation": m["aggregation"].upper(),
                "filter":      m.get("filter"),
            })

        # 4. Validate and resolve intelligence signals
        resolved_signals = []
        needs_two_pass   = False

        for s in obj.get("intelligence_signals", []):
            primitive_def = self._assert_primitive_valid(
                s["primitive"], s.get("input", ""), concept, object_name
            )
            pass_type = primitive_def.get("pass_type", "single")
            if pass_type == "two_pass":
                needs_two_pass = True

            resolved_signals.append({
                "name":             s["name"],
                "primitive":        s["primitive"],
                "input":            s.get("input", ""),
                "pass_type":        pass_type,
                "current_window":   s.get("current_window"),
                "previous_window":  s.get("previous_window"),
                "window":           s.get("window"),
                "amount_field":     s.get("amount_field"),
            })

        # 5. Collect applicable global quality checks
        applicable_checks = {}
        concept_def  = self.concepts[concept]
        all_fields   = (
            [grain]
            + [m["source"] for m in obj.get("measures", [])]
        )
        for check_name, check_def in self.global_checks.items():
            applies_to = check_def.get("applies_to", [])
            if any(f in applies_to for f in all_fields):
                applicable_checks[check_name] = check_def

        return {
            "name":             object_name,
            "description":      obj.get("description", ""),
            "concept":          concept,
            "grain":            grain,
            "group_by":         group_by,
            "measures":         resolved_measures,
            "signals":          resolved_signals,
            "needs_two_pass":   needs_two_pass,
            "output_columns":   obj.get("output_columns", []),
            "validation":       obj.get("validation", []),
            "quality_checks":   applicable_checks,
        }

    # ── Public interface ──────────────────────────────────────────────────────

    def resolve(self, object_name: str) -> Dict:
        """
        Validate and resolve a single named object.
        Returns the resolved spec. Raises GrammarViolation if invalid.
        """
        if object_name not in self.objects:
            raise KeyError(
                f"Object '{object_name}' not found. "
                f"Available: {list(self.objects.keys())}"
            )
        spec = self._resolve_object(object_name)
        logger.info(f"[{object_name}] Resolved successfully.")
        return spec

    def resolve_all(self) -> Dict[str, Dict]:
        """
        Validate and resolve all objects in the client objects file.
        Returns dict of object_name -> resolved spec.
        Raises GrammarViolation on first invalid object.
        """
        resolved = {}
        for name in self.objects:
            resolved[name] = self.resolve(name)
        logger.info(f"All {len(resolved)} objects resolved successfully.")
        return resolved

    def list_objects(self) -> List[str]:
        return list(self.objects.keys())

    def describe_grammar(self) -> Dict:
        """
        Return a summary of the grammar for inspection or tool exposure.
        """
        return {
            "domain":     self.grammar.get("domain"),
            "concepts":   {
                name: {
                    "grain":    c["grain"],
                    "measures": [m["name"] for m in c.get("measures", [])],
                }
                for name, c in self.concepts.items()
            },
            "primitives": {
                name: {
                    "description": p["description"],
                    "pass_type":   p["pass_type"],
                }
                for name, p in self.primitives.items()
            },
        }


# ── Smoke test ─────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    parser = argparse.ArgumentParser(description="Theseus Object Resolver")
    parser.add_argument("--grammar", default="engine/fintech_analysis_definition.yaml")
    parser.add_argument("--objects", default="engine/payd_objects.yaml")
    parser.add_argument("--object",  dest="target", default=None)
    args = parser.parse_args()

    resolver = ObjectResolver(
        grammar_path=args.grammar,
        objects_path=args.objects,
    )

    targets = [args.target] if args.target else resolver.list_objects()

    for name in targets:
        spec = resolver.resolve(name)
        print(f"\n{'=' * 60}")
        print(f"  {spec['name']}  [{spec['concept']}]")
        print(f"{'=' * 60}")
        print(f"  grain:          {spec['grain']}")
        print(f"  group_by:       {spec['group_by']}")
        print(f"  needs_two_pass: {spec['needs_two_pass']}")
        print(f"  measures:       {[m['name'] for m in spec['measures']]}")
        print(f"  signals:        {[s['name'] for s in spec['signals']]}")
        print(f"  quality_checks: {list(spec['quality_checks'].keys())}")

# # engine/objects.py
# # Theseus Layer 3 — Business Object Engine

# import yaml
# import duckdb
# import pandas as pd
# import logging
# from typing import Dict, List, Tuple

# logger = logging.getLogger(__name__)


# # ── Field alias safety net ────────────────────────────────────────────────────
# # Last-resort normalisation. Correct references live in the YAMLs now.
# FIELD_ALIASES = {
#     "transaction_amount": "amount_usd",
#     "tx_id":              "transaction_id",
# }

# def _resolve_field(name: str) -> str:
#     return FIELD_ALIASES.get(name, name)


# # ── BusinessObjectsEngine ──────────────────────────────────────────────────────

# class BusinessObjectsEngine:

#     def __init__(self, grammar_path: str, objects_path: str):
#         self.grammar    = self._load_yaml(grammar_path)
#         self.objects    = self._load_yaml(objects_path)
#         self.primitives = {
#             p["name"]: p
#             for p in self.grammar.get("intelligence_primitives", [])
#         }

#     @staticmethod
#     def _load_yaml(path: str) -> Dict:
#         with open(path, "r") as f:
#             return yaml.safe_load(f)

#     # ── GROUP BY resolution ───────────────────────────────────────────────────

#     @staticmethod
#     def _resolve_group_by(obj: Dict) -> List[str]:
#         grain      = obj["grain"]
#         dimensions = obj.get("dimensions", [])
#         seen       = {grain}
#         result     = [grain]
#         for d in dimensions:
#             if d not in seen:
#                 seen.add(d)
#                 result.append(d)
#         return result

#     # ── WHERE clause resolution ───────────────────────────────────────────────

#     @staticmethod
#     def _resolve_where(obj: Dict) -> str:
#         """
#         Returns the WHERE clause body (no WHERE keyword).
#         Prefers base_filter when present, otherwise falls back to
#         'status = completed' for backward-compatibility with objects
#         that do not declare base_filter.
#         """
#         base = obj.get("base_filter")
#         if base:
#             return base
#         return "status = 'completed'"

#     # ── ORDER BY resolution ───────────────────────────────────────────────────

#     @staticmethod
#     def _resolve_order(obj: Dict):
#         """
#         Returns an ORDER BY clause body string, or None.
#         Reads the 'sort' key (field + order) preferred by payd_objects.yaml,
#         with a fallback to the legacy 'order' key used in single-pass objects.
#         """
#         sort = obj.get("sort")
#         if sort:
#             field     = sort["field"]
#             direction = sort.get("order", "asc").upper()
#             return f"{field} {direction}"
#         order = obj.get("order")
#         if order:
#             grain = obj["grain"]
#             return f"{grain} {order.upper()}"
#         return None

#     # ── Measure SQL ───────────────────────────────────────────────────────────

#     @staticmethod
#     def _build_measures_sql(obj: Dict) -> List[str]:
#         """
#         Builds SELECT fragments for all measures in the object.

#         Respects render_as when present (used for COUNT(DISTINCT col)).
#         Falls back to aggregation + source construction otherwise.
#         Normalises COUNT_DISTINCT -> COUNT(DISTINCT col) as a safety net
#         even when render_as is absent, per grammar sql_note.
#         """
#         parts = []
#         for m in obj.get("measures", []):
#             source = _resolve_field(m["source"])
#             agg    = m["aggregation"].upper()
#             name   = m["name"]
#             f      = m.get("filter")

#             # render_as takes priority — exact SQL fragment from the YAML.
#             if m.get("render_as"):
#                 clause = m["render_as"]
#             elif agg == "COUNT_DISTINCT":
#                 # DuckDB has no COUNT_DISTINCT() scalar. Grammar sql_note.
#                 clause = f"COUNT(DISTINCT {source})"
#             elif f:
#                 clause = f"{agg}(CASE WHEN {f} THEN {source} END)"
#             else:
#                 clause = f"{agg}({source})"

#             parts.append(f"{clause} AS {name}")
#         return parts

#     # ── Primitive stitching ───────────────────────────────────────────────────

#     def _stitch_intelligence(self, signal: Dict, grain: str) -> str:
#         name      = signal["name"]
#         primitive = signal["primitive"]
#         field     = _resolve_field(signal.get("input", "amount_usd"))

#         # ── trajectory_velocity ───────────────────────────────────────────────
#         if primitive == "trajectory_velocity":
#             current  = signal["current_window"]
#             previous = signal["previous_window"]
#             return (
#                     f"COALESCE("
#                     f"SUM(CASE WHEN {current} THEN {field} ELSE 0 END) / "
#                     f"NULLIF(SUM(CASE WHEN {previous} THEN {field} ELSE 0 END), 0), "
#                     f"0.0) "
#                     f"AS {name}"
#                 )

#         # ── regularity_index ─────────────────────────────────────────────────
#         if primitive == "regularity_index":
#             # window may be None when computing over a reference cohort whose
#             # filter already scopes the population — omit the CASE WHEN guard
#             # so the cohort filter, not user_day <= 30, defines the window.
#             w = signal.get("window")
#             if w:
#                 count_expr  = f"COUNT(CASE WHEN {w} THEN 1 END)"
#                 stddev_expr = f"STDDEV(CASE WHEN {w} THEN {field} END)"
#                 avg_expr    = f"AVG(CASE WHEN {w} THEN {field} END)"
#             else:
#                 count_expr  = f"COUNT({field})"
#                 stddev_expr = f"STDDEV({field})"
#                 avg_expr    = f"AVG({field})"
#             return (
#                 f"CASE "
#                 f"WHEN {count_expr} < 2 THEN 0.0 "
#                 f"ELSE 1.0 / (1.0 + ("
#                 f"{stddev_expr} / "
#                 f"NULLIF({avg_expr}, 0)"
#                 f")) END AS {name}"
#             )

#         # ── decay_signal ──────────────────────────────────────────────────────
#         if primitive == "decay_signal":
#             amount = _resolve_field(signal.get("amount_field", "amount_usd"))
#             # Use the object's own WHERE so the cutoff anchor is drawn from
#             # the same population as the main query, not a hardcoded filter.
#             # _obj_where is stamped onto the signal dict before stitching.
#             obj_where = signal.get("_obj_where", "status = 'completed'")
#             cutoff = (
#                 f"(SELECT CAST(MAX(transaction_date) AS DATE) - INTERVAL '8 weeks' "
#                 f"FROM analytical_events WHERE {obj_where})"
#             )
#             return (
#                 f"AVG(CASE WHEN CAST(transaction_date AS DATE) >= {cutoff} "
#                 f"THEN {field} / NULLIF({amount}, 0) END) - "
#                 f"AVG(CASE WHEN CAST(transaction_date AS DATE) < {cutoff} "
#                 f"THEN {field} / NULLIF({amount}, 0) END) "
#                 f"AS {name}"
#             )

#         # ── trend_score ───────────────────────────────────────────────────────
#         # Reached only from the outer query of the two-pass CTE.
#         # pass2_corr_input names the CTE column to feed into CORR —
#         # never the raw source field.
#         if primitive == "trend_score":
#             corr_input = signal.get("pass2_corr_input", field)
#             return (
#                 f"CORR(_row_seq, {corr_input}) OVER (PARTITION BY {grain}) AS {name}"
#             )

#         raise ValueError(f"Unknown primitive '{primitive}' on signal '{name}'.")

#     # ── SQL assembly ──────────────────────────────────────────────────────────

#     def _needs_two_pass(self, obj: Dict) -> bool:
#         """True if any intelligence signal references a two-pass primitive."""
#         two_pass = {
#             name for name, p in self.primitives.items()
#             if p.get("pass_type") == "two_pass"
#         }
#         for signal in obj.get("intelligence_signals", []):
#             if signal["primitive"] in two_pass:
#                 return True
#         return False

#     def _build_sql_single_pass(self, obj: Dict) -> str:
#         """Flat SELECT … GROUP BY for objects with no two-pass primitives."""
#         group_by  = self._resolve_group_by(obj)
#         select    = list(group_by)
#         select   += self._build_measures_sql(obj)

#         grain = obj["grain"]
#         where = self._resolve_where(obj)

#         for signal in obj.get("intelligence_signals", []):
#             # Stamp the object's WHERE onto the signal so primitives like
#             # decay_signal can use it for their internal subqueries.
#             signal["_obj_where"] = where
#             select.append(self._stitch_intelligence(signal, grain))

#         sql = (
#             f"SELECT\n    {',\n    '.join(select)}\n"
#             f"FROM analytical_events\n"
#             f"WHERE {where}\n"
#             f"GROUP BY {', '.join(group_by)}"
#         )

#         having_clauses = obj.get("having", [])
#         if having_clauses:
#             sql += f"\nHAVING {' AND '.join(having_clauses)}"

#         order = self._resolve_order(obj)
#         if order:
#             sql += f"\nORDER BY {order}"

#         return sql

#     def _build_sql_two_pass(self, obj: Dict) -> str:
#         """
#         CTE pattern for objects that require trend_score.

#         Pass 1 (CTE 'weekly'): aggregate to grain + week_start.
#           - Produces the per-week measure column that CORR will consume,
#             aliased to pass2_corr_input (e.g. weekly_tx_count).
#           - Also produces windowed totals (total_tx_count, total_volume_usd,
#             weeks_with_activity) so the outer query can expose them without
#             re-aggregating.
#           - Adds _row_seq via ROW_NUMBER() for the CORR sequence.

#         Pass 2 (outer query): references CTE columns only.
#           - Selects grain + summary columns + intelligence signals.
#           - QUALIFY deduplicates to one row per grain — the window CORR
#             repeats the same score on every week row, so we keep only the
#             first week row per client.
#           - Does NOT re-select raw measure names to avoid duplicating the
#             windowed summary columns already in the CTE.
#         """
#         grain = obj["grain"]
#         where = self._resolve_where(obj)

#         # Pass 1 group-by is always grain + week_start for trend_score.
#         cte_group_by = [grain, "week_start"]

#         # ── CTE select ────────────────────────────────────────────────────────
#         cte_select = list(cte_group_by)

#         # Per-week measure column consumed by CORR in pass 2.
#         # Name and aggregation come from the trend_score signal definition.
#         for signal in obj.get("intelligence_signals", []):
#             if signal["primitive"] == "trend_score":
#                 corr_col  = signal.get("pass2_corr_input", "weekly_tx_count")
#                 raw_field = _resolve_field(signal.get("input", "transaction_id"))
#                 agg       = signal.get("aggregation_for_pass1", "count").upper()
#                 cte_select.append(f"{agg}({raw_field}) AS {corr_col}")
#                 break

#         # Windowed totals — carry full-client summaries into every CTE row
#         # so the outer query can project them without a second aggregation.
#         # These replace (not supplement) the plain measure aggregations.
#         cte_select.append(
#             f"SUM(COUNT(transaction_id)) OVER (PARTITION BY {grain}) AS total_tx_count"
#         )
#         cte_select.append(
#             f"SUM(SUM(amount_usd)) OVER (PARTITION BY {grain}) AS total_volume_usd"
#         )
#         # COUNT(DISTINCT col) — DuckDB has no COUNT_DISTINCT() scalar.
#         cte_select.append(
#             f"COUNT(DISTINCT week_start) OVER (PARTITION BY {grain}) AS weeks_with_activity"
#         )

#         # Row sequence for CORR.
#         cte_select.append(
#             f"ROW_NUMBER() OVER (PARTITION BY {grain} ORDER BY week_start) AS _row_seq"
#         )

#         cte = (
#             f"WITH weekly AS (\n"
#             f"    SELECT\n        {',\n        '.join(cte_select)}\n"
#             f"    FROM analytical_events\n"
#             f"    WHERE {where}\n"
#             f"    GROUP BY {', '.join(cte_group_by)}\n"
#             f")"
#         )

#         # ── Outer select ──────────────────────────────────────────────────────
#         # Project grain + windowed summary columns + intelligence signals.
#         # Raw measure names are intentionally omitted — already covered above.
#         outer_select = [grain, "total_tx_count", "total_volume_usd", "weeks_with_activity"]

#         for signal in obj.get("intelligence_signals", []):
#             outer_select.append(self._stitch_intelligence(signal, grain))

#         # FIX: QUALIFY to one row per grain.
#         # CORR(...) OVER (...) is a window function — it repeats the same
#         # score on every week row for a given client. Without QUALIFY the
#         # output has one row per client-week, not one row per client.
#         outer = (
#             f"SELECT\n    {',\n    '.join(outer_select)}\n"
#             f"FROM weekly\n"
#             f"QUALIFY ROW_NUMBER() OVER (PARTITION BY {grain} ORDER BY week_start) = 1"
#         )

#         order = self._resolve_order(obj)
#         if order:
#             outer += f"\nORDER BY {order}"

#         return f"{cte}\n{outer}"

#     def _build_sql(self, object_name: str) -> str:
#         obj = self.objects[object_name]
#         if self._needs_two_pass(obj):
#             return self._build_sql_two_pass(obj)
#         return self._build_sql_single_pass(obj)

#     # ── Validation ────────────────────────────────────────────────────────────

#     def _validate_output(
#         self, df: pd.DataFrame, obj: Dict, object_name: str
#     ) -> Tuple[bool, List[str]]:
#         passed   = True
#         failures = []

#         for rule in obj.get("validation", []):
#             field = rule["field"]
#             check = rule["rule"].strip().lower()

#             if field not in df.columns:
#                 failures.append(f"[{object_name}] '{field}' not in output columns.")
#                 passed = False
#                 continue

#             col = df[field]

#             if check == "is not null":
#                 n = col.isna().sum()
#                 if n > 0:
#                     failures.append(f"[{object_name}] '{field}': {n} null values.")
#                     passed = False

#             elif check.startswith("between"):
#                 parts = check.split()
#                 if len(parts) == 4:
#                     _, lo, _, hi = parts
#                     lo, hi = float(lo), float(hi)
#                     bad = col.dropna()
#                     bad = bad[(bad < lo) | (bad > hi)]
#                     if len(bad):
#                         failures.append(
#                             f"[{object_name}] '{field}': {len(bad)} rows outside "
#                             f"[{lo}, {hi}]. Min={col.min():.4f} Max={col.max():.4f}."
#                         )
#                         passed = False

#             elif check.startswith(">="):
#                 threshold = float(check.split()[1])
#                 bad = col.dropna()[col.dropna() < threshold]
#                 if len(bad):
#                     failures.append(
#                         f"[{object_name}] '{field}': {len(bad)} rows not >= {threshold}."
#                     )
#                     passed = False

#             elif check.startswith(">"):
#                 threshold = float(check.split()[1])
#                 bad = col.dropna()[col.dropna() <= threshold]
#                 if len(bad):
#                     failures.append(
#                         f"[{object_name}] '{field}': {len(bad)} rows not > {threshold}."
#                     )
#                     passed = False

#         return passed, failures

#     # ── Public interface ──────────────────────────────────────────────────────

#     def compute(
#         self,
#         conn: duckdb.DuckDBPyConnection,
#         object_name: str,
#         validate: bool = True,
#     ) -> pd.DataFrame:
#         if object_name not in self.objects:
#             raise KeyError(
#                 f"'{object_name}' not found. "
#                 f"Available: {list(self.objects.keys())}"
#             )

#         obj = self.objects[object_name]
#         sql = self._build_sql(object_name)

#         logger.info(f"[{object_name}] Executing...")
#         logger.debug(f"[{object_name}] SQL:\n{sql}")

#         try:
#             df = conn.execute(sql).df()
#         except Exception as e:
#             logger.error(f"[{object_name}] Failed:\n{sql}\n{e}")
#             raise

#         if len(df) == 0:
#             logger.warning(f"[{object_name}] 0 rows returned.")
#             return df

#         logger.info(f"[{object_name}] {len(df):,} rows.")

#         # ── Reference cohort benchmark ────────────────────────────────────────
#         # If the object declares a reference_cohort, compute the benchmark
#         # metric (median) over the cohort filter and broadcast it as a scalar
#         # column on every output row.
#         ref = obj.get("reference_cohort")
#         if ref:
#             metric     = ref["benchmark_metric"]
#             ref_filter = ref["filter"]
#             min_tx     = ref.get("min_tx_count", 1)
#             grain      = obj["grain"]

#             # Find the signal that produces the benchmark metric, then build
#             # a cohort-specific version of it:
#             #   - window is removed: the cohort filter already scopes the
#             #     population, so re-applying e.g. "user_day <= 30" would zero
#             #     out everyone in a "user_day > 90" cohort.
#             #   - _obj_where is set to ref_filter so any internal subqueries
#             #     (e.g. decay_signal cutoff) anchor to the cohort population.
#             for signal in obj.get("intelligence_signals", []):
#                 if signal["name"] == metric:
#                     cohort_signal = dict(signal)
#                     cohort_signal.pop("window", None)
#                     cohort_signal["_obj_where"] = ref_filter
#                     cohort_signal_sql = self._stitch_intelligence(cohort_signal, grain)

#                     ref_col    = f"reference_{metric}"
#                     cohort_sql = (
#                         f"SELECT MEDIAN({metric}) AS {ref_col} FROM (\n"
#                         f"    SELECT {grain}, {cohort_signal_sql}\n"
#                         f"    FROM analytical_events\n"
#                         f"    WHERE {ref_filter}\n"
#                         f"    GROUP BY {grain}\n"
#                         f"    HAVING COUNT(transaction_id) >= {min_tx}\n"
#                         f")"
#                     )
#                     logger.debug(f"[{object_name}] Reference cohort SQL:\n{cohort_sql}")
#                     try:
#                         ref_df  = conn.execute(cohort_sql).df()
#                         ref_val = ref_df[ref_col].iloc[0] if len(ref_df) > 0 else None
#                         df[ref_col] = ref_val
#                         if ref_val is not None:
#                             logger.info(
#                                 f"[{object_name}] Reference cohort benchmark "
#                                 f"'{ref_col}' = {ref_val:.6f}"
#                             )
#                         else:
#                             logger.warning(
#                                 f"[{object_name}] Reference cohort returned no rows — "
#                                 f"'{ref_col}' set to NULL."
#                             )
#                     except Exception as e:
#                         logger.warning(f"[{object_name}] Reference cohort failed: {e}")
#                     break

#         # Enforce output_columns ordering
#         output_cols = obj.get("output_columns", [])
#         if output_cols:
#             present = [c for c in output_cols if c in df.columns]
#             missing = [c for c in output_cols if c not in df.columns]
#             if missing:
#                 logger.warning(f"[{object_name}] Missing from output: {missing}")
#             df = df[present + [c for c in df.columns if c not in present]]

#         if validate:
#             ok, failures = self._validate_output(df, obj, object_name)
#             for msg in failures:
#                 logger.warning(msg)
#             if ok:
#                 logger.info(f"[{object_name}] All validation checks passed.")

#         return df

#     def compute_all(
#         self,
#         conn: duckdb.DuckDBPyConnection,
#         validate: bool = True,
#     ) -> Dict[str, pd.DataFrame]:
#         results = {}
#         for name in self.objects:
#             try:
#                 results[name] = self.compute(conn, name, validate=validate)
#             except Exception as e:
#                 logger.error(f"[{name}] Skipped due to error: {e}")
#         return results

#     def describe_object(self, object_name: str) -> str:
#         """Return assembled SQL without executing. Use with --show-sql."""
#         return self._build_sql(object_name)


# # ── POC execution ──────────────────────────────────────────────────────────────

# if __name__ == "__main__":
#     import argparse
#     logging.basicConfig(
#         level=logging.INFO,
#         format="%(asctime)s | %(levelname)-8s | %(message)s",
#         datefmt="%Y-%m-%d %H:%M:%S",
#     )

#     parser = argparse.ArgumentParser(description="Theseus Object Layer — POC")
#     parser.add_argument("--db-path",  default="data/theseus.duckdb")
#     parser.add_argument("--grammar",  default="engine/fintech_analysis_definition.yaml")
#     parser.add_argument("--objects",  default="engine/payd_objects.yaml")
#     parser.add_argument("--object",   dest="target", default=None)
#     parser.add_argument("--show-sql", action="store_true")
#     args = parser.parse_args()

#     conn   = duckdb.connect(args.db_path)
#     engine = BusinessObjectsEngine(
#         grammar_path=args.grammar,
#         objects_path=args.objects,
#     )

#     targets = [args.target] if args.target else list(engine.objects.keys())

#     for name in targets:
#         if args.show_sql:
#             print(f"\n{'-' * 60}\nSQL for {name}:\n{'-' * 60}")
#             print(engine.describe_object(name))

#         try:
#             df = engine.compute(conn, name)
#             print(f"\n{'=' * 60}\n  {name}  ({len(df):,} rows)\n{'=' * 60}")
#             print(df.to_string(index=False, max_rows=20))
#         except Exception as e:
#             print(f"Error computing {name}: {e}")

#     conn.close()
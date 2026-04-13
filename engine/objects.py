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
        - base_filter for the WHERE clause
        - having clauses (list of strings, or empty list)
        - sort block (dict with field + order, or None)
        - reference_cohort block (dict, or None)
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
                "render_as":   m.get("render_as"),   # exact SQL fragment when present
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
                # decay_signal: secondary field for denominator (e.g. amount_usd)
                "input_secondary":  s.get("input_secondary"),
                # trend_score two-pass config
                "aggregation_for_pass1": s.get("aggregation_for_pass1"),
                "pass1_group_by":        s.get("pass1_group_by"),
                "pass2_corr_input":      s.get("pass2_corr_input"),
                "pass2_partition_by":    s.get("pass2_partition_by"),
                "pass2_order_by":        s.get("pass2_order_by"),
            })

        # 5. Collect applicable global quality checks
        applicable_checks = {}
        all_fields   = (
            [grain]
            + [m["source"] for m in obj.get("measures", [])]
        )
        for check_name, check_def in self.global_checks.items():
            applies_to = check_def.get("applies_to", [])
            if any(f in applies_to for f in all_fields):
                applicable_checks[check_name] = check_def

        # 6. Resolve base_filter — required field, no fallback
        base_filter = obj.get("base_filter", "")

        # 7. Resolve having — list of clause strings, or empty list
        having = obj.get("having", [])

        # 8. Resolve sort — {field, order} dict or None
        sort = obj.get("sort")

        # 9. Resolve reference_cohort — full block or None
        reference_cohort = obj.get("reference_cohort")

        return {
            "name":             object_name,
            "description":      obj.get("description", ""),
            "concept":          concept,
            "grain":            grain,
            "group_by":         group_by,
            "base_filter":      base_filter,
            "measures":         resolved_measures,
            "signals":          resolved_signals,
            "needs_two_pass":   needs_two_pass,
            "having":           having,
            "sort":             sort,
            "reference_cohort": reference_cohort,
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
        print(f"  base_filter:    {spec['base_filter']}")
        print(f"  needs_two_pass: {spec['needs_two_pass']}")
        print(f"  measures:       {[m['name'] for m in spec['measures']]}")
        print(f"  signals:        {[s['name'] for s in spec['signals']]}")
        print(f"  having:         {spec['having']}")
        print(f"  sort:           {spec['sort']}")
        print(f"  reference_cohort: {'present' if spec['reference_cohort'] else 'None'}")
        print(f"  quality_checks: {list(spec['quality_checks'].keys())}")
# engine/planner.py
# Theseus Layer 6 — Planning Layer
#
# Three functions:
#   plan(question)        — LLM call. Returns a validated JSON execution plan.
#   execute(plan)         — Deterministic executor. Runs each step in the plan.
#   synthesise(...)       — LLM continuation. Generates finding from results.
#   answer(question)      — Plan + execute + synthesise in one call.

import re
import json
import logging
from black import lines
import yaml
from pathlib import Path
from typing import Dict, Any, List, Optional, Callable

from openai import OpenAI
import engine.tools as tools

logger = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────────────

MODEL             = "gpt-4o"
MAX_TOKENS        = 2048
SYNTHESIS_TOKENS  = 1024
CORE_PROMPT_PATH  = Path("engine/planner_core.txt")
CONTEXT_PATH      = Path("engine/payd_context.yaml")

SYNTHESIS_PROMPT = """
You have just executed an analytical plan. Below are the results.

Write a structured finding with exactly three parts:

FINDING
One to three sentences. The actual claim. Use specific numbers from the results.
Name the exact entities (corridor names, client IDs, user counts). No hedging.

EVIDENCE
Two to four bullet points. Each one cites a specific column value from the results
that supports the finding. Format: "• [entity]: [metric] = [value]"

RECOMMENDATION
One concrete action. Specific to the business context. Anchored to the finding.
Not generic advice.

Rules:
- Never say "the data shows" or "it appears". State the finding directly.
- Never invent numbers not present in the results.
- Never recommend investigating — recommend acting.
- When citing evidence for regularity_score, prefer users with tx_count_30d >= 5. Users with regularity_score = 1.0 and tx_count_30d < 3 have insufficient history — never cite them first.
- Always name the entity explicitly by its identifier field (corridor name, client ID, user ID). Never refer to an entity by its metric value alone — "EU→ZA" not "the corridor with volume $2.2M".
- In EVIDENCE, always start each bullet with the entity name, then the metric. Format: "• EU→ZA: margin_usd = $54,799, volume_usd = $2,259,477"
"""

# ── Tool dispatch map ─────────────────────────────────────────────────────────

TOOL_MAP: Dict[str, Callable] = {
    "query_object":   tools.query_object,
    "compute_metric": tools.compute_metric,
    "signal_check":   tools.signal_check,
    "build_chart":    tools.build_chart,
}

# ── Prompt assembly ───────────────────────────────────────────────────────────

def _load_core_prompt() -> str:
    return CORE_PROMPT_PATH.read_text(encoding="utf-8")


def _load_business_context() -> str:
    raw = yaml.safe_load(CONTEXT_PATH.read_text(encoding="utf-8"))

    lines = [
        f"Client: {raw['client']}",
        f"Description: {raw['description'].strip()}",
        f"Data coverage: {raw['data_coverage']}",
        "",
        "Terminology:",
    ]
    for term, definition in raw.get("terminology", {}).items():
        lines.append(f"  {term}: {definition.strip()}")

    if raw.get("domain_notes"):
        lines += ["", "Domain notes:", raw["domain_notes"].strip()]

    return "\n".join(lines)


def _build_schema_section() -> str:
    schema = tools.describe_schema()
    lines  = []

    for obj in schema["objects"]:
        lines.append(f"Object: {obj['name']}")
        lines.append(f"  Description: {obj['description'][:200]}")
        lines.append(f"  Grain: {obj['grain']}")
        lines.append(f"  Base filter: {obj['base_filter']}")
        lines.append(f"  Measures: {[m['name'] for m in obj['measures']]}")
        lines.append(f"  Signals: {[s['name'] for s in obj['signals']]}")
        lines.append(f"  Output columns: {obj['output_columns']}")
        if obj.get("sort"):
            lines.append(f"  Default sort: {obj['sort']['field']} {obj['sort']['order']}")
        if obj.get("has_reference_cohort"):
            lines.append(f"  Reference cohort: present")
        lines.append("")

    return "\n".join(lines)


def _build_system_prompt() -> str:
    core            = _load_core_prompt()
    schema_section  = _build_schema_section()
    context_section = _load_business_context()

    return (
        core
        .replace("{SCHEMA}", schema_section)
        .replace("{BUSINESS_CONTEXT}", context_section)
    )


# ── Planner ───────────────────────────────────────────────────────────────────

def plan(
    question: str,
    stream_callback: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """
    Translate a natural language question into a JSON execution plan.
    Streams the response token by token if stream_callback is provided.
    """
    system_prompt = _build_system_prompt()
    client        = OpenAI()

    logger.info(f"[planner] Planning: '{question}'")

    raw_chunks = []

    with client.chat.completions.create(
        model    = MODEL,
        max_tokens = MAX_TOKENS,
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user",   "content": question},
        ],
        stream = True,
    ) as stream:
        for chunk in stream:
            delta = chunk.choices[0].delta.content
            if delta:
                raw_chunks.append(delta)
                if stream_callback:
                    stream_callback(delta)

    raw       = "".join(raw_chunks).strip()
    plan_dict = _parse_and_validate(raw, question)

    logger.info(
        f"[planner] Plan ready — can_answer: {plan_dict['can_answer']}, "
        f"steps: {len(plan_dict['steps'])}"
    )
    return plan_dict


def _parse_and_validate(raw: str, question: str) -> Dict[str, Any]:
    cleaned = re.sub(r"^```[a-z]*\n?", "", raw, flags=re.MULTILINE)
    cleaned = re.sub(r"\n?```$", "", cleaned, flags=re.MULTILINE)
    cleaned = cleaned.strip()

    try:
        plan_dict = json.loads(cleaned)
    except json.JSONDecodeError as e:
        logger.error(f"[planner] JSON parse failed: {e}\nRaw:\n{raw}")
        return {
            "question":   question,
            "reasoning":  f"Planner returned invalid JSON: {e}",
            "can_answer": False,
            "steps":      [],
        }

    plan_dict.setdefault("question",   question)
    plan_dict.setdefault("reasoning",  "")
    plan_dict.setdefault("can_answer", False)
    plan_dict.setdefault("steps",      [])

    return plan_dict


# ── Executor ──────────────────────────────────────────────────────────────────

def execute(
    plan_dict: Dict[str, Any],
    stream_callback: Optional[Callable[[str, Any], None]] = None,
) -> List[Dict[str, Any]]:
    """
    Deterministically execute a validated plan dict.
    Substitutes {step_N_result_id} references between steps.
    """
    if not plan_dict.get("can_answer"):
        logger.info("[executor] Plan marked can_answer=False — nothing to execute.")
        return []

    steps   = plan_dict.get("steps", [])
    results = []

    for step in steps:
        step_n = step["step"]
        tool   = step["tool"]
        args   = _substitute_refs(step.get("args", {}), results)

        if tool not in TOOL_MAP:
            raise ValueError(f"Unknown tool '{tool}' in plan step {step_n}.")

        logger.info(f"[executor] Step {step_n}: {tool}({_safe_args_log(args)})")

        try:
            result = TOOL_MAP[tool](**args)
        except Exception as e:
            logger.error(f"[executor] Step {step_n} failed: {e}")
            raise

        entry = {"step": step_n, "tool": tool, "args": args, "result": result}
        results.append(entry)

        if stream_callback:
            stream_callback(step, result)

        logger.info(f"[executor] Step {step_n} complete.")

    return results


def _substitute_refs(args: Dict, results: List[Dict]) -> Dict:
    substituted = {}
    for key, value in args.items():
        if isinstance(value, str) and value.startswith("{step_") and value.endswith("_result_id}"):
            match = re.match(r"\{step_(\d+)_result_id\}", value)
            if match:
                n = int(match.group(1))
                if n < len(results):
                    actual_id = results[n]["result"].get("result_id")
                    if actual_id:
                        substituted[key] = actual_id
                        continue
                logger.warning(f"[executor] Could not resolve ref '{value}' — step {n} has no result_id.")
        substituted[key] = value
    return substituted


def _safe_args_log(args: Dict) -> str:
    parts = []
    for k, v in args.items():
        v_str = str(v)
        if len(v_str) > 60:
            v_str = v_str[:57] + "..."
        parts.append(f"{k}={v_str}")
    return ", ".join(parts)


# ── Synthesiser ───────────────────────────────────────────────────────────────

def synthesise(
    question: str,
    plan_dict: Dict[str, Any],
    execution_results: List[Dict[str, Any]],
    stream_callback: Optional[Callable[[str], None]] = None,
) -> str:
    """
    Generate a plain language finding from the execution results.

    Sends a continuation message in the same context as the plan —
    the model already has the schema, business context, and plan.
    Only the execution results are new. No system prompt re-read.
    """
    client          = OpenAI()
    results_summary = _summarise_results(execution_results)

    messages = [
        {
            "role":    "system",
            "content": _build_system_prompt(),
        },
        {
            "role":    "user",
            "content": question,
        },
        {
            "role":    "assistant",
            "content": json.dumps(plan_dict, indent=2),
        },
        {
            "role":    "user",
            "content": f"{SYNTHESIS_PROMPT}\n\nEXECUTION RESULTS:\n{results_summary}",
        },
    ]

    logger.info(f"[planner] Synthesising finding for: '{question}'")

    chunks = []
    with client.chat.completions.create(
        model      = MODEL,
        max_tokens = SYNTHESIS_TOKENS,
        messages   = messages,
        stream     = True,
    ) as stream:
        for chunk in stream:
            delta = chunk.choices[0].delta.content
            if delta:
                chunks.append(delta)
                if stream_callback:
                    stream_callback(delta)

    finding = "".join(chunks).strip()
    logger.info("[planner] Finding synthesised.")
    return finding


def _summarise_results(execution_results: List[Dict[str, Any]]) -> str:
    lines = []
    for entry in execution_results:
        step   = entry["step"]
        tool   = entry["tool"]
        result = entry["result"]

        lines.append(f"Step {step} — {tool}:")

        if tool == "build_chart":
            lines.append("  Chart spec produced (omitted for brevity).")
            continue

        if "row_count" in result:
            lines.append(f"  row_count: {result['row_count']}")

        if "preview" in result:
            lines.append("  preview (first 10 rows):")
            for row in result["preview"][:10]:
                lines.append(f"    {json.dumps(row)}")

        if "stats" in result:
            lines.append("  stats:")
            for col, stat in result["stats"].items():
                lines.append(f"    {col}: {json.dumps(stat)}")

        if "entities" in result:
            lines.append(f"  entity_count: {result.get('entity_count')}")
            lines.append("  entities (first 10):")
            for row in result["entities"][:10]:
                lines.append(f"    {json.dumps(row)}")

        if "magnitude_stats" in result:
            lines.append(f"  magnitude_stats: {json.dumps(result['magnitude_stats'])}")

        if "result" in result and tool == "compute_metric":
            lines.append(f"  metric result: {result['result']}")

        lines.append("")

    return "\n".join(lines)


# ── Convenience: plan + execute + synthesise in one call ──────────────────────

def answer(
    question: str,
    plan_stream_callback:    Optional[Callable[[str], None]] = None,
    step_stream_callback:    Optional[Callable[[Dict, Any], None]] = None,
    finding_stream_callback: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """
    Plan, execute, and synthesise in a single call.

    Returns dict with keys:
        question, reasoning, can_answer, steps, results, finding
    """
    plan_dict = plan(question, stream_callback=plan_stream_callback)

    if not plan_dict["can_answer"]:
        return {**plan_dict, "results": [], "finding": None}

    execution_results = execute(plan_dict, stream_callback=step_stream_callback)

    finding = synthesise(
        question          = question,
        plan_dict         = plan_dict,
        execution_results = execution_results,
        stream_callback   = finding_stream_callback,
    )

    return {
        **plan_dict,
        "results": execution_results,
        "finding": finding,
    }


# ── Entry point ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    parser = argparse.ArgumentParser(description="Theseus Planner — POC runner")
    parser.add_argument("--question",  required=True)
    parser.add_argument("--db-path",   default="data/theseus.duckdb")
    parser.add_argument("--grammar",   default="engine/fintech_analysis_definition.yaml")
    parser.add_argument("--objects",   default="engine/payd_objects.yaml")
    parser.add_argument("--context",   default="engine/payd_context.yaml")
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args()

    CONTEXT_PATH     = Path(args.context)
    CORE_PROMPT_PATH = Path("engine/planner_core.txt")

    tools.initialise(
        db_path      = args.db_path,
        grammar_path = args.grammar,
        objects_path = args.objects,
    )

    def _print_chunk(chunk):
        print(chunk, end="", flush=True)

    def _print_step(step, result):
        print(f"\n── Step {step['step']} complete: {step['tool']} ──")
        if "row_count" in result:
            print(f"   rows: {result['row_count']}")
        if "entity_count" in result:
            print(f"   entities: {result['entity_count']}")

    def _print_finding(chunk):
        print(chunk, end="", flush=True)

    print("\n── PLAN ─────────────────────────────────────────────────\n")

    if args.plan_only:
        plan(args.question, stream_callback=_print_chunk)
        print("\n")
    else:
        response = answer(
            question                = args.question,
            plan_stream_callback    = _print_chunk,
            step_stream_callback    = _print_step,
            finding_stream_callback = _print_finding,
        )
        print(f"\n\n── FINDING ──────────────────────────────────────────────\n")
        print(response["finding"])
        print(f"\n── DONE — {len(response['results'])} steps executed ──")
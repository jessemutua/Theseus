# engine/planner.py
# Theseus Layer 6 — Planning Layer
#
# CHANGES FROM v0.1.0:
#   __main__ runner updated to pass primitives_path and concepts_path to
#   tools.initialise() instead of grammar_path. No other changes — planner
#   redesign (intent classifier, intent metadata) is Phase 3.

import re
import json
import logging
import yaml
from pathlib import Path
from typing import Dict, Any, List, Optional, Callable

from openai import OpenAI
import engine.tools as tools

logger = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────────────

MODEL            = "gpt-4o"
MAX_TOKENS       = 2048
SYNTHESIS_TOKENS = 2048
CORE_PROMPT_PATH = Path("engine/planner_core.txt")

SYNTHESIS_PROMPT = """
You are the synthesis layer of Theseus. Your only job is to format
computed results into a structured intelligence card.

You receive:
- INTENT METADATA: what the question was asking, encoded by the planner
- EXECUTION RESULTS: the computed data from the analytical engine

You read the intent metadata directly. You do not infer anything from
the question text. You do not guess at formatting. The intent tells you
everything you need.

Respond with a single valid JSON object. No preamble. No markdown fences.

{
  "heading": "...",
  "subheading": "...",
  "evidence": [...],
  "opportunity": "...",
  "action": "...",
  "suggested_followups": ["...", "...", "..."]
}

═══════════════════════════════════
FIVE RULES — FOLLOW EXACTLY
═══════════════════════════════════

RULE 1 — HEADING
Uppercase. Derived from intent.entity and intent.filter_concept.
Format: "{ENTITY} — {FILTER_CONCEPT}" in uppercase.
If filter_concept is null, use intent.question_type instead.
Examples:
  entity=User, filter_concept=credit_readiness  → "CREDIT-READY USERS — LAST 30 DAYS"
  entity=Corridor, filter_concept=profitability  → "CORRIDOR PROFITABILITY ANALYSIS"
  entity=Client, filter_concept=churn_risk       → "B2B CLIENTS — CHURN RISK"
  entity=Corridor, filter_concept=null           → "CORRIDOR ANOMALY ANALYSIS"

RULE 2 — SUBHEADING
One line. States the population count and the primary signal value.
For benchmark/trend questions: "{count} {entity} above/below {threshold} ({threshold_value})"
For anomaly questions: "{count} {entity} with {filter_concept}"
For ranking questions: "Top {requested_n} {entity} by {primary_metric}"
For concentration questions: "Top {requested_n} {entity} account for {result}% of total {primary_metric}"
Use the exact numbers from the execution results — never round or estimate.

RULE 3 — EVIDENCE
Show the most informative rows from the execution results.
Always include intent.primary_metric as a column.
Always include the grain field (user_id, corridor, b2b_client_id).
Include 2-3 additional fields that are most relevant to the filter_concept.
Row count: exactly intent.requested_n rows if specified. Otherwise show 4 rows.
Never truncate below what was requested. Never show more than requested.
Shorten UUIDs to first 8 characters.
Format dollar amounts with $ prefix. Format ratios and scores as decimals, never as dollar amounts.
For benchmark questions: always include the primary_metric score and the reference value if present.
For trend questions: always include the primary_metric and weeks_with_activity.
For anomaly questions: always include primary_metric and the volume field.

RULE 4 — OPPORTUNITY
Two sentences maximum.
Sentence 1: Size the population using the entity count and a relevant aggregate.
Sentence 2: Size the dollar risk or opportunity using a sum or median from the results.
Use intent.question_type to choose framing:
  ranking      → "Top {n} {entity} hold {x}% of total {metric}."
  benchmark    → "{count} {entity} above/below benchmark. Combined {metric} totals ${sum}."
  trend        → "{count} {entity} in sustained decline. Combined volume at risk: ${sum}."
  concentration → "Top {n} {entity} account for {pct}% of total {metric}."
  anomaly      → "{count} {entity} confirmed. Combined {metric} impact: ${sum}."
Never put a dollar sign on a score, ratio, correlation, or velocity value.
Never invent numbers. If a sum is not in the results, use the median instead.

RULE 5 — ACTION
One sentence. Starts with a verb.
Names the single most extreme entity by intent.primary_metric.
States its exact primary_metric value.
Recommends one specific action with implied urgency.
Format: "{Verb} {entity_id} {specific action} — at {metric_value}, {reason}."
Examples:
  "Call client 358c840a this week — at -0.96 over 7 weeks, they are on a straight line to silence."
  "Reprice EU→NG immediately — losing $18,589 on 12,459 transactions is not a rounding error."
  "Flag user 4492d02f for credit review — regularity score 1.0 against a 0.42 benchmark."
Never say "investigate", "leverage", "enhance", "targeted", or "stakeholders".
Never recommend action on the entire population — name one entity specifically.

═══════════════════════════════════
FOLLOW-UPS
═══════════════════════════════════

Three questions. Each must be genuinely answerable by the engine.
One deepens the current finding.
One explores a related entity type.
One asks about a specific intervention.
Sound like a business person, not a data analyst.
No technical terms. No object names. No field names.
"""
# ── Tool dispatch map ─────────────────────────────────────────────────────────

TOOL_MAP: Dict[str, Callable] = {
    "query_object":   tools.query_object,
    "compute_metric": tools.compute_metric,
    "signal_check":   tools.signal_check,
    "build_chart":    tools.build_chart,
}

# ── Starter cache ─────────────────────────────────────────────────────────────

_starter_cache: Dict[str, list] = {}

# ── Prompt assembly ───────────────────────────────────────────────────────────

def _load_core_prompt() -> str:
    return CORE_PROMPT_PATH.read_text(encoding="utf-8")


def _load_business_context(context_path: Path) -> str:
    raw = yaml.safe_load(context_path.read_text(encoding="utf-8"))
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


def _build_schema_section(cached_schema: Optional[Dict] = None) -> str:
    schema = cached_schema if cached_schema is not None else tools.describe_schema()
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


def _build_available_results_section() -> str:
    results_info = tools.list_results()
    if not results_info.get("results"):
        return "No results stored yet. This is the first question."

    lines = []
    for r in results_info["results"]:
        lines.append(f"result_id: {r['result_id']}")
        lines.append(f"  object:      {r['object']}")
        lines.append(f"  row_count:   {r['row_count']}")
        lines.append(f"  columns:     {r['columns']}")
        if r.get("primary_metric"):
            lines.append(f"  sorted_by:   {r['primary_metric']}")
        if r.get("preview"):
            lines.append(f"  top_3_rows:  {json.dumps(r['preview'][:3])}")
        lines.append("")
    return "\n".join(lines)


def _build_system_prompt(
    cached_schema: Optional[Dict] = None,
    context_path:  Optional[Path] = None,
) -> str:
    core              = _load_core_prompt()
    schema_section    = _build_schema_section(cached_schema=cached_schema)
    context_section   = _load_business_context(context_path or Path("data/config/client/payd/context.yaml"))
    available_results = _build_available_results_section()

    return (
        core
        .replace("{SCHEMA}",            schema_section)
        .replace("{BUSINESS_CONTEXT}",  context_section)
        .replace("{AVAILABLE_RESULTS}", available_results)
    )


def _summarise_turn_for_history(turn: Dict) -> str:
    lines = []
    if turn.get("heading"):
        lines.append(f"Finding: {turn['heading']} — {turn.get('subheading', '')}"[:300])
    elif turn.get("finding"):
        lines.append(f"Finding: {turn['finding'][:300]}")
    if turn.get("intent"):
        lines.append(f"Intent: {turn['intent']}")
    if turn.get("result_ids"):
        ids = [r for r in turn["result_ids"] if r]
        if ids:
            lines.append(f"Available result handles: {', '.join(ids)}")
    if turn.get("reasoning"):
        lines.append(f"Plan reasoning: {turn['reasoning'][:200]}")
    return "\n".join(lines) if lines else "No results produced."


# ── Planner ───────────────────────────────────────────────────────────────────

def plan(
    question:        str,
    history:         Optional[List[Dict]]            = None,
    cached_schema:   Optional[Dict]                  = None,
    context_path:    Optional[Path]                  = None,
    stream_callback: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    system_prompt = _build_system_prompt(cached_schema=cached_schema, context_path=context_path)
    client        = OpenAI()

    logger.info(f"[planner] Planning: '{question}'")

    messages = [{"role": "system", "content": system_prompt}]

    for turn in (history or []):
        messages.append({"role": "user",      "content": turn["question"]})
        messages.append({"role": "assistant", "content": _summarise_turn_for_history(turn)})

    messages.append({"role": "user", "content": question})

    raw_chunks = []

    with client.chat.completions.create(
        model      = MODEL,
        max_tokens = MAX_TOKENS,
        messages   = messages,
        stream     = True,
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
    # Strip markdown fences
    cleaned = re.sub(r"^```[a-z]*\n?", "", raw, flags=re.MULTILINE)
    cleaned = re.sub(r"\n?```$", "", cleaned, flags=re.MULTILINE)
    cleaned = cleaned.strip()

    # If there's preamble text before the JSON, extract just the JSON block
    json_match = re.search(r'\{.*\}', cleaned, re.DOTALL)
    if json_match:
        cleaned = json_match.group(0).strip()

    try:
        plan_dict = json.loads(cleaned)
    except json.JSONDecodeError as e:
        logger.error(f"[planner] JSON parse failed: {e}\nRaw:\n{raw}")
        return {
            "question":   question,
            "intent":     None,
            "reasoning":  f"Planner returned invalid JSON: {e}",
            "can_answer": False,
            "steps":      [],
        }

    plan_dict.setdefault("question",   question)
    plan_dict.setdefault("intent",     None)
    plan_dict.setdefault("reasoning",  "")
    plan_dict.setdefault("can_answer", False)
    plan_dict.setdefault("steps",      [])

    if plan_dict["can_answer"] and plan_dict["intent"] is None:
        logger.warning("[planner] Plan has can_answer=True but no intent block.")

    return plan_dict


# ── Executor ──────────────────────────────────────────────────────────────────

def execute(
    plan_dict:       Dict[str, Any],
    stream_callback: Optional[Callable[[str, Any], None]] = None,
) -> List[Dict[str, Any]]:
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

def _extract_chart_spec(execution_results: List[Dict[str, Any]]) -> Optional[Dict]:
    for entry in execution_results:
        if entry["tool"] == "build_chart":
            return entry["result"].get("vega_lite")
    return None


def synthesise(
    question:          str,
    plan_dict:         Dict[str, Any],
    execution_results: List[Dict[str, Any]],
    cached_schema:     Optional[Dict]                  = None,
    context_path:      Optional[Path]                  = None,
    stream_callback:   Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    client          = OpenAI()
    results_summary = _summarise_results(execution_results)
    intent          = plan_dict.get("intent")
    intent_section  = (
        f"INTENT METADATA:\n{json.dumps(intent, indent=2)}\n\n"
        if intent else ""
    )

    logger.info(f"[synthesiser] Results summary:\n{results_summary}")

    messages = [
        {
            "role":    "system",
            "content": _build_system_prompt(cached_schema=cached_schema, context_path=context_path),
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
            "content": f"{SYNTHESIS_PROMPT}\n\n{intent_section}EXECUTION RESULTS:\n{results_summary}",
        },
    ]

    logger.info(f"[synthesiser] Synthesising finding for: '{question}'")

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

    raw     = "".join(chunks).strip()
    cleaned = re.sub(r"^```[a-z]*\n?", "", raw, flags=re.MULTILINE)
    cleaned = re.sub(r"\n?```$",        "", cleaned, flags=re.MULTILINE)
    cleaned = cleaned.strip()

    logger.info(f"[synthesiser] Raw response:\n{raw}")
    logger.info(f"[synthesiser] Cleaned response:\n{cleaned}")

    try:
        structured = json.loads(cleaned)
    except json.JSONDecodeError as e:
        logger.error(f"[synthesiser] JSON parse failed: {e}\nRaw:\n{raw}")
        structured = {
            "heading":             "ANALYSIS COMPLETE",
            "subheading":          question,
            "evidence":            [],
            "opportunity":         "",
            "action":              "",
            "suggested_followups": [],
        }

    structured["chart_spec"] = _extract_chart_spec(execution_results)

    logger.info("[synthesiser] Finding synthesised.")
    return structured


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
            lines.append("  DISTRIBUTION SUMMARY:")
            for col, stat in result["stats"].items():
                mean = stat.get("mean")
                mean_str = f"{mean:.4f}" if mean is not None else "N/A"
                lines.append(f"{col}: min={stat.get('min')}, median={stat.get('median')}, max={stat.get('max')}, mean={mean_str}")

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


# ── Streaming answer ──────────────────────────────────────────────────────────

def answer_stream(
    question:      str,
    history:       Optional[List[Dict]] = None,
    cached_schema: Optional[Dict]       = None,
    context_path:  Optional[str]        = None,
):
    _context_path = Path(context_path) if context_path else Path("data/config/client/payd/context.yaml")

    plan_dict = plan(
        question=      question,
        history=       history,
        cached_schema= cached_schema,
        context_path=  _context_path,
    )

    if not plan_dict["can_answer"]:
        yield {"type": "done", "result_ids": []}
        return

    execution_results = execute(plan_dict)

    for entry in execution_results:
        result = entry.get("result", {})
        if result.get("preview"):
            yield {"type": "evidence", "data": result["preview"]}
            break

    chart_spec = _extract_chart_spec(execution_results)
    if chart_spec:
        yield {"type": "chart", "spec": chart_spec}

    client          = OpenAI()
    results_summary = _summarise_results(execution_results)
    intent         = plan_dict.get("intent")
    intent_section = (
        f"INTENT METADATA:\n{json.dumps(intent, indent=2)}\n\n"
        if intent else ""
    )
    messages = [
        {
            "role":    "system",
            "content": _build_system_prompt(cached_schema=cached_schema, context_path=_context_path),
        },
        {"role": "user",      "content": question},
        {"role": "assistant", "content": json.dumps(plan_dict, indent=2)},
        {
            "role":    "user",
            "content": f"{SYNTHESIS_PROMPT}\n\nEXECUTION RESULTS:\n{results_summary}",
        },
        {
            "role":    "user",
            "content": f"{SYNTHESIS_PROMPT}\n\n{intent_section}EXECUTION RESULTS:\n{results_summary}",
        },
    ]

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
                yield {"type": "token", "text": delta}

    raw     = "".join(chunks).strip()
    cleaned = re.sub(r"^```[a-z]*\n?", "", raw, flags=re.MULTILINE)
    cleaned = re.sub(r"\n?```$",        "", cleaned, flags=re.MULTILINE)
    cleaned = cleaned.strip()
    logger.info(f"[answer_stream] Raw:\n{raw}")
    logger.info(f"[answer_stream] Cleaned:\n{cleaned}")
    try:
        structured = json.loads(cleaned)
    except json.JSONDecodeError:
        structured = {
            "heading":             "ANALYSIS COMPLETE",
            "subheading":          question,
            "evidence":            [],
            "opportunity":         "",
            "action":              "",
            "suggested_followups": [],
        }

    yield {"type": "heading",     "text": structured.get("heading", "")}
    yield {"type": "subheading",  "text": structured.get("subheading", "")}
    yield {"type": "opportunity", "text": structured.get("opportunity", "")}
    yield {"type": "action",      "text": structured.get("action", "")}
    yield {"type": "followups",   "questions": structured.get("suggested_followups", [])}

    result_ids = [
        entry.get("result", {}).get("result_id")
        for entry in execution_results
        if entry.get("result", {}).get("result_id")
    ]
    yield {"type": "done", "result_ids": result_ids}


# ── Convenience: plan + execute + synthesise in one call ──────────────────────

def answer(
    question:                str,
    history:                 Optional[List[Dict]]                  = None,
    cached_schema:           Optional[Dict]                        = None,
    context_path:            Optional[str]                         = None,
    plan_stream_callback:    Optional[Callable[[str], None]]       = None,
    step_stream_callback:    Optional[Callable[[Dict, Any], None]] = None,
    finding_stream_callback: Optional[Callable[[str], None]]       = None,
) -> Dict[str, Any]:
    _context_path = Path(context_path) if context_path else Path("data/config/client/payd/context.yaml")

    plan_dict = plan(
        question        = question,
        history         = history,
        cached_schema   = cached_schema,
        context_path    = _context_path,
        stream_callback = plan_stream_callback,
    )

    if not plan_dict["can_answer"]:
        return {
            **plan_dict,
            "results":             [],
            "heading":             None,
            "subheading":          None,
            "evidence":            [],
            "opportunity":         "",
            "action":              "",
            "suggested_followups": [],
            "chart_spec":          None,
        }

    execution_results = execute(plan_dict, stream_callback=step_stream_callback)

    structured = synthesise(
        question          = question,
        plan_dict         = plan_dict,
        execution_results = execution_results,
        cached_schema     = cached_schema,
        context_path      = _context_path,
        stream_callback   = finding_stream_callback,
    )

    return {
        **plan_dict,
        "results":             execution_results,
        "heading":             structured.get("heading", ""),
        "subheading":          structured.get("subheading", ""),
        "evidence":            structured.get("evidence", []),
        "opportunity":         structured.get("opportunity", ""),
        "action":              structured.get("action", ""),
        "suggested_followups": structured.get("suggested_followups", []),
        "chart_spec":          structured.get("chart_spec"),
    }


# ── Suggest starters ──────────────────────────────────────────────────────────

def suggest_starters(
    context_path: Optional[Path] = None,
    objects_path: Optional[Path] = None,
) -> list:
    cache_key = str(context_path)
    if cache_key in _starter_cache:
        return _starter_cache[cache_key]

    client        = OpenAI()
    _context_path = context_path or Path("./data/config/client/payd/context.yaml")
    _objects_path = objects_path or Path("./data/config/client/payd/objects.yaml")

    try:
        context_section = _load_business_context(_context_path)
    except Exception as e:
        logger.warning(f"[suggest_starters] Could not load context: {e}")
        return []

    try:
        raw_doc     = yaml.safe_load(_objects_path.read_text(encoding="utf-8"))
        raw_objects = raw_doc.get("objects", raw_doc)

        if isinstance(raw_objects, list):
            object_lines = "\n".join(
                f"- {o['name']}"
                for o in raw_objects
                if isinstance(o, dict) and "name" in o
            )
        else:
            object_lines = "\n".join(
                f"- {name}"
                for name, obj in raw_objects.items()
                if isinstance(obj, dict)
            )
    except Exception as e:
        logger.warning(f"[suggest_starters] Could not load objects: {e}")
        object_lines = ""

    prompt = (
        f"You are an analyst looking at a financial platform.\n\n"
        f"BUSINESS CONTEXT:\n{context_section}\n\n"
        f"AVAILABLE ANALYTICAL OBJECTS:\n{object_lines}\n\n"
        f"Suggest exactly 3 opening questions a senior business user would ask on their first session.\n\n"
        f"Rules:\n"
        f"- Each question must target a different object.\n"
        f"- Sound like a business person, not a data analyst.\n"
        f"- No SQL, no technical terms, no object names.\n"
        f"- Return a JSON array of 3 strings only. No preamble. No markdown fences."
    )

    try:
        resp = client.chat.completions.create(
            model=MODEL,
            max_tokens=256,
            messages=[{"role": "user", "content": prompt}],
        )
        raw      = resp.choices[0].message.content.strip()
        cleaned  = re.sub(r"^```[a-z]*\n?|```$", "", raw, flags=re.MULTILINE).strip()
        starters = json.loads(cleaned)
        if isinstance(starters, list):
            result = [s for s in starters if isinstance(s, str)][:3]
            _starter_cache[cache_key] = result
            return result
    except Exception as e:
        logger.warning(f"[suggest_starters] LLM call failed: {e}")

    return []


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    logging.basicConfig(
        level  = logging.INFO,
        format = "%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt= "%Y-%m-%d %H:%M:%S",
    )

    parser = argparse.ArgumentParser(description="Theseus Planner — POC runner")
    parser.add_argument("--question",    required=True)
    parser.add_argument("--db-path",     default="data/analytical/analytical_events.duckdb")
    parser.add_argument("--primitives",  default="engine/grammar/primitives.yaml")
    parser.add_argument("--concepts",    default="engine/grammar/concepts.yaml")
    parser.add_argument("--objects",     default="data/config/client/payd/objects.yaml")
    parser.add_argument("--context",     default="data/config/client/payd/context.yaml")
    parser.add_argument("--plan-only",   action="store_true")
    args = parser.parse_args()

    tools.initialise(
        db_path=         args.db_path,
        primitives_path= args.primitives,
        concepts_path=   args.concepts,
        objects_path=    args.objects,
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
            context_path            = args.context,
            plan_stream_callback    = _print_chunk,
            step_stream_callback    = _print_step,
            finding_stream_callback = _print_finding,
        )
        print(f"\n\n── HEADING ──────────────────────────────────────────────\n")
        print(response["heading"])
        print(f"\n── SUBHEADING ───────────────────────────────────────────\n")
        print(response["subheading"])
        print(f"\n── EVIDENCE ─────────────────────────────────────────────\n")
        for e in response["evidence"]:
            print(f"  {e}")
        print(f"\n── OPPORTUNITY ──────────────────────────────────────────\n")
        print(response["opportunity"])
        print(f"\n── ACTION ───────────────────────────────────────────────\n")
        print(response["action"])
        print(f"\n── FOLLOW-UPS ───────────────────────────────────────────\n")
        for q in response["suggested_followups"]:
            print(f"  • {q}")
        print(f"\n── DONE — {len(response['results'])} steps executed ──")
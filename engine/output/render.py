# output/render.py
# Theseus Layer 7 — Output Layer (POC)
#
# Writes a single HTML file from the answer() response.
# Opens it in the browser automatically.

import json
import webbrowser
from pathlib import Path
from typing import Dict, Any

OUTPUT_PATH = Path("output/finding.html")


def render(response: Dict[str, Any]) -> str:
    finding_raw = response.get("finding", "")
    reasoning   = response.get("reasoning", "")
    question    = response.get("question", "")

    # Parse finding if it came back as JSON string
    if isinstance(finding_raw, str) and finding_raw.strip().startswith("{"):
        try:
            finding = json.loads(finding_raw)
        except Exception:
            finding = {"FINDING": finding_raw, "EVIDENCE": [], "RECOMMENDATION": ""}
    else:
        finding = {"FINDING": finding_raw, "EVIDENCE": [], "RECOMMENDATION": ""}

    # Extract Vega-Lite spec from results
    vega_spec = None
    for entry in response.get("results", []):
        if entry["tool"] == "build_chart":
            vega_spec = entry["result"].get("vega_lite")
            break

    # Extract data preview
    preview_rows = []
    preview_cols = []
    for entry in response.get("results", []):
        if entry["tool"] in ("query_object", "signal_check"):
            result = entry["result"]
            preview_rows = result.get("preview") or result.get("entities", [])[:10]
            if preview_rows:
                preview_cols = list(preview_rows[0].keys())
            break

    html = _build_html(
        question    = question,
        reasoning   = reasoning,
        finding     = finding,
        vega_spec   = vega_spec,
        preview_rows = preview_rows,
        preview_cols = preview_cols,
    )

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(html, encoding="utf-8")
    print(f"\n[render] Written to {OUTPUT_PATH.resolve()}")
    webbrowser.open(OUTPUT_PATH.resolve().as_uri())
    return str(OUTPUT_PATH.resolve())


def _build_html(
    question: str,
    reasoning: str,
    finding: Dict,
    vega_spec: Any,
    preview_rows: list,
    preview_cols: list,
) -> str:

    # Evidence bullets
    evidence_items = finding.get("EVIDENCE", [])
    if isinstance(evidence_items, list):
        evidence_html = "\n".join(
            f"<li>{e.lstrip('• ')}</li>" for e in evidence_items
        )
    else:
        evidence_html = f"<li>{evidence_items}</li>"

    # Data table
    if preview_rows and preview_cols:
        header = "".join(f"<th>{c}</th>" for c in preview_cols)
        rows   = ""
        for row in preview_rows:
            cells = "".join(
                f"<td>{round(row[c], 4) if isinstance(row[c], float) else row[c]}</td>"
                for c in preview_cols
            )
            rows += f"<tr>{cells}</tr>"
        table_html = f"""
        <table>
            <thead><tr>{header}</tr></thead>
            <tbody>{rows}</tbody>
        </table>"""
    else:
        table_html = "<p>No data preview available.</p>"

    # Vega-Lite chart
    if vega_spec:
        vega_json  = json.dumps(vega_spec)
        chart_html = f"""
        <div id="chart"></div>
        <script>
            vegaEmbed('#chart', {vega_json}, {{actions: false}}).catch(console.error);
        </script>"""
    else:
        chart_html = ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Theseus — {question}</title>
<script src="https://cdn.jsdelivr.net/npm/vega@5"></script>
<script src="https://cdn.jsdelivr.net/npm/vega-lite@5"></script>
<script src="https://cdn.jsdelivr.net/npm/vega-embed@6"></script>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    background: #0f1117;
    color: #e2e8f0;
    padding: 40px;
    max-width: 1100px;
    margin: 0 auto;
  }}
  .label {{
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: #4ade80;
    margin-bottom: 8px;
  }}
  .question {{
    font-size: 28px;
    font-weight: 700;
    color: #f8fafc;
    margin-bottom: 40px;
    line-height: 1.3;
  }}
  .card {{
    background: #1e2330;
    border: 1px solid #2d3748;
    border-radius: 12px;
    padding: 28px;
    margin-bottom: 24px;
  }}
  .finding-text {{
    font-size: 17px;
    line-height: 1.7;
    color: #f1f5f9;
  }}
  .evidence-list {{
    list-style: none;
    margin-top: 12px;
  }}
  .evidence-list li {{
    font-size: 14px;
    color: #94a3b8;
    padding: 6px 0;
    border-bottom: 1px solid #2d3748;
    font-family: 'SF Mono', 'Fira Code', monospace;
  }}
  .evidence-list li:last-child {{ border-bottom: none; }}
  .recommendation {{
    font-size: 15px;
    line-height: 1.7;
    color: #e2e8f0;
    border-left: 3px solid #4ade80;
    padding-left: 16px;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
    font-family: 'SF Mono', 'Fira Code', monospace;
  }}
  th {{
    text-align: left;
    padding: 10px 12px;
    background: #161b27;
    color: #4ade80;
    font-weight: 600;
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    border-bottom: 1px solid #2d3748;
  }}
  td {{
    padding: 9px 12px;
    border-bottom: 1px solid #1e2330;
    color: #cbd5e1;
  }}
  tr:hover td {{ background: #1a2035; }}
  .reasoning {{
    font-size: 12px;
    color: #475569;
    line-height: 1.6;
    font-style: italic;
  }}
  #chart {{ margin-top: 8px; }}
</style>
</head>
<body>

<div class="label">Theseus Intelligence</div>
<div class="question">{question}</div>

<div class="card">
  <div class="label">Finding</div>
  <div class="finding-text">{finding.get("FINDING", "")}</div>
</div>

<div class="card">
  <div class="label">Evidence</div>
  <ul class="evidence-list">{evidence_html}</ul>
</div>

<div class="card">
  <div class="label">Recommendation</div>
  <div class="recommendation">{finding.get("RECOMMENDATION", "")}</div>
</div>

<div class="card">
  <div class="label">Supporting Data</div>
  {table_html}
</div>

{"<div class='card'><div class='label'>Chart</div>" + chart_html + "</div>" if chart_html else ""}

<div class="card">
  <div class="label">Planner Reasoning</div>
  <div class="reasoning">{reasoning}</div>
</div>

</body>
</html>"""


if __name__ == "__main__":
    import sys
    import logging
    logging.basicConfig(level=logging.INFO, format='%(levelname)s | %(message)s')

    sys.path.insert(0, str(Path(__file__).parent.parent))

    import engine.tools as tools
    from engine.planner import answer

    tools.initialise(
        db_path      = "data/theseus.duckdb",
        grammar_path = "engine/fintech_analysis_definition.yaml",
        objects_path = "engine/payd_objects.yaml",
    )

    question = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else "Which corridors are bleeding margin?"

    print(f"\nQuestion: {question}\n")

    response = answer(
        question                = question,
        plan_stream_callback    = lambda c: print(c, end="", flush=True),
        step_stream_callback    = lambda s, r: print(f"\n[step {s['step']}] {s['tool']} done"),
        finding_stream_callback = lambda c: print(c, end="", flush=True),
    )

    render(response)
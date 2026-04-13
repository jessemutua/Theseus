import logging
logging.basicConfig(level=logging.INFO, format='%(levelname)s | %(message)s')

import engine.tools as tools

tools.initialise(
    db_path="data/theseus.duckdb",
    grammar_path="engine/fintech_analysis_definition.yaml",
    objects_path="engine/payd_objects.yaml",
)

# Test 1 — describe_schema
print("\n=== describe_schema ===")
schema = tools.describe_schema()
for obj in schema["objects"]:
    print(f"  {obj['name']} | grain: {obj['grain']} | signals: {[s['name'] for s in obj['signals']]}")

# Test 2 — query_object
print("\n=== query_object: LeakyCorridors ===")
result = tools.query_object("LeakyCorridors")
print(f"  result_id: {result['result_id']}")
print(f"  row_count: {result['row_count']}")
print(f"  stats keys: {list(result['stats'].keys())}")
print(f"  preview[0]: {result['preview'][0]}")

# Test 3 — signal_check
print("\n=== signal_check: AtRiskClient below -0.5 ===")
check = tools.signal_check("AtRiskClient", "activity_velocity", -0.5, direction="below", min_support=3)
print(f"  entity_count: {check['entity_count']} / {check['total_count']}")
print(f"  magnitude_stats: {check['magnitude_stats']}")

# Test 4 — build_chart
print("\n=== build_chart: LeakyCorridors ===")
chart = tools.build_chart(result["result_id"], "bar", x="corridor", y="margin_decay_velocity", title="Corridor Margin Decay")
print(f"  row_count: {chart['row_count']}")
print(f"  vega schema: {chart['vega_lite']['$schema']}")

# Test 5 — list and clear
print("\n=== list_results ===")
listing = tools.list_results()
print(f"  stored results: {listing['count']}")
tools.clear_results()
print("  cleared.")
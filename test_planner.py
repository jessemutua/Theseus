import logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s | %(levelname)-8s | %(message)s')

import engine.tools as tools
from engine.planner import answer

# ── Initialise ────────────────────────────────────────────────────────────────
tools.initialise(
    db_path      = "data/theseus.duckdb",
    grammar_path = "engine/fintech_analysis_definition.yaml",
    objects_path = "engine/payd_objects.yaml",
)

# ── Test 1 — Corridors ────────────────────────────────────────────────────────
print("\n" + "="*60)
print("TEST 1 — Which corridors are bleeding margin?")
print("="*60)

r1 = answer("Which corridors are bleeding margin?")

print(f"\ncan_answer:      {r1['can_answer']}")
print(f"finding:         {r1['finding']}")
print(f"evidence count:  {len(r1['evidence'])}")
print(f"recommendation:  {r1['recommendation'][:100] if r1['recommendation'] else 'MISSING'}")
print(f"followups count: {len(r1['suggested_followups'])}")
print(f"chart_spec:      {'present' if r1['chart_spec'] else 'None'}")
print(f"steps executed:  {len(r1['results'])}")

assert r1["can_answer"]                    == True,  "FAIL: can_answer should be True"
assert r1["finding"]                       != "",    "FAIL: finding is empty"
assert isinstance(r1["evidence"],     list),         "FAIL: evidence is not a list"
assert isinstance(r1["suggested_followups"], list),  "FAIL: followups is not a list"
assert len(r1["evidence"])                 >= 2,     "FAIL: evidence has fewer than 2 items"
assert len(r1["suggested_followups"])      >= 1,     "FAIL: no followups returned"
print("\n✓ TEST 1 PASSED")

# ── Test 2 — Credit ready ─────────────────────────────────────────────────────
print("\n" + "="*60)
print("TEST 2 — Which users are credit ready?")
print("="*60)

r2 = answer("Which of our users are credit ready?")

print(f"\ncan_answer:      {r2['can_answer']}")
print(f"finding:         {r2['finding']}")
print(f"evidence count:  {len(r2['evidence'])}")
print(f"recommendation:  {r2['recommendation'][:100] if r2['recommendation'] else 'MISSING'}")
print(f"followups count: {len(r2['suggested_followups'])}")
print(f"steps executed:  {len(r2['results'])}")

assert r2["can_answer"]               == True, "FAIL: can_answer should be True"
assert r2["finding"]                  != "",   "FAIL: finding is empty"
assert isinstance(r2["evidence"], list),       "FAIL: evidence is not a list"
assert "744" in r2["finding"],                 "FAIL: expected 744 users in finding"
print("\n✓ TEST 2 PASSED")

# ── Test 3 — Churn ────────────────────────────────────────────────────────────
print("\n" + "="*60)
print("TEST 3 — Which B2B clients are about to churn?")
print("="*60)

r3 = answer("Which B2B clients are about to churn?")

print(f"\ncan_answer:      {r3['can_answer']}")
print(f"finding:         {r3['finding']}")
print(f"evidence count:  {len(r3['evidence'])}")
print(f"recommendation:  {r3['recommendation'][:100] if r3['recommendation'] else 'MISSING'}")
print(f"followups count: {len(r3['suggested_followups'])}")
print(f"steps executed:  {len(r3['results'])}")

assert r3["can_answer"]               == True, "FAIL: can_answer should be True"
assert r3["finding"]                  != "",   "FAIL: finding is empty"
assert isinstance(r3["evidence"], list),       "FAIL: evidence is not a list"
assert "74" in r3["finding"],                  "FAIL: expected 74 clients in finding"
print("\n✓ TEST 3 PASSED")

# ── Test 4 — Unknown question ─────────────────────────────────────────────────
print("\n" + "="*60)
print("TEST 4 — Unanswerable question")
print("="*60)

r4 = answer("What is the weather like in Nairobi today?")

print(f"\ncan_answer: {r4['can_answer']}")
print(f"finding:    {r4['finding']}")

assert r4["can_answer"] == False, "FAIL: should not be able to answer this"
print("\n✓ TEST 4 PASSED")

# ── Test 5 — Response shape matches MockSession ───────────────────────────────
print("\n" + "="*60)
print("TEST 5 — Response shape matches MockSession contract")
print("="*60)

REQUIRED_KEYS = {"can_answer", "finding", "evidence", "recommendation", "suggested_followups", "chart_spec"}
missing = REQUIRED_KEYS - set(r1.keys())
assert not missing, f"FAIL: missing keys in response: {missing}"
print(f"  All required keys present: {REQUIRED_KEYS}  ✓")

# Evidence items should be dicts
for i, item in enumerate(r1["evidence"]):
    assert isinstance(item, dict), f"FAIL: evidence[{i}] is not a dict, got {type(item)}"
print(f"  Evidence items are dicts  ✓")

# Followups should be strings
for i, q in enumerate(r1["suggested_followups"]):
    assert isinstance(q, str), f"FAIL: followup[{i}] is not a string"
print(f"  Followups are strings  ✓")

print("\n✓ TEST 5 PASSED")

print("\n" + "="*60)
print("ALL TESTS PASSED")
print("="*60)
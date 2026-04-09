import duckdb

# Connect to DuckDB
conn = duckdb.connect('data/theseus.duckdb')

print("=" * 80)
print("QUERY 1: Understand the data")
print("=" * 80)
result = conn.execute("""
SELECT 
  COUNT(*) as total_rows,
  COUNT(DISTINCT user_id) as unique_users,
  COUNT(DISTINCT corridor) as unique_corridors,
  COUNT(DISTINCT b2b_client_id) as unique_clients,
  COUNT(DISTINCT CASE WHEN is_first_30_days = 1 THEN user_id END) as users_in_first_30_days,
  COUNT(CASE WHEN is_completed = 1 THEN 1 END) as completed_txs,
  COUNT(CASE WHEN is_batch = 1 THEN 1 END) as batch_txs
FROM analytical_events;
""").fetchall()
for row in result:
    print(row)

print("\n" + "=" * 80)
print("QUERY 2: HighValueUser candidates (top 20)")
print("=" * 80)
result = conn.execute("""
SELECT 
  user_id,
  COUNT(*) as tx_count_early,
  COUNT(DISTINCT CAST(transaction_date AS DATE)) as days_active,
  MIN(transaction_date) as first_tx,
  MAX(transaction_date) as last_tx
FROM analytical_events
WHERE user_day <= 14 AND is_completed = 1
GROUP BY user_id
ORDER BY tx_count_early DESC
LIMIT 20;
""").fetchall()
for row in result:
    print(row)

print("\n" + "=" * 80)
print("QUERY 3: LeakyCorridors (worst 20)")
print("=" * 80)
result = conn.execute("""
SELECT 
  corridor,
  COUNT(*) as tx_count,
  SUM(amount_usd) as volume_usd,
  SUM(true_net_margin) as margin_usd,
  ROUND(100.0 * SUM(true_net_margin) / SUM(amount_usd), 2) as margin_pct
FROM analytical_events
WHERE is_completed = 1
GROUP BY corridor
ORDER BY margin_pct ASC
LIMIT 20;
""").fetchall()
for row in result:
    print(row)

print("\n" + "=" * 80)
print("QUERY 4: AtRiskClient (most active 20)")
print("=" * 80)
result = conn.execute("""
SELECT 
  b2b_client_id,
  COUNT(*) as tx_count,
  COUNT(DISTINCT CAST(transaction_date AS DATE)) as days_active,
  COUNT(DISTINCT week_start) as weeks_active,
  MIN(transaction_date) as first_tx,
  MAX(transaction_date) as last_tx
FROM analytical_events
WHERE is_batch = 1 AND b2b_client_id IS NOT NULL
GROUP BY b2b_client_id
ORDER BY weeks_active DESC
LIMIT 20;
""").fetchall()
for row in result:
    print(row)

conn.close()
print("\n" + "=" * 80)
print("DONE")
print("=" * 80)

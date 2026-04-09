"""
Payd Schema Configuration

This config defines:
- Primary table and key
- All JOINs (table, type, condition, alias)
- All derived fields (name, formula, type)

Phase 2: This dict becomes the OUTPUT of schema inference.
The rest of the standardization layer does not change.
"""

PAYD_SCHEMA_CONFIG = {
    "client": "payd",
    "primary_table": "transactions",
    "primary_key": "transaction_id",
    
    "joins": [
    {
        "table": "fx_events",
        "join_type": "LEFT",
        "on": "t.transaction_id = fx.transaction_id",
        "alias": "fx"
    },
    {
        "table": "users",
        "join_type": "LEFT",
        "on": "t.user_id = u.user_id",
        "alias": "u"
    },
    {
        "table": "b2b_clients",
        "join_type": "LEFT",
        "on": "t.b2b_client_id = c.b2b_client_id",
        "alias": "c"
    }
],
    
    "derived_fields": [
       {
            "name": "user_day",
            "formula": "DATEDIFF('day', CAST(u.signup_date AS DATE), CAST(t.transaction_date AS DATE))",
            "type": "integer",
            "description": "Days since user signup"
        },
        {
            "name": "week_start",
            "formula": "DATE_TRUNC('week', CAST(t.transaction_date AS DATE))",
            "type": "date",
            "description": "Start of ISO week for this transaction"
        },
        {
            "name": "month_start",
            "formula": "DATE_TRUNC('month', CAST(t.transaction_date AS DATE))",
            "type": "date",
            "description": "Start of month for this transaction"
        },

        {
            "name": "true_net_margin",
            "formula": "t.fee_usd + fx.net_fx_margin - fx.provider_cost",
            "type": "float",
            "description": "True profitability: fee + FX margin - provider cost"
        },
        {
            "name": "margin_pct",
            "formula": "(t.fee_usd + fx.net_fx_margin - fx.provider_cost) / NULLIF(t.amount_usd, 0) * 100",
            "type": "float",
            "description": "Margin as % of transaction amount"
        },
        {
            "name": "is_completed",
            "formula": "CASE WHEN t.status = 'completed' THEN 1 ELSE 0 END",
            "type": "integer",
            "description": "1 if transaction completed, 0 otherwise"
        },
     {
            "name": "is_first_30_days",
            "formula": "CASE WHEN DATEDIFF('day', CAST(u.signup_date AS DATE), CAST(t.transaction_date AS DATE)) <= 30 THEN 1 ELSE 0 END",
            "type": "integer",
            "description": "1 if transaction in user's first 30 days, 0 otherwise"
        }
    ],
    
  "raw_fields": [
    # From transactions
    {"name": "transaction_id", "source": "t.transaction_id", "type": "string"},
    {"name": "user_id", "source": "t.user_id", "type": "string"},
    {"name": "b2b_client_id", "source": "t.b2b_client_id", "type": "string"},
    {"name": "transaction_date", "source": "t.transaction_date", "type": "date"},
    {"name": "amount_usd", "source": "t.amount_usd", "type": "float"},
    {"name": "fee_usd", "source": "t.fee_usd", "type": "float"},
    {"name": "status", "source": "t.status", "type": "string"},
    {"name": "is_batch", "source": "t.is_batch", "type": "boolean"},
    {"name": "corridor", "source": "t.corridor", "type": "string"},
    {"name": "day_of_week", "source": "t.day_of_week", "type": "string"},
    
    # From fx_events
    {"name": "net_fx_margin", "source": "fx.net_fx_margin", "type": "float"},
    {"name": "provider_cost", "source": "fx.provider_cost", "type": "float"},
    
    # From users
    {"name": "user_signup_date", "source": "u.signup_date", "type": "date"},
    {"name": "user_segment", "source": "u.user_segment", "type": "string"},
    {"name": "country_of_residence", "source": "u.country_of_residence", "type": "string"},
    
    # From b2b_clients
    {"name": "client_signup_date", "source": "c.signup_date", "type": "date"},
    {"name": "contract_tier", "source": "c.contract_tier", "type": "string"},
    {"name": "primary_corridor", "source": "c.primary_corridor", "type": "string"},
 ]
}

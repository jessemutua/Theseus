"""
Tests for engine/builders.py

Tests the SQL generation pipeline:
  - generate_derived_fields_clause()
  - generate_raw_fields_clause()
  - generate_join_clause()
  - generate_select_clause()
  - generate_create_table_sql()
  - build_analytical_events()
"""

import pytest
import duckdb
import pandas as pd
from engine import builders, config


class TestGenerateDerivedFieldsClause:
    """Tests for generate_derived_fields_clause function."""
    
    def test_generate_derived_fields_success(self):
        """Test generating derived fields clause."""
        result = builders.generate_derived_fields_clause(config.PAYD_SCHEMA_CONFIG)
        
        # Should contain key derived fields
        assert "user_day" in result
        assert "true_net_margin" in result
        assert "margin_pct" in result
        assert "is_completed" in result
        assert "is_first_30_days" in result
        
        # Should be valid SQL (contains AS aliases)
        assert " AS " in result
    
    def test_generate_derived_fields_empty_config(self):
        """Test with empty config."""
        empty_config = {"derived_fields": []}
        result = builders.generate_derived_fields_clause(empty_config)
        assert result == ""
    
    def test_generate_derived_fields_format(self):
        """Test that output is properly formatted."""
        result = builders.generate_derived_fields_clause(config.PAYD_SCHEMA_CONFIG)
        
        # Should have multiple lines (one per field)
        lines = result.split("\n")
        assert len(lines) >= 7  # At least 7 derived fields
        
        # Each line should have AS
        for line in lines:
            if line.strip():
                assert " AS " in line


class TestGenerateRawFieldsClause:
    """Tests for generate_raw_fields_clause function."""
    
    def test_generate_raw_fields_success(self):
        """Test generating raw fields clause."""
        result = builders.generate_raw_fields_clause(config.PAYD_SCHEMA_CONFIG)
        
        # Should contain key raw fields
        assert "transaction_id" in result
        assert "user_id" in result
        assert "amount_usd" in result
        assert "fee_usd" in result
        assert "corridor" in result
    
    def test_generate_raw_fields_empty_config(self):
        """Test with empty config."""
        empty_config = {"raw_fields": []}
        result = builders.generate_raw_fields_clause(empty_config)
        assert result == ""
    
    def test_generate_raw_fields_format(self):
        """Test that output is properly formatted."""
        result = builders.generate_raw_fields_clause(config.PAYD_SCHEMA_CONFIG)
        
        # Should have multiple lines
        lines = result.split("\n")
        assert len(lines) >= 10  # At least 10 raw fields


class TestGenerateJoinClause:
    """Tests for generate_join_clause function."""
    
    def test_generate_join_success(self):
        """Test generating join clause."""
        result = builders.generate_join_clause(config.PAYD_SCHEMA_CONFIG)
        
        # Should contain all 3 joins
        assert "fx_events" in result
        assert "users" in result
        assert "b2b_clients" in result
        
        # Should use LEFT JOIN
        assert "LEFT JOIN" in result
    
    def test_generate_join_conditions(self):
        """Test that join conditions are correct."""
        result = builders.generate_join_clause(config.PAYD_SCHEMA_CONFIG)
        
        # Should have ON conditions
        assert " ON " in result
        
        # Should reference correct columns
        assert "transaction_id" in result
        assert "user_id" in result
        assert "b2b_client_id" in result
    
    def test_generate_join_aliases(self):
        """Test that aliases are used."""
        result = builders.generate_join_clause(config.PAYD_SCHEMA_CONFIG)
        
        # Should have aliases (fx, u, c)
        assert " fx " in result or " fx\n" in result
        assert " u " in result or " u\n" in result
        assert " c " in result or " c\n" in result


class TestGenerateSelectClause:
    """Tests for generate_select_clause function."""
    
    def test_generate_select_success(self):
        """Test generating select clause."""
        result = builders.generate_select_clause(config.PAYD_SCHEMA_CONFIG)
        
        # Should start with SELECT
        assert "SELECT" in result
        
        # Should contain both raw and derived fields
        assert "transaction_id" in result
        assert "true_net_margin" in result
    
    def test_generate_select_format(self):
        """Test that output is properly formatted."""
        result = builders.generate_select_clause(config.PAYD_SCHEMA_CONFIG)
        
        # Should have multiple lines
        lines = result.split("\n")
        assert len(lines) > 10
        
        # Should have comment for derived fields
        assert "DERIVED FIELDS" in result


class TestGenerateCreateTableSql:
    """Tests for generate_create_table_sql function."""
    
    def test_generate_create_table_success(self):
        """Test generating complete CREATE TABLE statement."""
        result = builders.generate_create_table_sql(config.PAYD_SCHEMA_CONFIG)
        
        # Should be valid SQL
        assert "CREATE OR REPLACE TABLE analytical_events AS" in result
        assert "SELECT" in result
        assert "FROM transactions t" in result
        assert "LEFT JOIN" in result
    
    def test_generate_create_table_format(self):
        """Test that SQL is properly formatted."""
        result = builders.generate_create_table_sql(config.PAYD_SCHEMA_CONFIG)
        
        # Should have multiple lines
        lines = result.split("\n")
        assert len(lines) > 20
        
        # Should end with semicolon
        assert result.strip().endswith(";")
    
    def test_generate_create_table_contains_all_elements(self):
        """Test that SQL contains all key elements."""
        result = builders.generate_create_table_sql(config.PAYD_SCHEMA_CONFIG)
        
        # Should have CREATE TABLE
        assert "CREATE OR REPLACE TABLE analytical_events" in result
        
        # Should have all joins
        assert "fx_events" in result
        assert "users" in result
        assert "b2b_clients" in result
        
        # Should have derived fields
        assert "user_day" in result
        assert "true_net_margin" in result


class TestBuildAnalyticalEvents:
    """Tests for build_analytical_events function."""
    
    def test_build_analytical_events_success(self):
        """Test building analytical_events table."""
        # Create test data
        conn = duckdb.connect(":memory:")
        
        # Create raw tables
        transactions = pd.DataFrame({
            "transaction_id": ["tx1", "tx2"],
            "user_id": ["u1", "u2"],
            "b2b_client_id": ["c1", None],
            "transaction_date": ["2025-01-01", "2025-01-02"],
            "amount_usd": [100.0, 200.0],
            "fee_usd": [1.0, 2.0],
            "status": ["completed", "completed"],
            "is_batch": [False, True],
            "corridor": ["US→KE", "EU→NG"],
            "day_of_week": ["Monday", "Tuesday"]
        })
        
        fx_events = pd.DataFrame({
            "transaction_id": ["tx1", "tx2"],
            "net_fx_margin": [5.0, 10.0],
            "provider_cost": [2.0, 3.0]
        })
        
        users = pd.DataFrame({
            "user_id": ["u1", "u2"],
            "signup_date": ["2024-12-01", "2024-12-15"],
            "user_segment": ["freelancer_direct", "freelancer_b2b"],
            "country_of_residence": ["KE", "NG"]
        })
        
        b2b_clients = pd.DataFrame({
            "b2b_client_id": ["c1"],
            "signup_date": ["2024-11-01"],
            "contract_tier": ["standard"],
            "primary_corridor": ["US→KE"]
        })
        
        credit_signals = pd.DataFrame({
            "user_id": ["u1"],
            "week_start": ["2025-01-01"],
            "tx_count_week": [1],
            "missed_weeks": [0]
        })
        
        # Register tables
        conn.register("transactions", transactions)
        conn.register("fx_events", fx_events)
        conn.register("users", users)
        conn.register("b2b_clients", b2b_clients)
        conn.register("credit_signals", credit_signals)
        
        # Build analytical_events
        builders.build_analytical_events(conn, config.PAYD_SCHEMA_CONFIG)
        
        # Verify table was created
        result = conn.execute("SELECT COUNT(*) FROM analytical_events").fetchall()
        assert result[0][0] == 2
        
        # Verify columns exist
        columns = conn.execute("DESCRIBE analytical_events").fetchall()
        column_names = [col[0] for col in columns]
        
        assert "transaction_id" in column_names
        assert "user_day" in column_names
        assert "true_net_margin" in column_names
        assert "margin_pct" in column_names
        
        conn.close()
    
    def test_build_analytical_events_derived_fields_computed(self):
        """Test that derived fields are computed correctly."""
        conn = duckdb.connect(":memory:")
        
        # Create minimal test data
        transactions = pd.DataFrame({
            "transaction_id": ["tx1"],
            "user_id": ["u1"],
            "b2b_client_id": [None],
            "transaction_date": ["2025-01-15"],
            "amount_usd": [100.0],
            "fee_usd": [1.0],
            "status": ["completed"],
            "is_batch": [False],
            "corridor": ["US→KE"],
            "day_of_week": ["Monday"]
        })
        
        fx_events = pd.DataFrame({
            "transaction_id": ["tx1"],
            "net_fx_margin": [5.0],
            "provider_cost": [2.0]
        })
        
        users = pd.DataFrame({
            "user_id": ["u1"],
            "signup_date": ["2025-01-01"],
            "user_segment": ["freelancer_direct"],
            "country_of_residence": ["KE"]
        })
        
        b2b_clients = pd.DataFrame({
            "b2b_client_id": [],
            "signup_date": [],
            "contract_tier": [],
            "primary_corridor": []
        })
        
        credit_signals = pd.DataFrame({
            "user_id": [],
            "week_start": [],
            "tx_count_week": [],
            "missed_weeks": []
        })
        
        conn.register("transactions", transactions)
        conn.register("fx_events", fx_events)
        conn.register("users", users)
        conn.register("b2b_clients", b2b_clients)
        conn.register("credit_signals", credit_signals)
        
        builders.build_analytical_events(conn, config.PAYD_SCHEMA_CONFIG)
        
        # Check derived fields
        result = conn.execute("""
            SELECT user_day, true_net_margin, margin_pct, is_completed, is_first_30_days
            FROM analytical_events
            WHERE transaction_id = 'tx1'
        """).fetchall()
        
        user_day, true_net_margin, margin_pct, is_completed, is_first_30_days = result[0]
        
        # user_day should be 14 (2025-01-15 minus 2025-01-01)
        assert user_day == 14
        
        # true_net_margin should be 1.0 + 5.0 - 2.0 = 4.0
        assert true_net_margin == 4.0
        
        # margin_pct should be 4.0 / 100.0 * 100 = 4.0
        assert margin_pct == 4.0
        
        # is_completed should be 1
        assert is_completed == 1
        
        # is_first_30_days should be 1 (14 <= 30)
        assert is_first_30_days == 1
        
        conn.close()


class TestGetAnalyticalEventsRowCount:
    """Tests for get_analytical_events_row_count function."""
    
    def test_get_row_count_success(self):
        """Test getting row count."""
        conn = duckdb.connect(":memory:")
        
        # Create a simple analytical_events table
        test_data = pd.DataFrame({
            "transaction_id": ["tx1", "tx2", "tx3"],
            "user_id": ["u1", "u2", "u3"],
            "b2b_client_id": [None, None, None],
            "transaction_date": ["2025-01-01", "2025-01-02", "2025-01-03"],
            "amount_usd": [100.0, 200.0, 300.0],
            "fee_usd": [1.0, 2.0, 3.0],
            "status": ["completed", "completed", "completed"],
            "is_batch": [False, False, False],
            "corridor": ["US→KE", "EU→NG", "US→TZ"],
            "day_of_week": ["Monday", "Tuesday", "Wednesday"],
            "net_fx_margin": [5.0, 10.0, 15.0],
            "provider_cost": [2.0, 3.0, 4.0],
            "user_signup_date": ["2024-12-01", "2024-12-15", "2024-12-20"],
            "user_segment": ["freelancer_direct", "freelancer_direct", "freelancer_direct"],
            "country_of_residence": ["KE", "NG", "TZ"],
            "client_signup_date": [None, None, None],
            "contract_tier": [None, None, None],
            "primary_corridor": [None, None, None],
            "user_day": [31, 17, 12],
            "week_start": ["2024-12-30", "2024-12-30", "2024-12-30"],
            "month_start": ["2025-01-01", "2025-01-01", "2025-01-01"],
            "true_net_margin": [4.0, 9.0, 14.0],
            "margin_pct": [4.0, 4.5, 4.67],
            "is_completed": [1, 1, 1],
            "is_first_30_days": [1, 1, 1]
        })
        
        conn.register("analytical_events", test_data)
        
        count = builders.get_analytical_events_row_count(conn)
        assert count == 3
        
        conn.close()

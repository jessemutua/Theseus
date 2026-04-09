"""
Tests for engine/loaders.py

Tests the data loading pipeline:
  - load_csv()
  - load_all_raw_tables()
  - register_tables_in_duckdb()
  - get_raw_table_row_count()
"""

import pytest
import pandas as pd
import duckdb
import os
import tempfile
from engine import loaders


class TestLoadCsv:
    """Tests for load_csv function."""
    
    def test_load_csv_success(self):
        """Test loading a valid CSV file."""
        # Create a temporary CSV
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            f.write("id,name,value\n")
            f.write("1,alice,100\n")
            f.write("2,bob,200\n")
            temp_path = f.name
        
        try:
            df = loaders.load_csv(temp_path)
            
            assert isinstance(df, pd.DataFrame)
            assert len(df) == 2
            assert list(df.columns) == ['id', 'name', 'value']
            assert df.iloc[0]['name'] == 'alice'
        finally:
            os.unlink(temp_path)
    
    def test_load_csv_file_not_found(self):
        """Test loading a non-existent file."""
        with pytest.raises(FileNotFoundError):
            loaders.load_csv("nonexistent/path/file.csv")
    
    def test_load_csv_empty_file(self):
        """Test loading an empty CSV."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            f.write("id,name,value\n")
            temp_path = f.name
        
        try:
            df = loaders.load_csv(temp_path)
            assert len(df) == 0
            assert list(df.columns) == ['id', 'name', 'value']
        finally:
            os.unlink(temp_path)


class TestLoadAllRawTables:
    """Tests for load_all_raw_tables function."""
    
    def test_load_all_raw_tables_success(self):
        """Test loading all 5 raw tables."""
        # Create a temporary directory with 5 CSV files
        with tempfile.TemporaryDirectory() as temp_dir:
            # Create 5 CSV files
            files = [
                "transactions.csv",
                "fx_events.csv",
                "users.csv",
                "b2b_clients.csv",
                "credit_signals.csv"
            ]
            
            for filename in files:
                filepath = os.path.join(temp_dir, filename)
                with open(filepath, 'w') as f:
                    f.write("id,value\n1,100\n")
            
            tables = loaders.load_all_raw_tables(temp_dir)
            
            assert len(tables) == 5
            assert all(name in tables for name in ['transactions', 'fx_events', 'users', 'b2b_clients', 'credit_signals'])
            assert all(isinstance(df, pd.DataFrame) for df in tables.values())
    
    def test_load_all_raw_tables_missing_file(self):
        """Test loading when a required file is missing."""
        with tempfile.TemporaryDirectory() as temp_dir:
            # Create only 4 of 5 files
            files = ["transactions.csv", "fx_events.csv", "users.csv", "b2b_clients.csv"]
            
            for filename in files:
                filepath = os.path.join(temp_dir, filename)
                with open(filepath, 'w') as f:
                    f.write("id,value\n1,100\n")
            
            with pytest.raises(FileNotFoundError):
                loaders.load_all_raw_tables(temp_dir)


class TestRegisterTablesInDuckdb:
    """Tests for register_tables_in_duckdb function."""
    
    def test_register_tables_success(self):
        """Test registering DataFrames in DuckDB."""
        conn = duckdb.connect(":memory:")
        
        # Create test DataFrames
        tables = {
            "test_table_1": pd.DataFrame({"id": [1, 2], "value": [100, 200]}),
            "test_table_2": pd.DataFrame({"name": ["alice", "bob"], "age": [25, 30]})
        }
        
        loaders.register_tables_in_duckdb(conn, tables)
        
        # Verify tables are registered
        result1 = conn.execute("SELECT COUNT(*) FROM test_table_1").fetchall()
        result2 = conn.execute("SELECT COUNT(*) FROM test_table_2").fetchall()
        
        assert result1[0][0] == 2
        assert result2[0][0] == 2
        
        conn.close()
    
    def test_register_empty_dict(self):
        """Test registering empty dict."""
        conn = duckdb.connect(":memory:")
        
        # Should not raise error
        loaders.register_tables_in_duckdb(conn, {})
        
        conn.close()


class TestGetRawTableRowCount:
    """Tests for get_raw_table_row_count function."""
    
    def test_get_row_count_success(self):
        """Test getting row count from a table."""
        tables = {
            "transactions": pd.DataFrame({"id": [1, 2, 3, 4, 5]}),
            "users": pd.DataFrame({"id": [1, 2]})
        }
        
        count = loaders.get_raw_table_row_count(tables, "transactions")
        assert count == 5
        
        count = loaders.get_raw_table_row_count(tables, "users")
        assert count == 2
    
    def test_get_row_count_table_not_found(self):
        """Test getting row count from non-existent table."""
        tables = {"transactions": pd.DataFrame({"id": [1, 2, 3]})}
        
        with pytest.raises(KeyError):
            loaders.get_raw_table_row_count(tables, "nonexistent")


class TestIntegration:
    """Integration tests for the loaders module."""
    
    def test_load_and_register_workflow(self):
        """Test the full load and register workflow."""
        with tempfile.TemporaryDirectory() as temp_dir:
            # Create 5 CSV files
            files = [
                "transactions.csv",
                "fx_events.csv",
                "users.csv",
                "b2b_clients.csv",
                "credit_signals.csv"
            ]
            
            for filename in files:
                filepath = os.path.join(temp_dir, filename)
                with open(filepath, 'w') as f:
                    f.write("id,value\n1,100\n2,200\n")
            
            # Load tables
            tables = loaders.load_all_raw_tables(temp_dir)
            assert len(tables) == 5
            
            # Register in DuckDB
            conn = duckdb.connect(":memory:")
            loaders.register_tables_in_duckdb(conn, tables)
            
            # Verify all tables are queryable
            for table_name in ['transactions', 'fx_events', 'users', 'b2b_clients', 'credit_signals']:
                result = conn.execute(f"SELECT COUNT(*) FROM {table_name}").fetchall()
                assert result[0][0] == 2
            
            conn.close()

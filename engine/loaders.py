"""
Data Loading Module

Responsibilities:
  - Load CSV files into pandas DataFrames
  - Register DataFrames as DuckDB views
  - Handle errors gracefully
"""

import os
import pandas as pd
import duckdb
from typing import Dict
import logging

logger = logging.getLogger(__name__)


def load_csv(filepath: str) -> pd.DataFrame:
    """
    Load a single CSV file into a pandas DataFrame.
    
    Args:
        filepath: Path to CSV file
        
    Returns:
        DataFrame with data from CSV
        
    Raises:
        FileNotFoundError: If file doesn't exist
        pd.errors.ParserError: If CSV is malformed
    """
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"CSV file not found: {filepath}")
    
    try:
        df = pd.read_csv(filepath)
        logger.info(f"Loaded {filepath}: {len(df)} rows, {len(df.columns)} columns")
        return df
    except pd.errors.ParserError as e:
        logger.error(f"Failed to parse {filepath}: {str(e)}")
        raise


def load_all_raw_tables(data_dir: str) -> Dict[str, pd.DataFrame]:
    """
    Load all 5 raw CSV files from data_dir.
    
    Expected files:
      - transactions.csv
      - fx_events.csv
      - users.csv
      - b2b_clients.csv
      - credit_signals.csv
    
    Args:
        data_dir: Directory containing raw CSV files
        
    Returns:
        Dict mapping table name to DataFrame
        
    Raises:
        FileNotFoundError: If any expected file is missing
    """
    expected_files = [
        "transactions.csv",
        "fx_events.csv",
        "users.csv",
        "b2b_clients.csv",
        "credit_signals.csv"
    ]
    
    tables = {}
    
    for filename in expected_files:
        filepath = os.path.join(data_dir, filename)
        table_name = filename.replace(".csv", "")
        
        try:
            tables[table_name] = load_csv(filepath)
        except FileNotFoundError:
            logger.error(f"Missing required file: {filename}")
            raise
    
    logger.info(f"Successfully loaded {len(tables)} tables from {data_dir}")
    return tables


def register_tables_in_duckdb(
    conn: duckdb.DuckDBPyConnection,
    tables: Dict[str, pd.DataFrame]
) -> None:
    """
    Register each DataFrame as a DuckDB view.
    
    This allows DuckDB SQL to query the DataFrames.
    
    Args:
        conn: DuckDB connection
        tables: Dict of table_name -> DataFrame
        
    Raises:
        Exception: If registration fails
    """
    for table_name, df in tables.items():
        try:
            conn.register(table_name, df)
            logger.info(f"Registered {table_name} in DuckDB: {len(df)} rows")
        except Exception as e:
            logger.error(f"Failed to register {table_name}: {str(e)}")
            raise


def get_raw_table_row_count(tables: Dict[str, pd.DataFrame], table_name: str) -> int:
    """
    Get row count from a raw table.
    
    Used by validators to get expected row counts.
    
    Args:
        tables: Dict of loaded tables
        table_name: Name of table to count
        
    Returns:
        Number of rows in table
        
    Raises:
        KeyError: If table not found
    """
    if table_name not in tables:
        raise KeyError(f"Table not found: {table_name}")
    
    return len(tables[table_name])

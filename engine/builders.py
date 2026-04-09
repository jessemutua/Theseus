"""
Analytical Table Building Module

Responsibilities:
  - Generate SQL from config
  - Build analytical_events table
  - Handle derived field computation
"""

import duckdb
from typing import List, Dict
import logging

logger = logging.getLogger(__name__)


def generate_derived_fields_clause(config: Dict) -> str:
    """
    Generate SQL for all derived fields.
    
    Args:
        config: PAYD_SCHEMA_CONFIG
        
    Returns:
        SQL string: "field1 AS alias1, field2 AS alias2, ..."
        
    Example:
        >>> sql = generate_derived_fields_clause(config)
        >>> print(sql)
        DATEDIFF('day', u.signup_date, t.transaction_date) AS user_day,
        DATE_TRUNC('week', t.transaction_date) AS week_start,
        ...
    """
    derived_fields = config.get("derived_fields", [])
    
    if not derived_fields:
        logger.warning("No derived fields in config")
        return ""
    
    clauses = []
    for field in derived_fields:
        name = field["name"]
        formula = field["formula"]
        clauses.append(f"{formula} AS {name}")
    
    result = ",\n    ".join(clauses)
    logger.debug(f"Generated derived fields clause: {len(derived_fields)} fields")
    return result


def generate_raw_fields_clause(config: Dict) -> str:
    """
    Generate SQL for all raw fields.
    
    Args:
        config: PAYD_SCHEMA_CONFIG
        
    Returns:
        SQL string: "t.field1, t.field2, ..."
    """
    raw_fields = config.get("raw_fields", [])
    
    if not raw_fields:
        logger.warning("No raw fields in config")
        return ""
    
    clauses = []
    for field in raw_fields:
        source = field["source"]  # e.g., "transactions.transaction_id"
        name = field["name"]      # e.g., "transaction_id"
        
        # If source has a table prefix, use it. Otherwise alias it.
        if "." in source:
            clauses.append(f"{source} AS {name}")
        else:
            clauses.append(name)
    
    result = ",\n    ".join(clauses)
    logger.debug(f"Generated raw fields clause: {len(raw_fields)} fields")
    return result


def generate_join_clause(config: Dict) -> str:
    """
    Generate SQL JOIN clauses from config.
    
    Args:
        config: PAYD_SCHEMA_CONFIG
        
    Returns:
        SQL string: "LEFT JOIN table1 ON ... LEFT JOIN table2 ON ..."
        
    Example:
        >>> sql = generate_join_clause(config)
        >>> print(sql)
        LEFT JOIN fx_events fx ON transactions.transaction_id = fx_events.transaction_id
        LEFT JOIN users u ON transactions.user_id = users.user_id
        LEFT JOIN b2b_clients c ON transactions.b2b_client_id = b2b_clients.b2b_client_id
    """
    joins = config.get("joins", [])
    
    if not joins:
        logger.warning("No joins in config")
        return ""
    
    clauses = []
    for join in joins:
        table = join["table"]
        join_type = join["join_type"]
        on_condition = join["on"]
        alias = join["alias"]
        
        clause = f"{join_type} JOIN {table} {alias} ON {on_condition}"
        clauses.append(clause)
    
    result = "\n".join(clauses)
    logger.debug(f"Generated join clause: {len(joins)} joins")
    return result


def generate_select_clause(config: Dict) -> str:
    """
    Generate complete SELECT clause (raw + derived fields).
    
    Args:
        config: PAYD_SCHEMA_CONFIG
        
    Returns:
        SQL string: "SELECT raw_fields, derived_fields"
    """
    raw_clause = generate_raw_fields_clause(config)
    derived_clause = generate_derived_fields_clause(config)
    
    # Combine with proper formatting
    if derived_clause:
        select_clause = f"SELECT\n    {raw_clause},\n    -- DERIVED FIELDS\n    {derived_clause}"
    else:
        select_clause = f"SELECT\n    {raw_clause}"
    
    logger.debug("Generated SELECT clause")
    return select_clause


def generate_create_table_sql(config: Dict) -> str:
    """
    Generate complete CREATE TABLE statement.
    
    This is the main function that orchestrates SQL generation.
    
    Args:
        config: PAYD_SCHEMA_CONFIG
        
    Returns:
        Complete SQL CREATE TABLE statement
    """
    primary_table = config["primary_table"]
    select_clause = generate_select_clause(config)
    join_clause = generate_join_clause(config)
    
    # Build the complete SQL
    sql = f"""CREATE OR REPLACE TABLE analytical_events AS
{select_clause}
FROM {primary_table} t
{join_clause}
;"""
    
    logger.info("Generated CREATE TABLE analytical_events SQL")
    logger.debug(f"SQL:\n{sql}")
    return sql


def build_analytical_events(
    conn: duckdb.DuckDBPyConnection,
    config: Dict
) -> None:
    """
    Execute CREATE TABLE analytical_events.
    
    This is the main entry point for the builders module.
    
    Args:
        conn: DuckDB connection
        config: PAYD_SCHEMA_CONFIG
        
    Raises:
        Exception: If SQL execution fails
    """
    try:
        sql = generate_create_table_sql(config)
        conn.execute(sql)
        logger.info("✓ analytical_events table created successfully")
    except Exception as e:
        logger.error(f"Failed to build analytical_events: {str(e)}")
        raise


def get_analytical_events_row_count(conn: duckdb.DuckDBPyConnection) -> int:
    """
    Get row count of analytical_events table.
    
    Used by validators.
    
    Args:
        conn: DuckDB connection
        
    Returns:
        Number of rows in analytical_events
    """
    result = conn.execute("SELECT COUNT(*) FROM analytical_events").fetchall()
    count = result[0][0]
    logger.debug(f"analytical_events row count: {count}")
    return count

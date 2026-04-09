"""
Metadata Registry and Reporting Module

Responsibilities:
  - Generate metadata registry (JSON)
  - Write validation report (plaintext)
  - Provide schema context for tools
"""

import duckdb
import json
from typing import Dict, List
from datetime import datetime
import logging
import os

logger = logging.getLogger(__name__)


def get_table_metadata(conn: duckdb.DuckDBPyConnection) -> Dict:
    """
    Query DuckDB for analytical_events metadata.
    
    Args:
        conn: DuckDB connection
        
    Returns:
        Dict with table metadata
    """
    try:
        # Get row count
        row_count_result = conn.execute(
            "SELECT COUNT(*) FROM analytical_events"
        ).fetchall()
        row_count = row_count_result[0][0]
        
        # Get date range
        date_range_result = conn.execute("""
            SELECT MIN(transaction_date), MAX(transaction_date)
            FROM analytical_events
        """).fetchall()
        min_date = str(date_range_result[0][0])
        max_date = str(date_range_result[0][1])
        
        # Get column names and types
        columns_result = conn.execute(
            "DESCRIBE analytical_events"
        ).fetchall()
        
        columns = {}
        for col_info in columns_result:
            col_name = col_info[0]
            col_type = col_info[1]
            columns[col_name] = {
                "type": col_type,
                "is_derived": col_name in [
                    "user_day", "week_start", "month_start",
                    "true_net_margin", "margin_pct", "is_completed", "is_first_30_days"
                ]
            }
        
        return {
            "grain": "transaction",
            "row_count": row_count,
            "primary_key": "transaction_id",
            "date_range": {
                "min": min_date,
                "max": max_date
            },
            "columns": columns,
            "business_objects": ["HighValueUser", "LeakyCorridors", "AtRiskClient"]
        }
    except Exception as e:
        logger.error(f"Failed to get table metadata: {str(e)}")
        raise


def get_credit_signals_metadata(conn: duckdb.DuckDBPyConnection) -> Dict:
    """
    Query DuckDB for credit_signals metadata.
    
    credit_signals is not joined into analytical_events.
    It's queried directly by HighValueUser object.
    
    Args:
        conn: DuckDB connection
        
    Returns:
        Dict with credit_signals metadata
    """
    try:
        # Get row count
        row_count_result = conn.execute(
            "SELECT COUNT(*) FROM credit_signals"
        ).fetchall()
        row_count = row_count_result[0][0]
        
        # Get date range
        date_range_result = conn.execute("""
            SELECT MIN(week_start), MAX(week_start)
            FROM credit_signals
        """).fetchall()
        min_date = str(date_range_result[0][0])
        max_date = str(date_range_result[0][1])
        
        # Get column names and types
        columns_result = conn.execute(
            "DESCRIBE credit_signals"
        ).fetchall()
        
        columns = {}
        for col_info in columns_result:
            col_name = col_info[0]
            col_type = col_info[1]
            columns[col_name] = {
                "type": col_type
            }
        
        return {
            "grain": "user_week",
            "row_count": row_count,
            "primary_key": "user_id, week_start",
            "date_range": {
                "min": min_date,
                "max": max_date
            },
            "columns": columns,
            "business_objects": ["HighValueUser"]
        }
    except Exception as e:
        logger.error(f"Failed to get credit_signals metadata: {str(e)}")
        raise


def generate_registry(
    conn: duckdb.DuckDBPyConnection,
    config: Dict,
    output_dir: str
) -> None:
    """
    Generate metadata registry and write to registry.json.
    
    The registry describes all analytical tables, their columns,
    and which business objects use them.
    
    Args:
        conn: DuckDB connection
        config: PAYD_SCHEMA_CONFIG
        output_dir: Directory to write registry.json
    """
    try:
        logger.info("Generating metadata registry...")
        
        # Create output directory if it doesn't exist
        os.makedirs(output_dir, exist_ok=True)
        
        # Get metadata for both tables
        analytical_events_meta = get_table_metadata(conn)
        credit_signals_meta = get_credit_signals_metadata(conn)
        
        # Build registry
        registry = {
            "generated_at": datetime.utcnow().isoformat() + "Z",
            "client": config.get("client", "unknown"),
            "data_reference_date": analytical_events_meta["date_range"]["max"],
            "analytical_tables": {
                "analytical_events": analytical_events_meta,
                "credit_signals": credit_signals_meta
            }
        }
        
        # Write to file - Explicitly use UTF-8 for Windows compatibility
        registry_path = os.path.join(output_dir, "registry.json")
        with open(registry_path, "w", encoding="utf-8") as f:
            json.dump(registry, f, indent=2)
        
        logger.info(f"✓ Metadata registry written to {registry_path}")
        
    except Exception as e:
        logger.error(f"Failed to generate registry: {str(e)}")
        raise


def write_validation_report(
    results: List,
    output_dir: str
) -> None:
    """
    Write validation results to plaintext file.
    
    Args:
        results: List of ValidationResult objects
        output_dir: Directory to write validation_report.txt
    """
    try:
        logger.info("Writing validation report...")
        
        # Create output directory if it doesn't exist
        os.makedirs(output_dir, exist_ok=True)
        
        # Format report
        lines = [
            "THESEUS STANDARDIZATION LAYER - VALIDATION REPORT",
            "=" * 70,
            f"Generated: {datetime.utcnow().isoformat()}Z",
            "",
        ]
        
        for result in results:
            status = "✓ PASS" if result.passed else "✗ FAIL"
            lines.append(f"{status} | Check {result.check_number}: {result.name}")
            lines.append(f"       {result.message}")
            lines.append("")
        
        all_passed = all(r.passed for r in results)
        lines.append("=" * 70)
        if all_passed:
            lines.append("RESULT: ALL CHECKS PASSED ✓")
        else:
            lines.append("RESULT: SOME CHECKS FAILED ✗")
        lines.append("=" * 70)
        
        report_text = "\n".join(lines)
        
        # Write to file - Explicitly use UTF-8 for Windows compatibility
        report_path = os.path.join(output_dir, "validation_report.txt")
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(report_text)
        
        logger.info(f"✓ Validation report written to {report_path}")
        
        # Also print to console
        logger.info("\n" + report_text)
        
    except Exception as e:
        logger.error(f"Failed to write validation report: {str(e)}")
        raise


def describe_schema() -> Dict:
    """
    Describe the schema for the planning layer (Claude).
    
    This is called by the MCP tools to tell Claude what's available.
    
    Returns:
        Dict describing all objects and their measures
    """
    return {
        "analytical_tables": {
            "analytical_events": {
                "grain": "transaction",
                "description": "One row per transaction with all context",
                "key_fields": [
                    "transaction_id",
                    "user_id",
                    "b2b_client_id",
                    "transaction_date",
                    "amount_usd",
                    "corridor"
                ],
                "derived_fields": [
                    "user_day",
                    "week_start",
                    "month_start",
                    "true_net_margin",
                    "margin_pct",
                    "is_completed",
                    "is_first_30_days"
                ]
            },
            "credit_signals": {
                "grain": "user_week",
                "description": "One row per user per week with consistency metrics",
                "key_fields": [
                    "user_id",
                    "week_start",
                    "tx_count_week",
                    "missed_weeks"
                ]
            }
        },
        "business_objects": {
            "HighValueUser": {
                "description": "Users likely to become high-LTV based on first 30 days",
                "grain": "user",
                "tables": ["analytical_events", "credit_signals"],
                "key_metrics": [
                    "tx_count_early",
                    "regularity_score",
                    "growth_trajectory"
                ]
            },
            "LeakyCorridors": {
                "description": "Corridors losing money or trending negative",
                "grain": "corridor",
                "tables": ["analytical_events"],
                "key_metrics": [
                    "margin_pct",
                    "total_volume_usd",
                    "margin_trend"
                ]
            },
            "AtRiskClient": {
                "description": "B2B clients showing signs of churn",
                "grain": "client",
                "tables": ["analytical_events"],
                "key_metrics": [
                    "batch_trend",
                    "freq_trend",
                    "risk_score"
                ]
            }
        }
    }

"""
Data Quality Validation Module

Responsibilities:
  - Run 6 validation checks
  - Report results (pass/fail)
  - Halt execution if any check fails
"""

import duckdb
from typing import Tuple, List, Dict
import logging

logger = logging.getLogger(__name__)


class ValidationResult:
    """
    Represents the result of a single validation check.
    """
    def __init__(self, check_number: int, name: str, passed: bool, message: str):
        self.check_number = check_number
        self.name = name
        self.passed = passed
        self.message = message
    
    def to_dict(self) -> Dict:
        """Convert to dict for JSON serialization."""
        return {
            "check_number": self.check_number,
            "name": self.name,
            "passed": self.passed,
            "message": self.message
        }
    
    def __str__(self) -> str:
        status = "✓ PASS" if self.passed else "✗ FAIL"
        return f"{status} | Check {self.check_number}: {self.name}\n  {self.message}"


def check_1_row_count(
    conn: duckdb.DuckDBPyConnection,
    expected_tx_count: int
) -> ValidationResult:
    """
    Check 1: Row count of analytical_events matches transactions.csv
    
    Args:
        conn: DuckDB connection
        expected_tx_count: Expected row count (from transactions.csv)
        
    Returns:
        ValidationResult
    """
    try:
        result = conn.execute("SELECT COUNT(*) FROM analytical_events").fetchall()
        actual_count = result[0][0]
        
        passed = actual_count == expected_tx_count
        message = f"Expected {expected_tx_count}, got {actual_count}"
        
        return ValidationResult(
            check_number=1,
            name="Row count matches transactions.csv",
            passed=passed,
            message=message
        )
    except Exception as e:
        return ValidationResult(
            check_number=1,
            name="Row count matches transactions.csv",
            passed=False,
            message=f"Error: {str(e)}"
        )


def check_2_no_duplicate_pks(conn: duckdb.DuckDBPyConnection) -> ValidationResult:
    """
    Check 2: No duplicate primary keys
    
    Args:
        conn: DuckDB connection
        
    Returns:
        ValidationResult
    """
    try:
        query = """
        SELECT COUNT(*) - COUNT(DISTINCT transaction_id)
        FROM analytical_events
        """
        result = conn.execute(query).fetchall()
        duplicate_count = result[0][0]
        
        passed = duplicate_count == 0
        message = f"Found {duplicate_count} duplicate transaction_ids"
        
        return ValidationResult(
            check_number=2,
            name="No duplicate primary keys",
            passed=passed,
            message=message
        )
    except Exception as e:
        return ValidationResult(
            check_number=2,
            name="No duplicate primary keys",
            passed=False,
            message=f"Error: {str(e)}"
        )


def check_3_true_net_margin_not_null(conn: duckdb.DuckDBPyConnection) -> ValidationResult:
    """
    Check 3: true_net_margin is never NULL on completed rows
    
    Args:
        conn: DuckDB connection
        
    Returns:
        ValidationResult
    """
    try:
        query = """
        SELECT COUNT(*)
        FROM analytical_events
        WHERE is_completed = 1 AND true_net_margin IS NULL
        """
        result = conn.execute(query).fetchall()
        null_count = result[0][0]
        
        passed = null_count == 0
        message = f"Found {null_count} NULL true_net_margin values on completed rows"
        
        return ValidationResult(
            check_number=3,
            name="true_net_margin not NULL on completed rows",
            passed=passed,
            message=message
        )
    except Exception as e:
        return ValidationResult(
            check_number=3,
            name="true_net_margin not NULL on completed rows",
            passed=False,
            message=f"Error: {str(e)}"
        )


def check_4_user_day_non_negative(conn: duckdb.DuckDBPyConnection) -> ValidationResult:
    """
    Check 4: user_day is non-negative for all rows
    
    Args:
        conn: DuckDB connection
        
    Returns:
        ValidationResult
    """
    try:
        query = """
        SELECT COUNT(*)
        FROM analytical_events
        WHERE user_day < 0
        """
        result = conn.execute(query).fetchall()
        negative_count = result[0][0]
        
        passed = negative_count == 0
        message = f"Found {negative_count} negative user_day values"
        
        return ValidationResult(
            check_number=4,
            name="user_day is non-negative",
            passed=passed,
            message=message
        )
    except Exception as e:
        return ValidationResult(
            check_number=4,
            name="user_day is non-negative",
            passed=False,
            message=f"Error: {str(e)}"
        )


def check_5_trap_corridors_low_margin(conn: duckdb.DuckDBPyConnection) -> ValidationResult:
    """
    Check 5: Trap corridors (EU→NG, US→TZ) have lower margin than healthy corridors
    
    Args:
        conn: DuckDB connection
        
    Returns:
        ValidationResult
    """
    try:
        query = """
        SELECT AVG(margin_pct)
        FROM analytical_events
        WHERE corridor IN ('EU→NG', 'US→TZ') AND is_completed = 1
        """
        result = conn.execute(query).fetchall()
        trap_margin = result[0][0]
        
        # Trap corridors should have margin < 1.0%
        passed = trap_margin is not None and trap_margin < 1.0
        message = f"Trap corridors avg margin: {trap_margin:.2f}% (should be < 1.0%)"
        
        return ValidationResult(
            check_number=5,
            name="Trap corridors have low margin",
            passed=passed,
            message=message
        )
    except Exception as e:
        return ValidationResult(
            check_number=5,
            name="Trap corridors have low margin",
            passed=False,
            message=f"Error: {str(e)}"
        )


def check_6_first_30_days_activity(conn: duckdb.DuckDBPyConnection) -> ValidationResult:
    """
    Check 6: At least 200 users have activity in first_30_days
    
    Args:
        conn: DuckDB connection
        
    Returns:
        ValidationResult
    """
    try:
        query = """
        SELECT COUNT(DISTINCT user_id)
        FROM analytical_events
        WHERE is_first_30_days = 1 AND is_completed = 1
        """
        result = conn.execute(query).fetchall()
        user_count = result[0][0]
        
        passed = user_count > 200
        message = f"Found {user_count} users with first_30_days activity (threshold: > 200)"
        
        return ValidationResult(
            check_number=6,
            name="At least 200 users with first_30_days activity",
            passed=passed,
            message=message
        )
    except Exception as e:
        return ValidationResult(
            check_number=6,
            name="At least 200 users with first_30_days activity",
            passed=False,
            message=f"Error: {str(e)}"
        )


def run_all_validations(
    conn: duckdb.DuckDBPyConnection,
    expected_tx_count: int
) -> Tuple[bool, List[ValidationResult]]:
    """
    Run all 6 validation checks.
    
    Args:
        conn: DuckDB connection
        expected_tx_count: Expected row count from transactions.csv
        
    Returns:
        Tuple of (all_passed: bool, results: List[ValidationResult])
    """
    logger.info("Starting validation checks...")
    
    results = [
        check_1_row_count(conn, expected_tx_count),
        check_2_no_duplicate_pks(conn),
        check_3_true_net_margin_not_null(conn),
        check_4_user_day_non_negative(conn),
        check_5_trap_corridors_low_margin(conn),
        check_6_first_30_days_activity(conn),
    ]
    
    all_passed = all(r.passed for r in results)
    
    # Log results
    logger.info("\n" + "="*70)
    for result in results:
        logger.info(str(result))
    logger.info("="*70)
    
    if all_passed:
        logger.info("✓ All validation checks passed")
    else:
        logger.error("✗ Some validation checks failed")
    
    return all_passed, results


def format_validation_report(results: List[ValidationResult]) -> str:
    """
    Format validation results as plaintext report.
    
    Args:
        results: List of ValidationResult objects
        
    Returns:
        Plaintext report string
    """
    lines = [
        "THESEUS STANDARDIZATION LAYER - VALIDATION REPORT",
        "=" * 70,
        ""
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
    
    return "\n".join(lines)

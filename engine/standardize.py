"""
Standardization Layer - Main Orchestration

This script coordinates all steps:
  1. Load raw tables
  2. Register in DuckDB
  3. Build analytical_events
  4. Validate data quality
  5. Generate metadata registry
  6. Write validation report
"""

import logging
import sys
import duckdb
from pathlib import Path

from engine import config, loaders, builders, validators, registry

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s | %(levelname)-8s | %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger(__name__)


def run(
    data_dir: str = 'data/raw',
    db_path: str = 'data/theseus.duckdb',
    metadata_dir: str = 'metadata'
) -> bool:
    """
    Main entry point for the standardization layer.
    
    Orchestrates the full pipeline:
      Load → Register → Build → Validate → Registry → Report
    
    Args:
        data_dir: Path to raw CSV files (default: data/raw)
        db_path: Path to output DuckDB file (default: data/theseus.duckdb)
        metadata_dir: Path to output metadata (default: metadata)
        
    Returns:
        True if all steps succeed, False otherwise
    """
    
    try:
        logger.info("=" * 70)
        logger.info("THESEUS STANDARDIZATION LAYER - POC")
        logger.info("=" * 70)
        
        # ====================================================================
        # STEP 1: Load raw tables
        # ====================================================================
        logger.info("\n[STEP 1/6] Loading raw tables...")
        try:
            tables = loaders.load_all_raw_tables(data_dir)
            logger.info(f"✓ Loaded {len(tables)} tables")
        except FileNotFoundError as e:
            logger.error(f"✗ Failed to load raw tables: {str(e)}")
            return False
        
        # Extract expected transaction count for validation
        expected_tx_count = loaders.get_raw_table_row_count(tables, "transactions")
        logger.info(f"  Expected analytical_events row count: {expected_tx_count}")
        
        # ====================================================================
        # STEP 2: Connect to DuckDB
        # ====================================================================
        logger.info("\n[STEP 2/6] Connecting to DuckDB...")
        try:
            conn = duckdb.connect(db_path)
            logger.info(f"✓ Connected to {db_path}")
        except Exception as e:
            logger.error(f"✗ Failed to connect to DuckDB: {str(e)}")
            return False
        
        # ====================================================================
        # STEP 3: Register tables in DuckDB
        # ====================================================================
        logger.info("\n[STEP 3/6] Registering tables in DuckDB...")
        try:
            loaders.register_tables_in_duckdb(conn, tables)
            logger.info(f"✓ Registered {len(tables)} tables")
        except Exception as e:
            logger.error(f"✗ Failed to register tables: {str(e)}")
            conn.close()
            return False
        
        # ====================================================================
        # STEP 4: Build analytical_events
        # ====================================================================
        logger.info("\n[STEP 4/6] Building analytical_events...")
        try:
            builders.build_analytical_events(conn, config.PAYD_SCHEMA_CONFIG)
            row_count = builders.get_analytical_events_row_count(conn)
            logger.info(f"✓ analytical_events created with {row_count} rows")
        except Exception as e:
            logger.error(f"✗ Failed to build analytical_events: {str(e)}")
            conn.close()
            return False
        
        # ====================================================================
        # STEP 5: Validate data quality
        # ====================================================================
        logger.info("\n[STEP 5/6] Running validation checks...")
        try:
            all_passed, validation_results = validators.run_all_validations(
                conn,
                expected_tx_count
            )
            
            if not all_passed:
                logger.error("✗ Some validation checks failed")
                logger.error("  See metadata/validation_report.txt for details")
                conn.close()
                return False
            
            logger.info("✓ All validation checks passed")
        except Exception as e:
            logger.error(f"✗ Validation failed: {str(e)}")
            conn.close()
            return False
        
        # ====================================================================
        # STEP 6: Generate metadata registry
        # ====================================================================
        logger.info("\n[STEP 6/6] Generating metadata and reports...")
        try:
            registry.generate_registry(conn, config.PAYD_SCHEMA_CONFIG, metadata_dir)
            registry.write_validation_report(validation_results, metadata_dir)
            logger.info("✓ Metadata registry and validation report generated")
        except Exception as e:
            logger.error(f"✗ Failed to generate metadata: {str(e)}")
            conn.close()
            return False
        
        # ====================================================================
        # SUCCESS
        # ====================================================================
        conn.close()
        logger.info("\n" + "=" * 70)
        logger.info("✓ STANDARDIZATION COMPLETE")
        logger.info("=" * 70)
        logger.info("\nOutput files:")
        logger.info(f"  - {db_path}")
        logger.info(f"  - {metadata_dir}/registry.json")
        logger.info(f"  - {metadata_dir}/validation_report.txt")
        logger.info("\nNext steps:")
        logger.info("  1. Review metadata/validation_report.txt")
        logger.info("  2. Run business objects against analytical_events")
        logger.info("  3. Answer questions via MCP tools")
        logger.info("=" * 70 + "\n")
        
        return True
        
    except Exception as e:
        logger.error(f"✗ Unexpected error: {str(e)}")
        return False


def main():
    """
    CLI entry point.
    
    Usage:
        python -m engine.standardize
        python -m engine.standardize --data-dir custom/path --db-path custom.duckdb
    """
    import argparse
    
    parser = argparse.ArgumentParser(
        description="Theseus Standardization Layer - POC"
    )
    parser.add_argument(
        "--data-dir",
        default="data/raw",
        help="Path to raw CSV files (default: data/raw)"
    )
    parser.add_argument(
        "--db-path",
        default="data/theseus.duckdb",
        help="Path to output DuckDB file (default: data/theseus.duckdb)"
    )
    parser.add_argument(
        "--metadata-dir",
        default="metadata",
        help="Path to output metadata (default: metadata)"
    )
    
    args = parser.parse_args()
    
    success = run(
        data_dir=args.data_dir,
        db_path=args.db_path,
        metadata_dir=args.metadata_dir
    )
    
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()

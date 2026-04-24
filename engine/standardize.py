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
import yaml
import duckdb
from pathlib import Path

from engine import loaders, builders, validators, registry

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s | %(levelname)-8s | %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger(__name__)

DEFAULT_SEMANTIC_MAPPING_PATH = "config/client/payd/semantic_mapping.yaml"


def load_semantic_mapping(mapping_path: str) -> dict:
    path = Path(mapping_path)
    if not path.exists():
        raise FileNotFoundError(f"Semantic mapping not found: {mapping_path}")
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def run(
    data_dir:             str = "data/raw",
    db_path:              str = "data/theseus.duckdb",
    metadata_dir:         str = "metadata",
    semantic_mapping_path: str = DEFAULT_SEMANTIC_MAPPING_PATH,
) -> bool:
    try:
        logger.info("=" * 70)
        logger.info("THESEUS STANDARDIZATION LAYER - POC")
        logger.info("=" * 70)

        # ── Load semantic mapping ─────────────────────────────────────────
        logger.info(f"\n[STEP 0/6] Loading semantic mapping from {semantic_mapping_path}...")
        try:
            schema_config = load_semantic_mapping(semantic_mapping_path)
            logger.info(f"✓ Semantic mapping loaded — client: {schema_config.get('client')}")
        except FileNotFoundError as e:
            logger.error(f"✗ {e}")
            return False

        # ── Step 1: Load raw tables ───────────────────────────────────────
        logger.info("\n[STEP 1/6] Loading raw tables...")
        try:
            tables = loaders.load_all_raw_tables(data_dir)
            logger.info(f"✓ Loaded {len(tables)} tables")
        except FileNotFoundError as e:
            logger.error(f"✗ Failed to load raw tables: {str(e)}")
            return False

        expected_tx_count = loaders.get_raw_table_row_count(tables, "transactions")
        logger.info(f"  Expected analytical_events row count: {expected_tx_count}")

        # ── Step 2: Connect to DuckDB ─────────────────────────────────────
        logger.info("\n[STEP 2/6] Connecting to DuckDB...")
        try:
            conn = duckdb.connect(db_path)
            logger.info(f"✓ Connected to {db_path}")
        except Exception as e:
            logger.error(f"✗ Failed to connect to DuckDB: {str(e)}")
            return False

        # ── Step 3: Register tables ───────────────────────────────────────
        logger.info("\n[STEP 3/6] Registering tables in DuckDB...")
        try:
            loaders.register_tables_in_duckdb(conn, tables)
            logger.info(f"✓ Registered {len(tables)} tables")
        except Exception as e:
            logger.error(f"✗ Failed to register tables: {str(e)}")
            conn.close()
            return False

        # ── Step 4: Build analytical_events ──────────────────────────────
        logger.info("\n[STEP 4/6] Building analytical_events...")
        try:
            builders.build_analytical_events(conn, schema_config)
            row_count = builders.get_analytical_events_row_count(conn)
            logger.info(f"✓ analytical_events created with {row_count} rows")
        except Exception as e:
            logger.error(f"✗ Failed to build analytical_events: {str(e)}")
            conn.close()
            return False

        # ── Step 5: Validate ──────────────────────────────────────────────
        logger.info("\n[STEP 5/6] Running validation checks...")
        try:
            all_passed, validation_results = validators.run_all_validations(
                conn, expected_tx_count
            )
            if not all_passed:
                logger.error("✗ Some validation checks failed")
                conn.close()
                return False
            logger.info("✓ All validation checks passed")
        except Exception as e:
            logger.error(f"✗ Validation failed: {str(e)}")
            conn.close()
            return False

        # ── Step 6: Metadata registry ─────────────────────────────────────
        logger.info("\n[STEP 6/6] Generating metadata and reports...")
        try:
            registry.generate_registry(conn, schema_config, metadata_dir)
            registry.write_validation_report(validation_results, metadata_dir)
            logger.info("✓ Metadata registry and validation report generated")
        except Exception as e:
            logger.error(f"✗ Failed to generate metadata: {str(e)}")
            conn.close()
            return False

        conn.close()
        logger.info("\n" + "=" * 70)
        logger.info("✓ STANDARDIZATION COMPLETE")
        logger.info("=" * 70)
        return True

    except Exception as e:
        logger.error(f"✗ Unexpected error: {str(e)}")
        return False


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Theseus Standardization Layer")
    parser.add_argument("--data-dir",              default="data/raw")
    parser.add_argument("--db-path",               default="data/theseus.duckdb")
    parser.add_argument("--metadata-dir",          default="metadata")
    parser.add_argument("--semantic-mapping-path", default=DEFAULT_SEMANTIC_MAPPING_PATH)
    args = parser.parse_args()

    success = run(
        data_dir=              args.data_dir,
        db_path=               args.db_path,
        metadata_dir=          args.metadata_dir,
        semantic_mapping_path= args.semantic_mapping_path,
    )

    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
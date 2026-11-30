from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Connection

from .base_scanner import (
    BaseScanner,
    ScannedColumn,
    ScannedConstraint,
    ScannedDatabase,
    ScannedTable,
    TableKey,
)

SYSTEM_SCHEMAS = "('information_schema', 'pg_catalog')"


class PostgresScanner(BaseScanner):
    def scan(self, connection_url: str | URL) -> ScannedDatabase:
        engine = create_engine(connection_url)
        try:
            with engine.connect() as conn:
                tables = self._scan_tables(conn)
                return ScannedDatabase(tables=tables)
        finally:
            engine.dispose()

    def _scan_tables(self, conn: Connection) -> list[ScannedTable]:
        result = conn.execute(
            text(f"""
            SELECT table_name, table_schema
            FROM information_schema.tables
            WHERE table_schema NOT IN {SYSTEM_SCHEMAS}
            AND table_type = 'BASE TABLE'
            ORDER BY table_schema, table_name
        """)
        )
        table_rows = result.fetchall()

        columns = self._scan_columns(conn)
        constraints = self._scan_constraints(conn)
        return self._build_tables(table_rows, columns, constraints)

    def _scan_columns(self, conn: Connection) -> dict[TableKey, list[ScannedColumn]]:
        result = conn.execute(
            text(f"""
            SELECT
                table_schema,
                table_name,
                column_name,
                data_type,
                is_nullable,
                column_default,
                ordinal_position
            FROM information_schema.columns
            WHERE table_schema NOT IN {SYSTEM_SCHEMAS}
            ORDER BY table_schema, table_name, ordinal_position
        """)
        )
        return self._group_columns(result.fetchall())

    def _scan_constraints(self, conn: Connection) -> dict[TableKey, list[ScannedConstraint]]:
        # information_schema only links constraints by name + schema, but
        # Postgres allows the same FK name on different tables of one schema -
        # joining referential_constraints/constraint_column_usage by name then
        # mixes up the target table and ON DELETE/UPDATE rules of those FKs.
        # FK details therefore come from pg_constraint, matched by the owning
        # table's oid. Everything else keeps the information_schema values.
        result = conn.execute(
            text(f"""
            SELECT
                tc.table_schema,
                tc.table_name,
                tc.constraint_name,
                tc.constraint_type,
                kcu.column_name,
                CASE WHEN fk.oid IS NOT NULL THEN fk_target.relname ELSE ccu.table_name END
                    AS references_table,
                {_referential_action("fk.confdeltype")} AS on_delete,
                {_referential_action("fk.confupdtype")} AS on_update,
                cc.check_clause AS check_expression,
                CASE WHEN fk.oid IS NOT NULL THEN fk_target_schema.nspname ELSE ccu.table_schema END
                    AS references_schema
            FROM information_schema.table_constraints tc
            LEFT JOIN information_schema.key_column_usage kcu
                ON tc.constraint_name = kcu.constraint_name
                AND tc.table_schema   = kcu.table_schema
                AND tc.table_name     = kcu.table_name
            LEFT JOIN information_schema.constraint_column_usage ccu
                ON tc.constraint_type   <> 'FOREIGN KEY'
                AND tc.constraint_name    = ccu.constraint_name
                AND tc.constraint_schema = ccu.constraint_schema
            LEFT JOIN information_schema.check_constraints cc
                ON tc.constraint_name = cc.constraint_name
                AND tc.table_schema   = cc.constraint_schema
            LEFT JOIN pg_catalog.pg_namespace owner_schema
                ON owner_schema.nspname = tc.table_schema
            LEFT JOIN pg_catalog.pg_class owner_table
                ON owner_table.relnamespace = owner_schema.oid
                AND owner_table.relname     = tc.table_name
            LEFT JOIN pg_catalog.pg_constraint fk
                ON fk.conrelid  = owner_table.oid
                AND fk.conname  = tc.constraint_name
                AND fk.contype  = 'f'
            LEFT JOIN pg_catalog.pg_class fk_target
                ON fk_target.oid = fk.confrelid
            LEFT JOIN pg_catalog.pg_namespace fk_target_schema
                ON fk_target_schema.oid = fk_target.relnamespace
            WHERE tc.table_schema NOT IN {SYSTEM_SCHEMAS}
            ORDER BY tc.table_schema, tc.table_name, tc.constraint_name, kcu.ordinal_position
        """)
        )
        return self._group_constraints(result.fetchall())


def _referential_action(column: str) -> str:
    # pg_constraint stores ON DELETE/UPDATE as one-letter codes; map them to
    # the names information_schema.referential_constraints used before.
    return f"""CASE {column}
                    WHEN 'a' THEN 'NO ACTION'
                    WHEN 'r' THEN 'RESTRICT'
                    WHEN 'c' THEN 'CASCADE'
                    WHEN 'n' THEN 'SET NULL'
                    WHEN 'd' THEN 'SET DEFAULT'
                END"""

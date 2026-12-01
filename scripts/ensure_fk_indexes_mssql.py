"""Create missing supporting indexes for FK parent columns; report orphans."""

from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from airfare_management.config import get_settings


def main() -> int:
    eng = create_engine(get_settings().database_url)
    q = text(
        """
        SELECT
          OBJECT_SCHEMA_NAME(fk.parent_object_id) AS sch,
          OBJECT_NAME(fk.parent_object_id) AS parent_table,
          COL_NAME(fkc.parent_object_id, fkc.parent_column_id) AS parent_col,
          fk.name AS fk_name
        FROM sys.foreign_keys fk
        INNER JOIN sys.foreign_key_columns fkc ON fkc.constraint_object_id = fk.object_id
        LEFT JOIN sys.index_columns ic
          ON ic.object_id = fkc.parent_object_id AND ic.column_id = fkc.parent_column_id
        WHERE ic.object_id IS NULL
        ORDER BY parent_table, parent_col
        """
    )
    created = 0
    with eng.begin() as c:
        rows = c.execute(q).fetchall()
        print(f"unindexed_fk_cols={len(rows)}")
        for r in rows:
            sch, table, col, fk = r.sch, r.parent_table, r.parent_col, r.fk_name
            idx = f"IX_{table}_{col}_fk"
            # Avoid illegal/dupe names
            idx = idx[:120]
            sql = f"CREATE INDEX [{idx}] ON [{sch}].[{table}] ([{col}])"
            try:
                c.execute(text(sql))
                created += 1
                print(f"CREATED {idx}")
            except Exception as exc:  # noqa: BLE001
                print(f"SKIP {idx}: {exc}")
        orphan = c.execute(
            text(
                """
                SELECT COUNT(*) FROM tt_attendance_day d
                LEFT JOIN employees e ON e.id = d.employee_id
                WHERE e.id IS NULL
                """
            )
        ).scalar()
        print(f"orphan_tt_attendance_day={orphan}")
        left = c.execute(
            text(
                """
                SELECT COUNT(*) FROM (
                  SELECT fk.name AS fk_name
                  FROM sys.foreign_keys fk
                  INNER JOIN sys.foreign_key_columns fkc
                    ON fkc.constraint_object_id = fk.object_id
                  LEFT JOIN sys.index_columns ic
                    ON ic.object_id = fkc.parent_object_id
                   AND ic.column_id = fkc.parent_column_id
                  WHERE ic.object_id IS NULL
                  GROUP BY fk.name
                ) x
                """
            )
        ).scalar()
        print(f"remaining_unindexed_fk={left}")
    print(f"indexes_created={created}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

import frappe

TABLE = 'tabRelay Message'


def execute():
    """Add Relay Message.automatic without a copy of the table. MariaDB adds a column in place only when no index reads a
    computed column, so the time indexes go first and come back after it; messages can be saved all the time. A rerun
    after a stop in between is safe: the after_migrate hook adds missing indexes."""
    if frappe.conf.db_type == 'postgres' or frappe.db.has_column('Relay Message', 'automatic'):
        return
    indexes = time_indexes()
    frappe.db.commit()  # MariaDB schema changes implicitly commit.
    if indexes:
        frappe.db.sql_ddl(f"ALTER TABLE `{TABLE}` {', '.join(f'DROP INDEX `{name}`' for name in indexes)}")
    frappe.db.sql_ddl(f'ALTER TABLE `{TABLE}` ADD COLUMN `automatic` tinyint(4) NOT NULL DEFAULT 0')
    if indexes:
        frappe.db.sql_ddl(f"ALTER TABLE `{TABLE}` {', '.join(f'ADD INDEX `{name}` ({columns})' for name, columns in indexes.items())}")
    frappe.clear_cache(doctype='Relay Message')


def time_indexes() -> dict[str, str]:
    """{index: its columns} of the indexes that read a computed column."""
    rows = frappe.db.sql("""SELECT s.INDEX_NAME, GROUP_CONCAT(CONCAT('`', s.COLUMN_NAME, '`') ORDER BY s.SEQ_IN_INDEX)
        FROM information_schema.STATISTICS s JOIN information_schema.COLUMNS c ON c.TABLE_SCHEMA=s.TABLE_SCHEMA
            AND c.TABLE_NAME=s.TABLE_NAME AND c.COLUMN_NAME=s.COLUMN_NAME
        WHERE s.TABLE_SCHEMA=DATABASE() AND s.TABLE_NAME=%s GROUP BY s.INDEX_NAME
        HAVING SUM(c.EXTRA LIKE '%%GENERATED%%')>0 ORDER BY s.INDEX_NAME""", (TABLE,))
    return dict(rows)

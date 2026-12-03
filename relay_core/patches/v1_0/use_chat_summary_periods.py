import frappe

MEMORY = 'Relay Memory'
SUMMARY = 'Relay Contact Summary'
SECTIONS = ('this_week', 'last_week', 'earlier', 'week_start')


def execute():
    """Key Relay Memory rows by chat: drop the old per-address key, delete the per-address rows (they have no chat and
    the backfill rebuilds them from messages) and empty the old week sections of Relay Contact Summary. Facts, open
    requests, mood and cursors stay. No model call: run contact_summary.backfill after migrate."""
    drop_old_key()
    if frappe.db.has_column(MEMORY, 'relay_contact'):
        old = frappe.db.count(MEMORY, {'relay_contact': ['is', 'not set']})
        if old:
            frappe.db.delete(MEMORY, {'relay_contact': ['is', 'not set']})
            print(f'Deleted {old} per-address Relay Memory rows; run relay_core.ai.contact_summary.backfill to rebuild')
    columns = [column for column in SECTIONS if frappe.db.has_column(SUMMARY, column)]
    if columns:
        frappe.db.sql(f"UPDATE `tab{SUMMARY}` SET {', '.join(f'`{column}` = NULL' for column in columns)}"
                      if frappe.conf.db_type != 'postgres' else
                      f'UPDATE "tab{SUMMARY}" SET {", ".join(f"{column} = NULL" for column in columns)}')


def drop_old_key():
    if frappe.conf.db_type == 'postgres':
        frappe.db.sql_ddl('ALTER TABLE "tabRelay Memory" DROP CONSTRAINT IF EXISTS relay_memory_key')
    elif frappe.db.has_index('tabRelay Memory', 'relay_memory_key'):
        frappe.db.sql_ddl('ALTER TABLE `tabRelay Memory` DROP INDEX relay_memory_key')

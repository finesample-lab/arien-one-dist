# MySQL connector

Syncs MySQL tables into Arien-One, row by row, with each row's permissions. It's built to the [connector contract](../../CONNECTOR-CONTRACT.md), version 1, and passes the conformance kit (`a-one connector-test`). It works with MySQL 8 (tested on 8.4) and with MariaDB, which it reads the same way.

## What it does

- **Every row becomes one item**: a JSON record named `<table>.json`, with the id `<table>/<primary key>`. In a key value, `%` is written `%25` and `,` is written `%2C`, so a key holding a comma still names one row. This is the same shape the built-in Postgres source produces, so rows from either database look the same to retrieval.
- **Changes stream from the binary log.** Inserts, updates and deletes reach Arien-One as they're committed. A changed primary key becomes a delete and an insert. A schema change (`ALTER TABLE`) is picked up before the next row.
- **Permissions come from the data**: a column holding labels for each row, or fixed labels per table. A row with no labels is still delivered, but Arien-One holds it and never shows it to anyone.
- **Foreign keys become links** between items, so "orders for this customer" can be followed.
- **Optional extras:**
  - Users and groups from your own tables (`principals`).
  - An exact permission check per row (`check`).
  - Search in place, for sources marked live-only (`query`). It's offered only when every table has permissions configured.

## Install

```
pip install -r requirements.txt
```

## Prepare MySQL

The connector reads the binary log the way a replica does. On the server:

```
log_bin             = ON     # on by default in MySQL 8
binlog_format       = ROW
binlog_row_image    = FULL
binlog_row_metadata = FULL   # MySQL 8 only; the default, MINIMAL, leaves columns unnamed
```

Without `binlog_row_metadata = FULL`, MySQL 8 writes rows to the binary log without their column names, so the connector can't read them. It then offers no `changes` and says so. If it's asked for changes anyway, it fails rather than send empty rows.

Then give the connector its own user:

```sql
CREATE USER 'arien'@'%' IDENTIFIED BY '...';
GRANT SELECT, REPLICATION CLIENT, REPLICATION SLAVE ON *.* TO 'arien'@'%';
```

If any of this is missing, the connector says exactly what to change, in `describe` and in Arien-One's log, leaves out `changes`, and Arien-One falls back to polling. Nothing breaks. It just gets slower.

Keep the binary log for longer than the longest time Arien-One might be stopped, for example `binlog_expire_logs_seconds = 604800` (seven days). If the position the connector last read has expired, it can't resume, and the source has to be copied again.

The last page of the first copy names the binary log position from when the copy began, and Arien-One starts reading changes there, so a row changed during the copy isn't missed.

## Configure

A JSON file, passed as the only argument:

```json
{
  "host": "db.internal",
  "port": 3306,
  "user": "arien",
  "password_env": "MYSQL_PASSWORD",
  "database": "shop",
  "tables": ["customers", "orders"],
  "permission_column": "acl",
  "per_table": {
    "customers": { "subject_column": "id", "name_columns": ["name"] },
    "products":  { "permission_column": null, "allow": ["group:staff"] }
  },
  "principals_query": "SELECT id, groups, identities FROM app_users",
  "ssl_ca": "/etc/ssl/db-ca.pem",
  "server_id": 4242
}
```

| Setting | Meaning |
|---|---|
| `password_env` | The environment variable that holds the password. A `password` in the file is refused. |
| `tables` | Tables to sync. Empty means every table in the database. |
| `permission_column` | A column holding the labels that may read the row, as a comma-separated list (`user:jake,group:support`) or a JSON array. The column itself isn't shown to readers. |
| `allow` | Fixed labels for every row, for tables with no permission column. |
| `per_table` | Any setting above, for one table. |
| `subject_column` | The column naming the person a row is about, so erasure can find it. |
| `name_columns` | Columns holding people's names. They're added to the name list used to detect personal data. |
| `exclude_columns` | Columns never sent to Arien-One, as content or in any attribute (subject, names, links). |
| `principals_query` | SQL returning user id, groups and linked identities, if your users and groups live in this database. |
| `server_id` | A replica id unique on this server. Pick any number no real replica uses. |

In Arien-One's configuration:

```toml
[[source]]
id = "shop"
kind = "connector"
collection = "shop"
command = ["python3", "connectors/mysql/mysql_connector.py", "/etc/arien/shop.json"]
```

## Known limits

- **Tables without a primary key** are identified by their content. Updates and deletes still work. Paging through such a table while it changes can repeat or skip a row, and the next reconciliation fixes it. Give every table a primary key where you can.
- **`TRUNCATE TABLE`** isn't in the binary log as row deletes. The rows go at the next reconciliation.
- **The network sandbox** works on macOS: declare the database in the source's `network` (for example `network = ["db.internal:3306"]`) with `sandbox = true`, and the connector reaches it through Arien-One's proxy. On Linux a sandboxed source can't declare destinations yet, so run it with `sandbox = false` there.
- **MariaDB** is read by binary log file and position, not by its own transaction ids. That's fine for one server. After a failover to another server, the source has to be copied again.

## Tested

- **Against MariaDB 10.11 with a row-format binary log:**
  - The conformance kit passes every check.
  - Inserts, updates, deletes, primary key changes, permission changes and `ALTER TABLE` all came through correctly.
  - Running inside `a-one serve`, an agent acting for one user saw only that user's rows. A new row was searchable within seconds of its insert.
- **Against MySQL 8.4.13:**
  - Every conformance check passes. A row with no permissions is counted and named, and held.
  - Inserts, updates, deletes, permission changes, a primary key change to a key holding a comma, and a two-row transaction all came through correctly, in commit order.
  - With the default `binlog_row_metadata`, `changes` was left out and the setting named.
  - Inside `a-one serve` with `sandbox = true`, through the proxy's tunnel: a new row was searchable within a second, and a user saw only the rows their group may read.

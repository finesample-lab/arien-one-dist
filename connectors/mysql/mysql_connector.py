#!/usr/bin/env python3
"""MySQL connector for Arien-One, built to the connector contract, version 1.

Each row of each configured table becomes one item: a JSON record named `<table>.json`,
the same shape the built-in Postgres source produces. Changes are read from the binary
log (row format), so inserts, updates and deletes reach Arien-One as they are committed.
Where the server's binary log isn't usable, the connector says exactly what to change
and offers no `changes`, and Arien-One falls back to polling with `snapshot`.

Usage: mysql_connector.py <config.json>. See README.md and CONNECTOR-CONTRACT.md.
"""
import base64
import datetime
import decimal
import hashlib
import json
import os
import re
import socket
import sys
import urllib.parse
import uuid

import pymysql

CONTRACT = 1
VERSION = "1.1.0"
LABEL = re.compile(r"^[a-z][a-z0-9_-]*:[^\s,]+$")
MAX_EVENTS = 500  # change events returned per `changes` call
QUERY_SCAN = 2000  # matching rows read per table by one `query`, at most


def log(msg):
    # Standard error is captured into Arien-One's log.
    print(f"mysql-connector: {msg}", file=sys.stderr, flush=True)


class Config:
    def __init__(self, path):
        raw = json.load(open(path))
        self.raw = raw
        self.host = raw.get("host", "127.0.0.1")
        self.port = int(raw.get("port", 3306))
        self.user = raw["user"]
        if "password" in raw:
            sys.exit("mysql-connector: a password in the configuration file is refused; name an environment variable in `password_env`")
        env = raw.get("password_env", "MYSQL_PASSWORD")
        self.password = os.environ.get(env, "")
        if not self.password:
            log(f"{env} is not set: connecting with no password")
        self.database = raw["database"]
        self.tables = raw.get("tables", [])
        self.page_size = int(raw.get("page_size", 500))
        self.server_id = int(raw.get("server_id", 4242))
        self.ssl_ca = raw.get("ssl_ca")
        self.principals_query = raw.get("principals_query")
        self.defaults = {
            "permission_column": raw.get("permission_column"),
            "allow": raw.get("allow", []),
            "subject_column": raw.get("subject_column"),
            "name_columns": raw.get("name_columns", []),
            "exclude_columns": raw.get("exclude_columns", []),
        }
        self.per_table = raw.get("per_table", {})

    def table(self, name):
        """Settings for one table: its own entry in `per_table` over the top-level ones."""
        merged = dict(self.defaults)
        merged.update(self.per_table.get(name, {}))
        return merged

    def connect(self, **extra):
        ssl = {"ca": self.ssl_ca} if self.ssl_ca else None
        return opened(pymysql.connect, host=self.host, port=self.port, user=self.user, password=self.password,
                      database=self.database, ssl=ssl, charset="utf8mb4", autocommit=True, **extra)

    def replication_settings(self):
        s = {"host": self.host, "port": self.port, "user": self.user, "password": self.password}
        if self.ssl_ca:
            s["ssl"] = {"ca": self.ssl_ca}
        return s


def tunnel(host, port):
    """A socket to host:port through Arien-One's sandbox proxy, opened with CONNECT
. The proxy reaches only destinations the source declares in `network`."""
    proxy_host, _, proxy_port = os.environ["ARIEN_CONNECT_PROXY"].rpartition(":")
    sock = socket.create_connection((proxy_host, int(proxy_port)), timeout=30)
    sock.sendall(f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode())
    head = b""
    while not head.endswith(b"\r\n\r\n") and len(head) < 8192:
        byte = sock.recv(1)
        if not byte:
            break
        head += byte
    status = head.split(b"\r\n", 1)[0].decode(errors="replace")
    if " 200 " not in status + " ":
        sock.close()
        raise ConnectionError(f"the sandbox proxy refused {host}:{port} ({status or 'no answer'}): declare it in the source's `network`")
    sock.settimeout(None)
    return sock


def opened(connect, **settings):
    """A pymysql connection, through the sandbox proxy when Arien-One runs the connector
    in a sandbox, directly otherwise. Used for queries and for the binary log stream."""
    # mysql-replication still passes pymysql's old names.
    for old, new in (("passwd", "password"), ("db", "database")):
        if old in settings:
            settings[new] = settings.pop(old)
    if not os.environ.get("ARIEN_CONNECT_PROXY"):
        return connect(**settings)
    conn = connect(defer_connect=True, **settings)
    conn.connect(tunnel(settings["host"], settings["port"]))
    return conn


def text(v):
    """A column value as text, the way the Postgres source renders `::text`."""
    if v is None:
        return None
    if isinstance(v, bytes):
        try:
            return v.decode("utf-8")
        except UnicodeDecodeError:
            return "base64:" + base64.b64encode(v).decode()
    if isinstance(v, (datetime.datetime, datetime.date, datetime.time)):
        return v.isoformat()
    if isinstance(v, datetime.timedelta):
        return str(v)
    if isinstance(v, (decimal.Decimal, uuid.UUID)):
        return str(v)
    if isinstance(v, (set, frozenset)):
        return ",".join(sorted(v))
    if isinstance(v, (dict, list)):
        return json.dumps(v, sort_keys=True)
    return str(v)


def key_part(v):
    """One primary key value in an item id. `%` and `,` are escaped, so a key holding a
    comma still names one row; other keys read exactly as the Postgres source writes them."""
    return (v or "").replace("%", "%25").replace(",", "%2C")


def labels_of(value):
    """Labels from a permission column: a JSON array, or a comma-separated list."""
    if value is None:
        return []
    value = value.strip()
    parts = []
    if value.startswith("["):
        try:
            parts = [str(x) for x in json.loads(value)]
        except ValueError:
            parts = []
    else:
        parts = value.strip("{}").split(",")
    return [p.strip().strip('"') for p in parts if LABEL.match(p.strip().strip('"'))]


class Schema:
    """Tables, their columns, primary keys and single-column foreign keys."""

    def __init__(self, cfg, conn):
        self.cfg = cfg
        with conn.cursor() as c:
            c.execute("SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME", (cfg.database,))
            present = [r[0] for r in c.fetchall()]
            wanted = cfg.tables or present
            missing = [t for t in wanted if t not in present]
            if missing:
                log(f"configured tables not found and skipped: {', '.join(missing)}")
            self.tables = [t for t in wanted if t in present]
            self.columns, self.keys, self.fks = {}, {}, {}
            for t in self.tables:
                c.execute("SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s ORDER BY ORDINAL_POSITION", (cfg.database, t))
                self.columns[t] = [r[0] for r in c.fetchall()]
                c.execute("SELECT COLUMN_NAME FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s AND CONSTRAINT_NAME='PRIMARY' ORDER BY ORDINAL_POSITION", (cfg.database, t))
                self.keys[t] = [r[0] for r in c.fetchall()]
                c.execute("""SELECT k.COLUMN_NAME, k.REFERENCED_TABLE_NAME FROM information_schema.KEY_COLUMN_USAGE k
                             JOIN (SELECT CONSTRAINT_NAME FROM information_schema.KEY_COLUMN_USAGE
                                   WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s AND REFERENCED_TABLE_NAME IS NOT NULL
                                   GROUP BY CONSTRAINT_NAME HAVING COUNT(*)=1) one ON one.CONSTRAINT_NAME=k.CONSTRAINT_NAME
                             WHERE k.TABLE_SCHEMA=%s AND k.TABLE_NAME=%s AND k.REFERENCED_TABLE_NAME IS NOT NULL""", (cfg.database, t, cfg.database, t))
                self.fks[t] = [(r[0], r[1]) for r in c.fetchall()]
                if not self.keys[t]:
                    log(f"table {t} has no primary key: its rows are identified by their content, and paging it is not stable while it changes")

    def doc_id(self, table, row):
        key = self.keys[table]
        if not key:
            digest = hashlib.blake2b(json.dumps(row, sort_keys=True).encode(), digest_size=12).hexdigest()
            return f"{table}/{digest}"
        return f"{table}/" + ",".join(key_part(row.get(k)) for k in key)

    def item(self, table, row):
        """One row as one item. `row` maps column names to text."""
        s = self.cfg.table(table)
        perm_col = s.get("permission_column")
        allow = labels_of(row.get(perm_col)) if perm_col else list(s.get("allow") or [])
        hidden = set(s.get("exclude_columns") or []) | ({perm_col} if perm_col else set())
        # Nothing from a hidden column leaves, as content or in attributes.
        visible = {k: v for k, v in row.items() if k not in hidden}
        attrs = {"table": table}
        subject_col = s.get("subject_column")
        if subject_col and visible.get(subject_col):
            attrs["subject"] = visible[subject_col]
        names = [visible[c] for c in s.get("name_columns") or [] if visible.get(c) and visible[c].strip()]
        if names:
            attrs["pii_names"] = "\u001f".join(names)
        edges = [{"kind": col, "to": f"{ref}/{key_part(visible[col])}", "method": "foreign_key", "span": f"{table}.{col}"}
                 for col, ref in self.fks.get(table, []) if visible.get(col) is not None]
        if edges:
            attrs["edges"] = json.dumps(edges)
        doc_id = self.doc_id(table, row)
        permissions = {"allow": sorted(set(allow)), "deny": []}
        body = json.dumps(visible, sort_keys=True).encode()
        version = hashlib.sha256(body + json.dumps([permissions, attrs], sort_keys=True).encode()).hexdigest()[:24]
        # An item with an empty `allow` list is held by Arien-One and never published.
        return {"id": doc_id, "version": version, "name": f"{table}.json", "title": doc_id,
                "permissions": permissions, "attrs": attrs, "content_base64": base64.b64encode(body).decode()}


class Connector:
    def __init__(self, cfg):
        self.cfg = cfg
        self._conn = None
        self._schema = None

    # Connections are reopened when they drop; nothing else is kept between calls.
    def conn(self):
        if self._conn is not None:
            try:
                self._conn.ping()
                return self._conn
            except pymysql.err.Error:
                self._conn = None
        self._conn = self.cfg.connect()
        return self._conn

    def schema(self, refresh=False):
        if self._schema is None or refresh:
            self._schema = Schema(self.cfg, self.conn())
        return self._schema

    def binlog_problems(self):
        """What stops the connector reading the binary log, as statements to fix it."""
        want = {"log_bin": "ON", "binlog_format": "ROW", "binlog_row_image": "FULL", "binlog_row_metadata": "FULL", "version": ""}
        have = {}
        with self.conn().cursor() as c:
            for name in want:
                c.execute("SHOW VARIABLES LIKE %s", (name,))
                r = c.fetchone()
                have[name] = (r[1] if r else "").upper()
            c.execute("SHOW GRANTS")
            grants = " ".join(r[0].upper() for r in c.fetchall())
        problems = []
        if have["log_bin"] not in ("ON", "1"):
            problems.append("binary logging is off: start the server with log_bin enabled")
        if have["binlog_format"] != "ROW":
            problems.append("SET GLOBAL binlog_format = 'ROW' (and in the server configuration)")
        if have["binlog_row_image"] != "FULL":
            problems.append("SET GLOBAL binlog_row_image = 'FULL' (and in the server configuration)")
        # MySQL 8 names a row's columns in the binary log only with full row metadata;
        # without it every value arrives unnamed. Found defect: rows arrived empty.
        if "MARIADB" not in have["version"] and have["binlog_row_metadata"] != "FULL":
            problems.append("SET GLOBAL binlog_row_metadata = 'FULL' (and in the server configuration)")
        replicates = "ALL PRIVILEGES" in grants or ("REPLICATION SLAVE" in grants or "REPLICATION REPLICA" in grants)
        if not problems and (self.position() is None or not replicates):
            problems.append(f"GRANT REPLICATION CLIENT, REPLICATION SLAVE ON *.* TO '{self.cfg.user}'")
        return problems

    def position(self):
        """The current end of the binary log, or None when this user may not read it."""
        with self.conn().cursor() as c:
            for stmt in ("SHOW BINARY LOG STATUS", "SHOW MASTER STATUS"):
                try:
                    c.execute(stmt)
                    r = c.fetchone()
                    return {"file": r[0], "pos": int(r[1])} if r else None
                except pymysql.err.MySQLError:
                    continue
        return None

    def rows(self, table, where="", args=(), order=True, limit=None, offset=None):
        sch = self.schema()
        cols = sch.columns[table]
        sql = "SELECT " + ", ".join(f"`{c}`" for c in cols) + f" FROM `{table}`"
        if where:
            sql += " WHERE " + where
        if order:
            sql += " ORDER BY " + ", ".join(f"`{c}`" for c in (sch.keys[table] or cols))
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        if offset:
            sql += f" OFFSET {int(offset)}"
        with self.conn().cursor() as c:
            c.execute(sql, args)
            return [{col: text(v) for col, v in zip(cols, r)} for r in c.fetchall()]

    # Contract calls

    def describe(self, _):
        caps = ["snapshot", "fetch", "check"]
        problems = self.binlog_problems()
        if problems:
            log("changes are not streamed, so Arien-One will poll. To stream them: " + "; ".join(problems))
        else:
            caps.append("changes")
        if self.cfg.principals_query:
            caps.append("principals")
        if all(self.cfg.table(t).get("permission_column") or self.cfg.table(t).get("allow") for t in self.schema().tables):
            caps.append("query")
        out = {"name": "mysql", "version": VERSION, "contract": CONTRACT, "capabilities": caps}
        if problems:
            out["problems"] = ["changes are not streamed, so Arien-One polls. To stream them: " + p for p in problems]
        return out

    def snapshot(self, params):
        sch = self.schema(refresh=params.get("cursor") is None)
        cur = json.loads(params["cursor"]) if params.get("cursor") else {"t": 0, "after": None, "offset": 0, "start": self.position()}
        items = []
        while cur["t"] < len(sch.tables) and len(items) < self.cfg.page_size:
            table = sch.tables[cur["t"]]
            key = sch.keys[table]
            room = self.cfg.page_size - len(items)
            if key:
                where, args = "", ()
                if cur["after"] is not None:
                    where = "(" + ", ".join(f"`{k}`" for k in key) + ") > (" + ", ".join(["%s"] * len(key)) + ")"
                    args = tuple(cur["after"])
                batch = self.rows(table, where, args, limit=room)
                if batch:
                    cur["after"] = [batch[-1][k] for k in key]
            else:
                batch = self.rows(table, limit=room, offset=cur["offset"])
                cur["offset"] += len(batch)
            items += [sch.item(table, r) for r in batch]
            if len(batch) < room:
                cur.update(t=cur["t"] + 1, after=None, offset=0)
        done = cur["t"] >= len(sch.tables)
        out = {"items": items, "next_cursor": json.dumps(cur, sort_keys=True), "done": done}
        if done and cur.get("start"):
            # Where streaming should begin so nothing committed during the snapshot is
            # missed. Runtimes that read it start `changes` here (see README).
            out["changes_cursor"] = json.dumps(cur["start"], sort_keys=True)
        return out

    def find(self, doc_id):
        table, _, rest = doc_id.partition("/")
        sch = self.schema()
        if table not in sch.columns:
            return None
        key = sch.keys[table]
        if key:
            values = [urllib.parse.unquote(v) for v in rest.split(",")]
            if len(values) != len(key):
                return None
            rows = self.rows(table, " AND ".join(f"`{k}` = %s" for k in key), tuple(values), order=False, limit=1)
            return (table, rows[0]) if rows else None
        for r in self.rows(table):
            if sch.doc_id(table, r) == doc_id:
                return table, r
        return None

    def fetch(self, params):
        found = self.find(params["id"])
        if not found:
            raise LookupError(f"no row {params['id']}")
        it = self.schema().item(*found)
        return {"content_base64": it["content_base64"], "name": it["name"]}

    def changes(self, params):
        from pymysqlreplication import BinLogStreamReader
        from pymysqlreplication.event import RotateEvent, XidEvent, QueryEvent
        from pymysqlreplication.row_event import DeleteRowsEvent, UpdateRowsEvent, WriteRowsEvent

        if not params.get("cursor"):
            # No cursor: start from now. Rows committed before this were in the snapshot.
            return {"events": [], "next_cursor": json.dumps(self.position(), sort_keys=True)}
        start = json.loads(params["cursor"])
        sch = self.schema()
        tables = set(sch.tables)
        stream = BinLogStreamReader(
            connection_settings=self.cfg.replication_settings(), server_id=self.cfg.server_id,
            log_file=start["file"], log_pos=start["pos"], resume_stream=True, blocking=False,
            pymysql_wrapper=lambda **kw: opened(pymysql.connect, **kw),
            only_events=[WriteRowsEvent, UpdateRowsEvent, DeleteRowsEvent, RotateEvent, XidEvent, QueryEvent],
            only_schemas=[self.cfg.database], only_tables=list(tables))
        # MariaDB is read the same way: by file and position, not by its own GTIDs.
        events, pending, committed = [], [], dict(start)
        current_file = start["file"]
        try:
            for ev in stream:
                if isinstance(ev, RotateEvent):
                    current_file = ev.next_binlog
                    continue
                if isinstance(ev, (WriteRowsEvent, UpdateRowsEvent, DeleteRowsEvent)):
                    if ev.table not in tables:
                        continue
                    for row in ev.rows:
                        pending += self.row_events(ev, row)
                    continue
                # A transaction ends with an XID event, or a COMMIT query for some engines.
                # The cursor only ever moves to the end of a whole transaction.
                if isinstance(ev, XidEvent) or (isinstance(ev, QueryEvent) and ev.query.strip().upper() == "COMMIT"):
                    events += pending
                    pending = []
                    committed = {"file": stream.log_file or current_file, "pos": int(stream.log_pos)}
                    if len(events) >= MAX_EVENTS:
                        break
                elif isinstance(ev, QueryEvent) and re.match(r"\s*(ALTER|CREATE|DROP|RENAME|TRUNCATE)\b", ev.query, re.I):
                    # A schema change: re-read columns and keys before the next rows.
                    sch = self.schema(refresh=True)
                    if re.match(r"\s*TRUNCATE\b", ev.query, re.I):
                        log("a table was truncated: its rows will be removed at the next reconciliation")
        finally:
            stream.close()
        return {"events": events, "next_cursor": json.dumps(committed, sort_keys=True)}

    def row_events(self, ev, row):
        from pymysqlreplication.row_event import DeleteRowsEvent, UpdateRowsEvent
        sch = self.schema()
        table = ev.table
        cols = sch.columns[table]

        def as_text(values):
            unknown = [c for c in values if c not in cols]
            if unknown:
                # Unnamed or unknown columns: sending the row would send nulls. Stop instead.
                raise RuntimeError(f"binary log row for {table} has columns {unknown[:3]} the table does not: set binlog_row_metadata = FULL")
            return {c: text(values.get(c)) for c in cols}

        if isinstance(ev, DeleteRowsEvent):
            return [{"kind": "delete", "id": sch.doc_id(table, as_text(row["values"]))}]
        if isinstance(ev, UpdateRowsEvent):
            before, after = as_text(row["before_values"]), as_text(row["after_values"])
            out = []
            if sch.doc_id(table, before) != sch.doc_id(table, after):
                # A changed primary key, or a table without one: the old item is gone.
                out.append({"kind": "delete", "id": sch.doc_id(table, before)})
            out.append({"kind": "upsert", "item": sch.item(table, after)})
            return out
        return [{"kind": "upsert", "item": sch.item(table, as_text(row["values"]))}]

    def principals(self, params):
        # `principals_query` returns (user id, groups, identities): groups and identities
        # as comma-separated lists or JSON arrays.
        with self.conn().cursor() as c:
            c.execute(self.cfg.principals_query)
            users = []
            for r in c.fetchall():
                def split(v):
                    v = text(v) or ""
                    if v.startswith("["):
                        return [str(x) for x in json.loads(v)]
                    return [x.strip() for x in v.split(",") if x.strip()]
                users.append({"id": text(r[0]), "groups": split(r[1] if len(r) > 1 else None), "identities": split(r[2] if len(r) > 2 else None)})
        return {"users": users, "next_cursor": None, "done": True}

    @staticmethod
    def allowed(item, labels):
        p = item["permissions"]
        return bool(labels & set(p["allow"])) and not labels & set(p["deny"])

    def check(self, params):
        labels = set(params["principal"]["labels"])
        sch = self.schema()
        allowed, keyless = [], {}
        for doc_id in params["ids"]:
            table = doc_id.partition("/")[0]
            if table in sch.columns and not sch.keys[table]:
                # A table with no primary key is read once per call, not once per id.
                if table not in keyless:
                    keyless[table] = {sch.doc_id(table, r): r for r in self.rows(table)}
                row = keyless[table].get(doc_id)
                found = (table, row) if row else None
            else:
                found = self.find(doc_id)
            if found and self.allowed(sch.item(*found), labels):
                allowed.append(doc_id)
        return {"allowed": allowed}

    def query(self, params):
        """A search inside MySQL, with the caller's permissions applied before anything returns."""
        labels = set(params["principal"]["labels"])
        words = [w for w in re.findall(r"\w+", params["text"].lower()) if len(w) > 2][:8]
        if not words:
            return {"items": []}
        sch = self.schema()
        hits = []
        for table in sch.tables:
            s = self.cfg.table(table)
            if not (s.get("permission_column") or s.get("allow")):
                continue
            cols = [c for c in sch.columns[table] if c not in (s.get("exclude_columns") or []) and c != s.get("permission_column")]
            clause = " OR ".join(f"LOWER(CAST(`{c}` AS CHAR)) LIKE %s" for c in cols for _ in words)
            args = tuple(f"%{w}%" for _ in cols for w in words)
            # Permissions are applied row by row, so matching rows are read in pages until
            # there are enough the caller may see, or QUERY_SCAN rows have been read.
            readable = []
            for offset in range(0, QUERY_SCAN, 200):
                page = self.rows(table, clause, args, limit=200, offset=offset)
                readable += [r for r in page if self.allowed(sch.item(table, r), labels)]
                if len(page) < 200 or len(readable) >= int(params.get("k", 10)):
                    break
            for r in readable:
                it = sch.item(table, r)
                body = json.dumps({k: v for k, v in r.items() if k in cols}, sort_keys=True)
                score = sum(body.lower().count(w) for w in words)
                it.pop("content_base64")
                it["text"] = body[:1000]
                it["score"] = float(score)
                hits.append(it)
        hits.sort(key=lambda h: -h["score"])
        return {"items": hits[: int(params.get("k", 10))]}


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: mysql_connector.py <config.json>")
    connector = Connector(Config(sys.argv[1]))
    for line in sys.stdin:
        if not line.strip():
            continue
        req = json.loads(line)
        method = req.get("method", "")
        try:
            handler = getattr(connector, method) if method in ("describe", "snapshot", "fetch", "changes", "principals", "check", "query") else None
            if handler is None:
                raise ValueError(f"unknown method {method}")
            reply = {"jsonrpc": "2.0", "id": req["id"], "result": handler(req.get("params") or {})}
        except pymysql.err.OperationalError as e:
            # Too many connections or a lock wait: ask Arien-One to wait and try again.
            if e.args and e.args[0] in (1040, 1203, 1205, 1226):
                reply = {"jsonrpc": "2.0", "id": req["id"], "error": {"code": -32029, "message": str(e), "data": {"retry_after_ms": 2000}}}
            else:
                reply = {"jsonrpc": "2.0", "id": req["id"], "error": {"code": -32000, "message": str(e)}}
        except Exception as e:  # report every failure to the caller instead of dying
            reply = {"jsonrpc": "2.0", "id": req["id"], "error": {"code": -32000, "message": f"{type(e).__name__}: {e}"}}
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()

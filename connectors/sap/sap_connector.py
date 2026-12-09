#!/usr/bin/env python3
"""SAP connector for Arien-One, built to the connector contract, version 1.

Syncs the records of the CDS views its configuration names, from S/4HANA or recent ECC,
through OData only: it never calls ODP over RFC, which SAP Note 3255746 prohibits for
third parties. Changes come from SAP's own delta token per view. SAP keeps no list of who
may read a record, so each record's audience is rebuilt from a mapping of view fields to
authorization object fields, and each user's authorization values come from a small
read-only service the customer's SAP team installs.

Usage: sap_connector.py <config.json>. See README.md and CONNECTOR-CONTRACT.md.
"""
import base64
import hashlib
import itertools
import json
import os
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request

CONTRACT = 1
VERSION = "1.0.0"
MAX_EVENTS = 500  # change events returned per `changes` call
DISPLAY = "03"  # the display activity
HIDDEN = ("__metadata", "ODQ_CHANGEMODE", "ODQ_ENTITYCNTR")
SAFE = "$(),'="  # left as they are in OData query options and key predicates


def log(msg):
    # Standard error is captured into Arien-One's log.
    print(f"sap-connector: {msg}", file=sys.stderr, flush=True)


class RateLimited(Exception):
    """SAP is overloaded or a record is locked: Arien-One waits and asks again."""

    def __init__(self, retry_after_ms, why):
        super().__init__(why)
        self.retry_after_ms = retry_after_ms


def esc(v):
    """A value inside a label or an id: the separators are escaped."""
    return urllib.parse.quote(str(v), safe="")


class Config:
    def __init__(self, path):
        raw = json.load(open(path))
        if "password" in raw:
            sys.exit("sap-connector: a password in the configuration file is refused; name an environment variable in `password_env`")
        self.base = raw["base_url"].rstrip("/")
        self.client = raw.get("sap_client")
        self.user = raw.get("user")
        self.password = os.environ.get(raw.get("password_env", "SAP_PASSWORD"), "")
        self.client_cert = raw.get("client_cert")
        self.client_key = raw.get("client_key")
        self.ca = raw.get("ca")
        self.views = raw["views"]
        self.auth_service = raw.get("auth_service")
        self.page_size = int(raw.get("page_size", 500))


class OData:
    """OData v2 calls in JSON, with throttling and locks passed back to Arien-One."""

    def __init__(self, cfg):
        self.cfg = cfg
        ctx = ssl.create_default_context(cafile=cfg.ca) if cfg.ca else ssl.create_default_context()
        if cfg.client_cert:
            ctx.load_cert_chain(cfg.client_cert, cfg.client_key)
        self.opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx))

    def url(self, path, query=None):
        q = dict(query or {})
        q["$format"] = "json"
        if self.cfg.client:
            q["sap-client"] = self.cfg.client
        return f"{self.cfg.base}{path}?{urllib.parse.urlencode(q, safe=SAFE, quote_via=urllib.parse.quote)}"

    def get(self, url, headers=None):
        h = {"Accept": "application/json", **(headers or {})}
        if self.cfg.user:
            h["Authorization"] = "Basic " + base64.b64encode(f"{self.cfg.user}:{self.cfg.password}".encode()).decode()
        try:
            with self.opener.open(urllib.request.Request(url, headers=h), timeout=120) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            if e.code in (429, 503, 423):
                wait = e.headers.get("Retry-After", "")
                raise RateLimited(int(wait) * 1000 if wait.isdigit() else 5_000, f"SAP answered {e.code} for {url}")
            if e.code == 404:
                raise LookupError(f"not found: {url}")
            raise RuntimeError(f"{e.code} from {url}: {e.read()[:300].decode(errors='replace')}")


class View:
    """One configured CDS view: its entity set, key, delta support and permission mapping."""

    def __init__(self, raw):
        self.service = raw["service"].rstrip("/")
        self.entity_set = raw["entity_set"]
        self.key = raw["key"]
        self.delta = bool(raw.get("delta", False))
        # [{"object": "V_VBAK_VKO", "fields": {"VKORG": "SalesOrganization", ...}}]
        self.mapping = raw.get("mapping") or []
        self.subject_field = raw.get("subject_field")

    def doc_id(self, rec):
        return f"{self.entity_set}/" + ",".join(esc(rec.get(k, "")) for k in self.key)

    def labels(self, rec):
        """Who may read the record, from its mapped fields. For n checked
        fields there are 2^n labels, one with `*` in each combination of positions, since
        a user may hold a wildcard. Several objects are joined with "or"."""
        out = set()
        for m in self.mapping:
            fields = sorted(m["fields"].items())
            values = [esc(rec.get(view_field, "")) for _, view_field in fields]
            for stars in itertools.product((False, True), repeat=len(fields)):
                parts = [f"{auth}={'*' if star else v}" for (auth, _), v, star in zip(fields, values, stars)]
                out.add(f"group:sap:{m['object']}:" + ";".join(parts))
        return sorted(out)

    def item(self, rec):
        body = {k: v for k, v in rec.items() if k not in HIDDEN}
        # A view with no mapping has no permissions, so Arien-One holds it.
        permissions = {"allow": self.labels(rec), "deny": []} if self.mapping else None
        attrs = {"view": self.entity_set}
        if self.subject_field and rec.get(self.subject_field):
            attrs["subject"] = str(rec[self.subject_field])
        content = json.dumps(body, sort_keys=True, default=str).encode()
        version = hashlib.sha256(content + json.dumps([permissions, attrs], sort_keys=True).encode()).hexdigest()[:24]
        return {"id": self.doc_id(rec), "version": version, "name": f"{self.entity_set}.json", "title": self.doc_id(rec),
                "permissions": permissions, "attrs": attrs, "content_base64": base64.b64encode(content).decode()}


def results(page):
    d = page.get("d", {})
    return d.get("results", d if isinstance(d, list) else [])


class Connector:
    def __init__(self, cfg):
        self.cfg = cfg
        self.odata = OData(cfg)
        self.views = [View(v) for v in cfg.views]

    def describe(self, _):
        caps = ["snapshot", "fetch"]
        problems = []
        no_delta = [v.entity_set for v in self.views if not v.delta]
        if no_delta:
            # Polling, because a view has no delta.
            problems.append(f"changes are not streamed, so Arien-One polls: no delta for {', '.join(no_delta)}")
        else:
            caps.append("changes")
        unmapped = [v.entity_set for v in self.views if not v.mapping]
        if unmapped:
            problems.append(f"no permission mapping for {', '.join(unmapped)}: their records are held")
        if self.cfg.auth_service:
            caps += ["principals", "check"]
        out = {"name": "sap", "version": VERSION, "contract": CONTRACT, "capabilities": caps}
        if problems:
            out["problems"] = problems
        return out

    def snapshot(self, params):
        """Each view in pages. A view with delta is read with change tracking requested, so
        its last page carries SAP's delta link: that is where `changes` begins."""
        cur = json.loads(params["cursor"]) if params.get("cursor") else {"v": 0, "next": None, "deltas": {}}
        items = []
        while cur["v"] < len(self.views) and not items:
            view = self.views[cur["v"]]
            headers = {"Prefer": "odata.track-changes"} if view.delta else {}
            page = self.odata.get(cur["next"] or self.odata.url(f"{view.service}/{view.entity_set}", {"$top": self.cfg.page_size}), headers)
            items += [view.item(r) for r in results(page) if r.get("ODQ_CHANGEMODE") != "D"]
            d = page.get("d", {})
            if d.get("__next"):
                cur["next"] = d["__next"]
            else:
                if view.delta and d.get("__delta"):
                    cur["deltas"][view.entity_set] = d["__delta"]
                cur.update(v=cur["v"] + 1, next=None)
        done = cur["v"] >= len(self.views)
        out = {"items": items, "next_cursor": json.dumps(cur, sort_keys=True), "done": done}
        if done and all(v.delta for v in self.views):
            out["changes_cursor"] = json.dumps(cur["deltas"], sort_keys=True)
        return out

    def view_of(self, doc_id):
        entity_set, _, rest = doc_id.partition("/")
        view = next((v for v in self.views if v.entity_set == entity_set), None)
        if not view:
            raise LookupError(f"no view {entity_set}")
        values = [urllib.parse.unquote(x) for x in rest.split(",")]
        return view, dict(zip(view.key, values))

    def record(self, doc_id):
        view, key = self.view_of(doc_id)
        keys = ",".join(f"{k}='{v.replace(chr(39), chr(39) * 2)}'" for k, v in key.items())
        predicate = urllib.parse.quote(keys, safe=SAFE)
        page = self.odata.get(self.odata.url(f"{view.service}/{view.entity_set}({predicate})"))
        return view, page.get("d", {})

    def fetch(self, params):
        view, rec = self.record(params["id"])
        it = view.item(rec)
        return {"content_base64": it["content_base64"], "name": it["name"]}

    def changes(self, params):
        if not params.get("cursor"):
            # No cursor: open a delta per view from now. Records before it were in the snapshot.
            deltas = {}
            for v in self.views:
                page = self.odata.get(self.odata.url(f"{v.service}/{v.entity_set}", {"$top": 0}), {"Prefer": "odata.track-changes"})
                deltas[v.entity_set] = page.get("d", {}).get("__delta")
            return {"events": [], "next_cursor": json.dumps(deltas, sort_keys=True)}
        deltas = json.loads(params["cursor"])
        events = []
        for view in self.views:
            link = deltas.get(view.entity_set)
            while link and len(events) < MAX_EVENTS:
                page = self.odata.get(link)
                for rec in results(page):
                    # Deletes arrive as delete images where SAP produces them.
                    if rec.get("ODQ_CHANGEMODE") == "D":
                        events.append({"kind": "delete", "id": view.doc_id(rec)})
                    else:
                        events.append({"kind": "upsert", "item": view.item(rec)})
                d = page.get("d", {})
                # A timestamp delta may send a record twice; upserts make that harmless.
                link = d.get("__next") or d.get("__delta")
                deltas[view.entity_set] = link
                if not d.get("__next"):
                    break
        return {"events": events, "next_cursor": json.dumps(deltas, sort_keys=True)}

    # The authorization service: `Users` (UserName, Email) and `UserValues` (UserName,
    # Object, Auth, Field, Value), and the function `AuthorityCheck`. See README.md.

    def objects(self):
        return sorted({m["object"] for v in self.views for m in v.mapping})

    def principals(self, params):
        """Each user's authorization values for the mapped objects, as groups.
        One authorization of an object gives every combination of its values for the
        mapped fields; it counts only where it allows display."""
        svc = self.cfg.auth_service
        users = {}
        for page in self.pages(self.odata.url(f"{svc}/Users")):
            for u in results(page):
                users[u["UserName"]] = {"id": (u.get("Email") or f"sap:{u['UserName']}").lower(), "groups": set(), "identities": [f"sap:user:{u['UserName']}"]}
        fields_of = {}
        for v in self.views:
            for m in v.mapping:
                fields_of.setdefault(m["object"], set()).update(m["fields"])
        for obj in self.objects():
            held = {}
            flt = f"Object eq '{obj}'"
            for page in self.pages(self.odata.url(f"{svc}/UserValues", {"$filter": flt})):
                for r in results(page):
                    if r.get("High"):
                        # A range of values can't be written as labels; it grants nothing.
                        log(f"{r['UserName']} holds a range for {obj}.{r['Field']}; only exact values and `*` are mapped, so it grants nothing here")
                        continue
                    held.setdefault((r["UserName"], r["Auth"]), {}).setdefault(r["Field"], set()).add(r["Value"])
            for (uname, _), values in held.items():
                u = users.get(uname)
                acts = values.get("ACTVT", {DISPLAY})
                if not u or not (DISPLAY in acts or "*" in acts):
                    continue
                fields = sorted(fields_of[obj])
                if any(f not in values for f in fields):
                    continue  # an authorization missing a checked field allows nothing
                for combo in itertools.product(*[sorted(values[f]) for f in fields]):
                    if any(not plain(x) for x in combo):
                        log(f"{uname} holds a pattern for {obj}; only exact values and `*` are mapped, so it grants nothing here")
                        continue
                    u["groups"].add(f"sap:{obj}:" + ";".join(f"{f}={x if x == '*' else esc(x)}" for f, x in zip(fields, combo)))
        return {"users": [{**u, "groups": sorted(u["groups"])} for u in users.values()], "next_cursor": None, "done": True}

    def pages(self, url):
        while url:
            page = self.odata.get(url)
            yield page
            url = page.get("d", {}).get("__next")

    def check(self, params):
        """SAP's own authority check for the named user: a record is
        readable when the user passes the check for any of its mapped objects."""
        labels = params["principal"]["labels"]
        user = next((l.split(":", 2)[2] for l in labels if l.startswith("sap:user:")), None)
        allowed = []
        for doc_id in params["ids"]:
            try:
                view, rec = self.record(doc_id)
            except LookupError:
                continue
            if not view.mapping:
                continue
            if user is None:
                # A group label has no SAP user to ask about: it reads what it labels.
                if set(labels) & set(view.labels(rec)):
                    allowed.append(doc_id)
                continue
            for m in view.mapping:
                values = ";".join(f"{f}={esc(rec.get(vf, ''))}" for f, vf in sorted(m["fields"].items()))
                q = {"UserName": f"'{user}'", "Object": f"'{m['object']}'", "Values": f"'{values}'", "Activity": f"'{DISPLAY}'"}
                if self.odata.get(self.odata.url(f"{self.cfg.auth_service}/AuthorityCheck", q)).get("d", {}).get("Allowed"):
                    allowed.append(doc_id)
                    break
        return {"allowed": allowed}


def plain(value):
    """An exact value or the full wildcard: what labels can express."""
    return value == "*" or not any(c in value for c in "*+")


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: sap_connector.py <config.json>")
    connector = Connector(Config(sys.argv[1]))
    for line in sys.stdin:
        if not line.strip():
            continue
        req = json.loads(line)
        method = req.get("method", "")
        try:
            handler = getattr(connector, method) if method in ("describe", "snapshot", "fetch", "changes", "principals", "check") else None
            if handler is None:
                raise ValueError(f"unknown method {method}")
            reply = {"jsonrpc": "2.0", "id": req["id"], "result": handler(req.get("params") or {})}
        except RateLimited as e:
            reply = {"jsonrpc": "2.0", "id": req["id"], "error": {"code": -32029, "message": str(e), "data": {"retry_after_ms": e.retry_after_ms}}}
        except Exception as e:  # report every failure to the caller instead of dying
            reply = {"jsonrpc": "2.0", "id": req["id"], "error": {"code": -32000, "message": f"{type(e).__name__}: {e}"}}
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()

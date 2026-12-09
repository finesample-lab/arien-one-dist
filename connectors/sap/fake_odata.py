#!/usr/bin/env python3
"""A stand-in for SAP Gateway OData, for testing the SAP connector.

It serves CDS view entity sets (paged with `$skiptoken`, change tracking with
`!deltatoken`, delete images with ODQ_CHANGEMODE 'D') and the read-only authorization
service the connector expects (Users, UserValues, AuthorityCheck), from a JSON state
file the test writes and changes; the file is read again on every request.
AuthorityCheck follows SAP's rules, ranges and patterns included, so it can disagree
with a mapping that can't express them. Usage: fake_odata.py <state.json> <port file>.
"""
import base64
import fnmatch
import json
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE = sys.argv[1]
PAGE = 2
AUTH_SERVICE = "/sap/opu/odata/sap/ZARIEN_AUTH_SRV"
lock = threading.Lock()


def state():
    with lock:
        return json.load(open(STATE))


def save(s):
    with lock:
        json.dump(s, open(STATE, "w"))


def value_ok(held, value):
    """SAP's rule for one field: an exact value, `*`, a pattern such as `10*`, or a range."""
    for h in held:
        if h.get("High"):
            if h["Value"] <= value <= h["High"]:
                return True
        elif h["Value"] == "*" or h["Value"] == value or ("*" in h["Value"] and fnmatch.fnmatchcase(value, h["Value"])):
            return True
    return False


def authority_check(s, user, obj, values, activity):
    instances = {}
    for r in s["values"]:
        if r["UserName"] == user and r["Object"] == obj:
            instances.setdefault(r["Auth"], {}).setdefault(r["Field"], []).append(r)
    wanted = dict(p.split("=", 1) for p in values.split(";") if p)
    for fields in instances.values():
        if "ACTVT" in fields and not value_ok(fields["ACTVT"], activity):
            continue
        if all(f in fields and value_ok(fields[f], urllib.parse.unquote(v)) for f, v in wanted.items()):
            return True
    return False


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if code == 429:
            self.send_header("Retry-After", "0")
        self.end_headers()
        self.wfile.write(data)

    def base(self):
        return f"http://{self.headers['Host']}"

    def do_GET(self):
        s = state()
        want = "Basic " + base64.b64encode(f"{s['user']}:{s['password']}".encode()).decode()
        if self.headers.get("Authorization") != want:
            return self.send(401, {"error": {"message": {"value": "not authorized"}}})
        if s.get("busy", 0) > 0:
            s["busy"] -= 1
            s["refused"] = s.get("refused", 0) + 1
            save(s)
            return self.send(429, {"error": {"message": {"value": "too many requests"}}})
        url = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(url.path)
        query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        if path.startswith(AUTH_SERVICE + "/"):
            return self.auth(s, path[len(AUTH_SERVICE) + 1:], query)
        for set_path, view in s["views"].items():
            if path == set_path:
                return self.collection(s, set_path, view, query)
            if path.startswith(set_path + "(") and path.endswith(")"):
                key = dict(p.split("=", 1) for p in path[len(set_path) + 1:-1].split(","))
                rec = view["records"].get(",".join(key[k].strip("'").replace("''", "'") for k in view["key"]))
                return self.send(200, {"d": rec}) if rec else self.send(404, {"error": {}})
        self.send(404, {"error": {"message": {"value": f"no {path}"}}})

    def collection(self, s, set_path, view, query):
        records = view["records"]
        high = max([r.get("seq", 0) for r in records.values()] + list(view.get("deleted", {}).values()) + [0])
        delta = f"{self.base()}{set_path}?!deltatoken='{high}'"
        if "!deltatoken" in query:
            # Changes after the token, including delete images, then a new delta link.
            since = int(query["!deltatoken"].strip("'"))
            out = [dict(r, ODQ_CHANGEMODE="U") for r in records.values() if r.get("seq", 0) > since]
            out += [{**dict(zip(view["key"], k.split(","))), "ODQ_CHANGEMODE": "D"} for k, seq in view.get("deleted", {}).items() if seq > since]
            return self.send(200, {"d": {"results": out, "__delta": delta}})
        if query.get("$top") == "0":
            return self.send(200, {"d": {"results": [], **({"__delta": delta} if view["delta"] else {})}})
        rows = [records[k] for k in sorted(records)]
        skip = int(query.get("$skiptoken", "0"))
        page = rows[skip: skip + PAGE]
        d = {"results": page}
        if skip + PAGE < len(rows):
            d["__next"] = f"{self.base()}{set_path}?$skiptoken={skip + PAGE}&$format=json"
        elif view["delta"] and "odata.track-changes" in (self.headers.get("Prefer") or ""):
            d["__delta"] = delta
        self.send(200, {"d": d})

    def auth(self, s, rest, query):
        if rest == "Users":
            return self.send(200, {"d": {"results": s["users"]}})
        if rest == "UserValues":
            obj = query.get("$filter", "").split("'")[1]
            return self.send(200, {"d": {"results": [r for r in s["values"] if r["Object"] == obj]}})
        if rest == "AuthorityCheck":
            arg = {k: v.strip("'") for k, v in query.items()}
            return self.send(200, {"d": {"Allowed": authority_check(s, arg["UserName"], arg["Object"], arg["Values"], arg["Activity"])}})
        self.send(404, {"error": {}})


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    with open(sys.argv[2], "w") as f:
        f.write(str(server.server_address[1]))
    server.serve_forever()


if __name__ == "__main__":
    main()

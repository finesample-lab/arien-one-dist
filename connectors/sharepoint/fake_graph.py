#!/usr/bin/env python3
"""A stand-in for Microsoft Graph and SharePoint REST, for testing the SharePoint connector.

It serves what the connector calls (token, sites, drives, delta, permissions, children,
content, users, groups, site groups, effective permissions) from a JSON state file the
test writes and changes; the file is read again on every request. It checks the
certificate-signed client assertion and refuses a client secret, so a connector that
signs in any other way fails. Usage: fake_graph.py <state.json> <port file>.
"""
import base64
import json
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE = sys.argv[1]
PAGE = 2
lock = threading.Lock()


def state():
    with lock:
        return json.load(open(STATE))


def save(s):
    with lock:
        json.dump(s, open(STATE, "w"))


def b64d(part):
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def verify_assertion(s, jwt, audience):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    head, body, sig = jwt.split(".")
    cert = x509.load_pem_x509_certificate(open(s["certificate_path"], "rb").read())
    cert.public_key().verify(b64d(sig), f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
    claims = json.loads(b64d(body))
    header = json.loads(b64d(head))
    thumb = base64.urlsafe_b64encode(cert.fingerprint(hashes.SHA1())).rstrip(b"=").decode()
    return claims["iss"] == s["client_id"] and claims["aud"] == audience and header.get("x5t") == thumb


def effective(drive, item_id):
    """Grants on an item and, unless it breaks inheritance, on every folder above it."""
    out, inherited_from = [], None
    while item_id:
        it = drive[item_id]
        out += [(g, inherited_from) for g in it.get("grants", [])]
        if it.get("inherit") is False:
            break
        item_id = it.get("parent")
        inherited_from = item_id
    return out


def graph_permission(g, inherited):
    p = {"id": json.dumps(g, sort_keys=True), "roles": ["read"]}
    if inherited:
        p["inheritedFrom"] = {"id": inherited}
    if "user" in g:
        p["grantedToV2"] = {"user": {"id": g["user"]}}
    elif "group" in g:
        p["grantedToV2"] = {"group": {"id": g["group"]}}
    elif "siteGroup" in g:
        p["grantedToV2"] = {"siteGroup": {"id": g["siteGroup"]}}
    elif "link" in g:
        p["link"] = {"scope": g["link"]}
        p["grantedToIdentitiesV2"] = [{"user": {"id": u}} for u in g.get("users", [])]
    return p


def view_allowed(s, site_id, drive, item_id, login):
    """SharePoint's own decision: may this login view the item?"""
    upn_of = {u["id"]: u["upn"] for u in s["users"]}
    # SharePoint compares login names without regard to case.
    oid_of = {u["upn"].lower(): u["id"] for u in s["users"]}
    groups = s["site_groups"].get(site_id, {})
    for g, _ in effective(drive, item_id):
        if login.startswith("i:0#.f|membership|"):
            upn = login.split("|")[-1].lower()
            oid = oid_of.get(upn)
            if g.get("user") == oid or (g.get("link") == "users" and oid in g.get("users", [])):
                return True
            if g.get("group") and oid in s["groups"].get(g["group"], []):
                return True
            if g.get("siteGroup") and upn in [m.lower() for m in groups.get(g["siteGroup"], {}).get("members", [])]:
                return True
        elif login.startswith("c:0t.c|tenant|"):
            if g.get("group") == login.split("|")[-1]:
                return True
        elif login.startswith("c:0-.f|rolemanager|spo-grid-all-users"):
            if g.get("link") == "organization":
                return True
        elif g.get("siteGroup") and groups.get(g["siteGroup"], {}).get("title") == login:
            return True
    # Anonymous links grant no named user anything.
    return False


def as_graph(drive_id, item_id, it, path):
    out = {"id": item_id, "name": it.get("name", item_id), "cTag": f"c{it.get('seq', 0)}", "eTag": f"e{it.get('seq', 0)}",
           "parentReference": {"driveId": drive_id, "id": it.get("parent"), "path": path}}
    if it.get("deleted"):
        out["deleted"] = {"state": "deleted"}
    if it.get("folder"):
        out["folder"] = {}
        if it.get("parent") is None:
            out["root"] = {}
    else:
        out["file"] = {}
        out["size"] = len(it.get("content", "").encode())
    return out


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body=b"", ctype="application/json", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def base(self):
        return f"http://{self.headers['Host']}"

    def do_POST(self):
        s = state()
        path = urllib.parse.urlparse(self.path).path
        if path.endswith("/oauth2/v2.0/token"):
            form = urllib.parse.parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode())
            if "client_secret" in form:
                return self.send(401, {"error": "invalid_client", "error_description": "secrets are not accepted"})
            try:
                ok = verify_assertion(s, form["client_assertion"][0], self.base() + path)
            except Exception as e:  # a bad signature or a malformed assertion
                ok = False
                sys.stderr.write(f"fake_graph: assertion refused: {e}\n")
            if not ok:
                return self.send(401, {"error": "invalid_client"})
            return self.send(200, {"access_token": "tok-" + form["scope"][0], "expires_in": 3600})
        if path.endswith("/extractSensitivityLabels"):
            if not self.authorized(s):
                return
            item = path.split("/")[-2]
            label = s.get("labels", {}).get(item)
            return self.send(200, {"labels": [{"sensitivityLabelId": label}] if label else []})
        self.send(404, {"error": "not found"})

    def authorized(self, s):
        if not (self.headers.get("Authorization") or "").startswith("Bearer tok-"):
            self.send(401, {"error": "no token"})
            return False
        if s.get("throttle", 0) > 0:
            s["throttle"] -= 1
            s["throttled"] = s.get("throttled", 0) + 1
            save(s)
            self.send(429, {"error": "throttled"}, headers={"Retry-After": "0.05"})
            return False
        return True

    def do_GET(self):
        s = state()
        if not self.authorized(s):
            return
        url = urllib.parse.urlparse(self.path)
        path, query = urllib.parse.unquote(url.path), urllib.parse.parse_qs(url.query)
        parts = path.strip("/").split("/")
        if parts[0] == "sp":
            return self.sharepoint(s, parts[1], "/".join(parts[2:]), query)
        if parts[0] != "v1.0":
            return self.send(404, {})
        parts = parts[1:]
        if parts[0] == "sites" and len(parts) >= 2:
            key = "/".join(parts[1:])
            if key.endswith("/drives"):
                site = next((v for v in s["sites"].values() if v["id"] == key[: -len("/drives")]), None)
                return self.send(200, {"value": [{"id": d} for d in site["drives"]]}) if site else self.send(404, {})
            site = s["sites"].get(key)
            if not site:
                return self.send(404, {"error": "itemNotFound"})
            return self.send(200, {"id": site["id"], "webUrl": f"{self.base()}/sp/{site['id']}"})
        if parts[0] == "drives":
            drive_id = parts[1]
            drive = s["items"].get(drive_id)
            if drive is None:
                return self.send(404, {})
            if parts[2:] == ["root", "delta"]:
                return self.delta(s, drive_id, drive, query)
            item_id = parts[3]
            it = drive.get(item_id)
            if it is None or it.get("deleted"):
                return self.send(404, {})
            rest = parts[4:]
            if rest == ["permissions"]:
                return self.send(200, {"value": [graph_permission(g, inh) for g, inh in effective(drive, item_id)]})
            if rest == ["children"]:
                kids = [as_graph(drive_id, k, v, "") for k, v in sorted(drive.items()) if v.get("parent") == item_id and not v.get("deleted")]
                return self.send(200, {"value": kids})
            if rest == ["content"]:
                return self.send(200, it.get("content", "").encode(), ctype="application/octet-stream")
            out = as_graph(drive_id, item_id, it, "")
            out["sharepointIds"] = {"listId": f"list-{drive_id}", "listItemId": item_id}
            return self.send(200, out)
        if parts == ["users"]:
            return self.send(200, {"value": [{"id": u["id"], "userPrincipalName": u["upn"]} for u in s["users"]]})
        if parts[0] == "users":
            u = next((u for u in s["users"] if u["id"] == parts[1]), None)
            return self.send(200, {"id": u["id"], "userPrincipalName": u["upn"]}) if u else self.send(404, {})
        if parts == ["groups"]:
            return self.send(200, {"value": [{"id": g} for g in s["groups"]]})
        if parts[0] == "groups":
            members = s["groups"].get(parts[1], [])
            return self.send(200, {"value": [{"id": u["id"], "userPrincipalName": u["upn"]} for u in s["users"] if u["id"] in members]})
        self.send(404, {})

    def delta(self, s, drive_id, drive, query):
        """Items changed after the token, in change order, two to a page. A folder whose
        permissions change is returned alone: like Graph, not the items under it."""
        token = query.get("token", ["0"])[0]
        high = max((v.get("seq", 0) for v in drive.values()), default=0)
        link = f"{self.base()}/v1.0/drives/{drive_id}/root/delta"
        if token == "latest":
            return self.send(200, {"value": [], "@odata.deltaLink": f"{link}?token={high}"})
        changed = sorted(((v.get("seq", 0), k) for k, v in drive.items() if v.get("seq", 0) > int(token)))
        skip = int(query.get("skip", ["0"])[0])
        page = changed[skip: skip + PAGE]
        value = [as_graph(drive_id, k, drive[k], "") for _, k in page]
        out = {"value": value}
        if skip + PAGE < len(changed):
            out["@odata.nextLink"] = f"{link}?token={token}&skip={skip + PAGE}"
        else:
            out["@odata.deltaLink"] = f"{link}?token={high}"
        self.send(200, out)

    def sharepoint(self, s, site_id, rest, query):
        groups = s["site_groups"].get(site_id, {})
        if rest == "_api/web/sitegroups":
            return self.send(200, {"value": [{"Id": int(k), "Title": v["title"], "LoginName": v["title"]} for k, v in groups.items()]})
        if rest.startswith("_api/web/sitegroups/getbyid("):
            gid = rest.split("(")[1].split(")")[0]
            g = groups.get(gid)
            if g is None:
                return self.send(404, {})
            if rest.endswith("/users"):
                return self.send(200, {"value": [{"UserPrincipalName": m, "Email": m} for m in g["members"]]})
            return self.send(200, {"Id": int(gid), "Title": g["title"], "LoginName": g["title"]})
        if "/getusereffectivepermissions" in rest:
            list_id = rest.split("GetById('")[1].split("')")[0]
            item_id = rest.split("/items(")[1].split(")")[0]
            drive = s["items"][list_id[len("list-"):]]
            login = query.get("@u", [""])[0].strip("'")
            allowed = item_id in drive and view_allowed(s, site_id, drive, item_id, login)
            return self.send(200, {"High": "0", "Low": "1" if allowed else "0"})
        self.send(404, {})


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    with open(sys.argv[2], "w") as f:
        f.write(str(server.server_address[1]))
    server.serve_forever()


if __name__ == "__main__":
    main()

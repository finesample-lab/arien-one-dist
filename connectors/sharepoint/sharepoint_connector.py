#!/usr/bin/env python3
"""SharePoint connector for Arien-One, built to the connector contract, version 1.

Syncs the files in the document libraries of the SharePoint sites its configuration
names, through Microsoft Graph. It signs in as an application with a certificate, never
a secret. Every file's effective permissions, inherited ones included, become labels:
Entra users `sharepoint:user:<object id>`, Entra groups `group:entra:<object id>`,
SharePoint site groups `group:sp:<site id>:<group id>`. An anonymous link grants nothing;
an organization-wide link grants only the label configured for it.

Usage: sharepoint_connector.py <config.json>. See README.md and CONNECTOR-CONTRACT.md.
"""
import base64
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

CONTRACT = 1
VERSION = "1.0.0"
MAX_EVENTS = 500  # change events returned per `changes` call
DELTA_PREFER = "deltashowsharingchanges, hierarchicalsharing, deltatraversepermissiongaps, deltashowremovedasdeleted"


def log(msg):
    # Standard error is captured into Arien-One's log.
    print(f"sharepoint-connector: {msg}", file=sys.stderr, flush=True)


class RateLimited(Exception):
    """Graph asked us to slow down: Arien-One waits the time it named and asks again."""

    def __init__(self, retry_after_ms):
        super().__init__(f"Microsoft Graph is throttling; retry after {retry_after_ms} ms")
        self.retry_after_ms = retry_after_ms


class Config:
    def __init__(self, path):
        raw = json.load(open(path))
        if "client_secret" in raw:
            # Certificates only. A secret in the file is refused outright.
            sys.exit("sharepoint-connector: `client_secret` is refused; sign in with a certificate (`certificate_path`, `private_key_path`)")
        self.tenant_id = raw["tenant_id"]
        self.client_id = raw["client_id"]
        self.certificate_path = raw["certificate_path"]
        self.private_key_path = raw["private_key_path"]
        env = raw.get("private_key_password_env")
        self.key_password = os.environ.get(env, "").encode() or None if env else None
        self.sites = raw["sites"]
        self.org_link_label = raw.get("org_link_label")
        self.max_file_bytes = int(raw.get("max_file_bytes", 50 << 20))
        self.sensitivity_labels = raw.get("sensitivity_labels", {})
        self.graph = raw.get("graph_url", "https://graph.microsoft.com/v1.0").rstrip("/")
        self.login = raw.get("login_url", "https://login.microsoftonline.com").rstrip("/")


def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class Auth:
    """Client-credential tokens, signed with the application's certificate."""

    def __init__(self, cfg):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization

        self.cfg = cfg
        cert = x509.load_pem_x509_certificate(open(cfg.certificate_path, "rb").read())
        self.thumbprint = b64url(cert.fingerprint(hashes.SHA1()))
        self.key = serialization.load_pem_private_key(open(cfg.private_key_path, "rb").read(), password=cfg.key_password)
        self.tokens = {}

    def assertion(self, audience):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding

        now = int(time.time())
        header = {"alg": "RS256", "typ": "JWT", "x5t": self.thumbprint}
        claims = {"aud": audience, "iss": self.cfg.client_id, "sub": self.cfg.client_id, "jti": str(uuid.uuid4()), "nbf": now, "exp": now + 600}
        signing = b64url(json.dumps(header).encode()) + "." + b64url(json.dumps(claims).encode())
        signature = self.key.sign(signing.encode(), padding.PKCS1v15(), hashes.SHA256())
        return signing + "." + b64url(signature)

    def token(self, scope):
        held = self.tokens.get(scope)
        if held and held[1] > time.time() + 60:
            return held[0]
        url = f"{self.cfg.login}/{self.cfg.tenant_id}/oauth2/v2.0/token"
        body = urllib.parse.urlencode({
            "grant_type": "client_credentials", "client_id": self.cfg.client_id, "scope": scope,
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": self.assertion(url),
        }).encode()
        reply = json.loads(urllib.request.urlopen(urllib.request.Request(url, data=body, method="POST"), timeout=60).read())
        self.tokens[scope] = (reply["access_token"], time.time() + int(reply.get("expires_in", 3600)))
        return reply["access_token"]


class Graph:
    """Microsoft Graph and SharePoint REST calls, with throttling passed back to Arien-One."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.auth = Auth(cfg)

    def call(self, url, scope="https://graph.microsoft.com/.default", headers=None, raw=False, method="GET"):
        if not url.startswith("http"):
            url = self.cfg.graph + url
        req = urllib.request.Request(url, method=method, data=b"" if method == "POST" else None,
                                     headers={"Authorization": "Bearer " + self.auth.token(scope), "Accept": "application/json;odata=nometadata", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                data = r.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 503):
                # The wait Graph named, as the contract's rate-limit error.
                wait = e.headers.get("Retry-After", "")
                raise RateLimited(int(float(wait) * 1000) if wait.replace(".", "", 1).isdigit() else 10_000)
            if e.code == 404:
                raise LookupError(f"not found: {url}")
            raise RuntimeError(f"{e.code} from {url}: {e.read()[:300].decode(errors='replace')}")
        return data if raw else json.loads(data or b"{}")

    def pages(self, url, **kw):
        """Every page of a collection, following `@odata.nextLink`."""
        while url:
            page = self.call(url, **kw)
            yield page
            url = page.get("@odata.nextLink")


def sp_scope(web_url):
    return f"https://{urllib.parse.urlparse(web_url).netloc}/.default"


class Connector:
    def __init__(self, cfg):
        self.cfg = cfg
        self.graph = Graph(cfg)
        self._sites = None
        self._upn = {}

    # Sites and libraries

    def sites(self):
        """The configured sites that can be read, and the ones that can't."""
        if self._sites is None:
            found, missing = [], []
            for s in self.cfg.sites:
                try:
                    site = self.graph.call(f"/sites/{s}")
                    found.append({"name": s, "id": site["id"], "web": site["webUrl"]})
                except (LookupError, RuntimeError) as e:
                    missing.append(f"site `{s}` can't be read: {e}")
            self._sites = (found, missing)
        return self._sites

    def drives(self):
        out = []
        for site in self.sites()[0]:
            for page in self.graph.pages(f"/sites/{site['id']}/drives"):
                out += [[site["id"], d["id"]] for d in page.get("value", [])]
        return out

    def site(self, site_id):
        return next(s for s in self.sites()[0] if s["id"] == site_id)

    # Permissions

    def labels(self, site_id, perm):
        """The labels one Graph permission grants. Anonymous links grant nothing."""
        link = perm.get("link") or {}
        if link.get("scope") == "anonymous":
            return []
        if link.get("scope") == "organization":
            # Only the configured label, and nothing while none is configured.
            return [self.cfg.org_link_label] if self.cfg.org_link_label else []
        grantees = []
        if perm.get("grantedToV2"):
            grantees.append(perm["grantedToV2"])
        grantees += perm.get("grantedToIdentitiesV2") or []
        out = []
        for g in grantees:
            if (g.get("siteGroup") or {}).get("id"):
                out.append(f"group:sp:{site_id}:{g['siteGroup']['id']}")
            elif (g.get("group") or {}).get("id"):
                out.append(f"group:entra:{g['group']['id']}")
            elif (g.get("user") or {}).get("id"):
                out.append(f"sharepoint:user:{g['user']['id']}")
        return out

    def permissions(self, site_id, drive_id, item_id):
        """The item's effective permissions, inherited ones included."""
        allow = set()
        for page in self.graph.pages(f"/drives/{drive_id}/items/{item_id}/permissions"):
            for perm in page.get("value", []):
                allow.update(self.labels(site_id, perm))
        return {"allow": sorted(allow), "deny": []}

    def item(self, site_id, drive_id, it):
        """One file as one item, its permissions read from the file itself."""
        perms = self.permissions(site_id, drive_id, it["id"])
        attrs = {"site": site_id, "path": (it.get("parentReference") or {}).get("path", "")}
        if it.get("webUrl"):
            attrs["web_url"] = it["webUrl"]
        level = self.data_class(drive_id, it["id"])
        if level:
            attrs["data_class"] = level
        version = hashlib.sha256(json.dumps([it.get("cTag") or it.get("eTag"), perms, attrs], sort_keys=True).encode()).hexdigest()[:24]
        return {"id": f"{drive_id}/{it['id']}", "version": version, "name": it["name"], "title": it["name"], "permissions": perms, "attrs": attrs}

    def data_class(self, drive_id, item_id):
        """A Purview sensitivity label, as the data class configured for it."""
        if not self.cfg.sensitivity_labels:
            return None
        try:
            found = self.graph.call(f"/drives/{drive_id}/items/{item_id}/extractSensitivityLabels", method="POST")
        except (LookupError, RuntimeError):
            return None
        for label in found.get("labels", []):
            level = self.cfg.sensitivity_labels.get(label.get("sensitivityLabelId"))
            if level:
                return level
        return None

    def folder_hash(self, site_id, drive_id, folder_id):
        return hashlib.sha256(json.dumps(self.permissions(site_id, drive_id, folder_id), sort_keys=True).encode()).hexdigest()[:16]

    def wanted(self, it):
        if "file" not in it or it.get("deleted"):
            return False
        if int(it.get("size") or 0) > self.cfg.max_file_bytes:
            log(f"{it.get('name')} is {it.get('size')} bytes, above max_file_bytes: skipped")
            return False
        return True

    # Contract calls

    def describe(self, _):
        found, missing = self.sites()
        out = {"name": "sharepoint", "version": VERSION, "contract": CONTRACT, "capabilities": ["snapshot", "fetch", "changes", "principals", "check"]}
        if missing:
            out["problems"] = missing
            log("; ".join(missing))
        return out

    def snapshot(self, params):
        """Each library, enumerated by a delta query from the start. The cursor is the
        library's place in that enumeration; the last page names where changes begin."""
        cur = json.loads(params["cursor"]) if params.get("cursor") else {"drives": self.drives(), "i": 0, "link": None, "after": {}, "folders": {}}
        items = []
        while cur["i"] < len(cur["drives"]) and not items:
            site_id, drive_id = cur["drives"][cur["i"]]
            page = self.graph.call(cur["link"] or f"/drives/{drive_id}/root/delta")
            folders = cur["folders"].setdefault(drive_id, {})
            for it in page.get("value", []):
                if "folder" in it and not it.get("deleted") and "root" not in it:
                    folders[it["id"]] = self.folder_hash(site_id, drive_id, it["id"])
                elif self.wanted(it):
                    items.append(self.item(site_id, drive_id, it))
            if page.get("@odata.nextLink"):
                cur["link"] = page["@odata.nextLink"]
            else:
                cur["after"][drive_id] = page.get("@odata.deltaLink")
                cur.update(i=cur["i"] + 1, link=None)
        done = cur["i"] >= len(cur["drives"])
        out = {"items": items, "next_cursor": json.dumps(cur, sort_keys=True), "done": done}
        if done:
            out["changes_cursor"] = json.dumps({d: {"link": cur["after"].get(d), "folders": cur["folders"].get(d, {})} for _, d in cur["drives"]}, sort_keys=True)
        return out

    def fetch(self, params):
        drive_id, _, item_id = params["id"].partition("/")
        meta = self.graph.call(f"/drives/{drive_id}/items/{item_id}")
        content = self.graph.call(f"/drives/{drive_id}/items/{item_id}/content", raw=True)
        return {"content_base64": base64.b64encode(content).decode(), "name": meta.get("name")}

    def changes(self, params):
        if not params.get("cursor"):
            # No cursor: start from now. What exists now was in the snapshot.
            state = {}
            for _, drive_id in self.drives():
                link = None
                for page in self.graph.pages(f"/drives/{drive_id}/root/delta?token=latest"):
                    link = page.get("@odata.deltaLink") or link
                state[drive_id] = {"link": link, "folders": {}}
            return {"events": [], "next_cursor": json.dumps(state, sort_keys=True)}
        state = json.loads(params["cursor"])
        site_of = {d: s for s, d in self.drives()}
        events = []
        for drive_id, st in state.items():
            site_id = site_of.get(drive_id)
            if site_id is None or not st.get("link"):
                continue
            while st["link"] and len(events) < MAX_EVENTS:
                page = self.graph.call(st["link"], headers={"Prefer": DELTA_PREFER})
                for it in page.get("value", []):
                    events += self.events_for(site_id, drive_id, it, st["folders"])
                # The cursor moves only past a page whose events are all returned.
                st["link"] = page.get("@odata.nextLink") or page.get("@odata.deltaLink")
                if page.get("@odata.deltaLink"):
                    break
        return {"events": events, "next_cursor": json.dumps(state, sort_keys=True)}

    def events_for(self, site_id, drive_id, it, folders):
        if it.get("deleted"):
            folders.pop(it["id"], None)
            return [{"kind": "delete", "id": f"{drive_id}/{it['id']}"}] if "folder" not in it else []
        if "folder" in it:
            if "root" in it:
                return []
            # A folder whose permissions or inheritance changed changes every
            # item under it, and delta doesn't list them, so each is reported here.
            now = self.folder_hash(site_id, drive_id, it["id"])
            before = folders.get(it["id"])
            folders[it["id"]] = now
            if before is None or before == now:
                return []
            return [{"kind": "permissions", "id": e["id"], "version": e["version"], "permissions": e["permissions"]} for e in self.under(site_id, drive_id, it["id"], folders)]
        if int(it.get("size") or 0) > self.cfg.max_file_bytes:
            log(f"{it.get('name')} grew above max_file_bytes: removed")
            return [{"kind": "delete", "id": f"{drive_id}/{it['id']}"}]
        # Permissions are read for every item in every page, whether or not
        # Graph marked a sharing change.
        return [{"kind": "upsert", "item": self.item(site_id, drive_id, it)}]

    def under(self, site_id, drive_id, folder_id, folders):
        """Every file below a folder, as items with their permissions read again."""
        out = []
        for page in self.graph.pages(f"/drives/{drive_id}/items/{folder_id}/children"):
            for child in page.get("value", []):
                if "folder" in child:
                    folders[child["id"]] = self.folder_hash(site_id, drive_id, child["id"])
                    out += self.under(site_id, drive_id, child["id"], folders)
                elif self.wanted(child):
                    out.append(self.item(site_id, drive_id, child))
        return out

    def principals(self, params):
        """Entra users with their transitive Entra groups and SharePoint site groups.
        Each user is keyed by their Entra object ID (Graph's `id`, the
        `oid` claim in their tokens), which stays the same when their user principal name
        changes, and is linked to the label its files grant it. SharePoint names site
        group members by user principal name, so those are matched, without regard to
        case, to the object ID."""
        users, oid_of_upn = {}, {}
        for page in self.graph.pages("/users?$select=id,userPrincipalName"):
            for u in page.get("value", []):
                oid = u["id"].lower()
                users[oid] = {"id": oid, "groups": set(), "identities": [f"sharepoint:user:{u['id']}"]}
                if u.get("userPrincipalName"):
                    oid_of_upn[u["userPrincipalName"].lower()] = oid
        for page in self.graph.pages("/groups?$select=id"):
            for g in page.get("value", []):
                for members in self.graph.pages(f"/groups/{g['id']}/transitiveMembers/microsoft.graph.user?$select=id"):
                    for m in members.get("value", []):
                        u = users.get(m["id"].lower())
                        if u:
                            u["groups"].add(f"entra:{g['id']}")
        for site in self.sites()[0]:
            scope = sp_scope(site["web"])
            for group in self.graph.call(site["web"] + "/_api/web/sitegroups", scope=scope).get("value", []):
                members = self.graph.call(f"{site['web']}/_api/web/sitegroups/getbyid({group['Id']})/users", scope=scope).get("value", [])
                for m in members:
                    u = users.get(oid_of_upn.get((m.get("UserPrincipalName") or m.get("Email") or "").lower()))
                    if u:
                        u["groups"].add(f"sp:{site['id']}:{group['Id']}")
        return {"users": [{**u, "groups": sorted(u["groups"])} for u in users.values()], "next_cursor": None, "done": True}

    def login(self, site, label):
        """The SharePoint login name a label stands for, or None."""
        if label.startswith("sharepoint:user:"):
            oid = label.split(":", 2)[2]
            if oid not in self._upn:
                try:
                    self._upn[oid] = self.graph.call(f"/users/{oid}?$select=userPrincipalName").get("userPrincipalName")
                except LookupError:
                    self._upn[oid] = None
            return f"i:0#.f|membership|{self._upn[oid]}" if self._upn[oid] else None
        if label.startswith("group:entra:"):
            return f"c:0t.c|tenant|{label.split(':', 2)[2]}"
        if label.startswith(f"group:sp:{site['id']}:"):
            gid = label.rsplit(":", 1)[1]
            try:
                return self.graph.call(f"{site['web']}/_api/web/sitegroups/getbyid({gid})", scope=sp_scope(site["web"])).get("LoginName")
            except LookupError:
                return None
        if self.cfg.org_link_label and label == self.cfg.org_link_label:
            return "c:0-.f|rolemanager|spo-grid-all-users/" + self.cfg.tenant_id
        return None

    def check(self, params):
        """SharePoint's own effective-permission decision, per item. A
        principal is allowed when any of its labels may view the item."""
        labels = params["principal"]["labels"]
        # A person is asked about as themselves: SharePoint's answer for a user already
        # counts their groups. Otherwise each group label is asked about.
        users = [l for l in labels if l.startswith("sharepoint:user:")]
        labels = users[:1] or labels
        site_of = {d: s for s, d in self.drives()}
        allowed = []
        for doc_id in params["ids"]:
            drive_id, _, item_id = doc_id.partition("/")
            if drive_id not in site_of:
                continue
            site = self.site(site_of[drive_id])
            ids = self.graph.call(f"/drives/{drive_id}/items/{item_id}?$select=sharepointIds").get("sharepointIds") or {}
            for label in labels:
                login = self.login(site, label)
                if not login or not ids.get("listId"):
                    continue
                url = f"{site['web']}/_api/web/lists/GetById('{ids['listId']}')/items({ids['listItemId']})/getusereffectivepermissions(@u)?@u='{urllib.parse.quote(login)}'"
                mask = self.graph.call(url, scope=sp_scope(site["web"]))
                if int(mask.get("Low", "0")) & 0x1:  # ViewListItems
                    allowed.append(doc_id)
                    break
        return {"allowed": allowed}


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: sharepoint_connector.py <config.json>")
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

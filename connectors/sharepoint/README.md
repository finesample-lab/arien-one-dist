# SharePoint connector

Syncs the files in the document libraries of the SharePoint sites you choose into Arien-One, each file with the permissions SharePoint gives it. It's built to the [connector contract](../../CONNECTOR-CONTRACT.md), version 1, through Microsoft Graph.

**Status:** built and tested against a stand-in for Graph (`fake_graph.py`). It has **not yet been run against a real Microsoft 365 tenant**. That and one pilot customer are the next steps.

## What it does

- **One item per file** in each library of each configured site, with the id `<drive id>/<item id>`. Lists, pages and OneDrive personal sites aren't covered yet.
- **Permissions are read from each file**, inherited ones included, and become labels:
  - an Entra user: `sharepoint:user:<object id>`, linked to the person through `principals`;
  - an Entra group: `group:entra:<object id>`;
  - a SharePoint site group: `group:sp:<site id>:<group id>`.
- **Sharing links:** a link for specific people grants those people. An organization-wide link grants only `org_link_label`, and nothing while it's unset. An anonymous link grants nothing. A file reachable only by links that grant nothing is held by Arien-One.
- **Changes** come from a delta query per library, with sharing changes requested. The connector reads every file's permissions in every delta page, because Graph's "sharing changed" marker can't be relied on. When a folder's permissions or inheritance change, Graph returns only the folder, so the connector reports a permissions change for every file under it.
- **`principals`:** Entra users, each keyed by their Entra object ID (Graph's `id`), with their transitive Entra groups and the SharePoint site groups they're in. SharePoint lists site group members by user principal name, so each is matched, ignoring case, to that person's object ID. A person keeps their memberships when their user name changes. Use `user_claim = "oid"` and `group_prefix = "entra:"` in `[identity_provider]` to match these labels. Revoke access by object ID.
- **`check`:** SharePoint's own effective-permission answer for the person, through SharePoint REST.
- **Throttling:** when Graph answers 429 or 503 with `Retry-After`, the connector passes that wait to Arien-One as the contract's rate-limit error.
- **Sensitivity labels:** where `sensitivity_labels` maps Purview label ids to data classes, a labelled file carries that class, so destination clearances apply.
- **No `query`:** Microsoft Search applies a user's permissions only with that user's own token, and Arien-One doesn't hold one.

## Set up in Entra ID

1. Register an application. Upload a certificate. Don't create a client secret: the connector refuses one.
2. Grant application permissions:
   - `Sites.Selected`, then grant the app access on each chosen site.
   - `User.Read.All` and `GroupMember.Read.All`, for `principals`.
   - SharePoint `Sites.Selected` as well, for site groups and effective permissions.
3. Microsoft's guidance says a scanning app needs `Sites.FullControl.All` to read permissions completely through delta. Whether full control granted only on the selected sites is enough remains a pilot question. If it isn't enough, the customer must grant the broader scope knowingly.

## Configure

A JSON file, passed as the only argument (see `example-config.json`):

| Setting | Meaning |
|---|---|
| `tenant_id`, `client_id` | The Entra tenant and the application. |
| `certificate_path`, `private_key_path` | The application's certificate and its private key, as PEM. `private_key_password_env` names an environment variable when the key is encrypted. |
| `sites` | The sites to sync, as `<host>:/sites/<name>`. Only these are read. A site that can't be read is reported in `describe` and on the source's status. |
| `org_link_label` | The label an organization-wide link grants. Leave it `null` to grant nothing. |
| `max_file_bytes` | Larger files are skipped, with the reason logged. 50 MB by default. |
| `sensitivity_labels` | Purview label id to Arien-One data class. |

In Arien-One's configuration:

```toml
[[source]]
id = "sharepoint"
kind = "connector"
collection = "documents"
command = ["python3", "connectors/sharepoint/sharepoint_connector.py", "/etc/arien/sharepoint.json"]
sandbox = true
network = ["graph.microsoft.com:443", "login.microsoftonline.com:443", "contoso.sharepoint.com:443"]
```

The connector uses HTTPS only, so on macOS it runs in the sandbox through the proxy. On Linux a sandboxed source can't declare destinations yet.

## Known limits

- **Group membership changes** don't show in a library's delta. They arrive through `principals`, which Arien-One calls each sync round.
- **A folder's permission change** is caught only when the folder appears in a delta page. The connector keeps each folder's permission fingerprint in its change cursor, so the cursor grows with the number of folders.
- **Effective permissions for an organization-wide link** are asked for as SharePoint's "everyone except external users" principal. Check this during the pilot.

## Tested

Run the connector conformance check from the repository root.

```sh
a-one connector-test -- python3 connectors/sharepoint/sharepoint_connector.py /path/to/sharepoint.json
```

- Conformance and live sync tests against `fake_graph.py` cover: certificate sign-in (the stand-in verifies the signed assertion) and the refusal of a secret, inheritance and broken inheritance, the three label kinds, the three link kinds, a folder's permission change reaching its files, throttling, a delete, a sensitivity label, an unreadable site reported as a problem, and `check` matching SharePoint's decisions person by person.
- **Not yet run against Microsoft Graph itself.**

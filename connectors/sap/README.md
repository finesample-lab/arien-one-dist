# SAP connector

Syncs business records from SAP S/4HANA or recent ECC into Arien-One, one item per record of each configured CDS view, each with an audience rebuilt from SAP's authorizations. It's built to the [connector contract](../../CONNECTOR-CONTRACT.md), version 1.

**Status:** built and tested against a stand-in for SAP Gateway (`fake_odata.py`). It has **not yet been run against a real SAP system**. That's the next step, against an S/4HANA trial with realistic roles. Only the Python standard library is needed.

## Access: OData only

- **SAP Note 3255746 prohibits third-party use of ODP over RFC.** This connector never calls RFC modules. It reads CDS views enabled for extraction through OData, including ODP-based delta through OData.
- **Whether this route is licensed** for the customer's contract is for their SAP team to confirm. It belongs on the onboarding checklist.
- **SAP Datasphere** is outside this connector's current scope.

## What it does

- **One item per record**, with the id `<entity set>/<key values>`, and the record as JSON content. The `ODQ_` bookkeeping fields aren't sent.
- **Changes:** a view marked `delta` is read with change tracking requested. Its last page carries SAP's delta link, and changes are read from there, so nothing changed during the first copy is missed. Delete images (`ODQ_CHANGEMODE = 'D'`) become deletes. A timestamp delta may return a record twice; upserts make that harmless. If any configured view has no delta, `changes` is left out and Arien-One polls.
- **Permissions:** SAP keeps no list of who may read a record, so the connector rebuilds it:
  1. **A mapping per view**, mirroring its CDS access control: which view fields are checked against which authorization object fields, for display (activity `03`).
  2. **Labels per record:** a record in sales organisation 1000 and channel 10 gets `group:sap:V_VBAK_VKO:VKORG=1000;VTWEG=10`, plus every variant with `*` in place of any value, since a user may hold a wildcard. That's 2^n labels for n checked fields.
  3. **Groups per user** from `principals`: a user holding organisation 1000 and every channel gets the group `sap:V_VBAK_VKO:VKORG=1000;VTWEG=*`, which Arien-One holds as the label above.
  4. **Several objects** on one view are joined with "or": a record readable under either gets the labels of both.
  - A view with no mapping is delivered with no permissions, so Arien-One holds its records. `describe` says so.
- **`check`** asks SAP to run its own authority check for the named user, through the authorization service. The conformance kit compares it with the labels, user by user. If they disagree, the source isn't published.
- **Throttling and locks:** answers 429, 503 and 423 become the contract's rate-limit error.

## Install on the SAP side

Only read access is needed. The customer's SAP team installs and reviews:

| Object | Purpose |
|---|---|
| The CDS views to sync, exposed as OData services with extraction enabled (`@Analytics.dataExtraction`) | The records and their delta |
| `ZARIEN_AUTH_SRV`, a read-only OData service | `Users` (UserName, Email), `UserValues` (UserName, Object, Auth, Field, Value, High), and the function `AuthorityCheck(UserName, Object, Values, Activity)` returning `Allowed`. It wraps SAP's own user authorization reads and `AUTHORITY-CHECK` |
| A technical user, for example `ARIEN_READ` | Display access to those services, and nothing else |

`Values` in `AuthorityCheck` is `FIELD=value;FIELD=value`, with each value percent-encoded.

## Configure

A JSON file, passed as the only argument (see `example-config.json`):

| Setting | Meaning |
|---|---|
| `base_url`, `sap_client` | SAP Gateway's address and the client number. |
| `user`, `password_env` | Basic authentication: the user, and the environment variable holding the password. A `password` in the file is refused. |
| `client_cert`, `client_key`, `ca` | Certificate authentication and the CA to trust, instead of or as well as basic authentication. |
| `auth_service` | The path of `ZARIEN_AUTH_SRV`. Without it, `principals` and `check` aren't offered, and no user is granted anything. |
| `views[]` | `service`, `entity_set`, `key` fields, `delta`, an optional `subject_field` naming the person a record is about, and `mapping`: `[{"object": ..., "fields": {auth field: view field}}]`. |

Gateway is often reachable only inside the customer's network, so the connector runs there, next to Arien-One.

## Known limits

- **Ranges and patterns** in a user's authorization values (`1000` to `1999`, `10*`) can't be written as labels. They grant nothing through `principals`, with a log line, and the kit reports the disagreement with SAP's own check. Add exact values, or extend the mapping.
- **Every SAP is configured differently.** Custom views need a mapping written during onboarding. Mappings for common standard sales and finance views are the pilot's job.
- **Records only.** Attachments, document management and facts from SAP are later versions.

## Tested

Run the connector conformance check from the repository root.

```sh
a-one connector-test -- python3 connectors/sap/sap_connector.py /path/to/sap.json
```

- Conformance and live sync tests against `fake_odata.py` cover: labels with wildcard variants, two objects joined with "or", an authorization without display granting nothing, users' values as groups, SAP's check agreeing user by user, a range user making the kit fail, polling for a view without delta, holding for a view without a mapping, delta with an update and a delete image, and refused calls sent again.
- **Not yet run against SAP Gateway itself.**

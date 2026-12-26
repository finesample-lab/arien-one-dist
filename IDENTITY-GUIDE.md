# Setting up permissions with Microsoft Entra ID

Arien-One decides what each person can read from two things: the access rules on each document, and who the person is. This guide connects the second half to Microsoft Entra ID, so the people who sign in to your apps with their work account get exactly the access their Entra groups give them. It also covers the Entra behaviours that most often cause sign-in or access problems, how to recognise them, and how to fix them in Entra.

The same steps apply to any OpenID Connect provider, such as Okta, Auth0, Keycloak or Google. Only the menu names and a few defaults differ.

During a pilot, we work through Part 3 with your Entra administrator in your own tenant before anything moves to production.

## How access is decided

Each document carries labels saying who should read it, such as `group:entra:3f2a…` for an Entra group, taken from SharePoint, a bucket's access list or a permission column in a table. Each person who signs in carries labels too, taken from their token or from the directory a connector syncs. A person sees a document when one of their labels matches one of its labels. Matching happens inside the search, so nothing they can't read ever shapes their results.

Everything in this guide is about making sure the person's labels arrive complete and match the labels on your documents.

## Part 1: Set up Entra

You'll need an Entra administrator for these steps. Note the values as you go; Part 2 uses them.

### 1. Register Arien-One as an application

In the Entra admin centre, open **App registrations** and choose **New registration**. Name it after your deployment, such as "Arien-One (production)". Single tenant is right for most organisations. No redirect address is needed for Arien-One itself.

Note the **Directory (tenant) ID** and the **Application (client) ID**.

### 2. Issue version 2 tokens

In the registration's **Manifest**, set `api.requestedAccessTokenVersion` to `2` and save. Older manifests call this setting `accessTokenAcceptedVersion`. Version 2 tokens name `https://login.microsoftonline.com/<tenant-id>/v2.0` as their issuer and the application ID as their audience. Without this, Entra issues version 1 tokens with a different issuer, and Arien-One rejects them.

### 3. Expose an API

Under **Expose an API**, accept the suggested Application ID URI (`api://<application-id>`) and add a scope such as `access_as_user`, for admins and users. Apps and MCP clients ask Entra for a token with this scope, and that token is the one Arien-One accepts.

### 4. Put groups in the token

Under **Token configuration**, choose **Add groups claim** and select **Security groups**. Then, in **Enterprise applications**, open Arien-One and, under **Single sign-on** or **Properties** depending on your tenant, set the groups claim to **Groups assigned to the application**. Finally, under **Users and groups**, assign the groups whose members should use Arien-One.

Sending only assigned groups keeps tokens small and avoids the 200-group limit described under "Known Entra issues".

If you'd rather grant access by role than by group, define **App roles** such as "Finance reader", assign groups to them, and set `groups_claim = "roles"` in Part 2.

### 5. Require assignment

Under **Enterprise applications**, open Arien-One, then **Properties**, and set **Assignment required** to **Yes**. Only people in the assigned groups can then get a token for Arien-One at all.

## Part 2: Configure Arien-One

```toml
public_url = "https://arien.acme.com"

[identity_provider]
issuer = "https://login.microsoftonline.com/<tenant-id>/v2.0"
audience = "<application-id>"
mcp_audience = "<application-id>"
jwks_uri = "https://login.microsoftonline.com/<tenant-id>/discovery/v2.0/keys"
user_claim = "oid"                    # the person's permanent Entra object ID
groups_claim = "groups"               # or "roles" for app roles
group_prefix = "entra:"               # so token groups match SharePoint's group:entra:<id>
operator_group = "<object id of your Arien-One operators group>"
```

- **`issuer` and `audience`** come from step 1. Use the version 2 issuer, ending in `/v2.0`.
- **`mcp_audience`.** Entra issues tokens for an application, not for a web address, so MCP clients' tokens name the application ID. This setting tells Arien-One to accept that at `/mcp`. Arien-One logs at startup that MCP tokens are bound to the application rather than the address.
- **`jwks_uri`.** Entra signs tokens with keys it changes regularly, and sometimes without warning. Arien-One fetches the current keys from this address, keeps them, and fetches again when a token names a key it hasn't seen.
- **`user_claim`.** Entra's `sub` claim is different for each application, so it can't match other systems. `oid` is the person's object ID, which is the same across your tenant and never changes, even when their name or email address does. The SharePoint connector records people by the same ID. Don't use `preferred_username` or `email` for this: people can change them.
- **`operator_group`.** Entra puts group object IDs in tokens, not names. Copy the ID from the group's overview page.

Restart Arien-One after changing the configuration. It refuses to start if a required setting is missing, and the error names it.

## Part 3: Check that it works

1. **Get a token as a test user.** With the Azure CLI signed in as that user:

   ```sh
   az account get-access-token --scope api://<application-id>/access_as_user --query accessToken -o tsv
   ```

2. **Look at what Entra put in it.** Paste the token into a JWT decoder you trust, such as jwt.ms. Check `iss` ends in `/v2.0`, `aud` is the application ID, `groups` lists the groups you expect, and there's no `_claim_names` entry.

3. **Ask Arien-One what it makes of the token.** As an operator:

   ```sh
   curl -s https://arien.acme.com/v1/admin/identity/check \
     -H "Authorization: Bearer $OPERATOR_TOKEN" \
     -d "{\"token\": \"$TEST_TOKEN\"}"
   ```

   The answer says whether the token is accepted, which check failed if it isn't, and the labels the person would carry. It never echoes the token back.

4. **Search as two people.** Ask the same question with tokens from two users in different groups. Each should see only the documents their groups allow.

If step 2 shows a problem, the fix is in Entra. If step 2 looks right and step 3 refuses the token, the answer names the setting in Part 2 to check.

## Part 4: Documents from SharePoint

The SharePoint connector reads each file's permissions and labels it with the Entra groups and users that may open it. It also syncs each person's group memberships, including nested groups, so a person's access to SharePoint files comes from the same Entra groups SharePoint itself uses. Because memberships come from the directory sync, people in hundreds of groups get their full access to SharePoint files even when their token can't list every group.

See the SharePoint connector's own guide for the Entra permissions the connector needs.

## When someone joins, moves or leaves

- **Joins or changes group.** Their next token carries the new groups. Tokens last about an hour, so a person already signed in sees the change after they sign in again or their app refreshes the token. The directory sync picks up SharePoint memberships on its next run.
- **Leaves.** Disable the account in Entra to stop new sign-ins. Tokens already issued stay valid until they expire. To cut access at once, revoke the person in Arien-One:

  ```sh
  curl -s -X POST https://arien.acme.com/v1/admin/identities/<object-id>/revoke \
    -H "Authorization: Bearer $OPERATOR_TOKEN"
  ```

  Use the person's object ID, the value `user_claim` reads. The server that receives this refuses the person on their next call, and every other server follows within about three seconds. An offboarding script or an Entra lifecycle workflow can make the call for you.

## Known Entra issues

| What you see | What's happening in Entra | Fix |
|---|---|---|
| Every token refused, issuer check failing | Entra is issuing version 1 tokens, whose issuer is `https://sts.windows.net/<tenant-id>/` | Set `api.requestedAccessTokenVersion` to `2` (Part 1, step 2). The change can take a few minutes to apply |
| A token refused, audience check failing | The app asked Entra for a token for another API, often Microsoft Graph. Graph tokens can only be checked by Graph | Request the token with Arien-One's scope, `api://<application-id>/access_as_user` |
| Everyone suddenly refused at once | Entra changed its signing keys | With `jwks_uri` set, Arien-One fetches the new keys by itself. If you supply keys as a file, refresh the file from the keys address |
| A person sees less than they should | They belong to more than 200 groups, so Entra leaves the group list out of the token and adds a `_claim_names` pointer instead | Send only groups assigned to Arien-One, or use app roles (Part 1, step 4). Arien-One logs a warning when a token arrives this way |
| A new group membership doesn't apply | The person's token was issued before the change | Sign out and in again, or wait for the token to refresh. Arien-One never keeps access longer than the token allows |
| A removed person still has access | Their token hasn't expired yet | Revoke them in Arien-One (see "Leaves") |
| Access rules naming people by email don't apply | Entra tokens don't normally include `email_verified`, and Arien-One only trusts an address the provider has verified | Grant by group instead of by email address |
| Operators can't use admin routes | `operator_group` names the group, but tokens carry the group's object ID | Use the object ID |
| Guests from another organisation see nothing | Their groups belong to your tenant, and only groups assigned to Arien-One are sent | Add guests to the assigned groups in your tenant |
| Tokens refused just after issue, or for a minute before expiry | The server's clock is off. Arien-One allows a minute either way | Keep the server's clock in sync |
| Claude or ChatGPT can't complete sign-in | Entra doesn't let clients register themselves, which MCP clients often try first | Register the client in Entra and enter its client ID in the client's connector settings, if the client supports it |

## Telling Entra problems from Arien-One problems

Start with the token. If its issuer, audience, expiry or groups are wrong when you decode it, Entra issued it that way and the fix is in Entra. If the token looks right, the token check route (Part 3, step 3) names the Arien-One setting that disagrees with it. Arien-One also logs each refused token with the check that failed and the token's issuer and audience, never the token itself, so a pattern across many people points straight at the cause.

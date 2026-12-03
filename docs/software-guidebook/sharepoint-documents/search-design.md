# SharePoint document search design

Group-drive discovery, metadata inventory, and document ingestion are implemented. The design below describes query-time reader access, identity binding, and the proposed Studio integration. See [Document ingestion](ingestion.md) for the current API and publication flow.

[ADR-006](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/docs/software-guidebook/adr/ADR-006-document-vector-storage.md) records the original vector storage decision. The [implemented publication flow](processing-and-storage.md#file-publication-and-outcomes) uses TypeDB to activate the generation. [ADR-007](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/docs/software-guidebook/adr/ADR-007-access-first-document-search.md) records the access-first search decision.

## Access-first search

Before every document retrieval request and before every MCP invocation in the Studio flow, call Microsoft Graph as the requesting person. Match the files Graph confirms to the catalogue by `(drive_id, item_id)`. Use that request's confirmed set to constrain local retrieval. An access or identity failure returns an explicit error and releases no document data. If Graph verifies only a subset, return results only for those files and report the incomplete coverage.

This decision accepts additional retrieval latency to check the person's current access on every request. Any broader access requires HAN Legal to determine which people may view which documents. [ADR-007](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/docs/software-guidebook/adr/ADR-007-access-first-document-search.md) records the decision and [issue #21](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/21) holds feature requirements and acceptance criteria.

Microsoft Search `driveItem` results are one candidate for building the accessible set. That approach still requires a successful tenant test and an exact join to stored file identities. The earlier tenant probe returned HTTP 403. If enumeration is incomplete, the design can use a smaller candidate set and verify those file identities directly with delegated Graph access before local retrieval.

Within the verified set, the API can return catalogue metadata and vectorization status. The MCP project-context tool uses annotated project links, and the relevant-passage tool uses the active TypeDB generation to retrieve Qdrant passages with source references.

### Permission observations for future application ingestion

A future application-token ingestion path may retrieve [sharing permissions for each drive item](https://learn.microsoft.com/en-us/graph/api/driveitem-list-permissions?view=graph-rest-1.0) and retain them in PostgreSQL for access governance.
Store these as dated observations keyed by `(drive_id, item_id)` with the collector identity and token mode, permission ID, roles, grantee identifiers, grant or link type and scope, expiration, and a marker for incomplete retrieval.
Do not persist sharing URLs or `shareId` tokens.
Refresh observations when items or grants change, and retain enough history to explain a governance finding.

The permission endpoint returns sharing grants, not a complete user-by-file authorization table.
Under delegated access, a non-owner sees only grants that apply to that caller; an application token may expose broader grants, but the target tenant must be checked before claiming complete coverage.
SharePoint and OneDrive for Business do not return `inheritedFrom` on permission resources, so a permission observation alone does not explain its inheritance path.
Group membership, link conditions, expiration, and later revocation also affect whether a person can use a grant.
Stored observations support governance analysis; the access-first search decision continues to use the requesting user's live delegated Graph results for authorization.
Validate this path by sampling item permission responses under delegated access, then repeat the same sample with an application token if one is provisioned.
Compare grant counts and facets without assuming that either response is a complete effective-access list.

The same delegated Graph sample returned a permission response for all 30 files: 92 permission entries in total, with one link grant and grantee data on all 92 entries. No entry included `inheritedFrom`. These are caller-visible sharing grants; application-token coverage remains untested because no application credential was used.

## Local identity and token handling

The current API establishes the operator's identity through Graph `GET /me` under its interactive delegated credential. For the proposed MCP flow, each local application would use its own delegated credential and permit one user per instance.
The proposed MCP authentication flow compares the signed project JWT's `user_id` with `GET /me` under MCP's current delegated Graph token.
Its retrieval middleware enforces that binding without treating a caller-supplied user ID as authority.
A mismatch or missing Graph credential is an authentication error.
The JWT contains only the user ID and minimal validation claims (`iss`, `aud`, `iat`, and `exp`), with an initially configurable 30-day lifetime; it never carries a Graph token.
Delegated Graph access and refresh tokens are not stored in PostgreSQL or sent between the applications.

Both MCP's local flow and an API token endpoint may invoke the shared token-issuance use case.
The use case derives identity from Graph `/me` and defines claims; infrastructure signs the token.
The API endpoint is intended only for Studio, which must authenticate the request with a separately configured signing key pair.
The JWT signing key pair is separate from Studio's request-authentication key pair, and Studio's private key remains outside browser code.
CORS restricts browser origins but does not authenticate Studio by itself.
`GET /me` belongs to authentication, while file discovery addresses the authenticated user through `GET /users/{user-id}/memberOf`.

A future application credential may be added behind ingestion ports only if the workflow still respects the intended user-visible drive scope.
An app-only token by itself does not establish an individual user's access and cannot replace the user-bound search source.

## Studio data destinations

Studio may store document-derived conversation text in its local chat history and send passages to its configured model endpoint for the approved drives.
It should continue logging token usage, tool names and usage, and the actual LLM response to Langfuse while masking raw document-tool output and repeated passages in generation inputs and agent or chain spans.
[Langfuse span masking](https://langfuse.com/docs/observability/features/masking) is the proposed mechanism; the [Studio MCP callback](https://github.com/AIM-kennisplatformen/studio/blob/e26579b/backend/src/utility/chat_util.py#L75-L87) currently logs tool activity.
A test trace with a known passage must confirm the mask before relying on it.
An LLM response may quote a passage, and logging that response is an accepted trade-off.

## Deferred decisions and validation gates

- Validate the delegated Graph lookup and exact file identity mapping in the HAN tenant. The Microsoft Search probe remains unresolved.
- Design the operator purge endpoint and authorization details during implementation; delegated delta observations alone cannot trigger global deletion.
- Confirm Studio's selective Langfuse masking with an exported trace while preserving token usage and LLM response logging.

Tenant identity validation was attempted on 18 November 2026 with `InteractiveBrowserCredential` and an empty Graph SDK scopes list. Interactive sign-in succeeded, but `POST /search/query` returned 403: the configured application lacks a file-search permission. No search hit identities were observed, so the access-first join gate remains open. The [Microsoft Search permission table](https://learn.microsoft.com/en-us/graph/api/resources/search-api-overview?view=graph-rest-1.0) lists `Files.Read.All` and `Sites.Read.All` among the delegated permissions for `driveItem` search.

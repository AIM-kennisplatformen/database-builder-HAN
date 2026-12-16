# SharePoint document search design

Group-drive discovery, metadata inventory, and document ingestion are implemented. The design below describes query-time reader access, identity binding, and the proposed Studio integration. See [Document ingestion](ingestion.md) for the current API and publication flow.

The [vector storage decision](../adr/ADR-006-document-vector-storage.md) records the original store responsibilities. PostgreSQL holds the active generation for each file. [Document processing state](../adr/ADR-010-document-processing-state.md) The [access-first search decision](../adr/ADR-007-access-first-document-search.md) applies to the planned reader workflow.

## Access-first search

Before every document retrieval request and before every MCP invocation in the Studio flow, call Microsoft Graph as the requesting person. Match the files Graph confirms to the catalogue by `(drive_id, item_id)`. Use that request's confirmed set to constrain local retrieval. An access or identity failure returns an explicit error and releases no document data. If Graph verifies only a subset, return results only for those files and report the incomplete coverage.

This decision accepts additional retrieval latency to check the person's current access on every request. Any broader access requires HAN Legal to determine which people may view which documents. [ADR-007](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/docs/software-guidebook/adr/ADR-007-access-first-document-search.md) records the decision and [issue #21](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/21) holds feature requirements and acceptance criteria.

Microsoft Search `driveItem` results are one candidate for building the accessible set. That approach still requires a successful tenant test and an exact join to stored file identities. The earlier tenant probe returned HTTP 403. If enumeration is incomplete, the design can use a smaller candidate set and verify those file identities directly with delegated Microsoft Graph access before local retrieval.

Within the verified set, the API can return catalogue metadata and vectorization status. The MCP project-context tool uses annotated project links, and the relevant-passage tool uses the active PostgreSQL generation to retrieve Qdrant passages with source references.

### Permission observations for future application ingestion

A future application-token ingestion path may retrieve [sharing permissions for each drive item](https://learn.microsoft.com/en-us/graph/api/driveitem-list-permissions?view=graph-rest-1.0) and retain them in PostgreSQL for access governance.
Store these as dated observations keyed by `(drive_id, item_id)` with the collector identity and token mode, permission ID, roles, grantee identifiers, grant or link type and scope, expiration, and a marker for incomplete retrieval.
Do not persist sharing URLs or `shareId` tokens.
Refresh observations when items or grants change, and retain enough history to explain a governance finding.

The permission endpoint returns sharing grants, not a complete user-by-file authorization table.
Under delegated access, a non-owner sees only grants that apply to that caller; an application token may expose broader grants, but the target tenant must be checked before claiming complete coverage.
SharePoint and OneDrive for Business do not return `inheritedFrom` on permission resources, so a permission observation alone does not explain its inheritance path.
Group membership, link conditions, expiration, and later revocation also affect whether a person can use a grant.
Stored observations support governance analysis; the access-first search decision continues to use the requesting user's live delegated Microsoft Graph results for authorization.
Validate this path by sampling item permission responses under delegated access, then repeat the same sample with an application token if one is provisioned.
Compare grant counts and facets without assuming that either response is a complete effective-access list.

The same delegated Microsoft Graph sample returned a permission response for all 30 files: 92 permission entries in total, with one link grant and grantee data on all 92 entries. No entry included `inheritedFrom`. These are caller-visible sharing grants; application-token coverage remains untested because no application credential was used.

## Local identity and token handling

The ingestion API establishes the operator's identity through Microsoft Graph `GET /me` under its existing interactive delegated credential.
For Studio sign-in, HAN creates a separate interactive browser credential for each attempt, calls `GET /me` to establish the reader's identity, and closes the credential.
The local flow uses the existing Entra application registration. In Compose, open the URL printed by the HAN backend in a browser on the Docker host. [Container sign-in setup](../10-infrastructure.md)
HAN returns the verified user ID and a one-hour, authenticated encrypted identity token to the Studio backend. [Studio authentication API](../07-external-interfaces.md#studio-authentication-api)

Studio authenticates backchannel requests with a service key.
The encryption key stays in HAN and is independent of the service key.
Studio sends the encrypted token back for identity resolution, and Microsoft Graph credentials stay within the application that acquired them.

For MCP expertise search, the reader identity must match `GET /me` under the credential used for downstream Graph reads.
An invalid identity, a mismatch, or a failed access check prevents the tool from returning protected data.
The Studio sign-in flow establishes identity for this check, and downstream retrieval still needs its own delegated authorization. [Access-first search](#access-first-search)

A future application credential may be added behind ingestion ports only if the workflow still respects the intended user-visible drive scope.
An app-only token by itself does not establish an individual user's access and cannot replace the user-bound search source.

## Studio data destinations

Studio may store document-derived conversation text in its local chat history and send passages to its configured model endpoint for the approved drives.
It should continue logging token usage, tool names and usage, and the actual LLM response to Langfuse while masking raw document-tool output and repeated passages in generation inputs and agent or chain spans.
[Langfuse span masking](https://langfuse.com/docs/observability/features/masking) is the proposed mechanism; the [Studio MCP callback](https://github.com/AIM-kennisplatformen/studio/blob/e26579b/backend/src/utility/chat_util.py#L75-L87) currently logs tool activity.
A test trace with a known passage must confirm the mask before relying on it.
An LLM response may quote a passage, and logging that response is an accepted trade-off.

## Deferred decisions and validation gates

- Validate the delegated Microsoft Graph lookup and exact file identity mapping in the HAN tenant. The Microsoft Search probe remains unresolved.
- Design the operator purge endpoint and authorization details during implementation; delegated delta observations alone cannot trigger global deletion.
- Confirm Studio's selective Langfuse masking with an exported trace while preserving token usage and LLM response logging.

Tenant identity validation was attempted on 18 November 2026 with `InteractiveBrowserCredential` and an empty Microsoft Graph SDK scopes list. Interactive sign-in succeeded, but `POST /search/query` returned 403: the configured application lacks a file-search permission. No search hit identities were observed, so the access-first join gate remains open. The [Microsoft Search permission table](https://learn.microsoft.com/en-us/graph/api/resources/search-api-overview?view=graph-rest-1.0) lists `Files.Read.All` and `Sites.Read.All` among the delegated permissions for `driveItem` search.

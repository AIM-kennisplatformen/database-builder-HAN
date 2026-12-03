# Teams and SharePoint files

Microsoft Graph provides file metadata and content from document libraries associated with the signed-in operator's direct group memberships. The source includes standard channel files on the group site and files in its visible private and shared channels. This discovery path can miss teams reached only through a shared channel and files shared directly with the operator.

## File metadata

| Data                | Graph fields                                                             | Use in HAN                                                                                                        |
| ------------------- | ------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------- |
| File identity       | Drive ID and drive item `id`                                             | Identify a file across renames and moves within a drive. A copy or move to another drive has a separate identity. |
| Name and location   | `name`, `parentReference.id`, `webUrl`                                   | Reconstruct the path for file selection and provide a link to the original.                                       |
| File attributes     | `file.mimeType`, `file.hashes`, `size`                                   | Describe the item and capture the hashes that Graph provides.                                                     |
| Content version     | `cTag`                                                                   | Detect changes to file content for reprocessing when a tag is available.                                          |
| SharePoint activity | `createdDateTime`, `createdBy`, `lastModifiedDateTime`, `lastModifiedBy` | Show when the file was created or modified and the actor where available.                                         |

A timestamp can be available when its actor is missing. [Graph drive item fields](https://learn.microsoft.com/en-us/graph/api/resources/driveitem?view=graph-rest-1.0)

## Content and use

HAN extracts searchable text from DOCX, UTF-8 TXT, MD, text-based PDF, and XLSX. Passages carry their best available source location, such as a PDF page, Excel worksheet, or the document itself. Scanned and image-only material is outside the current extraction coverage.

HAN currently discovers group drives, inventories files, and extracts and indexes passages. [Project metadata annotation](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/20) and [access-checked search in Studio](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/21) are planned.

## Graph endpoints and delegated scopes

| What HAN reads                                 | Graph call                                                                                | Delegated scope for this workflow                                                                                                                                                                                                                                                                      |
| ---------------------------------------------- | ----------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Operator identity and direct group memberships | `GET /me` and `GET /users/{user-id}/memberOf` with that operator's ID                     | `User.Read`. [Get user permissions](https://learn.microsoft.com/en-us/graph/api/user-get?view=graph-rest-1.0#permissions) · [Direct membership permissions](https://learn.microsoft.com/en-us/graph/api/user-list-memberof?view=graph-rest-1.0#permissions-for-the-signed-in-users-direct-memberships) |
| Group libraries and channel drive details      | `GET /groups/{group-id}/drives` and `GET /drives/{drive-id}`                              | `Files.Read.All`. [List drives permissions](https://learn.microsoft.com/en-us/graph/api/drive-list?view=graph-rest-1.0#permissions) · [Get drive permissions](https://learn.microsoft.com/en-us/graph/api/drive-get?view=graph-rest-1.0#permissions)                                                   |
| Channels                                       | `GET /teams/{group-id}/channels`                                                          | `Channel.ReadBasic.All`. [List channels permissions](https://learn.microsoft.com/en-us/graph/api/channel-list?view=graph-rest-1.0#permissions)                                                                                                                                                         |
| Channel library and folder root                | `GET /teams/{group-id}/channels/{channel-id}/filesFolder`                                 | `Files.Read.All`. [Channel folder permissions](https://learn.microsoft.com/en-us/graph/api/channel-get-filesfolder?view=graph-rest-1.0#permissions)                                                                                                                                                    |
| File and folder metadata                       | Drive item delta from the drive root or channel folder, and individual drive item lookups | `Files.Read.All`. [Delta permissions](https://learn.microsoft.com/en-us/graph/api/driveitem-delta?view=graph-rest-1.0#permissions) · [Get drive item permissions](https://learn.microsoft.com/en-us/graph/api/driveitem-get?view=graph-rest-1.0#permissions)                                           |
| File content                                   | `GET /drives/{drive-id}/items/{item-id}/content`                                          | `Files.Read.All`. [Download permissions](https://learn.microsoft.com/en-us/graph/api/driveitem-get-content?view=graph-rest-1.0#permissions)                                                                                                                                                            |

Microsoft lists `Files.Read` as the minimum for the individual drive and drive item calls. The full HAN workflow uses `Files.Read.All` to resolve channel folders and covers the other file calls with that same scope. The operator's own SharePoint and Teams access still limits which files Graph returns. [Channel folder permissions](https://learn.microsoft.com/en-us/graph/api/channel-get-filesfolder?view=graph-rest-1.0#permissions) · [Delegated file permission](https://learn.microsoft.com/en-us/graph/permissions-reference#filesreadall)

See the [SharePoint document ingestion guide](../../../software-guidebook/sharepoint-documents/ingestion.md) for the application workflow.

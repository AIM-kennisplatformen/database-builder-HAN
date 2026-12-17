# Microsoft Graph employee profiles

## Profiles used by HAN

Employee sync lists enabled users of type `Member` through `GET /groups/{group-id}/transitiveMembers/microsoft.graph.user` for the configured employee group.
It groups the selected `GET /users/{id}` lookups into `POST /$batch` calls and uses the Graph `id` to identify each Microsoft account. [Microsoft Graph JSON batching](https://learn.microsoft.com/en-us/graph/json-batching)

| Data                 | Graph fields                                | Use in HAN                                                                     |
| -------------------- | ------------------------------------------- | ------------------------------------------------------------------------------ |
| Identity and name    | `id`, `displayName`, `givenName`, `surname` | Identify colleagues and display their names.                                   |
| Work contact         | `mail`                                      | Give users a work email address for a colleague match.                         |
| Employment           | `companyName`, `department`, `jobTitle`     | Show the colleague's affiliation and role.                                     |
| Self-reported topics | `skills`, `responsibilities`, `interests`   | Explain a topic match and distinguish which kind of profile entry supports it. |

Graph profiles can have missing name, contact, employment, or topic fields. Topic entries are self-reported and provide evidence only when populated.

The [employee sync requests](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server/examples/api/v1/employees/sync) show how the profile data is imported.

## Identity matching for UBW FRIS

For an RHA employee, HAN first looks for a person already linked to the UBW FRIS employee number.
If there is no link, HAN resolves the employee by name.
IB employees and RHA project managers are matched by name. [UBW FRIS workbook fields](09-data.sources.ubwfris.md)

When HAN's employee directory has no match, the importer can look up the name through Graph's `GET /users`.
This lookup reads `id`, `givenName`, `surname`, and `accountEnabled` for users of type `Member`.
Only a unique match on the combined given name and surname supplies a Microsoft identity and profile.

## Delegated scopes

| What HAN reads                                                       | Graph call                                                      | Delegated scope                                                                                                                                                                                                                                                                                                                      |
| -------------------------------------------------------------------- | --------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Signed-in operator identity                                          | `GET /me`                                                       | `User.Read`. [Get user permissions](https://learn.microsoft.com/en-us/graph/api/user-get?view=graph-rest-1.0#permissions)                                                                                                                                                                                                            |
| Configured employee group's transitive membership                    | `GET /groups/{group-id}/transitiveMembers/microsoft.graph.user` | `GroupMember.ReadBasic.All` is the documented minimum for membership enumeration. Hidden membership also requires `Member.Read.Hidden`. [Transitive membership permissions](https://learn.microsoft.com/en-us/graph/api/group-list-transitivemembers?view=graph-rest-1.0#permissions)                                                |
| Colleague profiles and the directory used for workbook name matching | `GET /users/{id}` and `GET /users`                              | `User.Read.All` covers the profile fields HAN selects, including employment details and self-reported topics. [Full-profile permission](https://learn.microsoft.com/en-us/graph/permissions-reference#userreadall) · [List users permissions](https://learn.microsoft.com/en-us/graph/api/user-list?view=graph-rest-1.0#permissions) |

`GroupMember.ReadBasic.All` and `User.Read.All` require administrator consent. [Microsoft Graph permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference#groupmemberreadbasicall)

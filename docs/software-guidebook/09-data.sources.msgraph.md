# Microsoft Graph

- [Documents](09-data.sources.msgraph-documents.md) describes the Teams and SharePoint metadata and file content HAN imports and uses to prepare searchable passages.
- [Employees](09-data.sources.msgraph-employees.md) describes the profile fields HAN imports for colleague discovery and uses to match names from UBW FRIS.

## Delegated permissions

HAN signs in with `InteractiveBrowserCredential` and passes an empty scopes list to the Graph SDK. The SDK uses `https://graph.microsoft.com/.default`, so the token receives the Microsoft Graph delegated permissions granted to the Entra application for the signed-in user. The source pages list the permissions the current calls need. [Microsoft identity platform scope reference](https://learn.microsoft.com/en-us/entra/identity-platform/scopes-oidc#the-default-scope)

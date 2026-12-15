# Context

The planned HAN integration lets staff use Studio to ask about work happening across HAN and find colleagues they can contact about a topic.
The current local demonstration prioritizes SharePoint project and passage search and expert discovery.
The ingestion server prepares source-backed data for these journeys. Studio is a separate application, and the MCP integration is planned. [Functional Overview](02-functional-overview.md) · [MCP design issue #17](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/17)

Expert discovery became an early priority when the project could not obtain real UBW FRIS data.
Microsoft Graph provides work contact details and self-reported profile evidence, while demo workbooks let the project exercise project and employee associations.
This gives the local demonstration a way to show why a colleague matched and whom to contact, with production workbook coverage and HR access rules still to be validated. [Original scope record](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/f0e8c9be034e1819ff4b2427d2d2226f716a995a/docs/software-guidebook/01-context.md#why-this-system-exists) · [Employee source](../data-sources/msgraph/employees.md) · [Constraints](04-constraints.md)

## People

- **HAN staff** look for related projects and contactable colleagues. They use the source and match explanation to decide whether the result is relevant.
- **Operators** run ingestion and inspect its progress and outcomes.
- **Authorized project editors** will describe projects and link inventoried files through the planned annotation interface. [Annotation issue #20](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/20)
- **HAN Knowledge Platform researchers** need to assess the reliability of the chat system's information. Stijn Hoppenbrouwers needs visibility into data gaps caused by source access, and Marijn Siebel needs a working proof of concept connected to the wider platform. These concerns come from the local project plan, `plan_van_aanpak.docx` (§2.3).

## Systems and data

```plantuml
{{#include diagrams/system-context.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/system-context.puml}}
```

</details>

Microsoft Graph supplies employee data and content from selected Teams and SharePoint files. UBW FRIS supplies demo exports through workbook upload.
The project annotation interface is the only planned source of additional data. [Data sources](../data-sources/index.md) · [Functional Overview](02-functional-overview.md#data-scope)

The ingestion operator and the Studio reader are separate roles. The planned Studio search must establish the reader's current file access before returning project links or passages, even for files already indexed by an operator.
Studio can sign in through the local HAN API. Binding that identity to discovery calls and validating data tracing remain integration work. [Studio authentication API](07-external-interfaces.md#studio-authentication-api) · [Search issue #21](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/21)

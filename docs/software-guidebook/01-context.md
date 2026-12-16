# Context

## Purpose

The HAN application helps staff find colleagues who know about a topic or have worked on it.
Through Studio, staff can see why a colleague matched and use the available contact details to follow up.

HAN brings employee profiles and project records into a knowledge graph and gives editors a place to record connections between people, projects, topics, and documents.
Those connections give staff evidence to judge who may be able to help. [Functional overview](02-functional-overview.md)

See the [problem space](01-context.problem-space.md) for the broader questions that prompted this work.

## People and use

- **Operators** sync employee profiles, upload project workbooks, and ingest selected Teams and SharePoint files.
- **Editors** add project context and relationships in the annotation interface, including links between files and projects.
- **HAN staff** can use Studio's HAN integration to find colleagues and see why they matched a topic.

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

Microsoft Graph supplies employee profiles and access to Teams and SharePoint files.
UBW FRIS supplies project and hours data through workbook exports. The available workbooks contain demo data. [Data sources](../data-sources/index.md)

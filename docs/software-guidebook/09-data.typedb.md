# TypeDB

A grey-blue **E** circle marks an entity and a yellow **R** circle marks a relation. Italic names mark abstract types, and hollow arrows point to supertypes.
In the detailed diagrams, role compartments list declared roles and their player counts. Relation subtypes inherit roles, and `as` marks a specialised role.
Several entity types connected to the same role are alternatives. A count by a relation limits how often an entity can play that role.
[TypeQL migrations](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server/migrations/typedb/versions)

## Domain overview

This overview shows all top-level domain entities and relations.
Solid arrows point from role players to roles, and dashed arrows show players through subtypes.
Dotted arrows point from relations to their declared roles and show how many players each role takes per relation.
Select the diagram to zoom in.

```plantuml
{{#include diagrams/data/typedb/domain-overview.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/domain-overview.puml}}
```

</details>

## Person identities

HAN uses Microsoft's `account_enabled` as an employment indicator. An absent value means unknown.

```plantuml
{{#include diagrams/data/typedb/person-identities.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/person-identities.puml}}
```

</details>

## Contact and employment

An employment relation carries the job title. Separate contact cards may share an email address.

```plantuml
{{#include diagrams/data/typedb/contact-employment.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/contact-employment.puml}}
```

</details>

## Organisational structure

A unit can have multiple parents. The schema permits cycles.

```plantuml
{{#include diagrams/data/typedb/organization.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/organization.puml}}
```

</details>

## Projects

### Structure and observations

A child can belong to several parent projects. IB and RHA use the same project codes, and workbook observations have an unspecified effective date.

```plantuml
{{#include diagrams/data/typedb/project-structure.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/project-structure.puml}}
```

</details>

### Involvement

A person's involvement in a project can exist independently of their employment.

```plantuml
{{#include diagrams/data/typedb/project-involvement.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/project-involvement.puml}}
```

</details>

## Hours reporting

RHA records when hours were entered, which can be later than when the work took place. Its booking unit may differ from the employee's employing unit.
IB remaining hours come from the workbook. Choose which snapshots to use before summing figures across overlapping exports. [Workbook fields and semantics](../data-sources/ubwfris.md#how-han-uses-the-data)

```plantuml
{{#include diagrams/data/typedb/hours-reporting.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/hours-reporting.puml}}
```

</details>

## Annotations

A SharePoint document can be annotated before ingestion. [Document identity and processing state](adr/ADR-010-document-processing-state.md) · [Planned editor interface](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/20)

### Topics

People, projects and documents can share a topic, such as data management.

```plantuml
{{#include diagrams/data/typedb/topics.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/topics.puml}}
```

</details>

### Metadata

Each metadata entry adds one text key and value to a single subject.

```plantuml
{{#include diagrams/data/typedb/metadata.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/metadata.puml}}
```

</details>

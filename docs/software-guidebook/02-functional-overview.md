# Functional overview

HAN imports source data, lets editors add context, and makes topic-based expertise lookup available to Studio.

## Sign in to HAN

With the [local Compose stack](https://github.com/AIM-kennisplatformen/database-builder-HAN#annotation-interface) running, you need access to the `han-backend` container logs to complete Microsoft sign-in.

1. From the repository root, run `docker compose logs -f han-backend` to follow the backend logs.
2. Open the HAN annotation interface at `http://localhost:5173` by default. Loading the **Teams** page starts sign-in when the backend needs a Microsoft session.
3. Open the Microsoft sign-in URL printed in the logs in a browser on the Docker host. Sign in with your HAN account.
4. Return to the annotation interface once sign-in completes. The **Teams** page lists the teams whose drives you can access.

## Import source data

- **Sync employees.** Import names, work contact details, employment information, and self-reported skills, responsibilities, and interests from Microsoft Graph. [Employee profiles](../data-sources/msgraph/employees.md)
- **Upload project workbooks.** Import project and employee associations and hours figures from UBW FRIS IB and RHA exports. [Workbook formats](../data-sources/ubwfris.md)
- **Index Teams and SharePoint files.** Select files or folders from a team page and follow ingestion progress. HAN records file metadata and indexes passages with source references. [SharePoint ingestion](sharepoint-documents/selection-and-api.md#start-ingestion-from-the-annotation-interface) · [OpenAPI](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/openapi.json)

## Using the annotation interface

### Edit a team file or folder

Open a team and browse its drives and folders.
Choose **Edit** beside a file or folder to open its editor.
A file annotation starts with the document it describes.
Select an entity to see its available relationships, then select an existing entity or create one where the editor allows it.
You can link existing entities and add annotation metadata to them. Their existing fields are read-only.

Choose **Save annotation** to publish the file's changes to the knowledge graph.
The team page shows unsaved file drafts and lets you save them together.
All drafts are selected by default. Clear the selection for any file you want to leave as a draft.
Each file saves independently, and failed drafts remain available to correct or retry.
Re-saving a file replaces its contribution while preserving facts supported by other sources. [Annotation publication](09-data.md#annotation-publication)

### Reuse defaults

Use **Edit team defaults** to maintain a shared template.
When applying it, **Fill empty sections** fills the entity and relationship sections independently and includes any entities the copied relationships need.
**Replace all values** uses both sections from the template.
Applying team defaults to a file updates its draft. Applying them to a folder asks for confirmation, saves folder templates, and stages the descendant file drafts for review.

Use **Defaults** beside a drive or **Edit document defaults** in a folder's editor to suggest project material, document contribution, authoring, or topic assignment.
The file editor shows the nearest default for each relationship type and where it came from.
Choose **Copy** or **Copy all**, then save the annotation to publish the copied relationships.
Deleting a default changes subsequent suggestions. Previously saved annotations keep their copied relationships until edited or deleted. [Saved defaults](09-data.md#saved-annotations)

### Link a file to a project

Use **Default project** in the team editor to select or clear the team's project.
If the project is missing from the picker, create it in **Standalone annotations** first.
In the file's **Project link** editor, choose **Use team default**, **Choose another project**, or **Exclude from project linking**.
A file override or exclusion takes precedence even if the team default changes. [Project annotations](09-data.md#project-annotations)

### Create a standalone annotation

Open **Standalone annotations** to create or open a named draft in the shared workspace.
Select a person, project, or topic and add its supported relationships.
Drafts stay in the browser until you choose **Save annotation** to publish them to the knowledge graph. [Annotation publication](09-data.md#annotation-publication)

## Using the HAN data with Studio

For an overview of Studio and how to use it, see the [Studio software guidebook](https://github.com/AIM-kennisplatformen/studio/tree/docs/software-guidebook/docs/software%20guidebooks/general%20software%20guidebook).

### Find colleagues by topic

Studio can call HAN's authenticated `find_experts` tool with a topic name.
The tool ranks people by their strongest evidence path and returns available contact details.
A match can come from a direct connection such as a self-reported skill or an indirect connection through a project or document.
When a match depends on a SharePoint annotation, HAN checks that the reader can still access the file. [Expertise tool contract](07-external-interfaces.md#find-expertise)

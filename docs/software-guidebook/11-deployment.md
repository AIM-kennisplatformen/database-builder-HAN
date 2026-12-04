# Deployment

For the local demonstration, use the [local infrastructure steps](10-infrastructure.md) and record the Studio and backend revisions used to reproduce the run. The accepted runtime target is the existing Linux AMD64 VM running containers. [Runtime and deployment decision](adr/ADR-001-runtime-and-deployment-target.md) · [Studio search demonstration #21](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/21)

The repository's workflows verify the server against three local databases and publish the guidebook to GitHub Pages from `main`. Use the workflow files as the source for exact build and test commands. [Server CI](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/.github/workflows/server.yml) · [Guidebook build and publishing](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/.github/workflows/guidebook.yml)

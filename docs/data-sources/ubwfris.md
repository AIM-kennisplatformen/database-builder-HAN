# UBW FRIS workbooks

HAN uses two Excel exports from UBW FRIS. IB provides project hour figures by employee and reporting period. RHA provides dated hours registrations with project, employee, and organisational context. See the [workbook import examples](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server/examples/api/v1/ubwfris/snapshots).

## Workbook layout

The importer uses the first worksheet with a complete header row among its first 20 rows. Columns can appear in any order, and extra columns are ignored. Header matching is case-sensitive and trims surrounding whitespace.

All columns listed below are required. Data cells must be populated except where noted. Identifier cells are read as text. Store codes with leading zeros as Excel text to preserve those zeros.

### IB

| Excel header              | Value type | Definition                                  |
| ------------------------- | ---------- | ------------------------------------------- |
| `Project`                 | Text       | UBW FRIS project code.                      |
| `Project (T)`             | Text       | Project name.                               |
| `Medewerker (T)`          | Text       | Employee name as reported in the export.    |
| `Begrote uren`            | Decimal    | Budgeted hours.                             |
| `Prognose uren`           | Decimal    | Forecast hours.                             |
| `werkelijk geboekte uren` | Decimal    | Hours actually booked.                      |
| `Periode`                 | Integer    | Reporting period as supplied by the export. |
| `Resterende uren`         | Decimal    | Remaining hours as supplied by the export.  |
| `Kpl`                     | Text       | Cost centre code.                           |

### RHA

| Excel header               | Value type       | Definition                                                                                                                        |
| -------------------------- | ---------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `Medewerker Nummer`        | Text             | UBW FRIS employee number.                                                                                                         |
| `Naam Medewerker`          | Text             | Employee name as reported in the export.                                                                                          |
| `Projectmanager`           | Text             | Project manager name as reported in the export.                                                                                   |
| `Project`                  | Text             | UBW FRIS project code.                                                                                                            |
| `Status Project`           | Text             | Project status.                                                                                                                   |
| `Projectnaam`              | Text             | Project name.                                                                                                                     |
| `Deelproject`              | Text             | UBW FRIS subproject code.                                                                                                         |
| `Status Deelproject`       | Text             | Subproject status.                                                                                                                |
| `Deelprojectnaam`          | Text             | Subproject name.                                                                                                                  |
| `Kostenplaats`             | Text             | Cost centre code for the registered hours.                                                                                        |
| `Registratiedatum`         | Date             | Date of the hours registration. Accepts an Excel date or a numeric Excel date serial.                                             |
| `Uren`                     | Decimal          | Registered hours.                                                                                                                 |
| `Projecttype`              | Text             | Project type.                                                                                                                     |
| `Parttime %`               | Integer or blank | Part-time percentage as a whole number.                                                                                           |
| `Afdeling`                 | Text             | Department code.                                                                                                                  |
| `Afdeling Naam`            | Text             | Department name.                                                                                                                  |
| `Team Naam`                | Text             | Team name.                                                                                                                        |
| `Hoofdafdeling`            | Text             | Main department code.                                                                                                             |
| `Academie`                 | Text             | Academy as reported in the export.                                                                                                |
| `Hoofdafdeling Naam`       | Text             | Main department name.                                                                                                             |
| `Aanstellingskostenplaats` | Text             | Employment cost centre code. The importer uses the second column with this header, or falls back to `Aanstellingskostenplaats,1`. |

## How HAN uses the data

- **IB** links the named employee and project in each row to that period's budgeted, forecast, booked, and remaining hours. Remaining hours come from the workbook.
- **RHA** uses the employee number and project codes to associate registered hours with a person and project. The export also supplies subproject, project manager, and organisational context where applicable.

The workbook snapshot and Excel row number identify the source of each fact. Rows with no values in the listed columns are ignored, and malformed rows are reported as skipped.

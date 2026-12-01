"""Project workbook rows into the shared knowledge graph schema."""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Literal

from typedb.driver import Transaction

from domain.models.person import Person
from domain.models.ubwfris import IbRow, RhaRow
from infrastructure.typedb.query import execute, rows


def _given(parameters: dict[str, object]) -> str:
    declarations: list[str] = []
    for name, value in parameters.items():
        value_type = "string"
        if isinstance(value, Decimal):
            value_type = "decimal"
        elif isinstance(value, date):
            value_type = "date"
        elif isinstance(value, int):
            value_type = "integer"
        declarations.append(f"${name}: {value_type}")
    return "given " + ", ".join(declarations) + "; "


class WorkbookProjection:
    """Publish source facts and retain their workbook provenance."""

    def __init__(
        self, transaction: Transaction, row_type: Literal["ib", "rha"], snapshot_id: str
    ) -> None:
        self._transaction: Transaction = transaction
        self._row_type: Literal["ib", "rha"] = row_type
        self._snapshot_id: str = snapshot_id

    def is_published(self) -> bool:
        relation = (
            "ib_hours_declaration"
            if self._row_type == "ib"
            else "rha_hours_declaration"
        )
        return (
            next(
                rows(
                    self._transaction,
                    f"""given $snapshot: string;
            match $declaration isa {relation}, has ubwfris_workbook_snapshot_id == $snapshot;
            select $declaration; limit 1;""",
                    [{"snapshot": self._snapshot_id}],
                ),
                None,
            )
            is not None
        )

    def _project(self, code: str, name: str) -> None:
        execute(
            self._transaction,
            """given $code: string;
            put $project isa project, has project_id_ubwfris == $code;""",
            [{"code": code}],
        )
        execute(
            self._transaction,
            """given $code: string, $name: string;
            match $project isa project, has project_id_ubwfris == $code;
            update $project has name == $name;""",
            [{"code": code, "name": name}],
        )

    def _organizational_unit(self, kind: str, code: str, name: str) -> None:
        existing = rows(
            self._transaction,
            """given $code: string;
            match $unit isa organizational_unit, has organizational_unit_id_ubwfris == $code;
            select $unit;""",
            [{"code": code}],
        )
        if next(existing, None) is None:
            execute(
                self._transaction,
                f"given $code: string, $name: string; insert $unit isa {kind}, has organizational_unit_id_ubwfris == $code, has name == $name;",
                [{"code": code, "name": name}],
            )

    def _structure(
        self, kind: str, matches: str, roles: str, parameters: dict[str, object]
    ) -> None:
        existing = next(
            rows(
                self._transaction,
                _given(parameters)
                + "match "
                + matches
                + f" $fact isa {kind}, links ({roles}); select $fact;",
                [parameters],
            ),
            None,
        )
        if existing is not None:
            fact = existing.get("fact")
            if fact is None:
                raise RuntimeError("Hierarchy relation has no fact")
            # Reuse a manual hierarchy edge without adopting it as imported data.
            imported = next(
                rows(
                    self._transaction,
                    f"given $fact: {kind}; match $fact has ubwfris_workbook_snapshot_id $snapshot; select $snapshot; limit 1;",
                    [{"fact": fact}],
                ),
                None,
            )
            if imported is not None:
                execute(
                    self._transaction,
                    f"given $fact: {kind}, $snapshot: string; insert $fact has ubwfris_workbook_snapshot_id == $snapshot;",
                    [{"fact": fact, "snapshot": self._snapshot_id}],
                )
            return
        self._insert_fact(
            matches,
            f"$fact isa {kind}, links ({roles}), has ubwfris_workbook_snapshot_id == $snapshot;",
            {**parameters, "snapshot": self._snapshot_id},
        )

    def _insert_fact(
        self, matches: str, insertion: str, parameters: dict[str, object]
    ) -> None:
        inserted = list(
            rows(
                self._transaction,
                _given(parameters)
                + "match "
                + matches
                + " insert "
                + insertion
                + " select $fact;",
                [parameters],
            )
        )

        if len(inserted) != 1:
            raise RuntimeError(
                "Workbook fact did not resolve exactly one set of role players"
            )

    def _observation(
        self,
        code: str,
        status: str,
        reported_as: str,
        row_number: int,
        project_type: str | None = None,
    ) -> None:
        parameters: dict[str, object] = {
            "project_code": code,
            "status": status,
            "reported_as": reported_as,
            "snapshot": self._snapshot_id,
            "row": row_number,
        }
        type_attribute = ""
        if project_type is not None:
            parameters["type"] = project_type
            type_attribute = ", has project_type == $type"
        self._insert_fact(
            "$project isa project, has project_id_ubwfris == $project_code;",
            f"""$fact isa project_observation, links (project: $project), has project_status == $status,
            has reported_as == $reported_as, has ubwfris_workbook_snapshot_id == $snapshot,
            has ubwfris_workbook_row_number == $row{type_attribute};""",
            parameters,
        )

    def _rha_context(self, row: RhaRow) -> tuple[str, str, dict[str, object]]:
        parameters: dict[str, object] = {"department_code": row.department}
        roles = ", booking_unit: $booking_unit"
        matches = "$booking_unit isa organizational_unit, has organizational_unit_id_ubwfris == $department_code;"
        if row.department == row.main_department:
            self._organizational_unit("department", row.department, row.department_name)
        else:
            self._organizational_unit(
                "department", row.main_department, row.main_department_name
            )
            self._organizational_unit("team", row.department, row.team_name)
            parameters["main_department_code"] = row.main_department
            matches += " $main_department isa department, has organizational_unit_id_ubwfris == $main_department_code;"
            roles += ", main_department: $main_department"
            self._structure(
                "department_structure",
                """$parent isa department, has organizational_unit_id_ubwfris == $parent_code;
                $child isa organizational_unit, has organizational_unit_id_ubwfris == $child_code;
                { $child isa department; } or { $child isa team; };""",
                "department_parent: $parent, department_child: $child",
                {"parent_code": row.main_department, "child_code": row.department},
            )
        if row.project_id != row.subproject_id:
            self._project(row.subproject_id, row.subproject_name)
            self._structure(
                "project_structure",
                """$parent isa project, has project_id_ubwfris == $parent_code;
                $child isa project, has project_id_ubwfris == $child_code;""",
                "project_parent: $parent, project_child: $child",
                {"parent_code": row.project_id, "child_code": row.subproject_id},
            )
            parameters["child_project_code"] = row.subproject_id
            matches += " $child_project isa project, has project_id_ubwfris == $child_project_code;"
            roles += ", child_project: $child_project"
        self._observation(
            row.project_id,
            row.project_status,
            "project",
            row.row_number,
            row.project_type,
        )
        self._observation(
            row.subproject_id, row.subproject_status, "child_project", row.row_number
        )
        return matches, roles, parameters

    def write_row(
        self, row: IbRow | RhaRow, person: Person, manager: Person | None
    ) -> None:
        self._project(row.project_id, row.project_name)
        execute(
            self._transaction,
            "given $code: string; put $cost isa cost_center, has cost_center_id_ubwfris == $code;",
            [{"code": row.cost_center}],
        )
        parameters: dict[str, object] = {
            "person_id": person.id.id,
            "project_code": row.project_id,
            "cost_code": row.cost_center,
            "snapshot": self._snapshot_id,
            "row": row.row_number,
        }
        matches = (
            "$person isa person, has person_id == $person_id; "
            "$project isa project, has project_id_ubwfris == $project_code; "
            "$cost isa cost_center, has cost_center_id_ubwfris == $cost_code; "
        )
        roles = "person: $person, project: $project, cost_center: $cost"
        attributes = "has ubwfris_workbook_snapshot_id == $snapshot, has ubwfris_workbook_row_number == $row"
        if isinstance(row, IbRow):
            parameters.update(
                {
                    "period": row.period,
                    "budgeted": row.budgeted_hours,
                    "projected": row.projected_hours,
                    "booked": row.booked_hours,
                    "remaining": row.remaining_hours,
                }
            )
            relation = "ib_hours_declaration"
            attributes += ", has reporting_period == $period, has budgeted_hours == $budgeted, has projected_hours == $projected, has booked_hours == $booked, has remaining_hours == $remaining"
        else:
            context_matches, context_roles, context_parameters = self._rha_context(row)
            matches += context_matches
            roles += context_roles
            parameters.update(context_parameters)
            parameters.update({"registered": row.registration_date, "hours": row.hours})
            relation = "rha_hours_declaration"
            attributes += (
                ", has registered_on == $registered, has registered_hours == $hours"
            )
            if manager is not None:
                self._insert_fact(
                    "$manager isa person, has person_id == $manager_id; $project isa project, has project_id_ubwfris == $project_code;",
                    "$fact isa project_management, links (person: $manager, project: $project), has ubwfris_workbook_snapshot_id == $snapshot, has ubwfris_workbook_row_number == $row;",
                    {
                        "manager_id": manager.id.id,
                        "project_code": row.project_id,
                        "snapshot": self._snapshot_id,
                        "row": row.row_number,
                    },
                )
        self._insert_fact(
            matches, f"$fact isa {relation}, links ({roles}), {attributes};", parameters
        )

    @staticmethod
    def _remove_hierarchy_provenance(
        transaction: Transaction, relation: str, snapshot_id: str
    ) -> None:
        facts = list(
            rows(
                transaction,
                f"""given $snapshot: string;
            match $fact isa {relation}, has ubwfris_workbook_snapshot_id == $snapshot;
            select $fact;""",
                [{"snapshot": snapshot_id}],
            )
        )
        for row in facts:
            fact = row.get("fact")
            if fact is None:
                raise RuntimeError("Hierarchy relation has no fact")
            execute(
                transaction,
                f"""given $fact: {relation}, $snapshot: string;
                match $fact has ubwfris_workbook_snapshot_id $source;
                $source == $snapshot;
                delete has $source of $fact;""",
                [{"fact": fact, "snapshot": snapshot_id}],
            )
            execute(
                transaction,
                f"""given $fact: {relation};
                match not {{ $fact has ubwfris_workbook_snapshot_id $source; }};
                delete $fact;""",
                [{"fact": fact}],
            )

    @staticmethod
    def delete_snapshots(
        transaction: Transaction,
        row_type: Literal["ib", "rha"],
        snapshot_ids: Sequence[str],
    ) -> None:
        declaration_type = (
            "ib_hours_declaration" if row_type == "ib" else "rha_hours_declaration"
        )
        fact_types = [declaration_type]
        if row_type == "rha":
            fact_types.extend(["project_observation", "project_management"])
        for snapshot_id in snapshot_ids:
            for fact_type in fact_types:
                execute(
                    transaction,
                    f"""given $snapshot: string;
                    match $fact isa {fact_type}, has ubwfris_workbook_snapshot_id == $snapshot;
                    delete $fact;""",
                    [{"snapshot": snapshot_id}],
                )
            if row_type == "rha":
                for relation in ("project_structure", "organizational_structure"):
                    WorkbookProjection._remove_hierarchy_provenance(
                        transaction, relation, snapshot_id
                    )

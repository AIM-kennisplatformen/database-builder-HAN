"""Project workbook facts into TypeDB and collect their PostgreSQL evidence."""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from itertools import batched
from typing import Literal

from typedb.driver import Transaction

from domain.models.person import Person
from domain.models.ubwfris import IbRow, RhaRow
from infrastructure.shared.typedb.graph_ids import stable_graph_id
from infrastructure.shared.typedb.query import execute, rows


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
    """Publish domain facts with stable keys and collect their source evidence."""

    def __init__(
        self, transaction: Transaction, row_type: Literal["ib", "rha"], snapshot_id: str
    ) -> None:
        self._transaction: Transaction = transaction
        self._row_type: Literal["ib", "rha"] = row_type
        self._snapshot_id: str = snapshot_id
        self._project_codes: set[str] = set()
        self._cost_codes: set[str] = set()
        self._unit_types: dict[str, str] = {}
        self._unit_ids: dict[str, str] = {}
        self._shared_fact_ids: set[str] = set()
        self._row_queries: dict[str, list[dict[str, object]]] = {}
        self._facts_by_row: dict[int, dict[tuple[str, str], dict[str, str]]] = {}

    @property
    def facts_by_row(self) -> dict[int, list[dict[str, str]]]:
        return {
            row_number: [facts[key] for key in sorted(facts)]
            for row_number, facts in self._facts_by_row.items()
        }

    def _record_fact(self, kind: str, fact_id: str, row_number: int) -> None:
        self._facts_by_row.setdefault(row_number, {})[(kind, fact_id)] = {
            "type": kind,
            "id": fact_id,
        }

    def _row_fact_id(self, kind: str, row_number: int, qualifier: str = "") -> str:
        parts: tuple[str | int, ...] = (self._row_type, self._snapshot_id, row_number)
        if qualifier:
            parts += (qualifier,)
        return stable_graph_id(kind, *parts)

    def _queue_row_query(self, query: str, parameters: dict[str, object]) -> None:
        pending = self._row_queries.setdefault(query, [])
        pending.append({**parameters, "input": len(pending)})
        if len(pending) == 200:
            self._flush_row_query(query, pending)

    def _flush_row_query(self, query: str, parameters: list[dict[str, object]]) -> None:
        if not parameters:
            return
        inserted = list(rows(self._transaction, query, parameters))
        indices = [
            value.try_get_value()
            if (value := result.get("input")) is not None
            else None
            for result in inserted
        ]
        if len(indices) != len(parameters) or set(indices) != set(
            range(len(parameters))
        ):
            raise RuntimeError(
                "Workbook fact did not resolve exactly one set of role players per row"
            )
        parameters.clear()

    def flush_rha_rows(self) -> None:
        for query, parameters in self._row_queries.items():
            self._flush_row_query(query, parameters)

    def record_rha_person_facts(
        self, person: Person, row_number: int, employee_number: str | None = None
    ) -> None:
        self._record_fact("person", person.id.id, row_number)
        if employee_number is not None:
            self._record_fact("ubwfris_identity", employee_number, row_number)
            self._record_fact(
                "ubwfris_association",
                stable_graph_id("ubwfris_association", person.id.id, employee_number),
                row_number,
            )

    def is_published(self, representative_fact_id: str) -> bool:
        relation = f"{self._row_type}_hours_declaration"
        return (
            next(
                rows(
                    self._transaction,
                    f"""given $id: string;
                match $declaration isa {relation}, has graph_fact_id == $id;
                select $declaration; limit 1;""",
                    [{"id": representative_fact_id}],
                ),
                None,
            )
            is not None
        )

    def _project(self, code: str, name: str, row_number: int, reported_as: str) -> None:
        if code not in self._project_codes:
            execute(
                self._transaction,
                """given $code: string, $name: string;
                match not { $existing isa project, has project_id_ubwfris == $code; };
                insert $project isa project, has project_id_ubwfris == $code, has name == $name;""",
                [{"code": code, "name": name}],
            )
            self._project_codes.add(code)
        self._record_fact("project", code, row_number)
        self._insert_fact(
            "project_name_observation",
            "$project isa project, has project_id_ubwfris == $code;",
            "$fact isa project_name_observation, links (project: $project), has name == $name, has reported_as == $reported_as;",
            {"code": code, "name": name, "reported_as": reported_as},
            self._row_fact_id("project_name_observation", row_number, reported_as),
            row_number,
        )

    def _organizational_unit(
        self, kind: str, code: str, name: str, row_number: int
    ) -> None:
        if code in self._unit_ids:
            self._record_fact(self._unit_types[code], self._unit_ids[code], row_number)
            return
        existing = next(
            rows(
                self._transaction,
                """given $code: string;
                match $unit isa organizational_unit, has organizational_unit_id_ubwfris == $code,
                  has graph_fact_id $id;
                select $unit, $id;""",
                [{"code": code}],
            ),
            None,
        )
        fact_id = stable_graph_id("organizational_unit", "ubwfris", code)
        fact_type = kind
        if existing is None:
            execute(
                self._transaction,
                f"""given $code: string, $name: string, $id: string;
                insert $unit isa {kind}, has organizational_unit_id_ubwfris == $code,
                  has name == $name, has graph_fact_id == $id;""",
                [{"code": code, "name": name, "id": fact_id}],
            )
        else:
            unit = existing.get("unit")
            identity = existing.get("id")
            if unit is None or identity is None:
                raise RuntimeError("Organizational unit has no stable identity")
            fact_type = unit.as_entity().get_type().get_label()
            fact_id = identity.as_attribute().get_string()
        self._record_fact(fact_type, fact_id, row_number)
        self._unit_types[code] = fact_type
        self._unit_ids[code] = fact_id

    def _structure(
        self,
        kind: str,
        matches: str,
        roles: str,
        parameters: dict[str, object],
        row_number: int,
    ) -> None:
        parent_code = str(parameters["parent_code"])
        child_code = str(parameters["child_code"])
        parent_id = self._unit_ids.get(parent_code, parent_code)
        child_id = self._unit_ids.get(child_code, child_code)
        self._insert_fact(
            kind,
            matches,
            f"$fact isa {kind}, links ({roles});",
            parameters,
            stable_graph_id(kind, parent_id, child_id),
            row_number,
            shared=True,
        )

    def _insert_fact(
        self,
        kind: str,
        matches: str,
        insertion: str,
        parameters: dict[str, object],
        fact_id: str,
        row_number: int,
        *,
        shared: bool = False,
    ) -> None:
        self._record_fact(kind, fact_id, row_number)
        if shared:
            if fact_id in self._shared_fact_ids:
                return
            self._shared_fact_ids.add(fact_id)
        parameters = {**parameters, "fact_id": fact_id}
        insertion = insertion.removesuffix(";") + ", has graph_fact_id == $fact_id;"
        operation = "put" if shared else "insert"
        self._queue_row_query(
            f"{_given({**parameters, 'input': 0})}match {matches} {operation} {insertion} select $input;",
            parameters,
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
        }
        type_attribute = ""
        if project_type is not None:
            parameters["type"] = project_type
            type_attribute = ", has project_type == $type"
        self._insert_fact(
            "project_observation",
            "$project isa project, has project_id_ubwfris == $project_code;",
            f"""$fact isa project_observation, links (project: $project), has project_status == $status,
            has reported_as == $reported_as{type_attribute};""",
            parameters,
            self._row_fact_id("project_observation", row_number, reported_as),
            row_number,
        )

    def _rha_context(self, row: RhaRow) -> tuple[str, str, dict[str, object]]:
        parameters: dict[str, object] = {"department_code": row.department}
        roles = ", booking_unit: $booking_unit"
        matches = "$booking_unit isa organizational_unit, has organizational_unit_id_ubwfris == $department_code;"
        if row.department == row.main_department:
            self._organizational_unit(
                "department", row.department, row.department_name, row.row_number
            )
        else:
            self._organizational_unit(
                "department",
                row.main_department,
                row.main_department_name,
                row.row_number,
            )
            self._organizational_unit(
                "team", row.department, row.team_name, row.row_number
            )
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
                row.row_number,
            )
        if row.project_id != row.subproject_id:
            self._project(
                row.subproject_id, row.subproject_name, row.row_number, "child_project"
            )
            self._structure(
                "project_structure",
                """$parent isa project, has project_id_ubwfris == $parent_code;
                $child isa project, has project_id_ubwfris == $child_code;""",
                "project_parent: $parent, project_child: $child",
                {"parent_code": row.project_id, "child_code": row.subproject_id},
                row.row_number,
            )
            parameters["child_project_code"] = row.subproject_id
            matches += " $child_project isa project, has project_id_ubwfris == $child_project_code;"
            roles += ", child_project: $child_project"
        if row.project_id == row.subproject_id:
            self._project(
                row.subproject_id, row.subproject_name, row.row_number, "child_project"
            )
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

    def write_ib_rows(self, resolved_rows: Sequence[tuple[IbRow, Person]]) -> None:
        projects_by_code: dict[str, dict[str, object]] = {}
        costs_by_code: dict[str, dict[str, object]] = {}
        for row, person in resolved_rows:
            _ = projects_by_code.setdefault(
                row.project_id, {"code": row.project_id, "name": row.project_name}
            )
            _ = costs_by_code.setdefault(row.cost_center, {"code": row.cost_center})
            self._record_fact("person", person.id.id, row.row_number)
            self._record_fact("project", row.project_id, row.row_number)
            self._record_fact("cost_center", row.cost_center, row.row_number)
            self._record_fact(
                "project_name_observation",
                self._row_fact_id(
                    "project_name_observation", row.row_number, "project"
                ),
                row.row_number,
            )
            self._record_fact(
                "ib_hours_declaration",
                self._row_fact_id("ib_hours_declaration", row.row_number),
                row.row_number,
            )
        for batch in batched(projects_by_code.values(), 200):
            execute(
                self._transaction,
                """given $code: string, $name: string;
                match not { $existing isa project, has project_id_ubwfris == $code; };
                insert $project isa project, has project_id_ubwfris == $code, has name == $name;""",
                batch,
            )
        for batch in batched(costs_by_code.values(), 200):
            execute(
                self._transaction,
                "given $code: string; put $cost isa cost_center, has cost_center_id_ubwfris == $code;",
                batch,
            )
        for batch in batched(resolved_rows, 200):
            parameters = [
                {
                    "person_id": person.id.id,
                    "project_code": row.project_id,
                    "cost_code": row.cost_center,
                    "name": row.project_name,
                    "observation_id": self._row_fact_id(
                        "project_name_observation", row.row_number, "project"
                    ),
                    "declaration_id": self._row_fact_id(
                        "ib_hours_declaration", row.row_number
                    ),
                    "row": row.row_number,
                    "period": row.period,
                    "budgeted": row.budgeted_hours,
                    "projected": row.projected_hours,
                    "booked": row.booked_hours,
                    "remaining": row.remaining_hours,
                }
                for row, person in batch
            ]
            inserted = list(
                rows(
                    self._transaction,
                    """given $person_id: string, $project_code: string, $cost_code: string,
                    $name: string, $observation_id: string, $declaration_id: string,
                    $row: integer, $period: integer,
                    $budgeted: decimal, $projected: decimal, $booked: decimal, $remaining: decimal;
                    match $person isa person, has person_id == $person_id;
                    $project isa project, has project_id_ubwfris == $project_code;
                    $cost isa cost_center, has cost_center_id_ubwfris == $cost_code;
                    insert $observation isa project_name_observation, links (project: $project),
                      has name == $name, has reported_as "project", has graph_fact_id == $observation_id;
                    $declaration isa ib_hours_declaration,
                      links (person: $person, project: $project, cost_center: $cost),
                      has reporting_period == $period, has budgeted_hours == $budgeted,
                      has projected_hours == $projected, has booked_hours == $booked,
                      has remaining_hours == $remaining, has graph_fact_id == $declaration_id;
                    select $row;""",
                    parameters,
                )
            )
            inserted_row_numbers = [
                value.try_get_value()
                if (value := result.get("row")) is not None
                else None
                for result in inserted
            ]
            expected_row_numbers = [row.row_number for row, _ in batch]
            if len(inserted_row_numbers) != len(expected_row_numbers) or set(
                inserted_row_numbers
            ) != set(expected_row_numbers):
                raise RuntimeError(
                    "Workbook fact did not resolve exactly one set of role players per row"
                )

    def write_rha_row(
        self, row: RhaRow, person: Person, manager: Person | None
    ) -> None:
        self._project(row.project_id, row.project_name, row.row_number, "project")
        if row.cost_center not in self._cost_codes:
            execute(
                self._transaction,
                "given $code: string; put $cost isa cost_center, has cost_center_id_ubwfris == $code;",
                [{"code": row.cost_center}],
            )
            self._cost_codes.add(row.cost_center)
        self._record_fact("cost_center", row.cost_center, row.row_number)
        parameters: dict[str, object] = {
            "person_id": person.id.id,
            "project_code": row.project_id,
            "cost_code": row.cost_center,
        }
        matches = (
            "$person isa person, has person_id == $person_id; "
            "$project isa project, has project_id_ubwfris == $project_code; "
            "$cost isa cost_center, has cost_center_id_ubwfris == $cost_code; "
        )
        roles = "person: $person, project: $project, cost_center: $cost"
        context_matches, context_roles, context_parameters = self._rha_context(row)
        matches += context_matches
        roles += context_roles
        parameters.update(context_parameters)
        parameters.update({"registered": row.registration_date, "hours": row.hours})
        if manager is not None:
            self._insert_fact(
                "project_management",
                "$manager isa person, has person_id == $manager_id; $project isa project, has project_id_ubwfris == $project_code;",
                "$fact isa project_management, links (subject: $manager, project: $project);",
                {"manager_id": manager.id.id, "project_code": row.project_id},
                stable_graph_id("project_management", manager.id.id, row.project_id),
                row.row_number,
                shared=True,
            )
        self._insert_fact(
            "rha_hours_declaration",
            matches,
            f"$fact isa rha_hours_declaration, links ({roles}), has registered_on == $registered, has registered_hours == $hours;",
            parameters,
            self._row_fact_id("rha_hours_declaration", row.row_number),
            row.row_number,
        )

    @staticmethod
    def delete_facts(
        transaction: Transaction, facts: Sequence[tuple[str, str]]
    ) -> None:
        removable_types = {
            "ib_hours_declaration",
            "rha_hours_declaration",
            "project_name_observation",
            "project_observation",
            "project_management",
            "project_structure",
            "organization_structure",
            "department_structure",
            "team_structure",
        }
        removable = [fact for fact in facts if fact[0] in removable_types]
        for kind, fact_batch in _group_facts(removable):
            for batch in batched(fact_batch, 200):
                execute(
                    transaction,
                    f"""given $id: string;
                    match $fact isa {kind}, has graph_fact_id == $id;
                    delete $fact;""",
                    [{"id": fact_id} for fact_id in batch],
                )


def _group_facts(facts: Sequence[tuple[str, str]]) -> list[tuple[str, list[str]]]:
    groups: dict[str, list[str]] = {}
    for kind, fact_id in facts:
        groups.setdefault(kind, []).append(fact_id)
    return list(groups.items())

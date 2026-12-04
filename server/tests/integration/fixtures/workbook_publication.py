from decimal import Decimal

import pytest

from domain.models.ubwfris import IbRow


@pytest.fixture
def ib_row() -> IbRow:
    return IbRow(
        row_number=1,
        project_id="publication-project",
        project_name="Synthetic Project",
        employee_name="Synthetic Employee",
        budgeted_hours=Decimal(40),
        projected_hours=Decimal(32),
        booked_hours=Decimal(8),
        period=202612,
        remaining_hours=Decimal(24),
        cost_center="publication-cost-center",
    )

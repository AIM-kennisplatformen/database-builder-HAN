"""Graph employee profile schema shared by employee source adapters."""

from typing import ClassVar, cast

from httpx import Response
from kiota_abstractions.base_request_configuration import RequestConfiguration
from kiota_abstractions.native_response_handler import NativeResponseHandler
from kiota_http.middleware.options import ResponseHandlerOption
from msgraph.graph_service_client import GraphServiceClient
from pydantic import BaseModel, ConfigDict, Field

from domain.models.employee import (
    Employee,
    EmployeeSelfReportedDetails,
    EmploymentDetails,
)


class GraphEmployeeProfile(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True)

    id: str = Field(min_length=1)
    display_name: str | None = Field(default=None, alias="displayName")
    given_name: str | None = Field(default=None, alias="givenName")
    surname: str | None = None
    mail: str | None = None
    company_name: str | None = Field(default=None, alias="companyName")
    department: str | None = None
    job_title: str | None = Field(default=None, alias="jobTitle")
    skills: list[str] | None = None
    responsibilities: list[str] | None = None
    interests: list[str] | None = None
    account_enabled: bool | None = Field(default=None, alias="accountEnabled")


GRAPH_EMPLOYEE_PROFILE_FIELDS = (
    "id",
    "displayName",
    "givenName",
    "surname",
    "mail",
    "companyName",
    "department",
    "jobTitle",
    "skills",
    "responsibilities",
    "interests",
)


async def fetch_employee(
    client: GraphServiceClient, member_id: str, *, include_account_enabled: bool = False
) -> Employee:
    request = client.users.by_user_id(member_id)
    query = request.UserItemRequestBuilderGetQueryParameters(
        select=[
            *GRAPH_EMPLOYEE_PROFILE_FIELDS,
            *(["accountEnabled"] if include_account_enabled else []),
        ]
    )
    response = cast(
        Response | None,
        await request.get(
            request_configuration=RequestConfiguration(
                query_parameters=query,
                options=[ResponseHandlerOption(NativeResponseHandler())],
            )
        ),
    )
    if response is None:
        raise ValueError("Graph returned no employee profile")

    return parse_employee_profile(
        GraphEmployeeProfile.model_validate_json(response.content), member_id
    )


def parse_employee_profile(profile: GraphEmployeeProfile, member_id: str) -> Employee:
    if profile.id != member_id:
        raise ValueError("Graph profile id differs from group member id")
    return Employee(
        id=profile.id,
        display_name=profile.display_name,
        given_name=profile.given_name,
        surname=profile.surname,
        mail=profile.mail,
        employment_details=EmploymentDetails(
            company_name=profile.company_name,
            department=profile.department,
            job_title=profile.job_title,
        ),
        self_reported_details=EmployeeSelfReportedDetails(
            skills=profile.skills,
            responsibilities=profile.responsibilities,
            interests=profile.interests,
        ),
        account_enabled=profile.account_enabled,
    )

import httpx
from kiota_abstractions.authentication import AuthenticationProvider

class GraphRequestAdapter:
    def __init__(
        self,
        auth_provider: AuthenticationProvider,
        client: httpx.AsyncClient | None = ...,
    ) -> None: ...
    base_url: str

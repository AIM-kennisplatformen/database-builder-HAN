"""Shared Qdrant clients and collection setup."""

from qdrant_client import AsyncQdrantClient, QdrantClient, models

from config import config


class QdrantBase:
    """Own the configured sync setup client and async runtime client."""

    def __init__(self) -> None:
        self.collection: str = config.qdrant.collection
        self._setup_client: QdrantClient = QdrantClient(
            host=config.qdrant.host,
            port=config.qdrant.port_http,
            api_key=config.qdrant.api_key,
            timeout=30,
            https=config.qdrant.https,
        )
        try:
            if not self._setup_client.collection_exists(self.collection):
                _ = self._setup_client.create_collection(
                    collection_name=self.collection,
                    vectors_config=models.VectorParams(
                        size=config.openai.embedding_dimension,
                        distance=models.Distance.COSINE,
                    ),
                )
        except BaseException:
            self._setup_client.close()
            raise
        try:
            self.client: AsyncQdrantClient = AsyncQdrantClient(
                host=config.qdrant.host,
                port=config.qdrant.port_http,
                api_key=config.qdrant.api_key,
                timeout=30,
                https=config.qdrant.https,
            )
        except BaseException:
            self._setup_client.close()
            raise

    async def aclose(self) -> None:
        """Close the async client used for runtime requests."""
        try:
            await self.client.close()
        finally:
            self._setup_client.close()

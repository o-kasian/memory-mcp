import random
import time
from typing import Protocol, Sequence

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    OpenAI,
    RateLimitError,
)


class EmbeddingProviderError(RuntimeError):
    """Base error for embedding-provider failures."""


class EmbeddingAuthError(EmbeddingProviderError):
    """Authentication/authorization failures."""


class EmbeddingRateLimitError(EmbeddingProviderError):
    """Provider rate-limit failures."""


class EmbeddingConnectivityError(EmbeddingProviderError):
    """Connectivity/timeout/upstream transient failures."""


class EmbeddingInvalidRequestError(EmbeddingProviderError):
    """Invalid request payload or unsupported model/input."""


class EmbeddingProvider(Protocol):
    def embed_text(self, text: str) -> list[float]:
        ...

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        ...


class OpenAIEmbeddingProvider:
    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str | None = None,
        timeout: float = 20.0,
        max_attempts: int = 3,
        initial_backoff_seconds: float = 0.5,
    ) -> None:
        self.model = model
        self.max_attempts = max_attempts
        self.initial_backoff_seconds = initial_backoff_seconds
        self.client = OpenAI(api_key=api_key, base_url=base_url, timeout=timeout)

    def embed_text(self, text: str) -> list[float]:
        vectors = self.embed_texts([text])
        return vectors[0]

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        payload = list(texts)
        if not payload:
            raise EmbeddingInvalidRequestError("Embedding input cannot be empty.")

        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self.client.embeddings.create(model=self.model, input=payload)
                return [list(item.embedding) for item in response.data]
            except AuthenticationError as exc:
                raise EmbeddingAuthError(str(exc)) from exc
            except BadRequestError as exc:
                raise EmbeddingInvalidRequestError(str(exc)) from exc
            except RateLimitError as exc:
                if attempt < self.max_attempts:
                    self._sleep_with_backoff(attempt)
                    continue
                raise EmbeddingRateLimitError(str(exc)) from exc
            except (APIConnectionError, APITimeoutError) as exc:
                if attempt < self.max_attempts:
                    self._sleep_with_backoff(attempt)
                    continue
                raise EmbeddingConnectivityError(str(exc)) from exc
            except APIStatusError as exc:
                mapped = self._map_api_status_error(exc)
                if isinstance(mapped, (EmbeddingRateLimitError, EmbeddingConnectivityError)):
                    if attempt < self.max_attempts:
                        self._sleep_with_backoff(attempt)
                        continue
                raise mapped from exc

        raise EmbeddingConnectivityError("Unexpected retry loop termination.")

    def _sleep_with_backoff(self, attempt: int) -> None:
        # Exponential backoff with jitter to reduce retry synchronization.
        base = self.initial_backoff_seconds * (2 ** (attempt - 1))
        jitter = random.uniform(0, base * 0.25)
        time.sleep(base + jitter)

    @staticmethod
    def _map_api_status_error(exc: APIStatusError) -> EmbeddingProviderError:
        status_code = getattr(exc, "status_code", None)
        if status_code in (401, 403):
            return EmbeddingAuthError(str(exc))
        if status_code == 429:
            return EmbeddingRateLimitError(str(exc))
        if status_code in (400, 404, 422):
            return EmbeddingInvalidRequestError(str(exc))
        if status_code == 408 or (status_code is not None and status_code >= 500):
            return EmbeddingConnectivityError(str(exc))
        return EmbeddingProviderError(str(exc))

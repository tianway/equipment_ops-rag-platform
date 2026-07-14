import json
from typing import Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError


class MinerUClientError(RuntimeError):
    def __init__(self, code: str, message: str | None = None) -> None:
        super().__init__(message or code)
        self.code = code


class MinerUHealth(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: str
    version: str
    protocol_version: int


class MinerUParseResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: str
    backend: str
    content_list: tuple[dict[str, object], ...] = Field(default_factory=tuple)


class MinerUParserClient(Protocol):
    def health(self) -> MinerUHealth:
        """Check the service and protocol version."""

    def parse_pdf(self, content: bytes, *, filename: str) -> MinerUParseResult:
        """Return only the supported legacy content-list contract."""


class HttpMinerUClient:
    def __init__(
        self,
        *,
        base_url: str,
        expected_version: str = "3.4.4",
        expected_protocol_version: int = 2,
        connect_timeout_seconds: float = 5.0,
        read_timeout_seconds: float = 600.0,
        request_timeout_seconds: float = 900.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._expected_version = expected_version
        self._expected_protocol_version = expected_protocol_version
        self._client = httpx.Client(
            base_url=base_url,
            timeout=httpx.Timeout(
                request_timeout_seconds,
                connect=connect_timeout_seconds,
                read=read_timeout_seconds,
            ),
            transport=transport,
        )

    def health(self) -> MinerUHealth:
        payload = self._json_request("GET", "/health")
        try:
            health = MinerUHealth.model_validate(payload)
        except ValidationError as exc:
            raise MinerUClientError("invalid_health_response") from exc
        if health.status != "healthy":
            raise MinerUClientError("service_unhealthy")
        self._check_versions(
            version=health.version,
            protocol_version=health.protocol_version,
        )
        return health

    def parse_pdf(self, content: bytes, *, filename: str) -> MinerUParseResult:
        if not content:
            raise ValueError("content must not be empty")
        payload = self._json_request(
            "POST",
            "/file_parse",
            files={"files": (filename, content, "application/pdf")},
            data={
                "backend": "pipeline",
                "parse_method": "auto",
                "return_md": "false",
                "return_middle_json": "false",
                "return_model_output": "false",
                "return_content_list": "true",
                "return_images": "false",
                "response_format_zip": "false",
            },
        )
        version = _required_str(payload, "version")
        backend = _required_str(payload, "backend")
        if version != self._expected_version:
            raise MinerUClientError("version_mismatch")
        if backend != "pipeline":
            raise MinerUClientError("backend_mismatch")
        results = payload.get("results")
        if not isinstance(results, dict) or len(results) != 1:
            raise MinerUClientError("invalid_parse_response")
        result = next(iter(results.values()))
        if not isinstance(result, dict):
            raise MinerUClientError("invalid_parse_response")
        raw_content_list = result.get("content_list")
        if not isinstance(raw_content_list, str):
            raise MinerUClientError("content_list_missing")
        try:
            content_list = json.loads(raw_content_list)
        except (TypeError, json.JSONDecodeError) as exc:
            raise MinerUClientError("content_list_invalid_json") from exc
        if not isinstance(content_list, list) or not all(
            isinstance(block, dict) for block in content_list
        ):
            raise MinerUClientError("content_list_invalid_contract")
        for block in content_list:
            if not isinstance(block.get("type"), str):
                raise MinerUClientError("content_list_invalid_contract")
            page_idx = block.get("page_idx")
            if page_idx is not None and not isinstance(page_idx, int):
                raise MinerUClientError("content_list_invalid_contract")
        return MinerUParseResult(
            version=version,
            backend=backend,
            content_list=tuple(content_list),
        )

    def close(self) -> None:
        self._client.close()

    def _json_request(self, method: str, path: str, **kwargs: object) -> dict[str, object]:
        try:
            response = self._client.request(method, path, **kwargs)
            response.raise_for_status()
        except httpx.ConnectTimeout as exc:
            raise MinerUClientError("connection_timeout") from exc
        except httpx.ReadTimeout as exc:
            raise MinerUClientError("read_timeout") from exc
        except httpx.TimeoutException as exc:
            raise MinerUClientError("request_timeout") from exc
        except httpx.ConnectError as exc:
            raise MinerUClientError("connection_error") from exc
        except httpx.HTTPStatusError as exc:
            raise MinerUClientError(
                "http_error",
                f"mineru_http_{exc.response.status_code}",
            ) from exc
        try:
            payload = response.json()
        except json.JSONDecodeError as exc:
            raise MinerUClientError("invalid_json") from exc
        if not isinstance(payload, dict):
            raise MinerUClientError("invalid_json")
        return payload

    def _check_versions(self, *, version: str, protocol_version: int) -> None:
        if version != self._expected_version:
            raise MinerUClientError("version_mismatch")
        if protocol_version != self._expected_protocol_version:
            raise MinerUClientError("protocol_version_mismatch")


def _required_str(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise MinerUClientError("invalid_parse_response")
    return value

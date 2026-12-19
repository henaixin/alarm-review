import httpx

from crip import UpstreamError


class OpenAICompatibleAdapter:
    """Shared request transport for providers using Chat Completions semantics."""

    invalid_response_code = "OPENAI_COMPATIBLE_RESPONSE_INVALID"
    http_error_prefix = "OPENAI_COMPATIBLE_HTTP"

    def __init__(self, endpoint, model):
        self.endpoint = endpoint
        self.model = model

    def build_body(self, photo, alarm):
        raise NotImplementedError

    def parse_response(self, payload):
        raise NotImplementedError

    async def analyze(self, client, key, photo, alarm):
        try:
            response = await client.post(
                self.endpoint,
                headers={"Authorization": f"Bearer {key}"},
                json=self.build_body(photo, alarm),
            )
        except httpx.InvalidURL:
            raise
        except httpx.HTTPError as error:
            raise UpstreamError(f"{self.http_error_prefix}_NETWORK") from error
        if not response.is_success:
            raise UpstreamError(f"{self.http_error_prefix}_{response.status_code}")
        try:
            payload = response.json()
        except (ValueError, TypeError):
            raise UpstreamError(self.invalid_response_code) from None
        return self.parse_response(payload)

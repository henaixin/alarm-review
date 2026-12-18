import httpx
import pytest

from alarm_review.crip import CripAdapter, CripError


class Config:
    base = "http://crip.test"
    password = ""


@pytest.mark.anyio
async def test_image_fetches_authenticated_jpeg():
    def handler(request):
        assert request.url.path == "/media/a.jpg"
        assert request.headers["authorization"] == "Bearer token"
        return httpx.Response(200, content=b"\xff\xd8\xffphoto", headers={"content-type": "image/jpeg"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = CripAdapter(Config(), client)
        adapter.token = "token"
        assert await adapter.image("/media/a.jpg") == b"\xff\xd8\xffphoto"


@pytest.mark.anyio
async def test_image_rejects_unsafe_path():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200))) as client:
        adapter = CripAdapter(Config(), client)
        adapter.token = "token"
        with pytest.raises(CripError, match="CRIP_IMAGE_URL_INVALID"):
            await adapter.image("/um/get_public_key")

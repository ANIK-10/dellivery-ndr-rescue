from app.main import app
from tests.test_api import api, start  # noqa: F401  (the api fixture)


def test_only_chat_and_call_may_be_framed_and_only_by_this_site(api):  # noqa: F811
    cid = start(api).json()["conversation_id"]
    token = app.state.db.conversation(cid)["token"]
    for path in (f"/chat/{token}", f"/call/{token}"):
        h = api.get(path).headers
        assert (h["x-frame-options"], h["content-security-policy"]) == ("SAMEORIGIN", "frame-ancestors 'self'")
    for path in ("/ops", "/healthz", f"/api/chat/{token}", "/api/ops/metrics"):
        h = api.get(path).headers
        assert (h["x-frame-options"], h["content-security-policy"]) == ("DENY", "frame-ancestors 'none'")

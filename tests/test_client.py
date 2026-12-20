import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from advanced_ac_configurator.verkada.client import VerkadaClient


class StubResponse:
    status_code = 204
    content = b""
    text = ""


class StubSession:
    def __init__(self):
        self.headers = {}
        self.calls = []

    def request(self, method, url, params=None, json=None, timeout=None):
        self.calls.append((method, url, params))
        return StubResponse()


def test_delete_user_uses_query_param_shape():
    # Regression: DELETE /v2/core/users/{id} returns 403 live; the spec
    # shape is DELETE /v2/core/users?user_id={id}.
    client = VerkadaClient("test-key", "https://api.example.com")
    client.session = StubSession()
    client.delete_user("user-123")
    assert client.session.calls == [
        ("DELETE", "https://api.example.com/v2/core/users", {"user_id": "user-123"})
    ]

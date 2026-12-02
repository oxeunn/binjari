import io
import json

from binjari import update


def serve(monkeypatch, tag):
    body = json.dumps({"tag_name": tag, "html_url": f"https://github.com/oxeunn/binjari/releases/tag/{tag}"}).encode()
    monkeypatch.setattr(update.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(body))


def test_newer_release_is_reported(monkeypatch):
    monkeypatch.setattr(update, "__version__", "1.1.0")
    serve(monkeypatch, "v1.10.0")  # compared as numbers, not text
    assert update.fetch() == {"version": "1.10.0", "url": "https://github.com/oxeunn/binjari/releases/tag/v1.10.0"}


def test_same_or_older_release_is_not(monkeypatch):
    monkeypatch.setattr(update, "__version__", "1.1.0")
    serve(monkeypatch, "v1.1.0")
    assert update.fetch() is None
    serve(monkeypatch, "v1.0.0")
    assert update.fetch() is None

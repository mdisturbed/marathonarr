import pytest


@pytest.fixture(autouse=True)
def no_tvmaze(monkeypatch):
    """Tests never reach TVmaze; a test that wants logos passes its own fetch."""
    from mtn import logos

    def offline(user_agent, timeout=10.0):
        def fetch(url):
            raise OSError("offline in tests")
        return fetch
    monkeypatch.setattr(logos, "make_fetch", offline)

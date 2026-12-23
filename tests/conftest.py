import os

import pytest

# Local mode: in-memory tables, no AWS. Synthetic emails only.
for k in ("DATA_TABLE", "EVENTS_TABLE", "DATA_BUCKET"):
    os.environ.pop(k, None)
os.environ["APPHUB_USAGE"] = "off"      # no App Hub events from tests


@pytest.fixture(autouse=True)
def no_tagger(monkeypatch):
    """The tagger runs after every import; tests that aren't about tags get no tags (and no model call)."""
    from recipeagent import llm

    monkeypatch.setattr(llm, "FAKE_ROLES", {"tagger": lambda *a: {"tags": []}, "shopper": lambda *a: {"picks": []}})


@pytest.fixture(autouse=True)
def fresh_db():
    from recipeagent import blobs, db

    db.reset_memory()
    blobs.reset_memory()
    yield
    db.reset_memory()
    blobs.reset_memory()


@pytest.fixture
def sign_in():
    from recipeagent.domain import people

    def _sign_in(name: str, email: str | None = None, sub: str | None = None):
        email = email or f"{name.lower()}@example.test"
        return people.sign_in(sub or f"sub-{email}", email, name)

    return _sign_in

import re

from helpers import REPO_ROOT

COMPOSE = REPO_ROOT / "deploy" / "docker-compose.yml"


def test_compose_images_are_pinned_by_digest() -> None:
    # An image tagged `local` is built from this repo and never pulled.
    images = re.findall(r"^\s+image:\s+(\S+)$", COMPOSE.read_text(), flags=re.MULTILINE)
    pulled = [image for image in images if not image.endswith(":local")]
    assert len(pulled) == 2
    assert all(re.search(r"@sha256:[0-9a-f]{64}$", image) for image in pulled)


def test_no_update_statements_on_observation() -> None:
    pattern = re.compile(r"\b(UPDATE\s+observation|DELETE\s+FROM\s+observation)\b", re.IGNORECASE)
    for path in (REPO_ROOT / "ml-python" / "src").rglob("*.py"):
        assert not pattern.search(path.read_text()), path

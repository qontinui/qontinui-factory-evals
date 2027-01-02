import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_a_relock_keeps_the_release_age():
    config = tomllib.loads((ROOT / "poetry.toml").read_text())
    assert config["solver"]["min-release-age"] == 14
    # Poetry before 2.4.0 ignores that setting without a word.
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert project["tool"]["poetry"]["requires-poetry"] == ">=2.4"

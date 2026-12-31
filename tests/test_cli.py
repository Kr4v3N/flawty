import json
from pathlib import Path

import pytest

from tests.conftest import LEDGER_TOKEN
from valkeep.cli import main

EXAMPLES = Path(__file__).parent.parent / "examples"


def run(port: int, *extra: str) -> int:
    target, recipe = str(EXAMPLES / "target.toml"), str(EXAMPLES / "recipe.json")
    return main(["run", "--port", str(port), "--target", target, "--recipe", recipe, *extra])


def test_run_then_verify(
    shop_port: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("VALKEEP_LAB_LEDGER_TOKEN", LEDGER_TOKEN)
    report = tmp_path / "report.json"
    assert run(shop_port, "--output", str(report)) == 0
    assert "CONFIRMED" in capsys.readouterr().out
    assert main(["verify", str(report)]) == 0
    assert "CONFIRMED" in capsys.readouterr().out

    data = json.loads(report.read_text())
    report.write_text(json.dumps({**data, "verdict": "NOT_PROVEN"}))
    assert main(["verify", str(report)]) == 1
    assert "does not follow" in capsys.readouterr().err


def test_missing_credential_is_explained(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("VALKEEP_LAB_LEDGER_TOKEN", raising=False)
    assert run(1) == 2
    assert "VALKEEP_LAB_LEDGER_TOKEN" in capsys.readouterr().err


def test_credential_that_cannot_be_sent_is_explained(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("VALKEEP_LAB_LEDGER_TOKEN", "clé")
    assert run(1) == 2
    message = capsys.readouterr().err
    assert "VALKEEP_LAB_LEDGER_TOKEN" in message
    assert "clé" not in message


def test_missing_file_is_explained(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["verify", "/nonexistent/report.json"]) == 2
    assert "report.json" in capsys.readouterr().err


@pytest.mark.parametrize("content", ["not json", "[" * 100_000])
def test_unreadable_recipe_is_explained(
    content: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("VALKEEP_LAB_LEDGER_TOKEN", LEDGER_TOKEN)
    recipe = tmp_path / "recipe.json"
    recipe.write_text(content)
    target = str(EXAMPLES / "target.toml")
    assert main(["run", "--port", "1", "--target", target, "--recipe", str(recipe)]) == 2
    assert "recipe" in capsys.readouterr().err

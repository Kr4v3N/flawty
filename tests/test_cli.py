import json
from pathlib import Path

import pytest

from flawty.cli import main
from tests.conftest import LEDGER_TOKEN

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
    monkeypatch.setenv("FLAWTY_LAB_LEDGER_TOKEN", LEDGER_TOKEN)
    report = tmp_path / "report.json"
    assert run(shop_port, "--output", str(report)) == 0
    assert "CONFIRMED" in capsys.readouterr().out
    assert main(["verify", str(report)]) == 0
    assert "CONFIRMED" in capsys.readouterr().out

    data = json.loads(report.read_text())
    report.write_text(json.dumps({**data, "verdict": "NOT_PROVEN"}))
    assert main(["verify", str(report)]) == 1
    assert "does not follow" in capsys.readouterr().err


def test_run_shows_the_faulty_line(
    shop_port: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("FLAWTY_LAB_LEDGER_TOKEN", LEDGER_TOKEN)
    target, recipe = str(EXAMPLES / "charge-target.toml"), str(EXAMPLES / "charge-recipe.json")
    arguments = ["run", "--port", str(shop_port), "--target", target, "--recipe", recipe]
    output = ["--rule", "charge_integrity", "--output", str(tmp_path / "report.json")]
    assert main(arguments + output) == 0
    assert "charged 100, owed 1500, quantity 1, in minor units" in capsys.readouterr().out


def test_race_example_is_confirmed(
    shop_port: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("FLAWTY_LAB_LEDGER_TOKEN", LEDGER_TOKEN)
    target, recipe = str(EXAMPLES / "target.toml"), str(EXAMPLES / "race-recipe.json")
    report = tmp_path / "report.json"
    arguments = ["--target", target, "--recipe", recipe, "--output", str(report)]
    assert main(["run", "--port", str(shop_port), *arguments]) == 0
    assert "paid 5000, refunded 10000 in 2 refund(s)" in capsys.readouterr().out
    assert main(["verify", str(report)]) == 0


def test_missing_credential_is_explained(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("FLAWTY_LAB_LEDGER_TOKEN", raising=False)
    assert run(1) == 2
    assert "FLAWTY_LAB_LEDGER_TOKEN" in capsys.readouterr().err


def test_credential_that_cannot_be_sent_is_explained(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FLAWTY_LAB_LEDGER_TOKEN", "clé")
    assert run(1) == 2
    message = capsys.readouterr().err
    assert "FLAWTY_LAB_LEDGER_TOKEN" in message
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
    monkeypatch.setenv("FLAWTY_LAB_LEDGER_TOKEN", LEDGER_TOKEN)
    recipe = tmp_path / "recipe.json"
    recipe.write_text(content)
    target = str(EXAMPLES / "target.toml")
    assert main(["run", "--port", "1", "--target", target, "--recipe", str(recipe)]) == 2
    assert "recipe" in capsys.readouterr().err


def test_coupon_rule_from_the_command_line(
    shop_port: int,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("FLAWTY_LAB_LEDGER_TOKEN", LEDGER_TOKEN)
    recipe, report = str(EXAMPLES / "coupon-recipe.json"), str(tmp_path / "report.json")
    arguments = ["--rule", "coupon_limit", "--recipe", recipe, "--output", report]
    assert run(shop_port, *arguments) == 0
    assert "used 2 time(s), limit 1" in capsys.readouterr().out
    assert main(["verify", report]) == 0
    assert "WELCOME10" not in Path(report).read_text()

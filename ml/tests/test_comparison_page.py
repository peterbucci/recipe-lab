import json
import re
from pathlib import Path

import pytest

from recipe_lab_evaluation import comparison_page
from recipe_lab_evaluation.cli import main
from recipe_lab_evaluation.comparison import comparison_data

ROOT = Path(__file__).resolve().parents[2]
PUBLISHED_PAGE = ROOT / "docs" / "recommenders.html"
DEMO_PAGE = ROOT / "frontend" / "app" / "recommenders" / "walkthrough.html"


def _payload(page: str) -> str:
    return page.split('<script id="data" type="application/json">', 1)[1].split("</script>", 1)[0]


def test_checked_in_walkthrough_reproduces_the_bounded_report(tmp_path: Path) -> None:
    output = tmp_path / "preview" / "index.html"
    demo = tmp_path / "walkthrough.html"
    args = ["compare", "--output", str(output), "--output", str(demo)]
    assert main(args) == 0
    page = output.read_text(encoding="utf-8")
    assert page == PUBLISHED_PAGE.read_text(encoding="utf-8")
    assert page == DEMO_PAGE.read_text(encoding="utf-8")
    assert demo.read_bytes() == output.read_bytes()
    assert page.count("<!-- recipe-navigation -->") == 1
    assert json.loads(_payload(page)) == comparison_data()
    assert main(args) == 0
    assert output.read_bytes() == page.encode()
    assert "default-src 'none'" in page
    assert not re.search(r'\b(?:src|href)="(?!#)', page)
    assert not re.search(
        r"fetch\(|XMLHttpRequest|localStorage|sessionStorage|document.cookie", page
    )
    assert "Synthetic data" in page
    symbols = re.findall(r'<symbol id="dish-(\d+)"', page)
    assert sorted(map(int, symbols)) == list(range(1, 49))


def test_dish_titles_are_data_and_cannot_close_the_json_element(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = comparison_data()
    data["profiles"][0]["steps"][0]["rankings"][0][0]["title"] = "</script><b>Rice & peas</b>"
    monkeypatch.setattr(comparison_page, "comparison_data", lambda: data)
    html = comparison_page.comparison_html()
    assert "<b>Rice & peas</b>" not in html
    assert json.loads(_payload(html)) == data


def test_generation_failure_preserves_the_last_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def unavailable() -> None:
        raise ValueError("readiness check failed")

    page = tmp_path / "existing.html"
    page.write_bytes(b"existing page")
    monkeypatch.setattr(comparison_page, "comparison_data", unavailable)
    assert main(["compare", "--output", str(page)]) == 2
    assert "readiness" in capsys.readouterr().err
    assert page.read_bytes() == b"existing page"

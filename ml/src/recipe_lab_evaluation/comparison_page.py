"""Build the offline walkthrough from the fixed, synthetic comparison only."""

import json
from importlib.resources import files

from .comparison import comparison_data


def comparison_html() -> str:
    assets = files("recipe_lab_evaluation").joinpath("comparison_assets")
    template = assets.joinpath("template.html").read_text(encoding="utf-8")
    drawings = assets.joinpath("dishes.svg").read_text(encoding="utf-8")
    # Even a title containing a closing script tag stays inside the inert JSON block.
    payload = json.dumps(comparison_data(), ensure_ascii=False, separators=(",", ":"))
    payload = payload.replace("<", r"\u003c")
    return template.replace("<!-- dishes -->", drawings.strip()).replace("<!-- data -->", payload)

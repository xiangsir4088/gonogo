"""GoNoGo —— 生产变更起飞前检查单。

不要用 LLM 决定变更能不能上生产。

    >>> from gonogo import review
    >>> r = review({"meta": {"id": "CHG-1", "type": "normal"}, ...})
    >>> r.gate
    'BLOCK'
"""

from .engine import DEFAULT_RULES_DIR, build_context, review
from .models import Finding, Report, Rule, gate_for_score
from .report import render_html, render_json, render_markdown

__version__ = "0.1.0"

__all__ = [
    "review",
    "build_context",
    "render_markdown",
    "render_html",
    "render_json",
    "Report",
    "Rule",
    "Finding",
    "gate_for_score",
    "DEFAULT_RULES_DIR",
    "__version__",
]

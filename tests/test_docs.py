"""Every Python example in the README and the docs runs.

A page's code blocks run in order in one namespace, so a later block can use a name an earlier
one defined. The namespace starts with `requester` (answers every route with valid sample
data), `transport`, `token`, `channel_id` and `guild_id`. A block whose first line is
`# not run` is shown but skipped, because it needs the network or a library dispyre doesn't
depend on.
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import re
from pathlib import Path

import pytest

from tests.sample import Answering
from tests.test_gateway import FakeTransport

ROOT = Path(__file__).parent.parent
PAGES = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]
BLOCK = re.compile(r"^```python\n(.*?)^```", re.DOTALL | re.MULTILINE)


def blocks(page: Path) -> list[str]:
    """The runnable Python blocks of a page."""
    found = BLOCK.findall(page.read_text("utf-8"))
    return [code for code in found if not code.startswith("# not run")]


def run_block(code: str, namespace: dict[str, object], name: str) -> None:
    """Run one block, allowing a top-level `await`."""
    compiled = compile(code, name, "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
    result = eval(compiled, namespace)  # noqa: S307 - the docs are our own code
    if inspect.iscoroutine(result):
        asyncio.run(result)


def sent(requester: Answering) -> list[str]:
    """The operation ids the examples sent through `requester`."""
    return [request["route"].operation_id for request in requester.sent]


def test_every_page_has_a_runnable_example_or_none_at_all() -> None:
    assert sum(len(blocks(page)) for page in PAGES) >= 10  # noqa: PLR2004


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.name)
def test_the_examples_run(page: Path) -> None:
    requester = Answering()
    namespace: dict[str, object] = {
        "requester": requester,
        "transport": FakeTransport(),
        "token": "token",
        "channel_id": "5",
        "guild_id": "5",
    }
    for index, code in enumerate(blocks(page)):
        run_block(code, namespace, f"{page.name}[{index}]")
    if page.name == "caching.md":
        assert sent(requester).count("get_guild") == 1
    if page.name == "index.md":
        assert "create_message" in sent(requester)
    if page.name == "resolving.md":
        assert "get_guild" in sent(requester)

"""AST-based test: what an admin page does after it was sent runs the check again.

``test_route_coverage`` covers opening a page. An open page keeps its handlers for as
long as the browser stays on it, so each of them needs ``authorize_action`` too.

An async function in a page module passes when it

- is a page itself (``@ui.page``), which the route test covers, or
- calls ``authorize_action`` before anything else it awaits, and returns when refused, or
- awaits nothing but functions of its own module that pass, or
- is listed in ``_EXEMPT`` with the reason.

Plain functions are not checked: reading or writing stored data needs ``await``.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

_APP = "src/_apps/admin/pages/"

_EXEMPT: dict[tuple[str, str], str] = {
    (_APP + "agents.py", "refresh_runs"): "calls _render_recent_runs",
    (
        _APP + "accounts.py",
        "refresh_list",
    ): "runs in the page or after a checked action",
    (_APP + "accounts.py", "open_remove_confirm"): "opens a dialog; its button checks",
    (_APP + "agents.py", "_audit_sample"): "records a checked action",
    (
        _APP + "agents.py",
        "_render_recent_runs",
    ): "runs in the page or after a checked action",
    (
        _APP + "audit_log.py",
        "_on_row_clicked",
    ): "hands over to _show_detail, which checks",
    (_APP + "audit_log.py", "_report"): "shows or logs an error; reads no data",
    (_APP + "login.py", "try_login"): "signs in; there is no session yet",
    (_APP + "prompts.py", "_prompt_card"): "runs in the page",
    (_APP + "prompts.py", "render"): "runs in the page or after a checked action",
    (_APP + "setup.py", "create_first_admin"): "runs before the first admin exists",
}


def _calls(node: ast.AST, name: str) -> bool:
    return any(
        isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == name
        for n in ast.walk(node)
    )


def _own_nodes(function: ast.AsyncFunctionDef) -> list[ast.AST]:
    """The nodes of a function in source order, without nested functions."""
    found: list[ast.AST] = []

    def visit(node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            found.append(child)
            visit(child)

    for statement in function.body:
        if not isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found.append(statement)
            visit(statement)
    return found


def _awaits(function: ast.AsyncFunctionDef) -> list[ast.expr | ast.stmt]:
    """Every point where the function may wait, except for taking the button lock."""
    found = [
        n
        for n in _own_nodes(function)
        if isinstance(n, (ast.Await, ast.AsyncFor))
        or (
            isinstance(n, ast.AsyncWith)
            and not all(_calls(i.context_expr, "button_loading") for i in n.items)
        )
    ]
    return sorted(found, key=lambda n: (n.lineno, n.col_offset))


def _returns_when_refused(function: ast.AsyncFunctionDef) -> bool:
    """``if not await authorize_action(...): return`` or the two-step form of it."""
    names = {
        target.id
        for node in _own_nodes(function)
        if isinstance(node, ast.Assign) and _calls(node.value, "authorize_action")
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    for node in _own_nodes(function):
        if not isinstance(node, ast.If) or not isinstance(node.body[-1], ast.Return):
            continue
        test = node.test
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            if _calls(test.operand, "authorize_action"):
                return True
        elif (
            isinstance(test, ast.Compare)
            and isinstance(test.left, ast.Name)
            and test.left.id in names
            and isinstance(test.ops[0], ast.Is)
        ):
            return True
    return False


def _checks_first(function: ast.AsyncFunctionDef) -> bool:
    awaits = _awaits(function)
    return (
        bool(awaits)
        and isinstance(awaits[0], ast.Await)
        and _calls(awaits[0].value, "authorize_action")
        and _returns_when_refused(function)
    )


def _is_page(function: ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(d, ast.Call)
        and isinstance(d.func, ast.Attribute)
        and d.func.attr == "page"
        for d in function.decorator_list
    )


def _is_declaration(function: ast.AsyncFunctionDef) -> bool:
    """A Protocol method: its body is ``...``."""
    last = function.body[-1]
    return (
        isinstance(last, ast.Expr)
        and isinstance(last.value, ast.Constant)
        and last.value.value is Ellipsis
    )


def _unchecked(source: str) -> list[str]:
    """Names of the async functions that pass none of the first three rules."""
    functions = [
        n
        for n in ast.walk(ast.parse(source))
        if isinstance(n, ast.AsyncFunctionDef) and not _is_declaration(n)
    ]
    names = [f.name for f in functions]
    assert len(names) == len(set(names)), f"two async functions share a name: {names}"

    passing = {f.name for f in functions if _is_page(f) or _checks_first(f)}
    pages = {f.name for f in functions if _is_page(f)}
    while True:
        more = {
            f.name
            for f in functions
            if f.name not in passing
            and (awaits := _awaits(f))
            and all(
                isinstance(a, ast.Await)
                and isinstance(a.value, ast.Call)
                and isinstance(a.value.func, ast.Name)
                and a.value.func.id in passing - pages
                for a in awaits
            )
        }
        if not more:
            return [name for name in names if name not in passing]
        passing |= more


def _page_files() -> list[pathlib.Path]:
    return [
        p
        for p in sorted(pathlib.Path("src").rglob("*.py"))
        if "admin" in p.parts and "pages" in p.parts and p.name != "__init__.py"
    ]


def test_every_page_action_checks_access_again():
    unchecked = {
        (path.as_posix(), name)
        for path in _page_files()
        for name in _unchecked(path.read_text(encoding="utf-8"))
    }

    missing = sorted(unchecked - set(_EXEMPT))
    assert not missing, (
        "call authorize_action before the first other await, and return when it "
        f"refuses (or add an exemption with its reason): {missing}"
    )
    stale = sorted(set(_EXEMPT) - unchecked)
    assert not stale, f"no longer needed in _EXEMPT: {stale}"


_CHECK = "    if not await authorize_action(s, page_key='x'):\n        return\n"


@pytest.mark.parametrize(
    ("body", "passes"),
    [
        (_CHECK + "    await save()\n", True),
        (
            "    async with button_loading(b):\n"
            "        actor = await authorize_action(s, page_key='x')\n"
            "        if actor is None:\n"
            "            return\n"
            "        await save()\n",
            True,
        ),
        ("    await save()\n", False),
        ("    async with session() as s:\n        s.add(1)\n" + _CHECK, False),
        ("    await save()\n" + _CHECK, False),
        ("    await authorize_action(s, page_key='x')\n    await save()\n", False),
        (
            "    if not await authorize_action(s, page_key='x'):\n"
            "        note()\n"
            "    await save()\n",
            False,
        ),
    ],
)
def test_the_rule_itself(body: str, passes: bool):
    assert _unchecked(f"async def act():\n{body}") == ([] if passes else ["act"])


def test_a_function_may_rely_on_a_checked_one_but_not_on_a_page():
    checked = f"async def act():\n{_CHECK}    await save()\n"
    page = "@ui.page('/admin/x')\nasync def shown():\n    await require_auth()\n"

    assert _unchecked(checked + "async def click():\n    await act()\n") == []
    assert _unchecked(page + "async def click():\n    await shown()\n") == ["click"]

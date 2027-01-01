"""Reads the texts of the app's questions out of its source, so that a new question is checked too."""

import ast
import importlib
from collections import namedtuple
from pathlib import Path

import fieldcheck.cards

DEFAULT_YES, DEFAULT_NO = "go on", "cancel"

SourceQuestion = namedtuple("SourceQuestion", "where headline lines yes no")
Choice = namedtuple("Choice", "where title names")


def modules():
    folder = Path(fieldcheck.cards.__file__).parent
    for path in sorted(folder.glob("*.py")):
        yield importlib.import_module(f"fieldcheck.cards.{path.stem}"), ast.parse(path.read_text(encoding="utf-8"))


def calls(method):
    """(module, call) for every self.method(...) in the package."""
    for module, tree in modules():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == method:
                yield module, node


def argument(call, position, name):
    if len(call.args) > position:
        return call.args[position]
    return next((keyword.value for keyword in call.keywords if keyword.arg == name), None)


def text(module, node):
    """A text that is written out or named in the module, or None when it is put together while running."""
    if isinstance(node, ast.Name):
        node = ast.Constant(getattr(module, node.id, None))
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def fixed_texts(node):
    """The texts inside a list, without the pieces of those that are put together while running."""
    if isinstance(node, ast.JoinedStr):
        return []
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    return [found for child in ast.iter_child_nodes(node) for found in fixed_texts(child)]


def place(module, call):
    return f"{module.__name__.rpartition('.')[2]}:{call.lineno}"


def yes_no_questions():
    for module, call in calls("wait_enter"):
        yes, no = argument(call, 3, "yes"), argument(call, 4, "no")
        yield SourceQuestion(
            place(module, call),
            text(module, argument(call, 1, "big")),
            fixed_texts(argument(call, 2, "lines")),
            DEFAULT_YES if yes is None else text(module, yes),
            DEFAULT_NO if no is None else text(module, no),
        )


def choices():
    for module, call in calls("pick"):
        yield Choice(
            place(module, call),
            text(module, argument(call, 0, "title")),
            fixed_texts(argument(call, 1, "names")),
        )

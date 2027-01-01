"""Loads the tree-sitter parsers."""

import importlib
from functools import cache

from tree_sitter import Language, Node, Parser


def parse(module: str, loader: str, data: bytes) -> Node:
    return _parser(module, loader).parse(data).root_node


@cache
def _parser(module: str, loader: str) -> Parser:
    grammar = importlib.import_module(module)
    return Parser(Language(getattr(grammar, loader)()))

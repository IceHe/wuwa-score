"""Arithmetic for numeric expressions in weapon and character tables."""
import ast
from operator import add, sub, mul, truediv

_BINARY = {ast.Add: add, ast.Sub: sub, ast.Mult: mul, ast.Div: truediv}


def _number(node):
    if isinstance(node, ast.Constant) and type(node.value) in (float, int):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        return _BINARY[type(node.op)](_number(node.left), _number(node.right))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return (-1 if isinstance(node.op, ast.USub) else 1) * _number(node.operand)
    raise ValueError("Expected arithmetic expression")


def evaluate(expression):
    return _number(ast.parse(expression.strip(), mode="eval").body)

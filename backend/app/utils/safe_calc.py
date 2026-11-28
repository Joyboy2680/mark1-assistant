"""Safe deterministic arithmetic evaluator using Python AST (never uses eval)."""

from __future__ import annotations

import ast
import operator
import re

_ALLOWED_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
}

_ALLOWED_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_UNARY_OPS:
        return float(_ALLOWED_UNARY_OPS[type(node.op)](_eval_node(node.operand)))
    if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_BIN_OPS:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, (ast.Div, ast.Mod)) and right == 0:
            raise ValueError("หารด้วยศูนย์ไม่ได้")
        return float(_ALLOWED_BIN_OPS[type(node.op)](left, right))
    raise ValueError("นิพจน์คณิตศาสตร์ไม่รองรับ")


def evaluate_math_safely(raw_expr: str) -> float:
    """Evaluate basic arithmetic including `+ N%` / `- N%` VAT/discount expressions."""
    expr = raw_expr.replace(",", "").strip()
    # Support `1000 + 7%` -> `1000 * (1 + 7/100)` and `1000 - 10%` -> `1000 * (1 - 10/100)`
    expr = re.sub(
        r"(\d+(?:\.\d+)?)\s*([+\-])\s*(\d+(?:\.\d+)?)\s*%",
        r"(\1 \2 (\1 * \3 / 100))",
        expr,
    )
    expr = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1 / 100)", expr)

    if len(expr) > 120:
        raise ValueError("นิพจน์ยาวเกินกำหนด")

    tree = ast.parse(expr, mode="eval")
    result = _eval_node(tree)
    return round(result, 4)

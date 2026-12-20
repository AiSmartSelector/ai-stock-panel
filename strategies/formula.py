"""Evaluate the local selection formulas on time × stock arrays."""
import ast
from functools import lru_cache, reduce
import operator
from pathlib import Path
import re

import numpy as np
import pandas as pd


@lru_cache(maxsize=32)
def parse(source):
    definitions = {}
    output = None
    for line in source.split(";"):
        if not line.strip():
            continue
        name, sep, expr = re.split(r"(:=|:)", line.strip(), maxsplit=1)
        expr = re.sub(r"(?<![<>=])=(?!=)", "==", expr)
        expr = re.sub(r"\b(AND|OR)\b", lambda m: m[0].lower(), expr)
        tree = ast.parse(" ".join(expr.split()), mode="eval").body
        if sep == ":":
            output = tree
        else:
            definitions[name] = tree
    if output is None:
        raise ValueError("缺少选股输出")
    return definitions, output


def ref(x, n):
    result = np.zeros_like(x) if x.dtype == bool else np.full(x.shape, np.nan)
    result[n:] = x[:-n]
    return result


def barslast(x):
    i = np.arange(len(x))[:, None]
    return i - np.maximum.accumulate(np.where(x, i, -np.inf), axis=0)


def filtered(x, n):
    result = np.zeros_like(x, dtype=bool)
    next_allowed = np.zeros(x.shape[1], dtype=int)
    for i, row in enumerate(x):
        result[i] = row & (i >= next_allowed)
        next_allowed[result[i]] = i + n + 1
    return result


def rolling(x, n, method):
    window = pd.DataFrame(x).rolling(n)
    return getattr(window, method)().to_numpy()


def smooth(x, alpha):
    return pd.DataFrame(x).ewm(alpha=alpha, adjust=False).mean().to_numpy()


OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.Gt: operator.gt, ast.Lt: operator.lt, ast.Eq: operator.eq, ast.GtE: operator.ge, ast.LtE: operator.le,
    ast.And: np.logical_and, ast.Or: np.logical_or,
}


def evaluate(name, inputs, codes, names, shares):
    source = Path(__file__).with_name(name + ".txt").read_text(encoding="utf-8-sig")
    definitions, output = parse(source)
    values = dict(inputs)
    values.update(C=inputs["CLOSE"], H=inputs["HIGH"], L=inputs["LOW"], O=inputs["OPEN"])
    boards = {"创业板": ("30",), "科创板": ("68",), "北交所": ("4", "8", "92")}

    def finance(key):
        if key != 7:
            raise ValueError(f"缺少 FINANCE({key}) 数据")
        return np.where(shares > 0, shares, np.nan)

    functions = {
        "REF": ref, "BARSLAST": barslast, "FILTER": filtered,
        "BARSCOUNT": lambda x: np.isfinite(x).cumsum(axis=0),
        "HHV": lambda x, n: rolling(x, n, "max"),
        "LLV": lambda x, n: rolling(x, n, "min"),
        "MA": lambda x, n: rolling(x, n, "mean"),
        "COUNT": lambda x, n: rolling(x, n, "sum"),
        "SUM": lambda x, n: rolling(x, n, "sum"),
        "SMA": lambda x, n, m: smooth(x, m / n),
        "EMA": lambda x, n: smooth(x, 2 / (n + 1)),
        "CROSS": lambda x, y: (x > y) & (ref(x, 1) <= ref(y, 1)),
        "MAX": np.maximum, "MIN": np.minimum, "ABS": np.abs, "IF": np.where, "NOT": np.logical_not,
        "ZTPRICE": lambda x, r: np.floor(x * (1 + r) * 100 + 0.50000001) / 100,
        "DTPRICE": lambda x, r: np.floor(x * (1 - r) * 100 + 0.50000001) / 100,
        "FINANCE": finance,
        "INBLOCK": lambda board, yes, no: np.array([c.startswith(boards[board]) for c in codes]),
        "NAMELIKE": lambda prefix: np.array([s.upper().startswith(prefix) for s in names]),
    }

    # Resolve only dependencies of the output. Several files include unused financial fields.
    def visit(node):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id not in values:
                values[node.id] = visit(definitions[node.id])
            return values[node.id]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            return functions[node.func.id](*(visit(x) for x in node.args))
        if isinstance(node, ast.BoolOp):
            return reduce(OPS[type(node.op)], map(visit, node.values))
        if isinstance(node, ast.BinOp):
            return OPS[type(node.op)](visit(node.left), visit(node.right))
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            a, b = visit(node.left), visit(node.comparators[0])
            # Preserve inclusive thresholds at decimal price boundaries.
            if isinstance(node.ops[0], (ast.GtE, ast.LtE)):
                a, b = np.round(np.asarray(a, float), 10), np.round(np.asarray(b, float), 10)
            return OPS[type(node.ops[0])](a, b)
        raise ValueError(f"{name} 不支持的表达式 {ast.dump(node)}")

    with np.errstate(divide="ignore", invalid="ignore"):
        return visit(output)

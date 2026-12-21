"""Static validation of user strategy source. This is defence-in-depth, NOT the only barrier:
execution additionally happens in a separate, resource-limited, network-unshared subprocess."""
import ast
from dataclasses import dataclass

MAX_SOURCE_CHARS = 20_000
MAX_NODES = 5_000
ENTRY_CLASS = "TradingStrategy"
ENTRY_METHOD = "generate_signal"

BANNED_NODES = (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.Yield, ast.YieldFrom, ast.Await,
                ast.AsyncFunctionDef, ast.AsyncFor, ast.AsyncWith, ast.GeneratorExp, ast.With, ast.Delete)
BANNED_NAMES = {"exec", "eval", "compile", "open", "input", "getattr", "setattr", "delattr", "globals",
                "locals", "vars", "dir", "breakpoint", "help", "exit", "quit", "memoryview", "type",
                "super", "classmethod", "staticmethod", "property", "format", "print", "object",
                "bytearray", "bytes", "id", "hash", "callable", "issubclass", "isinstance"}
BANNED_ATTRS = {"format", "format_map", "mro", "tb_next"}
BANNED_ATTR_PREFIXES = ("gi_", "cr_", "ag_", "tb_", "f_", "co_", "func_")


@dataclass
class Issue:
    line: int
    msg: str


def validate_source(source: str) -> list[Issue]:
    """Returns [] if acceptable."""
    if len(source) > MAX_SOURCE_CHARS:
        return [Issue(1, f"source exceeds {MAX_SOURCE_CHARS} characters")]
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return [Issue(e.lineno or 1, f"syntax error: {e.msg}")]
    issues: list[Issue] = []
    add = lambda n, m: issues.append(Issue(getattr(n, "lineno", 1), m))  # noqa: E731

    cls = None
    for i, node in enumerate(tree.body):
        if i == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue  # module docstring
        if isinstance(node, ast.ClassDef) and node.name == ENTRY_CLASS and cls is None:
            cls = node
        elif isinstance(node, ast.Assign) and _is_literal(node.value) and all(isinstance(t, ast.Name) for t in node.targets):
            continue
        else:
            add(node, f"only class {ENTRY_CLASS} and literal constants are allowed at top level")
    if cls is None:
        return issues + [Issue(1, f"class {ENTRY_CLASS} with method {ENTRY_METHOD}(self, market_data) is required")]
    if cls.bases or cls.keywords or cls.decorator_list:
        add(cls, "class must not have bases, keywords or decorators")
    method = next((n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == ENTRY_METHOD), None)
    if method is None:
        add(cls, f"method {ENTRY_METHOD}(self, market_data) is required")
    else:
        a = method.args
        if [x.arg for x in a.args] != ["self", "market_data"] or a.vararg or a.kwarg or a.kwonlyargs or a.defaults:
            add(method, f"{ENTRY_METHOD} must have exactly the signature (self, market_data)")

    count = 0
    for node in ast.walk(tree):
        count += 1
        if isinstance(node, BANNED_NODES):
            add(node, f"{type(node).__name__} is not allowed")
        if isinstance(node, (ast.FunctionDef, ast.Lambda)) and getattr(node, "decorator_list", []):
            add(node, "decorators are not allowed")
        if isinstance(node, ast.Name) and (node.id.startswith("_") or node.id in BANNED_NAMES):
            add(node, f"name '{node.id}' is not allowed")
        if isinstance(node, ast.Attribute) and (node.attr.startswith("_") or node.attr in BANNED_ATTRS
                                                or node.attr.startswith(BANNED_ATTR_PREFIXES)):
            add(node, f"attribute '{node.attr}' is not allowed")
        if isinstance(node, ast.ClassDef) and node is not cls:
            add(node, "nested classes are not allowed")
        if isinstance(node, ast.arg) and node.arg.startswith("_"):
            add(node, "names starting with '_' are not allowed")
    if count > MAX_NODES:
        add(tree, "source too complex")
    return issues


def _is_literal(n: ast.AST) -> bool:
    try:
        ast.literal_eval(n)
        return True
    except (ValueError, SyntaxError):
        return False

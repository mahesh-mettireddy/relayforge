"""T01 / T02: architecture rules checked directly from the source, independent of import-linter.

Expectations come from docs/HLD.md section 5.1 and INV-20, not from observed code.
"""
import ast
import pathlib
import sys

SRC = pathlib.Path(__file__).resolve().parents[2] / "backend" / "src" / "relayforge"
STDLIB = set(sys.stdlib_module_names)
APP_ALLOWED_EXTERNAL = {"pydantic", "typing_extensions"}
LAYER_ORDER = ["domain", "application", "infrastructure|forge", "api|worker", "entrypoints"]


def imports(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            out.add(node.module)
    return out


def files(pkg: str) -> list[pathlib.Path]:
    return sorted((SRC / pkg).rglob("*.py"))


def top(mod: str) -> str:
    return mod.split(".")[0]


def test_domain_imports_only_stdlib_and_itself() -> None:
    for f in files("domain"):
        for m in imports(f):
            ok = top(m) in STDLIB or m == "relayforge.domain" or m.startswith("relayforge.domain.")
            assert ok, f"{f.name} imports {m}"


def test_application_imports_only_domain_stdlib_pydantic() -> None:
    for f in files("application"):
        for m in imports(f):
            ok = (
                top(m) in STDLIB
                or top(m) in APP_ALLOWED_EXTERNAL
                or m.startswith(("relayforge.domain", "relayforge.application"))
            )
            assert ok, f"{f.name} imports {m}"


def test_no_upward_imports() -> None:
    rank = {}
    for i, group in enumerate(LAYER_ORDER):
        for name in group.split("|"):
            rank[name] = i
    for pkg, r in rank.items():
        for f in files(pkg):
            for m in imports(f):
                if m.startswith("relayforge."):
                    target = m.split(".")[1]
                    if target in rank:
                        assert rank[target] <= r, f"{pkg}/{f.name} imports upward {m}"


def test_siblings_do_not_import_each_other() -> None:
    for a, b in (("api", "worker"), ("infrastructure", "forge")):
        for x, y in ((a, b), (b, a)):
            for f in files(x):
                hit = any(m.startswith(f"relayforge.{y}") for m in imports(f))
                assert not hit, f"{x}/{f.name} imports {y}"


def test_api_has_no_adapters_temporal_or_models() -> None:
    forbidden = {"temporalio", "presidio_analyzer", "presidio_anonymizer", "spacy"}
    for pkg in ("api",):
        for f in files(pkg):
            for m in imports(f):
                bad = top(m) in forbidden or m.startswith(("relayforge.forge", "relayforge.worker"))
                assert not bad, f"{f.name}: {m}"


def test_production_code_does_not_import_tests_or_examples() -> None:
    for f in SRC.rglob("*.py"):
        for m in imports(f):
            assert top(m) not in {"tests", "examples", "evals", "fixtures"}, f"{f}: {m}"


def test_no_fake_or_sample_adapters_in_src() -> None:
    for f in SRC.rglob("*.py"):
        stem = f.stem.lower()
        banned = ("fake", "mock", "sample", "demo", "stub")
        assert not any(w in stem for w in banned), f"suspicious module {f}"


def test_importing_api_entrypoint_loads_no_temporal_or_model_modules() -> None:
    import importlib
    import sys

    banned = ("temporalio", "presidio_analyzer", "presidio_anonymizer", "spacy", "mcp")

    def is_banned(name: str) -> bool:
        return name.split(".")[0] in banned

    saved = dict(sys.modules)
    try:
        for name in list(sys.modules):
            if name == "relayforge" or name.startswith("relayforge.") or is_banned(name):
                del sys.modules[name]
        importlib.import_module("relayforge.entrypoints.api")
        loaded = sorted(n for n in sys.modules if is_banned(n))
        assert not loaded, f"API entrypoint transitively loaded: {loaded[:5]}"
    finally:
        sys.modules.clear()
        sys.modules.update(saved)

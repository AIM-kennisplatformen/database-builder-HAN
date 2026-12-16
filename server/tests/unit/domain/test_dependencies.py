import ast
import sys
from pathlib import Path


def test_domain_imports_only_the_standard_library_and_domain_modules() -> None:
    domain = Path(__file__).resolve().parents[3] / "src" / "domain"
    assert domain.is_dir()
    allowed = sys.stdlib_module_names | {"domain"}
    violations: list[str] = []
    for path in sorted(domain.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules = [node.module]
            else:
                continue
            violations.extend(
                f"{path.relative_to(domain)}:{node.lineno} imports {module}"
                for module in modules
                if module.partition(".")[0] not in allowed
            )

    assert not violations, "\n".join(violations)

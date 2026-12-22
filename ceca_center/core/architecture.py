"""Static addon dependency checks; never execute addon code."""

import ast
from importlib.util import resolve_name
from pathlib import Path


def violations(root):
    root = Path(root)
    owners = {}
    dependencies = {}
    for base, prefix in ((root / "ceca_center/addons", "ceca_center.addons"),
                         (root / "custom_addons", "custom_addons")):
        for manifest in sorted(base.glob("*/__manifest__.py")):
            package = f"{prefix}.{manifest.parent.name}"
            owners[package] = manifest.parent
            dependencies[package] = set(ast.literal_eval(
                manifest.read_text(encoding="utf-8"))["depends"])
    errors = []
    files = sorted((root / "ceca_center").rglob("*.py"))
    files += sorted((root / "custom_addons").rglob("*.py"))
    for file in files:
        relative = file.relative_to(root)
        module = ".".join(relative.with_suffix("").parts)
        package = module.removesuffix(".__init__") if file.name == "__init__.py" else module.rpartition(".")[0]
        owner = next((key for key in owners if module == key or module.startswith(key + ".")), None)
        tree = ast.parse(file.read_text(encoding="utf-8"), filename=str(relative))
        aliases = {"importlib": "importlib", "__import__": "__import__"}
        for item in ast.walk(tree):
            if isinstance(item, ast.Import):
                for alias in item.names:
                    if alias.name == "importlib": aliases[alias.asname or "importlib"] = "importlib"
            elif isinstance(item, ast.ImportFrom) and item.module == "importlib":
                for alias in item.names:
                    aliases[alias.asname or alias.name] = "importlib." + alias.name
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, ast.Import):
                targets = [item.name for item in node.names]
            elif isinstance(node, ast.ImportFrom):
                target = node.module or ""
                if node.level:
                    target = resolve_name("." * node.level + target, package)
                targets = [target] + [target + "." + item.name for item in node.names]
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if aliases.get(node.func.id) in ("importlib.import_module", "__import__") and node.args:
                    arg = node.args[0]
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        targets = [arg.value]
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                base = node.func.value
                dotted = (base.id if isinstance(base, ast.Name) else "") + "." + node.func.attr
                if aliases.get(base.id, "") == "importlib" if isinstance(base, ast.Name) else False:
                    if node.func.attr in ("import_module",):
                        arg = node.args[0] if node.args else None
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str): targets = [arg.value]
                if dotted.endswith(("module_from_spec", "spec_from_loader", "spec_from_file_location", "exec_module", "load_module")):
                    errors.append(f"{relative.as_posix()}:{node.lineno}: dynamic module loading requires review")
            for target in targets:
                destination = next((key for key in owners if target == key or target.startswith(key + ".")), None)
                if not destination or destination == owner:
                    continue
                reason = None
                if owner and destination.rsplit(".", 1)[-1] not in dependencies[owner]:
                    reason = f"{owner} must directly depend on {destination}"
                elif not owner and relative.parts[:2] == ("ceca_center", "core"):
                    reason = f"core must not import {destination}"
                if reason:
                    message = f"{relative.as_posix()}:{node.lineno}: {reason}"
                    if message not in errors:
                        errors.append(message)
    return errors


if __name__ == "__main__":
    errors = violations(Path(__file__).resolve().parents[2])
    for error in errors:
        print(error)
    raise SystemExit(bool(errors))

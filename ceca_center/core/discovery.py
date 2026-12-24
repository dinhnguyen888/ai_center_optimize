"""Discover trusted addon directories without executing customer code."""

import hashlib
import os
import sys
from importlib.machinery import ModuleSpec
from importlib.util import module_from_spec
from pathlib import Path

from ceca_center.config import option

ROOT = Path(__file__).resolve().parents[1]
PATHS = {"ceca_center.addons": ROOT / "addons", "custom_addons": ROOT.parent / "custom_addons"}


class DiscoveryError(ValueError):
    """User-facing errors with no configuration values or absolute paths."""


def addon_paths():
    paths = dict(PATHS)
    raw = option("AI_ADDONS_PATH", "").strip()
    if not raw:
        return paths
    base = Path(os.environ.get("CECA_CONFIG", "ceca.conf")).resolve().parent
    for index, entry in enumerate(raw.split(","), 1):
        root = (base / Path(entry.strip()).expanduser()).resolve()
        if not entry.strip() or not root.is_dir() or not os.access(root, os.R_OK | os.X_OK):
            raise DiscoveryError(f"AI_ADDONS_PATH entry {index} must be a readable directory")
        if root in paths.values():
            raise DiscoveryError(f"Duplicate AI_ADDONS_PATH entry {index}")
        # A namespace per canonical directory prevents cross-project module cache hits.
        package = "_ceca_ext_" + hashlib.sha256(os.fsencode(root)).hexdigest()[:24]
        paths[package] = root
    return paths


def discover(paths):
    packages = {}
    for package, root in paths.items():
        for file in sorted(root.glob("*/__manifest__.py")):
            name = file.parent.name
            if not name.isidentifier() or name in packages:
                raise DiscoveryError(f"Invalid or duplicate addon: {name}")
            if package.startswith("_ceca_ext_"):
                init = file.parent / "__init__.py"
                if not init.is_file() or any(
                    path.is_symlink() for path in (file.parent, file, init, file.parent / "__settings__.py")
                ):
                    raise DiscoveryError(f"Expected a regular addon package: {name}")
            packages[name] = (f"{package}.{name}", file)
    return packages


def mount(package, root):
    """Provide a package for relative imports without changing sys.path."""
    spec = ModuleSpec(package, loader=None, is_package=True)
    spec.submodule_search_locations = [str(root)]
    namespace = sys.modules.setdefault(package, module_from_spec(spec))
    if list(namespace.__path__) != [str(root)]:
        raise DiscoveryError("Conflicting external addon namespace")

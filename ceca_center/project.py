"""Create an independent customer source tree without provisioning infrastructure."""

import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from . import __version__


def initialize(name, destination, port=8000):
    if not 1 <= port <= 65535:
        raise ValueError("Invalid HTTP port")
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", name) or "__" in name or name.endswith("_"):
        raise ValueError("Expected a lowercase customer identifier, e.g. abc")
    destination = Path(destination).resolve()
    target = destination / f"ceca-{name}"
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"Project already exists: {target}")
    base = name + "_base"
    major, minor, _ = map(int, __version__.split("."))
    manifest = dict(name=base, version="1.0", depends=[], core_min=__version__,
                    core_max_exclusive=f"{major}.{minor + 1}.0", settings="__settings__.py")
    conf = f"""# Private deployment. Supply the database URL and chat provider before startup.
CECA_CORE_VERSION={__version__}
CECA_INSTANCE_ID={name}
CECA_HTTP_PORT={port}
AI_PUBLIC_URL=http://localhost:{port}
AI_ADDONS_PATH=custom_addons
AI_ADDONS={base},chat
AI_DATABASE_URL=
AI_DATA_DIR=/var/lib/ceca/{name}
AI_REGISTRY=/var/lib/ceca/{name}/clients.json
AI_QDRANT_COLLECTION={name}_documents
AI_CHAT_PROVIDER=chat.default
AI_CHAT_PROVIDER_URL=
AI_CHAT_PROVIDER_MODEL=
AI_{name.upper()}_LABEL={name}
"""
    files = {
        ".gitignore": "ceca.conf\n.venv/\n__pycache__/\n*.pyc\n*.key\n.env\n*.egg-info/\n",
        "ceca.conf": conf,
        "ceca.conf.example": conf,
        "pyproject.toml": f"""[project]
name = "ceca-{name.replace('_', '-')}"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["ceca-center-service=={__version__}"]

[tool.setuptools]
packages = []
""",
        f"custom_addons/{base}/__manifest__.py": repr(manifest) + "\n",
        f"custom_addons/{base}/__settings__.py": repr({
            "fields": {name + "_label": {"type": "str", "default": name}}
        }) + "\n",
        f"custom_addons/{base}/__init__.py": (
            "def register(app, registry):\n"
            f'    registry.provide("{base}.label", lambda: app.state.settings.{name}_label)\n'
        ),
        "tests/test_project.py": f'''import os
from pathlib import Path
import unittest
from unittest.mock import patch

from ceca_center.core.registry import resolve
from ceca_center.settings import Settings


class Project(unittest.TestCase):
    def test_example(self):
        path = Path(__file__).resolve().parents[1] / "ceca.conf.example"
        with patch.dict(os.environ, {{"CECA_CONFIG": str(path)}}, clear=True):
            settings = Settings.from_env()
            self.assertEqual(settings.{name}_label, "{name}")
            self.assertIn("{base}", resolve(settings.addons))
''',
        "scripts/check.sh": (
            '#!/bin/sh\nset -eu\ncd "$(dirname "$0")/.."\n'
            'export CECA_CONFIG="$PWD/ceca.conf"\n'
            'python -m unittest discover -s tests -v\nceca config check --json\nceca addons plan\n'
        ),
        "README.md": f"""# CECA · {name}

Cài wheel nội bộ ceca-center-service {__version__} trong môi trường Python riêng.
Clone dự án vào thư mục độc lập. Nếu chưa có `ceca.conf`, sao chép từ
`ceca.conf.example`. Điền AI_DATABASE_URL, URL và model chat, cấu hình secret
riêng cho khách hàng. Xem [hướng dẫn vận hành](docs/operations.md).

Chạy `sh scripts/check.sh` từ môi trường đã cài CECA. Chạy `ceca scaffold {name}_inventory`
để tạo addon tiếp theo. Thêm tên addon vào AI_ADDONS khi sẵn sàng.
Kiểm tra `ceca instance check ceca.conf /path/to/peer/ceca.conf` trên cùng máy.
Chọn CECA_HTTP_PORT riêng và chạy `ceca instance serve` sau khi cấu hình xong.
""",
        "docs/operations.md": f"""# Vận hành {name}

Tách database, tài khoản PostgreSQL, thư mục dữ liệu, registry và khóa của khách hàng.
Chuẩn bị Qdrant và embedding hoặc đặt AI_RETRIEVAL_MODE=lexical cho tìm kiếm từ khóa.
Chỉ nạp mã nguồn đã được kiểm tra. Dùng đường dẫn tuyệt đối trong CECA_CONFIG
khi chạy service từ thư mục khác. `ceca config check` chạy ngoại tuyến.
Kiểm tra `ceca addons status` trước khi đổi lựa chọn đã lưu trong database.
Sao lưu trước khi nâng cấp. Đồng bộ pin core và khoảng phiên bản trong manifest.
""",
        "AGENTS.md": f"""# CECA · {name}

Đọc README.md và docs/operations.md. Viết mã riêng ở custom_addons, dùng
ceca_center.orm và khai báo phụ thuộc trực tiếp. Dùng UTF-8 không BOM.
Không commit ceca.conf, dữ liệu, secret hay mã khách hàng khác.
Chạy python -m unittest discover -s tests -v. Chỉ dùng database riêng cho test.
""",
    }
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination) as tmp:
        project = Path(tmp) / target.name
        for relative, content in files.items():
            path = project / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
        (project / "ceca.conf").chmod(0o600)
        project.rename(target)
    return target


def main(argv, machine=False):
    parser = argparse.ArgumentParser(prog="ceca project")
    init = parser.add_subparsers(required=True).add_parser("init")
    init.add_argument("name")
    init.add_argument("--dest", type=Path, default=Path.cwd())
    init.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    try:
        path = initialize(args.name, args.dest, args.port)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({"project": str(path), "core_version": __version__}) if machine else path)

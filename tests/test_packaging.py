"""CoreMesh comes from its release, by address and checksum: it is not on PyPI, where anyone could take the name."""

import re
from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_coremesh_is_never_asked_for_by_name():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    asked = re.findall(r'"(coremesh\b[^"]*)"', text)
    release = (r"coremesh\[sql,http,oidc,sso\] @ https://github\.com/mfalck/coremesh/releases/download/v[0-9.]+/"
               r"coremesh-[0-9.]+-py3-none-any\.whl#sha256=[0-9a-f]{64}")
    assert len(asked) == 1 and re.fullmatch(release, asked[0]), asked

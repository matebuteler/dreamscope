"""P8: plan export/import, and the shipped example plan."""

import json
from pathlib import Path

from dreamscope import cli
from dreamscope.lint import lint_state
from dreamscope.store import Store

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "proxmox" / "plan.json"


def test_the_example_imports_and_lints_clean(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DREAMSCOPE_DIR", str(tmp_path / ".dreamscope"))
    assert cli.main(["import", str(EXAMPLE)]) == 0
    assert capsys.readouterr().out.strip() == "imported 24 node(s) and the dream notes"
    st = Store(tmp_path / ".dreamscope").read()
    assert [n.id for n in st.nodes.values() if n.parentId is None] == ["P1", "P2", "P3", "P4", "P5"]
    assert st.nodes["I7b"].parentId == "I7" and st.nodes["I7b"].risk == "high"
    assert not [i for i in lint_state(st) if i.level == "error"]

    # round trip: export gives back the same file
    assert cli.main(["export"]) == 0
    assert json.loads(capsys.readouterr().out) == json.loads(EXAMPLE.read_text())

    # a second import is refused: it would mix two plans
    assert cli.main(["import", str(EXAMPLE)]) == 1
    assert "already has a plan" in capsys.readouterr().out


def test_import_refuses_other_files(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DREAMSCOPE_DIR", str(tmp_path / ".dreamscope"))
    f = tmp_path / "x.json"
    f.write_text('{"nodes": []}')
    assert cli.main(["import", str(f)]) == 1
    assert "not a dreamscope plan export" in capsys.readouterr().out

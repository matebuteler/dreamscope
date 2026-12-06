"""P8: the cost and token dashboard, built from the ledger."""

from dreamscope import cli, server
from dreamscope.costs import report, summary
from dreamscope.store import Store


def make(tmp_path):
    s = Store(tmp_path / ".dreamscope")
    s.upsert_node(label="Storage")
    s.upsert_node(parent_id="P1", label="Ceph pools", acceptance="ok")
    s.upsert_node(label="Backups")
    s.upsert_node(parent_id="P2", label="Retention", acceptance="ok")
    s.record_cost("worker", "sonnet", 0.30, 20_000, 2_000, ref="I1/W1")
    s.record_cost("worker", "haiku", 0.02, 5_000, 500, ref="I2/W2")
    s.record_cost("ctx", "haiku", 0.001, 800, 100, ref="file:I1/W1")
    s.record_cost("advisor", "opus", 0.06, 4_000, 1_400, ref="I1")
    return s


def test_summary_groups_by_model_kind_phase_and_node(tmp_path):
    sm = summary(make(tmp_path).read())
    assert sm["total"] == {"usd": 0.381, "tokensIn": 29_800, "tokensOut": 4_000, "calls": 4}
    assert sm["byModel"]["sonnet"]["usd"] == 0.3 and sm["byModel"]["haiku"]["calls"] == 2
    assert sm["byKind"]["advisor"]["usd"] == 0.06 and sm["byKind"]["ctx"]["tokensIn"] == 800
    assert sm["byPhase"]["P1"]["usd"] == 0.36 and sm["byPhase"]["P2"]["usd"] == 0.02
    assert sm["byPhase"]["(context)"]["calls"] == 1
    assert list(sm["topNodes"]) == ["I1", "I2"]


def test_report_reads_well(tmp_path):
    text = report(make(tmp_path).read())
    lines = text.splitlines()
    assert lines[0] == "dreamscope spend $0.381 · 29.8k tokens in · 4.0k out · 4 call(s)"
    by_model = lines[lines.index("by model") + 1:lines.index("by model") + 4]
    assert by_model[0].split()[0] == "sonnet" and "79%" in by_model[0]  # sorted by spend
    assert any(l.strip().startswith("P1 Storage") for l in lines)
    assert any(l.strip().startswith("I1 Ceph pools") for l in lines)
    assert "/cost" in lines[-1]


def test_deleted_nodes_and_empty_ledger(tmp_path):
    s = make(tmp_path)
    s.delete_node("P2")
    assert "(deleted)" in summary(s.read())["byPhase"]
    assert report(Store(tmp_path / "empty").read()) == "No model calls recorded yet."


def test_cli_and_mcp(tmp_path, monkeypatch, capsys):
    s = make(tmp_path)
    monkeypatch.setenv("DREAMSCOPE_DIR", str(s.dir))
    assert cli.main(["costs"]) == 0 and capsys.readouterr().out.startswith("dreamscope spend $0.381")
    assert cli.main(["costs", "--json"]) == 0 and '"byModel"' in capsys.readouterr().out
    server.use_store(s)
    assert server.cost_report().startswith("dreamscope spend")

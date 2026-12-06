import pytest

from dreamscope.store import Store


@pytest.fixture
def s(tmp_path):
    return Store(tmp_path / ".dreamscope")


def codes(s, root=None):
    return {(i.node, i.code) for i in s.lint(root)}


def good_tree(s):
    s.upsert_node(label="Proxmox cluster")
    s.upsert_node(parent_id="P1", label="Storage (Ceph)")
    s.upsert_node(parent_id="I1", label="Disk inventory", why="read-only discovery, testable alone",
                  acceptance="pytest tests/test_disks.py", allow_paths=["infra/disks/**"])
    s.upsert_node(parent_id="I1", label="Replication policy", why="a decision, needs design review",
                  risk="med", acceptance="ADR approved", allow_paths=["docs/adr/**"])


def test_clean_tree(s):
    good_tree(s)
    assert s.lint() == []


def test_empty_phase_and_leaf_without_acceptance(s):
    s.upsert_node(label="Proxmox cluster")
    assert codes(s) == {("P1", "phase-empty")}
    s.upsert_node(parent_id="P1", label="CPU/RAM sizing")
    assert codes(s) == {("I1", "acceptance-missing"), ("I1", "paths-missing")}
    assert {i.level for i in s.lint()} == {"error", "warn"}


@pytest.mark.parametrize("label", ["Misc fixes", "Remaining storage work", "Part 2", "Other things", "Step 3 cleanup"])
def test_vague_labels(s, label):
    good_tree(s)
    s.upsert_node(parent_id="P1", label=label, acceptance="x", allow_paths=["a"])
    assert ("I2", "label-vague") in codes(s)


@pytest.mark.parametrize("label", ["REST API client", "Token count estimates", "Plugin authoring docs", "General ledger export"])
def test_not_falsely_flagged(s, label):
    good_tree(s)
    s.upsert_node(parent_id="P1", label=label, acceptance="x", allow_paths=["a"])
    assert {c for n, c in codes(s) if n == "I2"} == set()


def test_sub_items_need_why(s):
    good_tree(s)
    s.upsert_node(parent_id="I1", label="Pool config draft", acceptance="x", allow_paths=["a"])
    assert codes(s) == {("I1c", "why-missing")}


def test_echo_and_duplicate_labels(s):
    good_tree(s)
    s.upsert_node(parent_id="I1", label="storage  (ceph)", why="w", acceptance="x", allow_paths=["a"])
    s.upsert_node(parent_id="I1", label="Disk Inventory", why="w", acceptance="x", allow_paths=["a"])
    assert codes(s) == {("I1c", "label-echoes-parent"), ("I1d", "label-duplicate")}


@pytest.mark.parametrize("label,paths", [
    ("Rotate API keys", []),
    ("SSH hardening", []),
    ("Deploy script", ["deploy/prod/**"]),
    ("Login page", ["src/authentication/**"]),
    ("Pipeline secrets", []),
])
def test_security_scope_cannot_be_low_risk(s, label, paths):
    good_tree(s)
    s.upsert_node(parent_id="P1", label=label, acceptance="x", allow_paths=paths or ["a"])
    assert ("I2", "risk-understated") in codes(s)
    s.upsert_node(id="I2", risk="high")
    assert ("I2", "risk-understated") not in codes(s)


def test_too_many_children(s):
    good_tree(s)
    for i in range(7):
        s.upsert_node(parent_id="P1", label=f"Node pool {chr(65 + i)}", acceptance="x", allow_paths=["a"])
    assert ("P1", "too-many-children") in codes(s)


def test_lint_subtree_only(s):
    good_tree(s)
    s.upsert_node(label="Second phase")
    assert ("P2", "phase-empty") in codes(s)
    assert codes(s, "I1") == set()


def test_dream_notes(s):
    assert s.dream_get() == ""
    s.dream_save("## Ideas\n- Proxmox, 3 nodes")
    s.dream_save("- Ceph on NVMe", mode="append")
    assert s.dream_get() == "## Ideas\n- Proxmox, 3 nodes\n\n- Ceph on NVMe\n"
    s.dream_save("fresh summary")
    assert s.dream_get() == "fresh summary\n"


def test_haiku_rules(s):
    good_tree(s)
    s.upsert_node(id="I1b", model="haiku", effort="low")  # risk med
    s.upsert_node(parent_id="P1", label="Report only", acceptance="x", model="haiku", effort="low")
    s.upsert_node(parent_id="P1", label="Half assigned", acceptance="x", allow_paths=["a"], model="sonnet")
    assert codes(s) >= {("I1b", "haiku-refused"), ("I2", "haiku-refused"), ("I3", "worker-partial")}
    s.upsert_node(id="I1a", model="haiku", effort="low")  # no check command yet
    assert ("I1a", "haiku-refused") in codes(s)
    s.upsert_node(id="I1a", check="pytest tests/test_disks.py")
    assert not {c for n, c in codes(s) if n == "I1a"}

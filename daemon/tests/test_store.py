import json
import multiprocessing as mp

import pytest

from dreamscope.models import StateError
from dreamscope.store import Store


@pytest.fixture
def s(tmp_path):
    return Store(tmp_path / ".dreamscope")


def build_proxmox(s: Store) -> None:
    """The example tree from PLAN.md §4.1."""
    s.upsert_node(label="Proxmox cluster")
    for label in ["CPU/RAM sizing", "Network & VLAN layout", "OS image building", "Storage (Ceph)"]:
        s.upsert_node(parent_id="P1", label=label)
    s.upsert_node(parent_id="I3", label="User-level utilities")
    s.upsert_node(parent_id="I3", label="Kernel tuning")
    for label in ["Disk inventory", "Pool config draft", "Replication policy"]:
        s.upsert_node(parent_id="I4", label=label)


# ---- ids and tree -------------------------------------------------------

def test_auto_ids_follow_p_i_ia_scheme(s):
    build_proxmox(s)
    assert sorted(s.read().nodes) == sorted(
        ["P1", "I1", "I2", "I3", "I4", "I3a", "I3b", "I4a", "I4b", "I4c"])
    assert s.upsert_node(label="Firmware", parent_id="I4a").id == "I4a1"
    assert s.upsert_node(label="Second phase").id == "P2"
    assert s.upsert_node(label="Backups", parent_id="P2").id == "I5"  # items numbered tree-wide


def test_tree_text_matches_plan_shape(s):
    build_proxmox(s)
    s.upsert_node(id="I4c", status="done")
    assert s.tree_text() == "\n".join([
        "P1: Proxmox cluster",
        "├─ I1: CPU/RAM sizing",
        "├─ I2: Network & VLAN layout",
        "├─ I3: OS image building",
        "│  ├─ I3a: User-level utilities",
        "│  └─ I3b: Kernel tuning",
        "└─ I4: Storage (Ceph)",
        "   ├─ I4a: Disk inventory",
        "   ├─ I4b: Pool config draft",
        "   └─ I4c: Replication policy ✓",
    ])
    assert s.tree_text("I3").splitlines()[0] == "I3: OS image building"


def test_tree_json_nests_children(s):
    build_proxmox(s)
    [p1] = s.tree_json()
    i3 = next(c for c in p1["children"] if c["id"] == "I3")
    assert [c["id"] for c in i3["children"]] == ["I3a", "I3b"]


@pytest.mark.parametrize("node_id,parent", [
    ("I9", None),       # an item at top level
    ("P2", "P1"),       # a phase under a phase
    ("I9a", "P1"),      # a sub-item directly under a phase
    ("I4d", "I3"),      # wrong parent prefix
    ("I3aa", "I3a"),    # letters must alternate with digits
    ("X1", None),
])
def test_explicit_ids_must_fit_parent(s, node_id, parent):
    build_proxmox(s)
    with pytest.raises(StateError):
        s.upsert_node(id=node_id, parent_id=parent, label="Bad")


def test_update_keeps_unspecified_fields(s):
    build_proxmox(s)
    s.upsert_node(id="I4a", risk="med", acceptance="pytest tests/disk", allow_paths=["infra/disk/**"])
    n = s.upsert_node(id="I4a", status="running")
    assert (n.risk, n.acceptance, n.allowPaths, n.status) == (
        "med", "pytest tests/disk", ["infra/disk/**"], "running")


def test_cannot_reparent(s):
    build_proxmox(s)
    with pytest.raises(StateError, match="moved"):
        s.upsert_node(id="I4a", parent_id="I3")


@pytest.mark.parametrize("label", ["", "   ", "a b c d e f g h i", "x" * 61])
def test_labels_must_be_short_and_concrete(s, label):
    with pytest.raises(StateError):
        s.upsert_node(label=label)


def test_label_whitespace_normalized(s):
    assert s.upsert_node(label="  Disk   inventory ").label == "Disk inventory"


def test_bad_enums_rejected(s):
    build_proxmox(s)
    with pytest.raises(StateError):
        s.upsert_node(id="I1", status="finished")
    with pytest.raises(StateError):
        s.upsert_node(id="I1", risk="extreme")


def test_delete_cascades_and_refuses_running(s):
    build_proxmox(s)
    s.upsert_node(id="I4b", status="running")
    with pytest.raises(StateError, match="running"):
        s.delete_node("I4")
    assert "I4" in s.read().nodes  # nothing committed
    s.upsert_node(id="I4b", status="todo")
    assert set(s.delete_node("I4")) == {"I4", "I4a", "I4b", "I4c"}
    assert "I4a" not in s.read().nodes


def test_failed_change_commits_nothing(s):
    build_proxmox(s)
    v = s.read().version
    with pytest.raises(StateError):
        s.upsert_node(id="I1", block_ids=["B99"])
    assert s.read().version == v


# ---- persistence -------------------------------------------------------

def test_state_persists_and_version_increments(tmp_path):
    d = tmp_path / ".dreamscope"
    a = Store(d)
    build_proxmox(a)
    v = a.read().version
    b = Store(d)
    assert b.tree_text() == a.tree_text()
    b.upsert_node(id="I1", status="done")
    assert a.read().version == v + 1
    assert json.loads((d / "state.json").read_text())["nodes"]["I1"]["status"] == "done"
    assert (d / ".gitignore").read_text() == "*\n"


def _add_items(d, n):
    s = Store(d)
    for i in range(n):
        s.upsert_node(parent_id="P1", label=f"Item {i}")


def test_concurrent_writers_do_not_lose_updates(tmp_path):
    d = tmp_path / ".dreamscope"
    Store(d).upsert_node(label="Phase")
    procs = [mp.get_context("fork").Process(target=_add_items, args=(d, 15)) for _ in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join()
    nodes = Store(d).read().nodes
    assert len(nodes) == 1 + 60
    assert len({n for n in nodes if n.startswith("I")}) == 60  # no duplicate ids


# ---- context blocks ----------------------------------------------------

def test_ctx_create_list_and_estimate(s):
    s.ctx_create("Slurm scheduling", "x" * 4000, sources=["notes/slurm.md"])
    s.ctx_create("AWS architecture", "y" * 400, pinned=True)
    blocks = s.ctx_list()
    assert [b.label for b in blocks] == ["AWS architecture", "Slurm scheduling"]  # pinned first
    assert blocks[1].tokens == 1000 and blocks[1].tokensEstimated
    assert s.ctx_get("B1")[1] == "x" * 4000


def test_ctx_duplicate_label_rejected(s):
    s.ctx_create("Slurm scheduling")
    with pytest.raises(StateError):
        s.ctx_create("slurm  scheduling")


def test_ctx_delete_detaches_from_nodes_and_removes_body(s, tmp_path):
    build_proxmox(s)
    b = s.ctx_create("GH repo commit audit", "secret-ish notes")
    s.upsert_node(id="I4a", block_ids=[b.id])
    s.upsert_node(id="I3a", block_ids=[b.id, b.id])
    assert s.read().nodes["I3a"].blockIds == [b.id]  # deduped
    assert sorted(s.ctx_delete(b.id)) == ["I3a", "I4a"]
    st = s.read()
    assert b.id not in st.blocks and st.nodes["I4a"].blockIds == []
    assert not (s.dir / "blocks" / f"{b.id}.md").exists()
    # ids are never reused, so a stale reference can't silently point at new material
    assert s.ctx_create("Another").id == "B2"


def test_ctx_pin_and_summarize(s):
    s.ctx_create("Cadence environment", "z" * 100)
    assert s.ctx_pin("B1").pinned
    assert not s.ctx_pin("B1", False).pinned
    assert s.ctx_summarize("B1", " short digest ").digest == "short digest"
    with pytest.raises(StateError):
        s.ctx_summarize("B1", "  ")
    with pytest.raises(StateError):
        s.ctx_pin("B7")


def test_set_pools(s):
    assert s.set_pools(sonnet=2, haiku=4) == {"sonnet": 2, "haiku": 4}
    assert s.set_pools(haiku=6) == {"sonnet": 2, "haiku": 6}
    with pytest.raises(StateError):
        s.set_pools(sonnet=-1)

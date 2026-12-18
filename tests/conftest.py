from pathlib import Path

import pytest

from govaudit_agent.controls import load_controls
from govaudit_agent.evidence import EvidenceStore
from govaudit_agent.generator import generate, write_dataset
from govaudit_agent.system import load_system

ROOT = Path(__file__).parent.parent
SYSTEM = ROOT / "examples" / "refund-agent" / "system.yaml"
CONTROLS = ROOT / "controls"


@pytest.fixture
def system():
    return load_system(SYSTEM)


@pytest.fixture
def controls():
    return load_controls(CONTROLS)


@pytest.fixture
def make_store(tmp_path):
    """Generate, write and ingest a dataset; returns (store, dataset, source folder)."""
    stores = []

    def _make(mutate=None, **kwargs):
        ds = generate(**kwargs)
        if mutate:
            mutate(ds)
        src = write_dataset(ds, tmp_path / f"src{len(stores)}")
        store = EvidenceStore(tmp_path / f"ws{len(stores)}" / "evidence.db")
        store.ingest_manifest(src["manifest"])
        store.ingest_otlp(src["spans"])
        store.ingest_approvals(src["approvals"])
        if "evals" in src:
            store.ingest_evals(src["evals"])
        stores.append(store)
        return store, ds, src

    yield _make
    for s in stores:
        s.close()

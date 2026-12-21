"""Time one edge write against a synthetic patch history.

Usage: python benchmarks/patch_history_benchmark.py <workdir> [history_rows] [snapshot_edges]
Each history row carries a legacy full-graph rollback snapshot, reproducing
logs written before per-key diffs (≈780 KB/row at 3,206 edges).
"""
import json
import random
import shutil
import sys
import time
from pathlib import Path

from memory_os.core.config import MemoryOSConfig
from memory_os.core.disk_guard import DiskGuard
from memory_os.core.repository import MemoryRepository
from memory_os.core.storage import FileSystemMemoryStorage


def main() -> None:
    root = Path(sys.argv[1])
    history_rows = int(sys.argv[2]) if len(sys.argv) > 2 else 1500
    n_edges = int(sys.argv[3]) if len(sys.argv) > 3 else 3206
    shutil.rmtree(root, ignore_errors=True)
    memory = root / "memory"
    memory.mkdir(parents=True)
    (root / "memory_os.config.json").write_text(json.dumps({"version": "0.1", "memory_dir": "memory"}))

    rng = random.Random(1)
    nodes = [{"id": f"fact:n{i:04d}", "type": "fact", "summary": f"node {i}", "status": "verified"} for i in range(1008)]
    pairs = set()
    while len(pairs) < n_edges:
        pairs.add(tuple(rng.sample(range(len(nodes)), 2)))
    edges = [{"source": nodes[a]["id"], "target": nodes[b]["id"], "type": "depends_on", "confidence": 0.7,
              "evidence": ["README.md"], "reason": "bm25", "origin": "INFERRED"} for a, b in sorted(pairs)]
    (memory / "nodes.jsonl").write_text("".join(json.dumps(n) + "\n" for n in nodes))
    (memory / "edges.jsonl").write_text("".join(json.dumps(e) + "\n" for e in edges))
    snapshot = json.dumps({"edges": edges})
    with open(memory / "patches.jsonl", "w") as handle:
        for i in range(history_rows):
            handle.write('{"operation": "upsert_edge", "payload": {"_rollback": %s}, "id": "hist-%d", '
                         '"status": "applied"}\n' % (snapshot, i))

    config = MemoryOSConfig(config_path=str(root / "memory_os.config.json"))
    repo = MemoryRepository(FileSystemMemoryStorage(), config)
    patches = memory / "patches.jsonl"
    before = patches.stat().st_size
    edge = {"source": nodes[0]["id"], "target": nodes[5]["id"], "type": "depends_on", "reason": "bench"}
    started = time.perf_counter()
    repo.upsert_edge_with_protocol(edge, protocol_level=3)
    elapsed = time.perf_counter() - started
    print(f"history={before / 1e6:.0f}MB rows={history_rows} edge_write={elapsed:.3f}s "
          f"log_growth={patches.stat().st_size - before}B")

    started = time.perf_counter()
    result = DiskGuard(config).compact_patches(dry_run=False)
    print(f"compact={time.perf_counter() - started:.1f}s rollbacks_archived={result['rollback_archived_records']} "
          f"patches_after={patches.stat().st_size / 1e6:.2f}MB")


if __name__ == "__main__":
    main()

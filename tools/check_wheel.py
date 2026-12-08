#!/usr/bin/env python3
"""Ensure a wheel contains the same schema as the canonical source."""

import re
import subprocess
import sys
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
wheel = sorted((root / "dist").glob("memoryking-*.whl"))[-1]
with zipfile.ZipFile(wheel) as archive:
    assert (
        archive.read("memoryking/contracts/schema.json")
        == (root / "contracts/foundation-v1.schema.json").read_bytes()
    )
    assert "memoryking/contracts/generated.py" in archive.namelist()
    assert "memoryking/contracts/experience_generated.py" in archive.namelist()
    assert (
        archive.read("memoryking/contracts/experience.schema.json")
        == (root / "contracts/experience-v1.schema.json").read_bytes()
    )
    assert "memoryking/reference_agent.py" in archive.namelist()
    licenses = {
        name.rsplit("/", 1)[-1] for name in archive.namelist() if ".dist-info/licenses/" in name
    }
    assert {"LICENSE", "NOTICE"} <= licenses, licenses
    metadata = [n for n in archive.namelist() if n.endswith(".dist-info/METADATA")]
    assert len(metadata) == 1
    assert "License-Expression: Apache-2.0" in archive.read(metadata[0]).decode()
    assert "Private :: Do Not Upload" not in archive.read(metadata[0]).decode()
    # Semantic search is part of the core install: the libraries are plain dependencies, and the
    # `embeddings` extra stays (empty) so that `memoryking[embeddings]` keeps resolving.
    # setuptools on Windows writes METADATA with CRLF line endings.
    text = archive.read(metadata[0]).decode().replace("\r\n", "\n")
    for requirement in ("onnxruntime==1.23.2", "numpy==2.5.4", "tokenizers==0.23.3"):
        assert f"Requires-Dist: {requirement}\n" in text, requirement
    assert "Provides-Extra: embeddings" in text
    assert "extra == 'embeddings'" not in text
    entrypoints = [
        name for name in archive.namelist() if name.endswith(".dist-info/entry_points.txt")
    ]
    assert len(entrypoints) == 1
    for entry, module in (
        ("memoryking", "__main__"),
        ("memoryking-hook", "hook_cli"),
        ("memoryking-migrate", "migration"),
        ("memoryking-embedding-worker", "embedding_worker"),
        ("memoryking-shared", "shared"),
    ):
        assert f"{entry} = memoryking.{module}:main" in archive.read(entrypoints[0]).decode()
        assert f"memoryking/{module}.py" in archive.namelist()
    for resource in (Path("src/memoryking/adapters")).rglob("*"):
        if resource.is_file() and resource.suffix in {".sql", ".json"}:
            assert archive.read(str(resource.relative_to("src"))) == resource.read_bytes()
    assert (
        "memoryking-reference-agent = memoryking.reference_agent:main"
        in archive.read(entrypoints[0]).decode()
    )
    assert (
        "memoryking-repository-worker = memoryking.repository_worker:main"
        in archive.read(entrypoints[0]).decode()
    )
    assert "memoryking/repository_worker.py" in archive.namelist()
    for resource in (
        "local_schema.sql",
        "local_wire.schema.json",
        "knowledge_schema.sql",
        "knowledge.schema.json",
        "retrieval_schema.sql",
        "working_schema.sql",
        "handoff_schema.sql",
        "repository_schema.sql",
        "repository.schema.json",
        "optional_schema.sql",
        "experience_schema.sql",
        "experience.schema.json",
        "inspection.schema.json",
        "postgres_experience_schema.sql",
        "handoff.schema.json",
        "inference.schema.json",
        "working.schema.json",
        "stdio.tools.json",
        "retrieval.schema.json",
        "tokenizers/cl100k_base.tiktoken",
        "tokenizers/LICENSE",
        "web/index.html",
        "web/app.js",
        "web/app.css",
        "web/elephant.png",
        "web/crown.svg",
        *[f"web/{name}.svg" for name in ("favicon", "wordmark", "crown-mono")],
        *[
            f"web/{name}.js"
            for name in ("observatory", "graph", "graph-layout", "graph-worker", "brand")
        ],
    ):
        assert (
            archive.read("memoryking/adapters/" + resource)
            == (root / "src/memoryking/adapters" / resource).read_bytes()
        )
    # Permission bits do not depend on the builder's umask (tools/build_release.py).
    modes = {
        info.filename: (info.external_attr >> 16) & 0o7777
        for info in archive.infolist()
        if info.create_system == 3 and info.external_attr >> 16
    }
    # The wheel builder writes RECORD itself, always as 0664.
    odd = {
        name: oct(mode)
        for name, mode in modes.items()
        if mode not in {0o644, 0o755} and not (name.endswith(".dist-info/RECORD") and mode == 0o664)
    }
    assert not odd, f"permission bits other than 0644/0755: {sorted(odd.items())[:5]}"
    # PyPI shows the README as the project description and cannot follow a relative link.
    description = text.split("\n\n", 1)[1] if "\n\n" in text else ""
    relative = re.findall(r"\]\((?!https?://|#|mailto:)([^)\s]+)\)", description)
    assert not relative, f"relative links in the package description: {relative[:5]}"
entry = Path(sys.executable).with_name("memoryking-reference-agent")
result = subprocess.run([str(entry), "--help"], capture_output=True, text=True, timeout=10)
assert result.returncode == 0 and "create-file" in result.stdout
worker = Path(sys.executable).with_name("memoryking-repository-worker")
result = subprocess.run([str(worker), "--help"], capture_output=True, text=True, timeout=10)
assert result.returncode == 0 and "--once" in result.stdout
print("Packaged schema and Python types verified:", wheel.name)

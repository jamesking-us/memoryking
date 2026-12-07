"""Adapter: the Knowledge Graph Memory server (`@modelcontextprotocol/server-memory`).

A knowledge graph (entities, relations, observations) in one JSONL file, nine MCP tools, no
model of its own. The product has no ingest path of its own other than its tools, because its
design is that the agent decides what to write. Seeding a recorded history therefore needs a
fixed rule, stated here and in SYSTEMS.md: one entity per session holding every turn as one
observation, linked to project, user and agent entities. See `SYSTEMS.md` for what that
mapping cannot express.

`shape` (T10-4; `seed --kg-shape`) chooses the entity: `session` (the default, every stage up to T9),
`part` (one entity for each run of turns of about `PART_CHARS` characters, the granularity of
MemoryKing's session-end capture) or `turn` (one entity a turn). With `part` or `turn`, each session
is an entity of its own holding one observation (its start, user, agent and number of pieces) and
the three relations of the `session` shape; each piece is an entity named after its session and
place (`session:<id>#part003`) whose first observation says where it belongs and whose other
observations are its turns, with no relation. The server returns every relation that touches an
entity it returns, and matches a word against every observation: a relation or the project's name
in every small entity would make a search for a word of the project's name return all of them.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Iterable

from . import _common as c
from .base import HostConfig, Scope, SeedReport, Session

NAME = "mcp-memory"
OBS_CAP = 1500  # characters kept per turn observation
SHAPES = ("session", "part", "turn")
PART_CHARS = 2048  # a part entity's turns, about as many characters as a MemoryKing hook part
# The system prompt the project's README suggests for the knowledge graph; the only
# instruction text its documentation tells a user to add. Verbatim, with the user name kept.
README_PROMPT = """Follow these steps for each interaction:

1. User Identification:
   - You should assume that you are interacting with default_user
   - If you have not identified default_user, proactively try to do so.

2. Memory Retrieval:
   - Always begin your chat by saying only "Remembering..." and retrieve all relevant information from your knowledge graph
   - Always refer to your knowledge graph as your "memory"

3. Memory
   - While conversing with the user, be attentive to any new information that falls into these categories:
     a) Basic Identity (age, gender, location, job title, education level, etc.)
     b) Behaviors (interests, habits, etc.)
     c) Preferences (communication style, preferred language, etc.)
     d) Goals (goals, targets, aspirations, etc.)
     e) Relationships (personal and professional relationships up to 3 degrees of separation)

4. Memory Update:
   - If any new information was gathered during the interaction, update your memory as follows:
     a) Create entities for recurring organizations, people, and significant events
     b) Connect them to the current entities using relations
     c) Store facts about them as observations
"""


class McpMemory:
    name = NAME
    needs_llm = False
    # characters kept per turn observation; None keeps every turn whole (track T5 feeds the
    # haystack that way, since a question can depend on the end of a long answer)
    obs_cap: int | None = OBS_CAP
    #: Sessions written per pair of `create_entities` / `create_relations` calls while seeding. Both
    #: tools take lists, and the server reads and rewrites its whole file on every call, so one call
    #: per session grows as the square of the history (200 long sessions took a minute); the file
    #: written is the same for any batch (entities and relations are appended in the same order;
    #: `tests/test_longhaul_t9.py` compares them).
    seed_batch = 50
    #: The entity a session is written as (`SHAPES`; T10-4).
    shape = "session"

    def __init__(self) -> None:
        self.home = c.install_dir(NAME)
        self.pkg = self.home / "prefix/node_modules/@modelcontextprotocol/server-memory"
        self.node = os.environ.get("LONGHAUL_NODE24", "/opt/node24/bin/node")
        self.version = "unknown"
        if (self.pkg / "package.json").is_file():
            self.version = json.loads((self.pkg / "package.json").read_text())["version"]
        self.root: Path | None = None
        self.procs: c.Procs | None = None
        self.client: c.McpStdio | None = None
        self.reads = 0
        self.writes = 0

    @staticmethod
    def installed() -> bool:
        return (
            c.install_dir(NAME)
            / "prefix/node_modules/@modelcontextprotocol/server-memory/dist/index.js"
        ).is_file() and Path(os.environ.get("LONGHAUL_NODE24", "/opt/node24/bin/node")).is_file()

    # -- lifecycle -------------------------------------------------------------
    @property
    def graph(self) -> Path:
        assert self.root is not None
        return self.root / "memory.jsonl"

    def _env(self) -> dict[str, str]:
        assert self.root is not None
        return c.clean_env({"MEMORY_FILE_PATH": str(self.graph)}, home=self.root / "home")

    def _command(self) -> list[str]:
        return [self.node, str(self.pkg / "dist/index.js")]

    def prepare(self, root: Path) -> None:
        self.root = Path(root)
        (self.root / "home").mkdir(parents=True, exist_ok=True)
        self.procs = c.Procs(self.root)
        self.reads = self.writes = 0

    def _client(self) -> c.McpStdio:
        if self.client is None:
            assert self.root is not None and self.procs is not None
            self.client = c.McpStdio(
                self.procs,
                self._command(),
                env=self._env(),
                cwd=self.root,
                log=self.root / "server.log",
            )
        return self.client

    def _stop_client(self) -> None:
        if self.procs is not None:
            self.procs.stop_all()
        self.client = None

    def close(self) -> None:
        self._stop_client()

    # -- ingest ----------------------------------------------------------------
    def seed(self, sessions: Iterable[Session]) -> SeedReport:
        cl = self._client()
        started = time.monotonic()
        n = 0
        known: set[str] = set()

        def entity(name: str, kind: str, obs: list[str]) -> dict:
            return {"name": name, "entityType": kind, "observations": obs}

        ents: list[dict] = []
        rels: list[dict] = []

        def flush() -> None:
            if ents:
                cl.call("create_entities", {"entities": list(ents)})
                cl.call("create_relations", {"relations": list(rels)})
                self.writes += 2
                ents.clear()
                rels.clear()

        for s in sessions:
            sc = s.scope
            for nm, kind in (
                (f"project:{sc.project}", "project"),
                (f"user:{sc.user}", "user"),
                (f"agent:{sc.agent}", "agent"),
            ):
                if nm not in known:
                    known.add(nm)
                    ents.append(entity(nm, kind, []))
            turns = [
                f"{t.role}: {c.clip(t.text, self.obs_cap) if self.obs_cap else t.text}"
                for t in s.turns
            ]
            meta = f"started {s.started}; user {sc.user}; project {sc.project}; agent {sc.agent}"
            if self.shape == "session":
                sname = f"session:{s.id}"
                ents.append(entity(sname, "session", [meta, *turns]))
                for to, rel in (
                    (f"project:{sc.project}", "part_of"),
                    (f"user:{sc.user}", "held_by"),
                    (f"agent:{sc.agent}", "run_by"),
                ):
                    rels.append({"from": sname, "to": to, "relationType": rel})
            else:
                pieces = split_turns(s, turns, self.shape)
                sname = f"session:{s.id}"
                head = f"started {s.started}; user {sc.user}; agent {sc.agent}"
                ents.append(entity(sname, "session", [f"{head}; {len(pieces)} {self.shape}s"]))
                for to, rel in (
                    (f"project:{sc.project}", "part_of"),
                    (f"user:{sc.user}", "held_by"),
                    (f"agent:{sc.agent}", "run_by"),
                ):
                    rels.append({"from": sname, "to": to, "relationType": rel})
                for k, piece in enumerate(pieces, 1):
                    name = f"{sname}#{self.shape}{k:03d}"
                    where = (
                        f"{self.shape} {k} of {len(pieces)} of session {s.id}, started {s.started}"
                    )
                    ents.append(entity(name, f"session {self.shape}", [where, *piece]))
            n += 1
            if n % max(1, self.seed_batch) == 0:
                flush()
        flush()
        return SeedReport(
            sessions=n,
            seconds=time.monotonic() - started,
            llm_calls=0,
            llm_tokens=0,
            notes=(
                "one entity per session (turns as observations), relations to project/user/agent "
                "entities; no model involved"
                if self.shape == "session"
                else f"one entity per {self.shape} of a session (turns as observations) and one per "
                "session with relations to project/user/agent entities; no model involved"
            ),
        )

    # -- host ------------------------------------------------------------------
    def host(self, workdir: Path, scope: Scope) -> HostConfig:
        return HostConfig(
            mcp={
                "mcpServers": {
                    "memory": {
                        "command": self.node,
                        "args": self._command()[1:],
                        "env": {"MEMORY_FILE_PATH": str(self.graph)},
                    }
                }
            },
            settings={},
            files={"CLAUDE.md": README_PROMPT},
            allowed_tools=["mcp__memory"],
            env={},
            prompt_note="",
        )

    # -- retrieval -------------------------------------------------------------
    def context_for(self, query: str, scope: Scope, budget_chars: int) -> str:
        """search_nodes matches one literal substring, so a sentence finds nothing. The query
        is split into its content words and each is searched (what an agent calling the tool
        would do); entities are ranked by how many distinct words they matched."""
        cl = self._client()
        words = c.keywords(query)
        hits: dict[str, dict] = {}
        for w in words:
            _, data, err = cl.call("search_nodes", {"query": w})
            self.reads += 1
            if err or not data:
                continue
            for e in data.get("entities", []):
                h = hits.setdefault(e["name"], {"entity": e, "words": set()})
                h["words"].add(w)
        ranked = sorted(hits.values(), key=lambda h: -len(h["words"]))
        out, used = [], 0
        for h in ranked:
            e = h["entity"]
            lines = [
                o for o in e.get("observations", []) if any(w in o.lower() for w in h["words"])
            ] or e.get("observations", [])[:3]
            block = f"[{e['name']}]\n" + "\n".join(f"- {o}" for o in lines)
            if used + len(block) > budget_chars:
                break
            out.append(block)
            used += len(block) + 1
        return "\n".join(out)

    def forget(self, text_marker: str, scope: Scope) -> bool | None:
        cl = self._client()
        _, data, err = cl.call("search_nodes", {"query": text_marker})
        self.reads += 1
        if err or not data:
            return False
        deletions = []
        for e in data.get("entities", []):
            gone = [o for o in e.get("observations", []) if text_marker.lower() in o.lower()]
            if gone:
                deletions.append({"entityName": e["name"], "observations": gone})
        if not deletions:
            return False
        cl.call("delete_observations", {"deletions": deletions})
        self.writes += 1
        return True

    def usage(self) -> dict:
        return {"reads": self.reads, "writes": self.writes}

    def disk_bytes(self) -> int:
        return self.graph.stat().st_size if self.graph.exists() else 0


def split_turns(s: Session, observations: list[str], shape: str) -> list[list[str]]:
    """A session's turn observations grouped as `shape` says: one group a turn, or runs of whole
    turns of about `PART_CHARS` characters of the session's text (a turn longer than that is a part
    of its own; a turn is never split)."""
    if shape == "turn":
        return [[o] for o in observations]
    if shape != "part":
        raise ValueError(f"unknown shape {shape!r}; one of {SHAPES}")
    parts: list[list[str]] = []
    size = 0
    for turn, obs in zip(s.turns, observations, strict=True):
        if parts and size + len(turn.text) <= PART_CHARS:
            parts[-1].append(obs)
            size += len(turn.text)
        else:
            parts.append([obs])
            size = len(turn.text)
    return parts


def make() -> McpMemory:
    return McpMemory()


def installed() -> bool:
    return McpMemory.installed()


def create():
    """The arm for the benchmark driver (`systems.load`)."""
    return make()

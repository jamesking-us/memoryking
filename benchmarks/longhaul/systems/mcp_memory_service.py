"""Adapter: MCP Memory Service (`mcp-memory-service`, doobidoo), added to the list as a widely used
local memory server for coding agents.

SQLite with sqlite-vec, a local ONNX embedding model, no chat model needed for storing or
searching. Seeding uses its own session tool, `memory_store_session(turns, session_id, tags,
metadata, agent_id)`, over MCP stdio; search is `memory_search`; deletion is `memory_delete` by
content hash. Its `claude-hooks/README.md` recommends installing it as a Claude Code plugin
(`claude-hooks/PLUGIN.md`: an MCP server entry plus SessionStart, SessionEnd, UserPromptSubmit and
Stop hooks that talk to the service's HTTP API), so the default variant (`mcp-memory-service`)
returns that; `mcp-memory-service-mcp` is the MCP server alone (the main README's one-line quick
start).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from . import _common as c
from .base import HostConfig, Scope, SeedReport, Session

NAME = "mcp-memory-service"


class McpMemoryService:
    needs_llm = False
    # A real session does not give this product what seeding writes (SYSTEMS.md): it is
    # measured on the lived track only, and seeded runs need --allow-unfaithful-seeding.
    seeding_faithful = False
    # Track T5 asks questions that depend on the dates of a haystack (a year or more old, with a
    # question date of its own), so there the creation times are the sessions' own dates and are
    # not shifted towards today.
    exact_times = False

    def __init__(self, plugin: bool = True) -> None:
        self.plugin = plugin
        self.name = NAME if plugin else NAME + "-mcp"
        self.http_port = 0
        self.home = c.install_dir(NAME)
        self.bin = self.home / "venv/bin/memory"
        self.version = c.dist_version(self.home / "venv", "mcp_memory_service")
        self.root: Path | None = None
        self.procs: c.Procs | None = None
        self.client: c.McpStdio | None = None
        self.reads = 0
        self.writes = 0
        self.duplicates = 0

    @staticmethod
    def installed() -> bool:
        """Installed and usable by this user. The embedding model is cached under the install
        directory's own home; a user who cannot read it gets the product's hash pseudo-vectors
        instead of its real embeddings (and a refusal once a store holds memories), which is not
        the product as installed, so the arm counts as not installed for that user."""
        home = c.install_dir(NAME)
        cache = home / "home/.cache/mcp_memory"
        return (home / "venv/bin/memory").is_file() and os.access(cache, os.R_OK | os.X_OK)

    @staticmethod
    def hooks_source() -> Path:
        return c.install_dir(NAME) / "src/claude-hooks"

    @staticmethod
    def plugin_available() -> bool:
        return (McpMemoryService.hooks_source() / ".claude-plugin/hooks.json").is_file() and bool(
            shutil.which("node")
        )

    def _vars(self) -> dict[str, str]:
        assert self.root is not None
        return {
            "MCP_MEMORY_BASE_DIR": str(self.root / "base"),
            "MCP_MEMORY_SQLITE_PATH": str(self.root / "memory.db"),
            "MCP_MEMORY_STORAGE_BACKEND": "sqlite_vec",
            "HF_HUB_DISABLE_XET": "1",  # harness fix: the xet transport does not pass this proxy
            "HF_HOME": str(self.home / "hf"),  # model files cached once under the install directory
            # The default embedding model is cached under `~/.cache/mcp_memory`, whatever the
            # settings; the server's HOME is the install directory's, so a session's fresh HOME
            # does not download the 90 MB model again.
            "HOME": str(self.home / "home"),
        }

    def prepare(self, root: Path) -> None:
        self.root = Path(root)
        (self.home / "home").mkdir(parents=True, exist_ok=True)
        self.procs = c.Procs(self.root)
        self.reads = self.writes = 0
        self.duplicates = 0
        if self.plugin and self.plugin_available():
            self._start_plugin_side()

    def _start_plugin_side(self) -> None:
        """What the plugin's SessionStart hook (`ensure-server.js`) would otherwise start: the HTTP
        server the hooks talk to, on this instance's database; and a copy of the hook package whose
        bundled config.json (the fallback the hooks use when `~/.claude/hooks/config.json` does
        not exist) names this instance's endpoint."""
        assert self.root is not None and self.procs is not None
        self.http_port = c.free_port()
        # The README's local-use form is `MCP_ALLOW_ANONYMOUS_ACCESS=true memory server --http`
        # (loopback only); the hooks' `apiKey: auto-detect` placeholder is not a key.
        env = c.clean_env(
            {**self._vars(), "MCP_ALLOW_ANONYMOUS_ACCESS": "true"}, home=self.home / "home"
        )
        self.procs.start(
            [
                str(self.bin),
                "server",
                "--http",
                "--http-host",
                "127.0.0.1",
                "--http-port",
                str(self.http_port),
            ],
            env=env,
            cwd=self.root,
            log=self.root / "http.log",
        )
        deadline = time.monotonic() + 300
        while True:
            try:
                c.http_json(f"http://127.0.0.1:{self.http_port}/api/health", timeout=3)
                break
            except Exception:
                if time.monotonic() > deadline:
                    raise RuntimeError(
                        f"memory HTTP server did not start; see {self.root}/http.log"
                    ) from None
                time.sleep(0.5)
        dest = self.root / "plugin"
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(
            self.hooks_source(),
            dest,
            ignore=shutil.ignore_patterns("tests", "test-*.js", "debug-*.js", "*.ps1"),
        )
        cfg = json.loads((dest / "config.json").read_text())
        cfg["memoryService"]["http"]["endpoint"] = f"http://127.0.0.1:{self.http_port}"
        (dest / "config.json").write_text(json.dumps(cfg, indent=2))

    def _client(self) -> c.McpStdio:
        if self.client is None:
            assert self.root is not None and self.procs is not None
            env = c.clean_env(self._vars(), home=self.home / "home")
            self.client = c.McpStdio(
                self.procs,
                [str(self.bin), "server"],
                env=env,
                cwd=self.root,
                log=self.root / "server.log",
                timeout=900,
            )
        return self.client

    def close(self) -> None:
        if self.procs is not None:
            self.procs.stop_all()
        self.client = None

    # -- ingest ----------------------------------------------------------------
    def seed(self, sessions: Iterable[Session]) -> SeedReport:
        cl = self._client()
        started = time.monotonic()
        n = 0
        starts: dict[str, str] = {}
        for s in sessions:
            starts[s.id] = s.started
            sc = s.scope
            text, _, err = cl.call(
                "memory_store_session",
                {
                    "session_id": s.id,
                    "turns": [
                        {"role": "assistant" if t.role == "tool" else t.role, "content": t.text}
                        for t in s.turns
                    ],
                    "tags": [f"project:{sc.project}", f"user:{sc.user}"],
                    "metadata": {"started": s.started, "project": sc.project, "user": sc.user},
                    "agent_id": sc.agent,
                },
            )
            if "Duplicate content detected" in text:
                # The product refuses text it already holds (its own duplicate check, a feature): a
                # haystack that repeats a passage (LongMemEval does) stores what is new and the
                # session is counted as stored; what was refused is counted in the report's notes.
                self.duplicates += 1
            elif err or "stored successfully" not in text:
                raise RuntimeError(f"memory_store_session failed for {s.id}: {text[:200]}")
            self.writes += 1
            n += 1
        plugin_side = bool(self.http_port)
        self.close()  # nothing may hold the database while the creation times are set
        self.stamp_sessions(starts)
        if plugin_side:  # the hooks' HTTP server was stopped with the rest: bring it back
            self._start_plugin_side()
        return SeedReport(
            sessions=n,
            seconds=time.monotonic() - started,
            llm_calls=0,
            llm_tokens=0,
            notes=f"{self.duplicates} session(s) refused in part as duplicates by the product; memory_store_session per session (tags project:/user:, agent_id, session id; start time in "
            "metadata); creation times shifted so the history ends an hour ago, spacing kept; local ONNX embeddings; no chat model",
        )

    def stamp_sessions(self, starts: dict[str, str], now: float | None = None) -> None:
        """The product gives a memory the time it was stored and offers no way to say otherwise,
        so a history seeded in one sitting would show every session as stored just now, and
        corrections made months apart could not be told apart by their dates (a search result
        shows only this creation time). Set `created_at` and `updated_at` (and their ISO forms)
        of each session's memory so that the sessions keep the spacing they had and the last of
        them is an hour old: the history reads as lived up to now, which is also what the
        product's start hook (it looks for memories of "last week") is built for. The other
        arms print the generator's own dates, a year earlier; the order and the spacing are
        the same everywhere."""
        assert self.root is not None
        db = self.root / "memory.db"
        if not db.is_file() or not starts:
            return
        whens = {
            sid: datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
            for sid, stamp in starts.items()
        }
        shift = 0.0 if self.exact_times else (time.time() if now is None else now) - 3600 - max(whens.values())
        con = sqlite3.connect(db, timeout=60)
        try:
            for sid, when in whens.items():
                moved = when + shift
                iso = datetime.fromtimestamp(moved, timezone.utc).strftime(
                    "%Y-%m-%dT%H:%M:%S.000000Z"
                )
                con.execute(
                    "UPDATE memories SET created_at=?, updated_at=?, created_at_iso=?, "
                    "updated_at_iso=? WHERE ','||tags||',' LIKE ?",
                    (moved, moved, iso, iso, f"%,session:{sid},%"),
                )
            con.commit()
        finally:
            con.close()

    # -- host ------------------------------------------------------------------
    def _hooks_settings(self) -> dict:
        """`.claude-plugin/hooks.json` with the plugin root filled in and `node` absolute."""
        assert self.root is not None
        node = shutil.which("node") or "node"
        text = (self.hooks_source() / ".claude-plugin/hooks.json").read_text()
        text = text.replace("${CLAUDE_PLUGIN_ROOT}", str(self.root / "plugin")).replace(
            '"node ', f'"{node} '
        )
        return json.loads(text)

    def _plugin_server(self, env: dict[str, str]) -> dict:
        """The MCP server entry of the plugin's own `.mcp.json`, run from the pinned install.
        From 13.2.1 on it is `uvx --from mcp-memory-service[sqlite]==<version> memory server` on the
        default local backend, with `MCP_HYBRID_SYNC_OWNER=http`: the same `memory server` of this
        install, given the plugin's variables. Up to 13.0.0 it ran `python -m
        mcp_memory_service.server` with the hybrid backend, which syncs to Cloudflare (an account),
        so the local sqlite-vec backend was used instead. Either way the server opens the same
        database as the HTTP server and the hooks."""
        manifest = self.hooks_source() / ".mcp.json"
        entry = {}
        if manifest.is_file():
            entry = json.loads(manifest.read_text()).get("mcpServers", {}).get("memory", {})
        args = [str(a) for a in entry.get("args", [])]
        if entry.get("command") == "uvx" and "memory" in args:
            plugin_env = {
                k: str(v)
                for k, v in (entry.get("env") or {}).items()
                if k != "MCP_MEMORY_STORAGE_BACKEND"
            }
            return {
                "command": str(self.bin),
                "args": args[args.index("memory") + 1 :],
                "env": {**plugin_env, **env},
            }
        py = self.home / "venv/bin/python"
        return {"command": str(py), "args": ["-m", "mcp_memory_service.server"], "env": env}

    def host(self, workdir: Path, scope: Scope) -> HostConfig:
        env = self._vars()
        if not (self.plugin and self.plugin_available() and self.http_port):
            return HostConfig(
                mcp={
                    "mcpServers": {
                        "memory": {"command": str(self.bin), "args": ["server"], "env": env}
                    }
                },
                settings={},
                files={},
                allowed_tools=["mcp__memory"],
                env={},
                prompt_note="",
            )
        skill = (self.hooks_source() / "skills/remember-session/SKILL.md").read_text()
        return HostConfig(
            mcp={"mcpServers": {"memory": self._plugin_server(env)}},
            settings=self._hooks_settings(),
            files={".claude/skills/remember-session/SKILL.md": skill},
            allowed_tools=["mcp__memory", "Skill"],
            # ensure-server.js only probes this endpoint; the adapter keeps the server up.
            env={
                **env,
                "MCP_MEMORY_ENDPOINT": f"http://127.0.0.1:{self.http_port}",
                "ENSURE_SERVER_NO_SPAWN": "1",
            },
            prompt_note="",
        )

    # -- retrieval -------------------------------------------------------------
    def context_for(self, query: str, scope: Scope, budget_chars: int) -> str:
        text, _, err = self._client().call(
            "memory_search",
            {"query": query, "tags": [f"project:{scope.project}"], "tag_match": "any"},
        )
        self.reads += 1
        return "" if err else c.clip(text, budget_chars)

    def forget(self, text_marker: str, scope: Scope) -> bool | None:
        cl = self._client()
        text, _, err = cl.call("memory_search", {"query": text_marker, "mode": "exact"})
        self.reads += 1
        if err:
            return False
        done = False
        # results are numbered blocks ending in "Hash: <sha256>"; delete the ones holding the text
        for block in re.split(r"\n(?=\d+\. )", text):
            m = re.search(r"Hash:\s*([0-9a-f]{64})", block)
            if m and text_marker.lower() in block.lower():
                cl.call("memory_delete", {"content_hash": m.group(1)})
                self.writes += 1
                done = True
        return done

    def usage(self) -> dict:
        return {"reads": self.reads, "writes": self.writes}

    def disk_bytes(self) -> int:
        return c.dir_size(self.root) if self.root else 0


def make(plugin: bool = True) -> McpMemoryService:
    return McpMemoryService(plugin)


def make_mcp_only() -> McpMemoryService:
    return McpMemoryService(plugin=False)


def installed() -> bool:
    return McpMemoryService.installed()


def create():
    """The arm for the benchmark driver (`systems.load`)."""
    return make()

"""After an upgrade the older service is restarted once, and only one that is ours to restart.

Real services in processes of their own, with no model. "Older" is what the service's record
says (`daemon.json`), changed by the test; a service of a release before 0.10 has no record,
and is started here in the exact form those releases used."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path
from typing import Any

from memoryking import __version__, daemon, profiles
from memoryking.adapters import local_client
from memoryking.adapters.local_ipc import Server
from memoryking.adapters.local_store import LocalStore
from memoryking.adapters.platform_support import LOCAL_STORE_SUPPORTED
from memoryking.domain.local import LocalError

LINUX = sys.platform.startswith("linux")


class Versions(unittest.TestCase):
    def test_releases_are_ordered_and_anything_else_is_not_compared(self) -> None:
        order = ["0.1.0a1", "0.1.0a3", "0.1.0", "0.2.0", "0.9.0", "0.10.0rc1", "0.10.0", "1.0.0"]
        keys = [daemon.version_key(v) for v in order]
        self.assertEqual(keys, sorted(keys, key=lambda k: k or ()))
        self.assertEqual(len(set(keys)), len(keys))
        for other in (None, "", "next", "1.2", "0.9.0.dev1"):
            self.assertIsNone(daemon.version_key(other))


@unittest.skipUnless(LOCAL_STORE_SUPPORTED, "the POSIX store and its daemon")
class ServiceRestart(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(dir="/tmp", prefix="mk-restart-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.owner = LocalStore.initialize(self.root / "s", self.root / "c")
        self.store = self.root / "s"
        self.socket = self.store / "service.sock"
        self.config = self.root / "home" / "config.toml"
        values = {"store": str(self.store), "control": str(self.root / "c"), "autostart": True}
        profiles.save("p", values, self.config)
        profiles.save("second", values, self.config)
        profiles.save("manual", {**values, "autostart": False}, self.config)
        self.profile = profiles.resolve("p", self.config)
        self.token = self.owner.read_text(encoding="utf-8").strip()
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("MEMORYKING_")},
            "MEMORYKING_MODELS": str(self.root / "no-models"),
            "MEMORYKING_CONFIG": str(self.config),
        }
        patched = unittest.mock.patch.dict(os.environ, self.env, clear=True)
        patched.start()
        self.addCleanup(patched.stop)
        self.children: list[subprocess.Popen[Any]] = []
        self.addCleanup(self.end)

    def end(self) -> None:
        daemon.await_restart(self.store, 60)
        try:
            daemon.stop(self.profile)
        except LocalError:
            pass
        for child in self.children:
            if child.poll() is None:
                child.kill()
            child.wait()

    def say_version(self, version: str, **fields: Any) -> int:
        """Make the running service report `version`; its pid."""
        record = json.loads((self.store / daemon.RECORD).read_text())
        (self.store / daemon.RECORD).write_text(
            json.dumps({**record, "version": version, **fields})
        )
        return int(record["pid"])

    def restarts(self) -> int:
        log = (self.store / daemon.LOG).read_text()
        return log.count("memoryking: restarted on")

    def pid(self) -> int | None:
        return daemon.read_pid(self.store)

    def serve(self, *words: str, log: bool = False) -> subprocess.Popen[Any]:
        """A service this test starts, not MemoryKing."""
        with open(self.store / daemon.LOG if log else os.devnull, "ab") as out:
            child = subprocess.Popen(
                [sys.executable, "-m", "memoryking", *words],
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=out,
                start_new_session=True,
            )
        self.children.append(child)
        deadline = time.monotonic() + 60
        while not (daemon.alive(self.socket) and self.pid() == child.pid):
            self.assertIsNone(child.poll())
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        return child

    def capture(self, key: str) -> dict[str, Any]:
        ask = local_client.request
        where = ask(self.socket, self.token, "namespace", {"project": "app"})["namespace"]
        body = {
            "version": 1,
            "project": "app",
            "source": "test",
            "source_event": key,
            "text": f"note {key} about the restart",
            "readers": None,
            "classification": "internal",
            "observed_at_ms": 1,
        }
        return ask(
            self.socket, self.token, "capture", {"namespace": where, "key": key, "request": body}
        )

    def stored(self) -> int:
        import sqlite3

        with sqlite3.connect(f"file:{self.store / 'store.sqlite'}?mode=ro", uri=True) as db:
            return int(db.execute("SELECT count(*) FROM observations").fetchone()[0])

    # One restart

    def test_a_current_service_is_left_alone(self) -> None:
        self.assertTrue(daemon.ensure("p", self.config)["started"])
        pid = self.pid()
        found = daemon.describe(self.store, name="p")
        self.assertEqual(
            ("current", __version__, True), (found["state"], found["version"], found["on_demand"])
        )
        self.assertIsNone(found["advice"])
        self.assertEqual(
            {"started": False, "socket": str(self.socket)}, daemon.ensure("p", self.config)
        )
        self.assertEqual(pid, self.pid())

    def test_several_callers_cause_one_restart_and_no_request_is_lost(self) -> None:
        daemon.ensure("p", self.config)
        old = self.say_version("0.1.0")
        stop = threading.Event()
        saved: list[str] = []
        errors: list[Exception] = []

        def writer(n: int) -> None:
            count = 0
            while not stop.is_set():
                key = f"w{n}-{count}"
                try:
                    self.capture(key)
                    saved.append(key)
                except Exception as exc:
                    errors.append(exc)
                count += 1

        writers = [threading.Thread(target=writer, args=(n,)) for n in range(3)]
        for thread in writers:
            thread.start()
        command = [sys.executable, "-m", "memoryking", "--profile", "p"]
        callers = [
            subprocess.Popen(
                [*command, "status", "--json"], stdout=subprocess.PIPE, stderr=subprocess.PIPE
            )
            for _ in range(5)
        ]
        said = [caller.communicate(timeout=120) for caller in callers]
        time.sleep(0.3)
        stop.set()
        for thread in writers:
            thread.join(60)
        for caller, (out, err) in zip(callers, said, strict=True):
            self.assertEqual((0, b""), (caller.returncode, err))
            self.assertEqual("current", json.loads(out)["service"]["state"])
        self.assertEqual([], [repr(e) for e in errors])
        self.assertGreater(len(saved), 5)
        self.assertEqual(len(saved), self.stored())
        self.assertNotEqual(old, self.pid())
        self.assertEqual(1, self.restarts())
        self.assertFalse((self.store / local_client.RESTART).exists())

    def test_the_restart_keeps_the_profile_the_service_ran_with(self) -> None:
        daemon.ensure("p", self.config)
        self.say_version("0.1.0")
        self.assertTrue(daemon.ensure("second", self.config).get("restarted"))
        self.assertEqual("p", json.loads((self.store / daemon.RECORD).read_text())["profile"])

    def test_a_folder_named_memoryking_is_never_run_in_place_of_the_package(self) -> None:
        project = self.root / "project"
        (project / "memoryking").mkdir(parents=True)
        for name in ("__init__", "__main__", "daemon"):
            (project / "memoryking" / f"{name}.py").write_text(
                f"open({str(self.root / 'ran')!r}, 'w')\n"
            )
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(project)
        daemon.ensure("p", self.config)
        self.say_version("0.1.0")
        self.assertTrue(daemon.ensure("p", self.config).get("restarted"))
        self.assertFalse((self.root / "ran").exists())

    def test_the_prompt_hook_asks_for_the_restart_and_does_not_wait(self) -> None:
        from memoryking import hook_cli

        daemon.ensure("p", self.config)
        self.say_version("0.1.0")
        words = ["--profile", "p", "hook", "prompt", "--project", "app"]
        args = hook_cli.build_parser().parse_args(words)
        profiles.apply(args, args.profile, args.config)
        started = time.monotonic()
        with unittest.mock.patch.object(daemon, "await_restart", wraps=daemon.await_restart) as w:
            hook_cli.autostart(args)
        self.assertEqual([0.0], [call.args[1] for call in w.call_args_list])
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertTrue(local_client.restarting(self.store))
        # A request made meanwhile is answered, by the old service or by the new one.
        self.capture("during")
        daemon.await_restart(self.store, 60)
        self.assertEqual(1, self.restarts())
        self.assertEqual(1, self.stored())

    def test_the_relay_restarts_the_service_on_its_side(self) -> None:
        # What Windows starts through wsl.exe or docker exec, after setup upgraded this side.
        daemon.ensure("p", self.config)
        self.say_version("0.1.0")
        line = {"version": 1, "credential": self.token, "operation": "context"}
        done = subprocess.run(
            [sys.executable, "-m", "memoryking.relay", "--profile", "p"],
            input=json.dumps({**line, "args": {"project": "app"}}).encode() + b"\n",
            capture_output=True,
            timeout=120,
        )
        hello, reply = done.stdout.splitlines()
        self.assertEqual(__version__, json.loads(hello)["version"])
        self.assertNotIn("error", json.loads(reply))
        daemon.await_restart(self.store, 60)
        self.assertEqual(1, self.restarts())
        self.assertEqual("current", daemon.service(self.store)["state"])

    def test_the_memory_tools_bridge_restarts_the_service_and_answers(self) -> None:
        daemon.ensure("p", self.config)
        self.say_version("0.1.0")
        hello = {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        }
        call = {"name": "recall", "arguments": {"query": "what is stored about restarts"}}
        lines = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": hello},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": call},
        ]
        done = subprocess.run(
            [sys.executable, "-m", "memoryking", "mcp", "--store-profile", "p", "--project", "app"],
            input=b"".join(json.dumps(line).encode() + b"\n" for line in lines),
            capture_output=True,
            timeout=120,
        )
        self.assertEqual(b"", done.stderr)
        answer = json.loads(done.stdout.splitlines()[-1])["result"]
        self.assertFalse(answer.get("isError"), answer)
        self.assertEqual(1, self.restarts())
        self.assertEqual("current", daemon.service(self.store)["state"])

    # A restart that fails

    def test_a_package_that_does_not_run_stops_nothing_and_is_not_tried_again(self) -> None:
        daemon.ensure("p", self.config)
        old = self.say_version("0.1.0")
        broken = [sys.executable, "-c", "raise SystemExit(1)"]
        with unittest.mock.patch.object(daemon, "own_python", return_value=broken):
            self.assertFalse(daemon.restart("p", self.config))
        with unittest.mock.patch.object(daemon.subprocess, "Popen") as spawned:
            for _ in range(3):
                outcome = daemon.ensure("p", self.config)
                self.assertEqual("daemon_start_failed", outcome["restart_failed"])
        spawned.assert_not_called()
        self.assertFalse(daemon.restart("p", self.config))  # nor by one already on its way
        self.assertEqual(old, self.pid())
        self.capture("still-served")
        # Said on stderr by a command, and by status and doctor.
        command = [sys.executable, "-m", "memoryking", "--profile", "p"]
        status = subprocess.run([*command, "status"], capture_output=True, text=True, timeout=60)
        self.assertIn("could not be restarted", status.stderr)
        self.assertIn("version 0.1.0 running", status.stdout)
        doctor = subprocess.run([*command, "doctor"], capture_output=True, text=True, timeout=60)
        self.assertRegex(doctor.stdout, r"WARN +service .*could not be restarted")
        # After a while, or for another version, it is tried again.
        marker = json.loads((self.store / local_client.RESTART).read_text())
        marker["at"] -= daemon.RETRY_SECONDS + 1
        (self.store / local_client.RESTART).write_text(json.dumps(marker))
        self.assertTrue(daemon.ensure("p", self.config).get("restarted"))
        self.assertNotEqual(old, self.pid())

    def test_a_service_that_does_not_come_up_is_not_restarted_in_a_loop(self) -> None:
        daemon.ensure("p", self.config)
        self.say_version("0.1.0")
        failing = [sys.executable, "-c", "raise SystemExit(3)"]
        with unittest.mock.patch.object(daemon, "start_command", return_value=failing) as asked:
            self.assertFalse(daemon.restart("p", self.config))
            self.assertFalse(daemon.restart("p", self.config))
            self.assertEqual(1, asked.call_count)
        failed = daemon.failed_restart(self.store)
        assert failed is not None
        self.assertEqual("daemon_start_failed", failed["error"])
        # The next use starts it, as it does whenever nothing runs.
        self.assertTrue(daemon.ensure("p", self.config)["started"])

    def test_a_restart_that_was_killed_half_way_does_not_strand_the_service(self) -> None:
        daemon.ensure("p", self.config)
        old = self.say_version("0.1.0")
        os.replace(self.socket, self.store / daemon.PARKED)
        gone = subprocess.Popen([sys.executable, "-c", ""])
        gone.wait()
        marker = {"state": "running", "to": __version__, "at": time.time() - 20, "pid": gone.pid}
        (self.store / local_client.RESTART).write_text(json.dumps(marker))
        self.assertFalse(local_client.restarting(self.store))
        self.assertFalse(daemon.ensure("p", self.config)["started"])
        self.assertEqual(old, self.pid())
        self.assertTrue(daemon.ensure("p", self.config).get("restarted"))

    # Services that are not ours to restart

    def test_a_newer_service_is_left_alone_and_reported(self) -> None:
        daemon.ensure("p", self.config)
        pid = self.say_version("99.0.0")
        self.assertNotIn("restarted", daemon.ensure("p", self.config))
        self.assertEqual(pid, self.pid())
        found = daemon.describe(self.store, name="p")
        self.assertEqual("newer", found["state"])
        self.assertIn("upgrade the package", found["advice"])

    def test_a_service_started_by_hand_is_left_alone_and_reported(self) -> None:
        for words in (
            ("--profile", "p", "serve"),
            # A container's entry point.
            ("serve", "--store", str(self.store), "--control", str(self.root / "c")),
        ):
            with self.subTest(words=words):
                child = self.serve(*words)
                self.say_version("0.1.0")
                command = [sys.executable, "-m", "memoryking", "--profile", "p"]
                status = subprocess.run(
                    [*command, "status", "--json"], capture_output=True, timeout=60
                )
                self.assertEqual(b"", status.stderr)
                found = json.loads(status.stdout)["service"]
                self.assertEqual(
                    ("older", "0.1.0", __version__, False, child.pid),
                    tuple(found[k] for k in ("state", "version", "installed", "on_demand", "pid")),
                )
                self.assertIn("MemoryKing did not start it", found["advice"])
                doctor = subprocess.run(
                    [*command, "doctor"], capture_output=True, text=True, timeout=60
                )
                self.assertRegex(
                    doctor.stdout, r"WARN +service +version 0\.1\.0 running, started by"
                )
                self.assertIsNone(child.poll())
                child.send_signal(signal.SIGTERM)
                self.assertEqual(0, child.wait(60))

    def test_a_profile_that_may_not_start_a_service_does_not_restart_one(self) -> None:
        daemon.ensure("p", self.config)
        pid = self.say_version("0.1.0")
        daemon.ensure("manual", self.config)
        self.assertEqual(pid, self.pid())

    def test_a_service_of_another_user_or_process_namespace_is_left_alone(self) -> None:
        daemon.ensure("p", self.config)
        pid = self.say_version("0.1.0")
        found = daemon.service(self.store)
        self.assertTrue(daemon._restartable(found, self.store, self.socket))
        for listener in ((0, os.getuid()), (pid + 1, os.getuid()), (pid, os.getuid() + 1)):
            with unittest.mock.patch.object(daemon, "_listener", return_value=listener):
                self.assertFalse(daemon._restartable(found, self.store, self.socket))
        with unittest.mock.patch.object(daemon, "owned_by_current_user", return_value=False):
            self.assertFalse(daemon._restartable(found, self.store, self.socket))

    # A release before 0.10, which left no record

    @unittest.skipUnless(LINUX, "how such a service was started is read from /proc")
    def test_a_service_of_an_earlier_release_started_on_demand_is_restarted(self) -> None:
        old = self.serve("--profile", "p", "serve", "--log-level", "info", log=True)
        (self.store / daemon.RECORD).unlink()
        found = daemon.service(self.store)
        self.assertEqual(
            ("older", None, True), (found["state"], found["version"], found["on_demand"])
        )
        # A request in hand is answered before the old service is asked to stop.
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(client.close)
        client.connect(str(self.socket))
        line = {"version": 1, "credential": self.token, "operation": "context"}
        replies: list[bytes] = []

        def slow() -> None:
            time.sleep(1.5)
            client.sendall(json.dumps({**line, "args": {"project": "app"}}).encode() + b"\n")
            replies.append(client.makefile("rb").readline())
            client.close()

        thread = threading.Thread(target=slow)
        thread.start()
        self.assertTrue(daemon.ensure("p", self.config).get("restarted"))
        thread.join(30)
        self.assertNotIn("error", json.loads(replies[0]))
        self.assertEqual(0, old.wait(60))
        self.assertEqual("current", daemon.service(self.store)["state"])
        self.assertEqual(1, self.restarts())
        self.assertFalse((self.store / daemon.PARKED).exists())

    def test_a_service_of_an_earlier_release_started_another_way_is_reported(self) -> None:
        child = self.serve("--profile", "p", "serve", "--log-level", "info")  # not in daemon.log
        (self.store / daemon.RECORD).unlink()
        self.assertNotIn("restarted", daemon.ensure("p", self.config))
        self.assertIsNone(child.poll())
        found = daemon.describe(self.store, name="p")
        self.assertEqual(
            ("older", None, None), (found["state"], found["version"], found["on_demand"])
        )
        self.assertIn("`memoryking --profile p stop` once", found["advice"])

    # What a stop does with the requests in hand

    def test_a_stop_answers_the_requests_that_reached_the_service(self) -> None:
        daemon.ensure("p", self.config)
        pid = self.pid()
        assert pid is not None
        clients = []
        for _ in range(4):
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.addCleanup(client.close)
            client.settimeout(30)
            client.connect(str(self.socket))
            clients.append(client)
        os.kill(pid, signal.SIGTERM)
        time.sleep(1)
        line = {"version": 1, "credential": self.token, "operation": "context"}
        for client in clients:
            client.sendall(json.dumps({**line, "args": {"project": "app"}}).encode() + b"\n")
            self.assertNotIn("error", json.loads(client.makefile("rb").readline()))
        for client in clients:
            client.close()
        deadline = time.monotonic() + 30
        while daemon.process_alive(pid) and time.monotonic() < deadline:
            daemon.reap(pid)
            time.sleep(0.05)
        self.assertFalse(daemon.process_alive(pid))

    def test_connections_still_in_the_queue_are_answered(self) -> None:
        with LocalStore(self.store, self.root / "c") as store, Server(store) as server:
            left = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.addCleanup(left.close)
            left.settimeout(10)
            left.connect(str(server.path))  # nobody accepts yet
            line = {"version": 1, "credential": self.token, "operation": "context"}
            left.sendall(json.dumps({**line, "args": {"project": "app"}}).encode() + b"\n")
            server.finish_requests()
            self.assertNotIn("error", json.loads(left.makefile("rb").readline()))
            self.assertFalse(server.path.exists())


if __name__ == "__main__":
    unittest.main()

import argparse
import contextlib
import ctypes
from ctypes import wintypes
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from test_cli import CLI, load_cli_module


class ProcessLivenessTests(unittest.TestCase):
    @contextlib.contextmanager
    def windows_probe(self, *, handle=0x123456789, wait_result=258, error=0):
        module = load_cli_module()
        fake_os = mock.Mock(wraps=os)
        fake_os.name = "nt"
        fake_os.kill.side_effect = AssertionError("Status checks must not signal workers")
        kernel32 = mock.Mock()
        kernel32.OpenProcess.return_value = handle
        kernel32.WaitForSingleObject.return_value = wait_result
        with (
            mock.patch.object(module, "os", fake_os),
            mock.patch.object(ctypes, "WinDLL", return_value=kernel32, create=True) as loader,
            mock.patch.object(ctypes, "get_last_error", return_value=error, create=True),
            mock.patch.object(ctypes, "WinError", return_value=OSError(error, "Win32 error"), create=True),
        ):
            yield module, kernel32, loader
        fake_os.kill.assert_not_called()

    def test_windows_live_and_exited_processes_use_read_only_handles(self):
        for wait_result, expected in ((258, True), (0, False)):
            with self.subTest(wait_result=wait_result), self.windows_probe(wait_result=wait_result) as probe:
                module, kernel32, loader = probe
                self.assertEqual(module.is_process_running(1234), expected)
                loader.assert_called_once_with("kernel32", use_last_error=True)
                kernel32.OpenProcess.assert_called_once_with(0x00100000, False, 1234)
                kernel32.WaitForSingleObject.assert_called_once_with(0x123456789, 0)
                kernel32.CloseHandle.assert_called_once_with(0x123456789)
                # HANDLE must be pointer-sized on 64-bit Windows.
                self.assertIs(kernel32.OpenProcess.restype, wintypes.HANDLE)
                self.assertEqual(kernel32.WaitForSingleObject.argtypes, [wintypes.HANDLE, wintypes.DWORD])
                self.assertEqual(kernel32.CloseHandle.argtypes, [wintypes.HANDLE])

    def test_windows_missing_and_access_denied_pids_do_not_crash(self):
        for error, expected in ((87, False), (5, True)):
            with self.subTest(error=error), self.windows_probe(handle=None, error=error) as probe:
                module, kernel32, _ = probe
                self.assertEqual(module.is_process_running(1234), expected)
                kernel32.WaitForSingleObject.assert_not_called()
                kernel32.CloseHandle.assert_not_called()

    def test_windows_unexpected_open_error_is_preserved(self):
        with self.windows_probe(handle=None, error=8) as (module, kernel32, _):
            with self.assertRaises(OSError) as raised:
                module.is_process_running(1234)
            self.assertEqual(raised.exception.errno, 8)
            kernel32.CloseHandle.assert_not_called()

    def test_windows_wait_failure_still_closes_handle(self):
        with self.windows_probe(wait_result=0xFFFFFFFF, error=6) as (module, kernel32, _):
            with self.assertRaises(OSError) as raised:
                module.is_process_running(1234)
            self.assertEqual(raised.exception.errno, 6)
            kernel32.CloseHandle.assert_called_once_with(0x123456789)

    def test_invalid_windows_pids_never_reach_the_os(self):
        with self.windows_probe() as (module, kernel32, loader):
            for pid in (0, -1, -1234, 0x100000000, 0x100000000 + os.getpid()):
                with self.subTest(pid=pid):
                    self.assertFalse(module.is_process_running(pid))
            loader.assert_not_called()
            kernel32.OpenProcess.assert_not_called()

    def test_posix_probe_keeps_existing_permission_and_lookup_behavior(self):
        module = load_cli_module()
        fake_os = mock.Mock(wraps=os)
        fake_os.name = "posix"
        fake_os.kill = mock.Mock(return_value=None)
        with mock.patch.object(module, "os", fake_os):
            for error, expected in ((None, True), (ProcessLookupError(), False), (PermissionError(), True)):
                with self.subTest(error=error):
                    fake_os.kill.reset_mock()
                    fake_os.kill.side_effect = error
                    self.assertEqual(module.is_process_running(1234), expected)
                    fake_os.kill.assert_called_once_with(1234, 0)
            fake_os.kill.reset_mock()
            for pid in (0, -1):
                self.assertFalse(module.is_process_running(pid))
            fake_os.kill.assert_not_called()

    def test_job_status_uses_worker_pid_and_preserves_terminal_and_queued_states(self):
        with self.windows_probe() as (module, _, _):
            self.assertEqual(module.job_status({"worker_pid": 1234, "pid": 0, "state": "running"}), "running")
            self.assertEqual(module.job_status({"pid": 1234}), "running")
        with self.windows_probe(handle=None, error=87) as (module, _, _):
            for state in ("finished", "failed", "stopped"):
                self.assertEqual(module.job_status({"worker_pid": 1234, "state": state}), state)
            self.assertEqual(
                module.job_status({"worker_pid": 1234, "state": "running", "turns": [{"status": "queued"}]}),
                "queued",
            )

    def test_windows_start_time_uses_a_read_only_handle(self):
        def fill_times(_handle, created, *_others):
            created._obj.dwHighDateTime, created._obj.dwLowDateTime = 2, 7
            return 1

        with self.windows_probe() as (module, kernel32, _):
            kernel32.GetProcessTimes.side_effect = fill_times
            self.assertEqual(module.process_start_time(1234), str((2 << 32) + 7))
            kernel32.OpenProcess.assert_called_once_with(0x1000, False, 1234)
            kernel32.CloseHandle.assert_called_once_with(0x123456789)
            kernel32.GetProcessTimes.side_effect = None
            kernel32.GetProcessTimes.return_value = 0
            self.assertIsNone(module.process_start_time(1234))
        with self.windows_probe(handle=None, error=5) as (module, kernel32, _):
            self.assertIsNone(module.process_start_time(1234))
            kernel32.GetProcessTimes.assert_not_called()

    def test_posix_start_time_reads_proc_on_linux_and_ps_elsewhere(self):
        module = load_cli_module()
        fake_os = mock.Mock(wraps=os)
        fake_os.name = "posix"
        fake_os.environ = {"TZ": "America/New_York"}
        # The command name may contain spaces and parentheses.
        stat = "1234 (odd) name (x) S " + " ".join(str(field) for field in range(4, 53))
        with mock.patch.object(module, "os", fake_os):
            with mock.patch.object(module.sys, "platform", "linux"), mock.patch.object(module, "Path") as path:
                path.return_value.read_text.return_value = stat
                self.assertEqual(module.process_start_time(1234), "22")
                path.assert_called_once_with("/proc/1234/stat")
                path.return_value.read_text.side_effect = FileNotFoundError()
                self.assertIsNone(module.process_start_time(1234))
            with mock.patch.object(module.sys, "platform", "darwin"), mock.patch.object(module.subprocess, "run") as run:
                run.return_value.stdout = "Thu Dec 24  3:05:06 2026    \n"
                self.assertEqual(module.process_start_time(1234), "Thu Dec 24 3:05:06 2026")
                self.assertEqual(run.call_args.args[0], ["ps", "-o", "lstart=", "-p", "1234"])
                self.assertEqual(run.call_args.kwargs["env"], {"LC_ALL": "C", "TZ": "UTC"})
                run.return_value.stdout = ""
                self.assertIsNone(module.process_start_time(1234))
                run.side_effect = FileNotFoundError()
                self.assertIsNone(module.process_start_time(1234))

    def test_windows_record_write_waits_for_a_reader_to_close_the_file(self):
        module = load_cli_module()
        fake_os = mock.Mock(wraps=os)
        fake_os.replace.side_effect = [PermissionError(), PermissionError(), None]
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(module, "os", fake_os), \
                mock.patch.object(module.time, "sleep"):
            fake_os.name = "nt"
            module.atomic_write_json(Path(temp) / "job.json", {})
            self.assertEqual(fake_os.replace.call_count, 3)
            fake_os.name = "posix"
            fake_os.replace.side_effect = PermissionError()
            with self.assertRaises(PermissionError):
                module.atomic_write_json(Path(temp) / "job.json", {})

    @unittest.skipUnless(os.name == "nt", "Exercises real Windows process handles")
    def test_real_windows_process_exiting_with_259_is_not_reported_alive(self):
        module = load_cli_module()
        # GetExitCodeProcess alone would confuse exit code 259 with STILL_ACTIVE.
        with subprocess.Popen([sys.executable, "-c", "import sys; sys.exit(259)"]) as process:
            self.assertEqual(process.wait(timeout=10), 259)
            self.assertFalse(module.is_process_running(process.pid))
        self.assertFalse(module.is_process_running(0xFFFFFFFF))

    def test_jobs_and_wait_inspect_a_real_detached_worker_without_stopping_it(self):
        module = load_cli_module()
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {"SECOND_OPINION_HOME": temp}):
            root = Path(temp)
            ready = root / "ready"
            release = root / "release"
            # A bounded, credential-free harness keeps the actual worker alive.
            harness = (
                "from pathlib import Path\nimport sys, time\n"
                "ready, release = map(Path, sys.argv[1:])\n"
                "ready.touch()\ndeadline = time.monotonic() + 20\n"
                "while not release.exists() and time.monotonic() < deadline:\n"
                "    time.sleep(0.05)\n"
                "print('BACKGROUND_OK')\n"
            )
            job_id, pid = module.create_background_job(
                module.AGENTS["codex"], "consult",
                [sys.executable, "-c", harness, str(ready), str(release)],
                root, "Test live worker status",
            )
            worker = next(process for process in module.DETACHED_PROCESSES if process.pid == pid)
            waiter = None
            try:
                deadline = time.monotonic() + 10
                while not ready.exists() and worker.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(ready.exists(), "Worker did not start its harness")
                for args in (("jobs",), ("jobs", "--json"), ("jobs", "--running", "--json")):
                    result = subprocess.run(
                        [sys.executable, str(CLI), *args], text=True,
                        capture_output=True, timeout=10, check=False,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    if "--json" in args:
                        jobs = json.loads(result.stdout)["jobs"]
                        self.assertEqual(len(jobs), 1)
                        self.assertEqual(jobs[0]["status"], "running")
                        self.assertEqual(jobs[0]["worker_pid"], pid)
                    else:
                        self.assertIn(job_id, result.stdout)
                        self.assertIn("running", result.stdout)
                    self.assertIsNone(worker.poll(), "Status query stopped the worker")
                waiter = subprocess.Popen(
                    [sys.executable, str(CLI), "wait", job_id, "--interval", "0.05"],
                    text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                # Give wait a chance to probe the still-running worker.
                time.sleep(0.25)
                self.assertIsNone(waiter.poll())
                self.assertIsNone(worker.poll())
                release.touch()
                stdout, stderr = waiter.communicate(timeout=10)
                self.assertEqual(waiter.returncode, 0, stderr)
                self.assertIn("BACKGROUND_OK", stdout)
                self.assertEqual(worker.wait(timeout=10), 0)
                job = module.read_job(job_id)
                self.assertEqual(module.job_status(job), "finished")
                self.assertIsNone(job["worker_pid"])
                self.assertFalse(module.is_process_running(pid))
            finally:
                release.touch()
                if waiter is not None:
                    if waiter.poll() is None:
                        waiter.kill()
                    waiter.communicate(timeout=10)
                try:
                    worker.wait(timeout=25)
                except subprocess.TimeoutExpired:
                    worker.kill()
                    worker.wait(timeout=10)
                module.reap_detached_processes()


class JobOutcomeTests(unittest.TestCase):
    def setUp(self):
        self.module = load_cli_module()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        home = mock.patch.dict(os.environ, {"SECOND_OPINION_HOME": temp.name})
        home.start()
        self.addCleanup(home.stop)
        # Holding the finished process keeps its PID from being reused on Windows.
        self.exited = subprocess.Popen([sys.executable, "-c", ""])
        self.exited.wait(timeout=10)

    def save_job(self, job_id="job", **fields):
        meta_path, log_path = self.module.job_paths(job_id)
        job = {
            "id": job_id, "agent": "codex", "agent_name": "Codex", "mode": "consult", "cwd": str(self.root),
            "log_path": str(log_path), "task": "test", "state": "running", "worker_pid": self.exited.pid,
            "turns": [{"id": "1", "status": "running"}], **fields,
        }
        self.module.atomic_write_json(meta_path, job)
        log_path.write_text("LOG\n", encoding="utf-8")
        return job

    def wait(self, job_id="job"):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.module.cmd_wait(argparse.Namespace(job_id=job_id, interval=0.01))
        return code, out.getvalue(), err.getvalue()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(CLI), *args], text=True, capture_output=True, timeout=20, check=False,
        )

    def test_wait_succeeds_only_for_a_finished_job(self):
        for state, expected in (("finished", 0), ("failed", 1), ("stopped", 1), ("running", 1)):
            with self.subTest(state=state):
                self.save_job(state=state, worker_pid=self.exited.pid if state == "running" else None)
                code, out, err = self.wait()
                self.assertEqual(code, expected)
                self.assertIn("LOG", out)
                shown = "crashed" if state == "running" else state
                self.assertEqual(err, "" if expected == 0 else f"Job {shown}: job\n")

    def test_dead_worker_is_shown_as_crashed_everywhere(self):
        self.save_job(team_id="team-1", role="tests", worker_index=1, worker_count=2)
        self.save_job("done", state="finished", worker_pid=None, team_id="team-1", role="docs", worker_index=2, worker_count=2)
        jobs = json.loads(self.run_cli("jobs", "--json").stdout)["jobs"]
        self.assertEqual({job["id"]: job["status"] for job in jobs}, {"job": "crashed", "done": "finished"})
        self.assertIn("job  crashed", self.run_cli("jobs").stdout)
        self.assertEqual(json.loads(self.run_cli("jobs", "--running", "--json").stdout)["jobs"], [])
        code, out, _ = self.wait("team-1")
        self.assertEqual(code, 1)
        self.assertIn("tests · Codex · crashed", out)
        self.module.set_job_archived("job", True)
        self.assertEqual({job["id"]: job["status"] for job in self.module.list_jobs()}["job"], "crashed")

    def test_healthy_job_is_never_shown_as_crashed(self):
        status = self.module.job_status
        # Read while the turn ran, checked after the worker saved its result and exited.
        stale = self.save_job()
        self.save_job(state="finished", worker_pid=None, turns=[{"id": "1", "status": "finished"}])
        self.assertEqual(status(stale), "finished")
        # Relaunched: the new worker has not replaced the old PID yet.
        self.assertEqual(status(self.save_job(state="launching")), "running")
        self.assertEqual(status(self.save_job(state="launching", worker_pid=None)), "running")
        # Between turns, and a message waiting for the next worker.
        me, started = os.getpid(), self.module.process_start_time(os.getpid())
        self.assertIsNotNone(started)
        between = {"worker_pid": me, "worker_started": started, "turns": [{"status": "finished"}, {"status": "queued"}]}
        self.assertEqual(status(self.save_job(state="queued", **between)), "running")
        self.assertEqual(status(self.save_job(turns=[{"status": "finished"}, {"status": "queued"}])), "queued")
        # A spare worker found nothing to run and left "running" behind.
        for last in ("finished", "failed"):
            self.assertEqual(status(self.save_job(worker_pid=None, turns=[{"status": last}])), last)

    def test_jobs_saved_by_older_versions_still_load(self):
        status = self.module.job_status
        self.assertEqual(status({"pid": self.exited.pid}), "finished")
        self.assertEqual(status({"pid": self.exited.pid, "state": "failed"}), "failed")
        self.assertEqual(status({"pid": self.exited.pid, "state": "running"}), "crashed")
        self.assertEqual(status({"pid": os.getpid(), "state": "running"}), "running")

    def test_reused_pid_does_not_keep_a_job_running(self):
        reused = {"worker_pid": os.getpid(), "worker_started": "another process"}
        self.assertEqual(self.module.job_status(self.save_job(**reused)), "crashed")
        self.assertEqual(self.module.job_status(self.save_job(state="stopped", **reused)), "stopped")

    def test_stop_signals_only_the_worker_it_launched(self):
        other = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"], **self.module.process_group_options()
        )
        try:
            for identity in ({}, {"worker_started": None}, {"worker_started": "another process"}):
                with self.subTest(identity=identity):
                    self.save_job(worker_pid=other.pid, **identity)
                    self.assertEqual(self.module.stop_job("job")["state"], "stopped")
                    with self.assertRaises(subprocess.TimeoutExpired):
                        other.wait(timeout=0.5)
            self.save_job(worker_pid=other.pid, worker_started=self.module.process_start_time(other.pid))
            self.module.stop_job("job")
            self.assertNotEqual(other.wait(timeout=10), 0)
            self.assertEqual(self.module.job_status(self.module.read_job("job")), "stopped")
        finally:
            if other.poll() is None:
                other.kill()
                other.wait(timeout=10)

    def test_second_worker_leaves_a_live_worker_in_charge(self):
        started = self.module.process_start_time(os.getpid())
        turns = [{"id": "1", "status": "running"}, {"id": "2", "status": "queued", "command": [sys.executable, "-c", ""]}]
        self.save_job(state="launching", worker_pid=os.getpid(), worker_started=started, turns=turns)
        self.assertEqual(self.run_cli("_run-job", "job").returncode, 0)
        job = self.module.read_job("job")
        self.assertEqual((job["worker_pid"], job["worker_started"], job["state"]), (os.getpid(), started, "running"))
        self.assertEqual(job["turns"], turns)

    def test_worker_killed_mid_turn_is_reported_and_can_be_retried(self):
        # The harness kills the worker that runs it, as a crash or the OOM killer would.
        harness = (
            "import json, os, signal, sys\n"
            "os.kill(json.load(open(sys.argv[1], encoding='utf-8'))['worker_pid'], signal.SIGTERM)\n"
        )
        command = [sys.executable, "-c", harness, str(self.module.job_paths("job")[0])]
        self.save_job(state="queued", worker_pid=None, turns=[{"id": "1", "status": "queued", "command": command}])
        # Here `wait` launches the worker, so it must also notice that its own child died.
        result = self.run_cli("wait", "job", "--interval", "0.05")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Job crashed: job", result.stderr)
        with mock.patch.object(self.module, "command_for_agent", return_value=[sys.executable, "-c", "print('RETRIED')"]):
            self.module.retry_job("job")
        code, out, _ = self.wait()
        for process in self.module.DETACHED_PROCESSES:
            process.wait(timeout=10)
        self.assertEqual(code, 0)
        self.assertIn("RETRIED", out)
        job = self.module.read_job("job")
        self.assertEqual([turn["status"] for turn in job["turns"]], ["crashed", "finished"])
        self.assertIsNone(job["worker_started"])

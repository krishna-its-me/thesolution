from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import uvicorn

from backend import main
from backend.analyzer import AnalysisError, Git, inspect, source_metrics
from backend.train import COLUMNS, snapshots


def commit(path, subject, date, author):
    env = dict(os.environ, GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date,
               GIT_AUTHOR_NAME=author, GIT_AUTHOR_EMAIL=f"{author}@example.com")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.com",
                    "commit", "-qm", subject], cwd=path, env=env, check=True)


@contextmanager
def fixture():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)
        subprocess.run(["git", "init", "-q", "--template="], cwd=path, check=True)
        module = path / "hotspot.py"
        module.write_text("import os, re\n\ndef f(x):\n    if x and x > 2:\n        return x\n    return 0\n", encoding="utf-8")
        (path / "README.md").write_text("fixture", encoding="utf-8")
        commit(path, "add module", "2025-01-01T12:00:00Z", "First")
        module.write_text(module.read_text().replace("return 0", "return 1"), encoding="utf-8")
        commit(path, "fix fallback", "2025-01-02T12:00:00Z", "Second")
        hotspots = ["def hot(value):"]
        for index in range(175):
            hotspots.extend([f"    if value == {index}:", f"        return {index}"])
        (path / "stress.py").write_text("\n".join(hotspots) + "\n", encoding="utf-8")
        commit(path, "add branching module", "2025-01-03T12:00:00Z", "Second")
        yield path


class Demo(unittest.TestCase):
    def test_metrics_and_historical_labels(self):
        with fixture() as path:
            report = inspect(Git(path))
            by_path = {item["path"]: item for item in report["files"]}
            actual = by_path["hotspot.py"]["metrics"]
            expected = dict(loc=5, complexity=4, functions=1, classes=0, imports=2,
                            commits=2, added=7, deleted=1, contributors=2, bugfixes=1)
            self.assertEqual({key: actual[key] for key in expected}, expected)
            self.assertEqual(report["files"][0]["category"], "High")
            self.assertEqual(report["skipped"], [{"path": "README.md", "reason": "Unsupported language"}])
            self.assertEqual(report["window"]["commits"], 3)
            rows = snapshots(path, days=1, stride=1, max_snapshots=5)
            self.assertEqual(rows[0]["features"][COLUMNS.index("commits")], 1)
            self.assertEqual(rows[0]["features"][COLUMNS.index("bugfixes")], 0)
            self.assertEqual(rows[0]["label"], 2)
        self.assertIsNone(source_metrics(b"def broken(:\n")["complexity"])

    def test_full_http_flow(self):
        with fixture() as path, tempfile.TemporaryDirectory() as storage:
            def local_analysis(url, name):
                if name.endswith("/missing"):
                    raise AnalysisError("Could not retrieve the public repository.")
                revision = "HEAD"
                if name.endswith("/empty"):
                    with tempfile.TemporaryDirectory() as directory:
                        subprocess.run(["git", "init", "-q", "--template="], cwd=directory, check=True)
                        (Path(directory) / "README.md").write_text("only markdown", encoding="utf-8")
                        commit(directory, "initial", "2025-01-01T12:00:00Z", "First")
                        return inspect(Git(directory), revision, name, url)
                return inspect(Git(path), revision, name, url)

            with patch.object(main, "analyze", local_analysis), patch.object(main, "DATABASE", Path(storage) / "test.sqlite3"):
                with socket.socket() as listener:
                    listener.bind(("127.0.0.1", 0))
                    origin = f"http://127.0.0.1:{listener.getsockname()[1]}/api/runs"
                    server = uvicorn.Server(uvicorn.Config(main.app, log_level="error"))
                    worker = threading.Thread(target=server.run, kwargs={"sockets":[listener]}, daemon=True)
                    worker.start()

                    def request(route="", method="GET", data=None):
                        body = json.dumps(data).encode() if data is not None else None
                        with urlopen(Request(origin + route, data=body, method=method,
                                             headers={"Content-Type": "application/json"}), timeout=5) as response:
                            return response.read() if route.endswith(".pdf") else json.load(response)

                    def submit(name):
                        run_id = request("", "POST", {"url": f"https://github.com/fixture/{name}"})["id"]
                        route = "/" + run_id
                        for _ in range(200):
                            run = request(route)
                            if run["status"] != "running":
                                return route, run
                            time.sleep(.05)
                        self.fail("Analysis did not finish")

                    try:
                        for _ in range(100):
                            if server.started:
                                break
                            time.sleep(.05)
                        self.assertTrue(server.started)
                        with self.assertRaises(HTTPError) as invalid:
                            request("", "POST", {"url": "https://example.com/owner/repo"})
                        self.assertEqual(invalid.exception.code, 422)
                        route, run = submit("demo")
                        self.assertEqual(run["status"], "complete")
                        hotspots = [item for item in run["result"]["files"] if item["category"] == "High"]
                        self.assertEqual(len(hotspots), 1)
                        self.assertIn("Cyclomatic complexity", [item["label"] for item in hotspots[0]["drivers"]])
                        request(route + "/importance", "PATCH", {"path": hotspots[0]["path"], "importance": "High"})
                        self.assertEqual(request(route)["result"]["files"][0]["importance"], "High")
                        self.assertEqual(request()[0]["id"], run["id"])
                        pdf = request(route + "/report.pdf")
                        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
                        self.assertIn(b"Business importance: High", pdf)
                        self.assertEqual(submit("missing")[1]["status"], "failed")
                        empty = submit("empty")[1]
                        self.assertEqual(empty["status"], "failed")
                        self.assertEqual(empty["result"]["files"], [])
                        self.assertEqual(len(empty["result"]["skipped"]), 1)
                    finally:
                        server.should_exit = True
                        worker.join(8)


if __name__ == "__main__":
    unittest.main()


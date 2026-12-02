import ast
from collections import Counter, defaultdict
from datetime import datetime, timezone
import io
import keyword
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
import tokenize

URL = re.compile(r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9_.-]{1,100})/?")
HISTORY = 150
MAX_REPO = 75 * 1024 * 1024
MAX_FILE = 256 * 1024
MAX_FILES = 500
MAX_OUTPUT = 16 * 1024 * 1024
BUGFIX = re.compile(r"\b(?:fix(?:es|ed)?|bug(?:fix)?|regression|hotfix)\b", re.I)
FEATURES = {
    "complexity": ("Cyclomatic complexity", 45, 27, "Extract branches into smaller functions and add tests around decision paths."),
    "loc": ("Source lines", 550, 14, "Split the module along responsibility boundaries."),
    "duplication": ("Repeated token windows (%)", 35, 12, "Review repeated logic and extract shared helpers where behavior matches."),
    "imports": ("Imported names", 25, 7, "Review direct imports and isolate tightly coupled responsibilities."),
    "commits": ("Commit frequency", 16, 14, "Review recent changes and add regression coverage around frequently edited code."),
    "churn": ("Lines added and deleted", 900, 12, "Review high-churn sections before restructuring the file."),
    "bugfixes": ("Estimated bug-fix commits", 5, 10, "Inspect suspected bug-fix commits and add targeted regression tests."),
    "contributors": ("Contributors", 6, 4, "Document module ownership and record its key design decisions."),
}


class AnalysisError(Exception):
    pass


def canonical_url(value):
    match = URL.fullmatch(value.strip())
    if not match:
        raise ValueError("Enter a public repository URL like https://github.com/owner/repo.")
    owner, repo = match.groups()
    repo = repo.removesuffix(".git")
    if repo in {"", ".", ".."}:
        raise ValueError("Enter a valid GitHub repository name.")
    return f"https://github.com/{owner}/{repo}", f"{owner}/{repo}"


class Git:
    def __init__(self, path, seconds=105):
        self.path = Path(path).resolve()
        self.deadline = time.monotonic() + seconds

    def run(self, *args, cloning=False):
        # Strip inherited Git configuration, credentials, repository overrides and tracing.
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
        command = ["git", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
                   "-c", "http.followRedirects=false", "-c", "http.lowSpeedLimit=1024",
                   "-c", "http.lowSpeedTime=15", "-c", "core.hooksPath=" + os.devnull,
                   "-c", "credential.helper=", *args]
        with subprocess.Popen(command, cwd=self.path, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
            output = bytearray()
            def collect():
                while chunk := process.stdout.read(65536):
                    output.extend(chunk)
                    if len(output) > MAX_OUTPUT:
                        process.kill()
                        return

            reader = threading.Thread(target=collect)
            reader.start()
            try:
                while True:
                    remaining = self.deadline - time.monotonic()
                    if remaining <= 0:
                        raise AnalysisError("Repository analysis timed out.")
                    try:
                        process.wait(timeout=min(0.3, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        if cloning and sum(p.stat().st_size for p in self.path.rglob("*") if p.is_file()) > MAX_REPO:
                            raise AnalysisError("Repository exceeds the download size limit.")
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
                reader.join()
            if len(output) > MAX_OUTPUT:
                raise AnalysisError("Repository data exceeds the processing limit.")
            if process.returncode:
                raise AnalysisError("Could not retrieve the public repository." if cloning
                                    else "Could not read repository data.")
            return bytes(output)


def source_metrics(raw):
    encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
    source = raw.decode(encoding)
    loc = sum(bool(line.strip()) and not line.lstrip().startswith("#") for line in source.splitlines())
    metrics = dict(loc=loc, bytes=len(raw), complexity=None, functions=None,
                   classes=None, imports=None, duplication=None)
    tokens = []
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type in (tokenize.NAME, tokenize.NUMBER, tokenize.STRING, tokenize.OP):
                tokens.append("identifier" if token.type == tokenize.NAME and not keyword.iskeyword(token.string)
                              else "literal" if token.type in (tokenize.NUMBER, tokenize.STRING) else token.string)
        windows = list(zip(*(tokens[offset:] for offset in range(12))))
        repeated = Counter(windows)
        metrics["duplication"] = round(100 * sum(n for n in repeated.values() if n > 1) / max(1, len(windows)), 1)
    except (tokenize.TokenError, SyntaxError):
        pass
    try:
        nodes = list(ast.walk(ast.parse(source)))
    except (SyntaxError, ValueError, RecursionError):
        return metrics
    metrics["functions"] = sum(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) for node in nodes)
    metrics["classes"] = sum(isinstance(node, ast.ClassDef) for node in nodes)
    metrics["imports"] = sum(len(node.names) for node in nodes if isinstance(node, (ast.Import, ast.ImportFrom)))
    metrics["complexity"] = (1 + metrics["functions"]
        + sum(isinstance(node, (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler,
                                ast.Match, ast.comprehension, ast.Assert)) for node in nodes)
        + sum(len(node.values) - 1 for node in nodes if isinstance(node, ast.BoolOp))
        + sum(len(node.ifs) for node in nodes if isinstance(node, ast.comprehension))
        + sum(max(0, len(node.cases) - 1) for node in nodes if isinstance(node, ast.Match)))
    return metrics


def risk(metrics):
    available = [item for item in FEATURES.items() if metrics.get(item[0]) is not None]
    weight = sum(spec[2] for _, spec in available)
    drivers = []
    for key, (label, cap, points, advice) in available:
        value = metrics[key]
        contribution = min(value / cap, 1) * points * 100 / weight
        if contribution:
            drivers.append(dict(label=label, value=value, points=round(contribution, 1), advice=advice))
    score = round(sum(min(metrics[key] / spec[1], 1) * spec[2] for key, spec in available) * 100 / weight, 1)
    category = "Critical" if score >= 75 else "High" if score >= 50 else "Medium" if score >= 25 else "Low"
    return score, category, sorted(drivers, key=lambda item: -item["points"])


def history(git, revision, paths, limit=HISTORY):
    # First-parent diffs give one consistent lineage and count merged changes once.
    log = git.run("log", "-z", "--first-parent", "-n", str(limit), "--format=%H%x00%P%x00%aE%x00%cI%x00%s", revision)
    fields = log.decode("utf-8", "replace").split("\0")[:-1]
    records = [fields[index:index+5] for index in range(0, len(fields), 5)]
    changes = defaultdict(lambda: dict(commits=0, added=0, deleted=0, bugfixes=0, authors=set()))
    for sha, parent_ids, author, _, subject in records if paths else ():
        # Git suppresses diffs at a shallow boundary unless the original parent is available.
        parents = parent_ids.split()
        if parents:
            diff = git.run("diff", "--numstat", "-z", "--no-renames", "--no-ext-diff", "--no-textconv",
                           parents[0], sha, "--")
        else:
            header = git.run("cat-file", "-p", sha).split(b"\n\n", 1)[0]
            if any(line.startswith(b"parent ") for line in header.splitlines()):
                continue
            diff = git.run("diff-tree", "--root", "--no-commit-id", "-r", "--numstat", "-z", sha)
        for entry in diff.split(b"\0"):
            if not entry:
                continue
            added, deleted, path = entry.split(b"\t", 2)
            if path not in paths:
                continue
            item = changes[path]
            item["commits"] += 1
            item["bugfixes"] += bool(BUGFIX.search(subject))
            item["authors"].add(author.casefold())
            if added.isdigit() and item["added"] is not None:
                item["added"] += int(added)
                item["deleted"] += int(deleted)
            elif not added.isdigit():
                item["added"] = item["deleted"] = None
    window = dict(commits=len(records), newest=records[0][3] if records else None,
                  oldest=records[-1][3] if records else None, limit=limit)
    return changes, window


def inspect(git, revision="HEAD", name="Fixture", url=None):
    sha = git.run("rev-parse", revision).decode().strip()
    tree = git.run("ls-tree", "-lr", "-z", sha)
    candidates, skipped = {}, []
    for entry in tree.split(b"\0"):
        if not entry:
            continue
        fields, path = entry.split(b"\t", 1)
        mode, _, blob, size = fields.split()
        display = path.decode("utf-8", "backslashreplace")
        if mode not in {b"100644", b"100755"}:
            reason = "Not a regular file"
        elif not path.lower().endswith(b".py"):
            reason = "Unsupported language"
        elif int(size) > MAX_FILE:
            reason = "Exceeds 256 KiB file limit"
        elif len(candidates) >= MAX_FILES:
            reason = "Exceeds 500 Python file limit"
        else:
            candidates[path] = blob
            continue
        skipped.append(dict(path=display, reason=reason))
    changes, window = history(git, sha, candidates)
    files = []
    for path, blob in candidates.items():
        display = path.decode("utf-8", "backslashreplace")
        try:
            metrics = source_metrics(git.run("cat-file", "blob", blob.decode()))
        except (UnicodeError, LookupError, SyntaxError):
            skipped.append(dict(path=display, reason="Unreadable Python source encoding"))
            continue
        git_metrics = changes[path]
        metrics.update({key: value for key, value in git_metrics.items() if key != "authors"})
        metrics["contributors"] = len(git_metrics["authors"])
        metrics["churn"] = metrics["added"] + metrics["deleted"] if metrics["added"] is not None else None
        score, category, drivers = risk(metrics)
        files.append(dict(path=display, language="Python", metrics=metrics, score=score,
                          category=category, drivers=drivers, importance=None))
    files.sort(key=lambda item: (-item["score"], item["path"]))
    return dict(sha=sha, name=name, url=url, window=window, files=files, skipped=skipped,
                date=datetime.now(timezone.utc).isoformat(), method="Heuristic v1",
                overall=round(sum(file["score"] for file in files) / len(files), 1) if files else None)


def analyze(url, name):
    with tempfile.TemporaryDirectory(prefix="refactai-") as directory:
        git = Git(directory)
        git.run("clone", "--bare", "--template=", "--single-branch", "--no-tags", "--depth", str(HISTORY + 1),
                "--", url + ".git", "repo", cloning=True)
        repo = Path(directory) / "repo"
        if sum(path.stat().st_size for path in repo.rglob("*") if path.is_file()) > MAX_REPO:
            raise AnalysisError("Repository exceeds the download size limit.")
        git.path = repo
        return inspect(git, name=name, url=url)


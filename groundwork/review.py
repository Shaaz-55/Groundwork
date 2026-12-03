import ast
import hashlib
import html
import json
import re
from pathlib import PurePosixPath
from urllib.parse import quote

from .checks import inspect


class Incomplete(Exception):
    """A review dependency failed or the input exceeded the supported scope."""


def index_patch(file):
    """Validate hunk lengths and totals while indexing both sides of the change."""
    patch = file.get("patch")
    if not patch:
        if file.get("status") == "renamed" and file["additions"] == file["deletions"] == 0:
            return []
        raise Incomplete("A changed file has no textual patch.")
    old = new = 0
    remaining = [0, 0]
    changes = []
    for row in patch.split("\n"):
        if row.startswith("@@"):
            match = re.fullmatch(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@.*", row)
            if not match or any(remaining):
                raise Incomplete("Invalid or truncated patch hunk.")
            old, oc, new, nc = match.groups()
            old, new = int(old), int(new)
            remaining = [int(oc or 1), int(nc or 1)]
        elif row == r"\ No newline at end of file":
            continue
        elif row and row[0] in " +-":
            kind, content = row[0], row[1:]
            if kind != " ":
                changes.append(dict(side="R" if kind == "+" else "L",
                                    line=new if kind == "+" else old, quote=content))
            if kind != "+":
                remaining[0] -= 1
                old += 1
            if kind != "-":
                remaining[1] -= 1
                new += 1
            if min(remaining) < 0:
                raise Incomplete("Invalid patch line counts.")
        else:
            raise Incomplete("Unreadable patch.")
    if any(remaining) or len(changes) != file["additions"] + file["deletions"]:
        raise Incomplete("GitHub returned an incomplete patch.")
    return changes


def select_context(paths, changed, sources):
    stems = {PurePosixPath(p).stem.removeprefix("test_").removesuffix("_test") for p in changed}
    imported = set()
    for path, source in sources.items():
        if not path.endswith(".py"):
            continue
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module] + [node.module + "." + alias.name for alias in node.names]
            else:
                continue
            for module in modules:
                relative = module.replace(".", "/")
                for suffix in (relative + ".py", relative + "/__init__.py"):
                    imported.add(suffix)
                    imported.add(str(PurePosixPath(path).parent / suffix))
    matches = []
    related_names = {name for stem in stems for name in
                     (stem, "test_" + stem, stem + "_test", stem + ".test", stem + ".spec")}
    for path in paths:
        if path in changed:
            continue
        if PurePosixPath(path).stem in related_names:
            matches.append((0, path))
        elif path in imported:
            matches.append((1, path))
    return [path for _, path in sorted(matches)[:8]]


def review(files, paths, read, model):
    if len(files) > 50 or sum(len(f.get("patch") or "") for f in files) > 75000:
        raise Incomplete("The PR exceeds the review input budget.")
    anchors, patches, documents = {}, {}, {}
    changed = [f["filename"] for f in files]
    for file in files:
        path = file["filename"]
        for row in index_patch(file):
            anchors[path, row["side"], row["line"]] = row["quote"]
        patches[path] = file.get("patch", "")
        if file["status"] != "removed" and path in paths:
            documents[path] = read(path)
        elif file["status"] != "removed":
            raise Incomplete("A changed file is unavailable in the head snapshot.")
    for path in select_context(paths, changed, documents):
        documents[path] = read(path)
    if sum(map(len, documents.values())) > 110000:
        raise Incomplete("Repository context exceeds the review input budget.")
    checks = inspect(documents)
    evidence = dict(patches=patches, head_sources=documents, checks=checks)
    candidates = model("propose", evidence)
    valid = []
    for item in candidates:
        if (item["quote"].strip() and anchors.get((item["file"], item["side"], item["line"])) == item["quote"]
                and item["behavior"].strip() and item["reason"].strip()):
            valid.append(item)
    findings = []
    if valid:
        decisions = model("verify", dict(evidence=evidence, candidates=valid))
        for idx in dict.fromkeys(decisions):
            if type(idx) != int or not 0 <= idx < len(valid):
                raise Incomplete("The verifier returned an invalid candidate index.")
            if valid[idx] not in findings:
                findings.append(valid[idx])
    if any(not c["passed"] for c in checks) and not findings:
        failed = next(c for c in checks if not c["passed"])
        raise Incomplete("A targeted check failed and no finding was verified. "
                         + "<pre>" + safe(json.dumps(failed, ensure_ascii=False)) + "</pre>")
    return dict(findings=findings, checks=checks, context=list(documents),
                proposed=len(candidates), anchored=len(valid))


def safe(value):
    # Render untrusted text inside HTML code/pre elements and suppress mentions.
    return html.escape(str(value)).replace("@", "&#64;").replace("\n", "&#10;").replace("\r", "&#13;")


def render(report, repo, number, sha):
    out = [f"## Groundwork PR review · <code>{safe(sha[:12])}</code>"]
    if not report["findings"]:
        out.append("No evidence-backed defect found in the reviewed changes.")
    for f in report["findings"]:
        path = f["file"]
        anchor = hashlib.sha256(path.encode()).hexdigest()
        url = f"https://github.com/{repo}/pull/{number}/files#diff-{anchor}{f['side']}{f['line']}"
        if f["side"] == "R":
            url = f"https://github.com/{repo}/blob/{sha}/{quote(path, safe='/')}#L{f['line']}"
        out.extend([f'**{f["severity"].capitalize()}** · <a href="{html.escape(url)}"><code>{safe(path)} · {f["side"]}{f["line"]}</code></a>',
                    f'<pre>{safe(f["quote"])}</pre>', f'<p>{safe(f["behavior"])}</p>',
                    f'<p>Evidence: {safe(f["reason"])}</p>'])
    checks = report["checks"]
    out.append(f'{len(report["context"])} source/context files inspected · {len(checks)} targeted checks · '
               f'{sum(not c["passed"] for c in checks)} failed.')
    for c in checks:
        if not c["passed"]:
            out.append("<pre>" + safe(json.dumps(c, ensure_ascii=False)) + "</pre>")
    return "\n\n".join(out)

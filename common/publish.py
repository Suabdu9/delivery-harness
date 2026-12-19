"""Publish a product repository to GitHub under the harness's own token
(GITHUB_TOKEN, GITHUB_OWNER in secrets/github.env; never committed).

For one local product repo (repos/<product_id>):
  1. create the GitHub repository if it does not exist (private: this sandbox's
     proxy allows nothing else; the owner switches it to public);
  2. open, in order, every issue in issues/NNNN-*.md that GitHub does not have
     yet, so GitHub issue #N is the local issue #N each commit message names;
  3. push the branch.
Each publish is written to the ledger with the commit it pushed.

Called by products/generic/app.py after every build commit, and by
tools/publish_all.py for products built before publishing existed.
"""
import base64
import json
import os
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

from common import ledger

API = "https://api.github.com"


def _token():
    return os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_OWNER")


def _api(method, path, body=None):
    token, _ = _token()
    req = urllib.request.Request(API + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token}",
                                          "Accept": "application/vnd.github+json",
                                          "X-GitHub-Api-Version": "2022-11-28",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def enabled():
    token, owner = _token()
    return bool(token and owner)


def repo_url(name):
    _, owner = _token()
    return f"https://github.com/{owner}/{name}"


def publish(repo_dir, name, description=""):
    """Returns {"repo_url", "commit", "issues_opened", "pushed"}."""
    token, owner = _token()
    repo_dir = Path(repo_dir)
    out = {"repo_url": repo_url(name), "commit": None, "issues_opened": 0, "pushed": False}
    status, _ = _api("GET", f"/repos/{owner}/{name}")
    if status != 200:
        # This sandbox's network proxy lets a session create only private repos;
        # the owner switches visibility on GitHub.
        status, body = _api("POST", "/user/repos", {"name": name, "private": True, "has_issues": True,
                                                     "description": description[:300]})
        if status not in (200, 201):
            raise RuntimeError(f"could not create {owner}/{name}: {status} {str(body)[:200]}")
        out["created"] = "private"
    # issues, in local order, so GitHub numbers match the local numbers
    status, existing = _api("GET", f"/repos/{owner}/{name}/issues?state=all&per_page=100")
    if status != 200 or not isinstance(existing, list):
        raise RuntimeError(f"cannot list issues of {owner}/{name}: {status} {str(existing)[:200]}")
    have = {i["number"] for i in existing if "pull_request" not in i}
    for f in sorted((repo_dir / "issues").glob("*.md")) if (repo_dir / "issues").exists() else []:
        n = int(f.name.split("-", 1)[0])
        if n in have:
            continue
        text = f.read_text()
        title = text.splitlines()[0].lstrip("# ").strip() or f.stem
        body = "\n".join(text.splitlines()[1:]).strip() + "\n\n_Opened by delivery-harness from " \
                                                          f"`issues/{f.name}` in this repository._"
        status, made = _api("POST", f"/repos/{owner}/{name}/issues", {"title": title[:250], "body": body[:60000]})
        if status in (200, 201):
            out["issues_opened"] += 1
            if made.get("number") != n:
                ledger.record(name, "publish", outcome="issue_number_mismatch",
                              notes=f"local #{n} became GitHub #{made.get('number')}")
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_dir, capture_output=True, text=True).stdout.strip()
    auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    push = subprocess.run(["git", "-c", f"http.extraheader=Authorization: Basic {auth}", "push", "-q",
                           f"https://github.com/{owner}/{name}.git", "HEAD:main"],
                          cwd=repo_dir, capture_output=True, text=True, timeout=300)
    out["commit"], out["pushed"] = sha, push.returncode == 0
    ledger.record(name, "publish", commit=sha, outcome="ok" if out["pushed"] else "failed",
                  notes=f"{out['repo_url']}; {out['issues_opened']} issues opened; "
                        + (push.stderr.strip().splitlines() or [""])[-1][:200])
    return out

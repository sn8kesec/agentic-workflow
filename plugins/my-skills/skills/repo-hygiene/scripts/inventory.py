#!/usr/bin/env python3
"""Read-only hygiene inventory for GitHub repos and their local clones.

Usage: inventory.py [--stale-days N] OWNER/REPO[=LOCAL_PATH] ...

Prints JSON: per repo, remote branches with their tip SHA, PR state/head SHA and
ahead/behind, all open PRs with age, mergeability and checks, and local branches,
worktrees, stashes and dirty files. Branches are flagged stale at 14 days.
Open PRs are stale if they conflict, have failed checks or are idle for more
than 7 days (14 for drafts). --stale-days overrides the age cutoffs. Makes no changes.

Anything it couldn't read is null and listed under "errors"; never treat an
inventory with errors as clean, and don't base cleanup on it.
"""
import argparse, json, os, re, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

LEGACY_INSTRUCTION_NAMES = {"CLAUDE.md", "CLAUDE.local.md", "GEMINI.md", "GROK.md"}
AGENTS_MD_MAX_BYTES = 24000
SLUG = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]{1,100}")
COMMAND_TIMEOUT = 30
STALE_BRANCH_DAYS = 14
STALE_PR_DAYS = 7
STALE_DRAFT_DAYS = 14
GIT_CONTEXT = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG", "GIT_CEILING_DIRECTORIES",
)

QUERY = """
query($owner:String!, $name:String!, $after:String, $prAfter:String, $default:String!) {
  repository(owner:$owner, name:$name) {
    defaultBranchRef { name }
    agentsMd: object(expression:"HEAD:AGENTS.md") { ... on Blob { byteSize } }
    claudeMd: object(expression:"HEAD:CLAUDE.md") { ... on Blob { byteSize } }
    dotClaudeMd: object(expression:"HEAD:.claude/CLAUDE.md") { ... on Blob { byteSize } }
    claudeLocalMd: object(expression:"HEAD:CLAUDE.local.md") { ... on Blob { byteSize } }
    geminiMd: object(expression:"HEAD:GEMINI.md") { ... on Blob { byteSize } }
    grokMd: object(expression:"HEAD:GROK.md") { ... on Blob { byteSize } }
    refs(refPrefix:"refs/heads/", first:100, after:$after) {
      pageInfo { hasNextPage endCursor }
      nodes {
        name
        target { oid ... on Commit { committedDate } }
        compare(headRef:$default) { aheadBy behindBy }
        associatedPullRequests(first:5, orderBy:{field:UPDATED_AT, direction:DESC}) {
          nodes { number state isDraft headRefOid mergedAt }
        }
      }
    }
    pullRequests(states:OPEN, first:50, after:$prAfter) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number title isDraft headRefName headRefOid updatedAt createdAt mergeable
        author { login }
        commits(last:1) { nodes { commit { statusCheckRollup { state } } } }
      }
    }
  }
}"""


def run(*cmd, cwd=None):
    env = None
    if cmd[0] == "git":
        env = {key: value for key, value in os.environ.items()
               if key not in GIT_CONTEXT and not key.startswith("GIT_CONFIG_")}
        env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=COMMAND_TIMEOUT, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def days_since(ts):
    if not ts:
        return None
    t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return (datetime.now(timezone.utc) - t).total_seconds() / 86400


def display_days(days):
    return round(days, 1) if days is not None else None


def remote(owner, name, stale_days=None):
    branch_days = STALE_BRANCH_DAYS if stale_days is None else stale_days
    branches, prs, after, pr_after, refs_done, prs_done = [], [], None, None, False, False
    default = run("gh", "repo", "view", "--json", "defaultBranchRef",
                  "-q", ".defaultBranchRef.name", "--", f"{owner}/{name}")
    if not default:
        return {"error": "repo lookup failed (network or auth)"}
    while True:
        args = ["gh", "api", "graphql", "-f", f"query={QUERY}",
                "-f", f"owner={owner}", "-f", f"name={name}", "-f", f"default={default}"]
        if after:
            args += ["-F", f"after={after}"]
        if pr_after:
            args += ["-F", f"prAfter={pr_after}"]
        out = run(*args)
        if out is None:
            return {"error": "graphql query failed (network or auth)"}
        try:
            repo = json.loads(out)["data"]["repository"]
        except (ValueError, KeyError, TypeError):
            return {"error": "graphql query returned no repository data"}
        if not isinstance(repo, dict):
            return {"error": "graphql query returned no repository data"}
        if not prs_done:
            prs += repo["pullRequests"]["nodes"]
            pp = repo["pullRequests"]["pageInfo"]
            prs_done, pr_after = not pp["hasNextPage"], pp["endCursor"]
        for n in ([] if refs_done else repo["refs"]["nodes"]):
            if n["name"] == default:
                continue
            cmp = n.get("compare") or {}
            age = days_since((n["target"] or {}).get("committedDate"))
            # Ref.compare uses this branch as base: aheadBy = commits on default not on the branch.
            branches.append({
                "name": n["name"], "tip": (n["target"] or {}).get("oid"),
                "age_days": display_days(age), "stale": None if age is None else age >= branch_days,
                "ahead": cmp.get("behindBy"), "behind": cmp.get("aheadBy"),
                "prs": [{"number": p["number"], "state": p["state"], "draft": p["isDraft"],
                         "head": p["headRefOid"], "merged_at": p["mergedAt"]}
                        for p in n["associatedPullRequests"]["nodes"]],
            })
        if not refs_done:
            page = repo["refs"]["pageInfo"]
            refs_done, after = not page["hasNextPage"], page["endCursor"]
        if refs_done and prs_done:
            break
    open_prs = []
    for p in prs:
        rollup = (p["commits"]["nodes"][0]["commit"]["statusCheckRollup"] or {}) if p["commits"]["nodes"] else {}
        idle = days_since(p["updatedAt"])
        checks = rollup.get("state")
        pr_days = stale_days if stale_days is not None else (STALE_DRAFT_DAYS if p["isDraft"] else STALE_PR_DAYS)
        stale = None if idle is None else idle > pr_days
        if p["mergeable"] == "CONFLICTING" or checks == "FAILURE":
            stale = True
        open_prs.append({
            "number": p["number"], "title": p["title"], "draft": p["isDraft"],
            "head": p["headRefName"], "head_sha": p["headRefOid"], "author": (p["author"] or {}).get("login"),
            "idle_days": display_days(idle), "stale": stale,
            "age_days": display_days(days_since(p["createdAt"])),
            "mergeable": p["mergeable"], "checks": checks,
        })
    legacy_docs = [rel for key, rel in (
        ("claudeMd", "CLAUDE.md"), ("dotClaudeMd", ".claude/CLAUDE.md"),
        ("claudeLocalMd", "CLAUDE.local.md"), ("geminiMd", "GEMINI.md"), ("grokMd", "GROK.md"),
    ) if isinstance(repo.get(key), dict)]
    agents_blob = repo.get("agentsMd") if isinstance(repo.get("agentsMd"), dict) else None
    result = {"default": default, "branches": branches, "open_prs": open_prs}
    if legacy_docs or agents_blob is not None:
        result["instruction_files"] = {
            "agents_md_bytes": agents_blob.get("byteSize") if agents_blob else None,
            "legacy": legacy_docs,
        }
    return result


def local(path, default, slug=None, stale_days=STALE_BRANCH_DAYS):
    """Local clone state. An unreadable or mismatched clone includes an explicit error."""
    if path is None:
        return None
    if not path:
        return {"errors": ["empty clone path"]}
    path = str(Path(path).expanduser())
    root = run("git", "-C", path, "rev-parse", "--show-toplevel")
    if not root:
        return {"errors": [f"couldn't open clone at {path}"]}
    path = root
    if slug:
        origin = run("git", "-C", path, "remote", "get-url", "origin")
        match = re.fullmatch(r"(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)([^/]+/[^/]+?)(?:\.git)?/?",
                             origin or "", re.I)
        if not match or match[1].lower() != slug.lower():
            return {"errors": [f"origin for {path} isn't github.com/{slug}"]}
    errors = []

    def g(*args, what):
        out = run("git", "-C", path, *args)
        if out is None:
            errors.append(f"couldn't read {what}")
        return out

    refs = g("for-each-ref",
             "--format=%(refname:short)\t%(objectname)\t%(upstream:short)\t%(upstream:track)\t%(committerdate:iso-strict)",
             "refs/heads", what="local branches")
    merged_out = g("branch", "--format=%(refname:short)", "--merged", f"origin/{default}",
                   what=f"branches merged into origin/{default}")
    merged = set((merged_out or "").split())
    branches = None
    if refs is not None:
        branches = []
        for line in refs.splitlines():
            b, sha, up, track, date = (line.split("\t") + [""] * 5)[:5]
            age = days_since(date)
            branches.append({"name": b, "tip": sha, "upstream": up or None, "track": track or None,
                             "merged_into_origin_default": (b in merged) if merged_out is not None else None,
                             "age_days": display_days(age), "stale": None if age is None else age >= stale_days})
    wt_out = g("worktree", "list", "--porcelain", what="worktrees")
    wts = None
    if wt_out is not None:
        wts = []
        for block in wt_out.split("\n\n"):
            f = dict((l.split(" ", 1) + [""])[:2] for l in block.splitlines() if l)
            if "worktree" in f:
                wts.append({"path": f["worktree"], "branch": f.get("branch", "").replace("refs/heads/", "") or None,
                            "prunable": "prunable" in f})
    status = g("status", "--porcelain", what="git status")
    stashes = g("stash", "list", what="stashes")
    tracked = g("ls-files", what="tracked files")
    legacy_docs, untracked_local_docs, oversized_agents = None, None, None
    if tracked is not None:
        root = Path(path)
        files = tracked.splitlines()
        tracked_set = set(files)
        legacy_docs = sorted(rel for rel in files if Path(rel).name in LEGACY_INSTRUCTION_NAMES)
        untracked_local_docs = (
            ["CLAUDE.local.md"]
            if "CLAUDE.local.md" not in tracked_set
            and ((root / "CLAUDE.local.md").exists() or (root / "CLAUDE.local.md").is_symlink())
            else []
        )
        oversized_agents = []
        for rel in files:
            if Path(rel).name == "AGENTS.md":
                blob_sz = run("git", "-C", path, "cat-file", "-s", f"HEAD:{rel}")
                if blob_sz is not None and blob_sz.isdigit():
                    size = int(blob_sz)
                else:
                    try:
                        size = (root / rel).stat().st_size
                    except OSError:
                        continue
                if size > AGENTS_MD_MAX_BYTES:
                    oversized_agents.append({"path": rel, "bytes": size})
    return {
        "current": g("branch", "--show-current", what="current branch"),
        "dirty_files": None if status is None else len(status.splitlines()),
        "stashes": None if stashes is None else stashes.splitlines(),
        "legacy_instruction_files": legacy_docs,
        "untracked_local_instruction_files": untracked_local_docs,
        "oversized_agents_md": oversized_agents,
        "branches": branches, "worktrees": wts, "errors": errors,
    }


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stale-days", type=int, help="override the default age cutoffs")
    parser.add_argument("repos", nargs="+", metavar="OWNER/REPO[=LOCAL_PATH]")
    args = parser.parse_args(argv)
    if args.stale_days is not None and args.stale_days < 0:
        parser.error("--stale-days must be nonnegative")
    specs = [spec.partition("=") for spec in args.repos]
    for slug, _, _ in specs:
        if not SLUG.fullmatch(slug) or slug.split("/")[1] in (".", ".."):
            parser.error(f"invalid GitHub owner/repo: {slug!r}")
    branch_days = STALE_BRANCH_DAYS if args.stale_days is None else args.stale_days
    report = {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "stale_days": branch_days, "repos": {}}
    for slug, sep, path in specs:
        owner, name = slug.split("/")
        r = remote(owner, name, args.stale_days)
        r["local"] = local(path if sep else None, r.get("default") or "main", slug, branch_days)
        report["repos"][slug] = r
    json.dump(report, sys.stdout, indent=1)


if __name__ == "__main__":
    main(sys.argv[1:])

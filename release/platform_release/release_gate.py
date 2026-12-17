"""The release gate: the committed release, checked on the workstation before anything is pushed.

- The test suites that can see a shipping repository (its own, and every suite whose PYTHONPATH
  includes it) are named, to run once in the deployment's CI, which its push waits on.
- Every public shipping repository is scanned by the deployment's own scan (committed credentials,
  internal names in its release diff).
- The deployment's settings check runs once.
- Every version declaration agrees with its record (`versions.check`).

Each repository's HEAD is read before and after; a HEAD that moved during the gate fails it. What the
suites are, what a scan looks for and how settings resolve are the deployment's: `gate_step` takes
them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from . import gitrepo, versions
from .platform_manifest import Manifest, Repo


class GateError(RuntimeError):
    pass


def suites_for(shipping: Iterable[str], suites: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Every suite in `suites` (name to {"cmd", "pythonpath", "reads"}) that imports from a shipping
    repository path, its own included, and every suite that reads the whole workspace
    (`"reads": "workspace"`) whenever anything ships."""
    shipping = set(shipping)
    out = []
    for name, spec in suites.items():
        if not spec.get("cmd"):
            continue
        if spec.get("reads") == "workspace" and shipping:
            out.append(name)
            continue
        roots = {name} | {p.split("/src")[0].rstrip("/") for p in spec["pythonpath"]}
        if any(r == s or r.startswith(s + "/") or s.startswith(r + "/") for r in roots for s in shipping):
            out.append(name)
    return out


def gate_step(st, manifest: Manifest, workspace: Path, *,
              suites: Mapping[str, Mapping[str, Any]],
              scan: Callable[[Repo, Path, dict], list[str]],
              settings_failures: Callable[[], list[str]],
              out: Callable[[str], None] = print) -> list[str]:
    """Run the gate on the release state `st` (`done`, `repos`, `steps`, `save`, `mark`); returns the
    failures (empty: the release may be pushed). `scan(repo, root, record)` returns the findings in a
    public shipping repository; `settings_failures()` the deployment's settings that do not resolve."""
    if not st.done("commit"):
        raise GateError("the release is not committed; run `commit` first")
    shipping = {name: rec for name, rec in st.repos.items() if rec.get("stage")}
    paths = {manifest.repo(n).path for n in shipping}
    heads = {n: gitrepo.head(manifest.repo(n).root(workspace)) for n in shipping}
    failures: list[str] = []
    results: dict[str, dict] = {}

    # The suites run once, in the CI's clean clone of the candidates, which the push waits on;
    # running them here as well would measure the same commits twice.
    measured_in_ci = suites_for(paths, suites)
    results["ci_suites"] = {"ok": True, "suites": measured_in_ci}
    out(f"tests: the CI measures {len(measured_in_ci)} suite(s) at push: " + ", ".join(measured_in_ci))

    for name in shipping:
        repo = manifest.repo(name)
        root = repo.root(workspace)
        if repo.public:
            found = scan(repo, root, shipping[name])
            results[f"public:{name}"] = {"ok": not found, "findings": found}
            failures += [f"{name}: {f}" for f in found]
        try:
            problems = versions.check(repo, root)
        except versions.VersionError as e:
            problems = [str(e)]
        failures += problems

    failures += settings_failures()

    for name, before in heads.items():
        if gitrepo.head(manifest.repo(name).root(workspace)) != before:
            failures.append(f"{name}: HEAD moved while the gate ran")

    st.steps["gate"] = {"results": results, "failures": failures, "heads": heads}
    if failures:
        st.save()
    else:
        st.mark("gate", results=results, failures=[], heads=heads)
    return failures

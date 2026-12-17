"""A deployment's platform manifest, loaded and checked: its repositories, its services and the
workspace they are fetched from.

Everything a release touches is named there. Loading refuses a manifest that is incomplete or
contradicts itself, so no step downstream ever has to guess: an unknown version source, a deploy
naming a service that is not declared, or a service depending on one that does not exist is an
error here, not a skipped step later. Where the manifest file lives and where the workspace is are
the deployment's: `load` takes the path, `Repo.root` the workspace.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import deployment

VERSION_SOURCES = ("pyproject", "package.json", "none")
VISIBILITIES = ("public", "private")
PUBLISH_KINDS = ("pypi", "npm", "ghcr")
SERVICE_KINDS = ("caddy", "systemd", "static", "static+container", "container")


class ManifestError(ValueError):
    """The manifest cannot be acted on as written."""


@dataclass(frozen=True)
class Repo:
    name: str
    path: str
    visibility: str
    version: str
    also_declares: tuple[str, ...] = ()
    publish: str | None = None
    deploys: tuple[str, ...] = ()
    generated: tuple[str, ...] = ()
    remotes: tuple[str, ...] | None = None

    def root(self, workspace: Path) -> Path:
        return workspace / self.path

    @property
    def public(self) -> bool:
        return self.visibility == "public"

    @property
    def version_file(self) -> str | None:
        """The file holding the version of record, relative to the repo root; None if unversioned."""
        if self.version == "pyproject":
            return "pyproject.toml"
        if self.version == "package.json":
            return "package.json"
        if self.version.startswith("attr:"):
            return self.version.split(":", 1)[1]
        return None


@dataclass(frozen=True)
class Service:
    name: str
    kind: str
    depends: tuple[str, ...] = ()
    unit: str | None = None
    env: str | None = None
    user: str | None = None
    port: int | None = None
    root: str | None = None
    container: str | None = None
    source: str | None = None             # static: the build directory, relative to its repo
    container_source: str | None = None   # container: the image's build context, same
    health: str | None = None             # systemd: a loopback path that answers 200 only when the
                                          # service reaches its own state, not a bare liveness probe
    package: str | None = None            # systemd: what the slot's venv installs (a pip requirement)
    exec: str | None = None               # systemd: the venv command; `{port}` is filled per slot
    replaces: str | None = None           # systemd: an older unit this one takes over from
    probes: tuple[str, ...] = ()          # systemd: loopback paths whose status the RC must match
    public: str | None = None             # static: the public URL that serves `root`
    box_files: tuple[str, ...] = ()       # static: files only the box holds, carried into each slot
    config_file: str | None = None        # static: rendered from this service's settings into each slot
    container_port: int | None = None     # container: the loopback port it publishes
    volume: str | None = None             # container: its named data volume (never recreated)
    network: str | None = None            # container: its docker network
    identity: str | None = None           # systemd: the name it signs service JWTs as (`identities`)
    #: systemd: further identities the service's process holds and signs as: personas that sign
    #: their delegation exchange as themselves and receive sealed secrets. A pair absent
    #: everywhere is generated (`identities`): a new persona identity is not a change of trust.
    personas: tuple[str, ...] = ()
    #: systemd: data migrations, modules run in the new slot against the service's data (`migrations`).
    migrations: tuple[str, ...] = ()
    #: systemd: their reverses, run with the release's own code before a rollback switches it back
    #: (`migrations`); `rc` proves each round trip on its copy of the data.
    rollback_migrations: tuple[str, ...] = ()
    #: systemd: the service's own keys folder and data folders, its user's alone, mode 0700, and
    #: hidden from every other unit (`isolation`, `units`).
    keys_dir: str | None = None
    data_dirs: tuple[str, ...] = ()
    #: systemd: platform files placed into its own keys folder from the platform's keys folder when
    #: missing, refused when different (an authority manifest, an instance id). No service's keys
    #: come from another service's folder.
    keys_place: tuple[str, ...] = ()
    #: systemd: private keys an earlier release left in another folder, removed from
    #: there once its own copy is byte-identical; never read as its source.
    stale_keys_in: str | None = None
    stale_keys: tuple[str, ...] = ()
    #: Fernet keys the service makes for itself in its own keys folder when missing, never copied
    #: from another service.
    keys_generate: tuple[str, ...] = ()
    #: caddy: edge files whose LIVE copy keeps serving until the final edge, because the service
    #: behind them switches later than the edge does (a web app's site keeps the running release's
    #: relays until the app itself switches).
    edge_keep_live: tuple[str, ...] = ()
    #: systemd: once switched, the release cannot be rolled back past this service: its start
    #: migrates data the release before cannot read, and no `rollback_migrations` undo that. A
    #: rollback after its switch is refused up front, and the release is repaired forward.
    forward_only: bool = False
    #: systemd: the unix socket production listens on instead of a loopback port, made by systemd
    #: (`<unit>.socket`) and owned by the service with `socket_group` (Caddy's), mode 0660, so only
    #: that group reaches it. The release candidate keeps its own loopback port.
    socket: str | None = None
    socket_group: str | None = None


@dataclass(frozen=True)
class Manifest:
    shared_base: str
    github_org: str
    remotes: tuple[str, ...]
    branch: str
    repos: tuple[Repo, ...]
    services: dict[str, Service] = field(default_factory=dict)
    #: Folders a service used before isolation and no service owns now: root-only
    #: from the first isolating release, hidden from every unit, and scrubbed after cutover.
    retired_dirs: tuple[str, ...] = ()

    def repo(self, name: str) -> Repo:
        for r in self.repos:
            if r.name == name:
                return r
        raise ManifestError(f"no repository named {name!r} in the manifest")

    def holding(self, names) -> "Manifest":
        """This manifest without the repositories in `names`: a held repository is left out of the
        release untouched, its changes neither staged, committed, pushed nor deployed. Another
        session's unfinished work in one repository then does not stop, or ride along with, a release
        of the others. The deployment's `record_repo` holds the release record, so it cannot be held."""
        names = set(names)
        if not names:
            return self
        unknown = sorted(names - {r.name for r in self.repos})
        if unknown:
            raise ManifestError("--hold names no repository in the manifest: " + ", ".join(unknown))
        record = deployment.current().record_repo
        if record and record in names:
            raise ManifestError(f"{record} holds the release record and cannot be held")
        return replace(self, repos=tuple(r for r in self.repos if r.name not in names))

    def promotion_order(self) -> list[str]:
        """Services ordered so each comes after everything it depends on (stable by declaration)."""
        order: list[str] = []
        placing: set[str] = set()

        def place(name: str) -> None:
            if name in order:
                return
            if name in placing:
                raise ManifestError(f"service dependency cycle through {name!r}")
            placing.add(name)
            for dep in self.services[name].depends:
                place(dep)
            placing.discard(name)
            order.append(name)

        for name in self.services:
            place(name)
        return order

    def repos_deploying(self, service: str) -> list[Repo]:
        return [r for r in self.repos if service in r.deploys]


def _check_version(value: str, repo: str) -> None:
    if value in VERSION_SOURCES:
        return
    if value.startswith("attr:") and value.split(":", 1)[1]:
        return
    raise ManifestError(f"{repo}: version {value!r} is not one of {VERSION_SOURCES} or attr:<file>")


def _check_publish(value: str | None, repo: str) -> None:
    if value is None:
        return
    kind, _, target = value.partition(":")
    if kind not in PUBLISH_KINDS or not target:
        raise ManifestError(f"{repo}: publish {value!r} is not <{'|'.join(PUBLISH_KINDS)}>:<name>")


def load(path: Path) -> Manifest:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ManifestError(f"no manifest at {path}") from None

    ws = raw.get("workspace") or {}
    for key in ("shared_base", "github_org", "remotes", "branch"):
        if key not in ws:
            raise ManifestError(f"[workspace] is missing {key!r}")

    services: dict[str, Service] = {}
    for name, s in (raw.get("services") or {}).items():
        kind = s.get("kind")
        if kind not in SERVICE_KINDS:
            raise ManifestError(f"service {name!r}: kind {kind!r} is not one of {SERVICE_KINDS}")
        if kind == "container":
            # A container alone: no static half, so no `root` or `source` for a release to switch.
            for key in ("container", "container_source"):
                if key not in s:
                    raise ManifestError(f"service {name!r} ({kind}) is missing {key!r}")
            for key in ("root", "source"):
                if key in s:
                    raise ManifestError(f"service {name!r} ({kind}) declares {key!r}: a container "
                                        "service has no static half")
        if kind == "systemd":
            for key in ("unit", "env", "user", "port", "keys_dir", "data_dirs"):
                if key not in s:
                    raise ManifestError(f"service {name!r} ({kind}) is missing {key!r}")
            for key in ("keys_from", "keys_move", "keys_copy"):
                if key in s:
                    raise ManifestError(f"service {name!r} declares {key!r}: no service's keys come "
                                        "from another service's folder (keys_place takes them from "
                                        "the platform's)")
            if str(s["user"]) in ("root", "0") or not str(s["user"]).strip():
                raise ManifestError(f"service {name!r} runs as root; every service runs as its own "
                                    "unprivileged user")
        services[name] = Service(
            name=name, kind=kind, depends=tuple(s.get("depends", ())), unit=s.get("unit"),
            env=s.get("env"), user=s.get("user"), port=s.get("port"), root=s.get("root"),
            container=s.get("container"), source=s.get("source"),
            container_source=s.get("container_source"), health=s.get("health"),
            package=s.get("package"), exec=s.get("exec"), replaces=s.get("replaces"),
            probes=tuple(s.get("probes", ())), public=s.get("public"),
            box_files=tuple(s.get("box_files", ())), config_file=s.get("config_file"),
            container_port=s.get("container_port"),
            volume=s.get("volume"), network=s.get("network"), identity=s.get("identity"),
            personas=tuple(s.get("personas", ())),
            migrations=tuple(s.get("migrations", ())),
            rollback_migrations=tuple(s.get("rollback_migrations", ())),
            keys_dir=s.get("keys_dir"), data_dirs=tuple(s.get("data_dirs", ())),
            keys_place=tuple(s.get("keys_place", ())),
            socket=s.get("socket"), socket_group=s.get("socket_group"),
            stale_keys_in=s.get("stale_keys_in"), stale_keys=tuple(s.get("stale_keys", ())),
            keys_generate=tuple(s.get("keys_generate", ())),
            edge_keep_live=tuple(s.get("edge_keep_live", ())),
            forward_only=bool(s.get("forward_only", False)),
        )
    users = [svc.user for svc in services.values() if svc.kind == "systemd"]
    if len(users) != len(set(users)):
        raise ManifestError("two services share a user; each runs as its own")
    for svc in services.values():
        for dep in svc.depends:
            if dep not in services:
                raise ManifestError(f"service {svc.name!r} depends on undeclared {dep!r}")

    repos: list[Repo] = []
    seen: set[str] = set()
    for r in raw.get("repo") or []:
        for key in ("name", "path", "visibility", "version"):
            if key not in r:
                raise ManifestError(f"a [[repo]] entry is missing {key!r}: {r}")
        name = r["name"]
        if name in seen:
            raise ManifestError(f"repository {name!r} is declared twice")
        seen.add(name)
        if r["visibility"] not in VISIBILITIES:
            raise ManifestError(f"{name}: visibility {r['visibility']!r} is not one of {VISIBILITIES}")
        _check_version(r["version"], name)
        _check_publish(r.get("publish"), name)
        for svc in r.get("deploys", ()):
            if svc not in services:
                raise ManifestError(f"{name}: deploys undeclared service {svc!r}")
        repos.append(Repo(
            name=name, path=r["path"], visibility=r["visibility"], version=r["version"],
            also_declares=tuple(r.get("also_declares", ())), publish=r.get("publish"),
            deploys=tuple(r.get("deploys", ())), generated=tuple(r.get("generated", ())),
            remotes=tuple(r["remotes"]) if "remotes" in r else None,
        ))
    if not repos:
        raise ManifestError("the manifest declares no repositories")

    retired = tuple(str(d).rstrip("/") for d in (raw.get("isolation") or {}).get("retired_dirs", ()))
    for d in retired:
        if not d.startswith("/") or any(d == f or d.startswith(f + "/") or f.startswith(d + "/")
                                        for s in services.values() if s.kind == "systemd"
                                        for f in [s.keys_dir, *s.data_dirs] if f):
            raise ManifestError(f"retired folder {d!r} is not absolute, or a service still uses it")
    manifest = Manifest(
        shared_base=ws["shared_base"], github_org=ws["github_org"],
        remotes=tuple(ws["remotes"]), branch=ws["branch"], repos=tuple(repos), services=services,
        retired_dirs=retired,
    )
    manifest.promotion_order()  # refuses a cycle at load time
    return manifest

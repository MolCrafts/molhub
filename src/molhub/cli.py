"""``molhub`` command line.

The verbs deliberately match the Python API and the planned TypeScript client:
``search`` / ``info`` / ``fetch`` mean the same thing everywhere, so moving
between the three does not mean relearning the vocabulary.

Profiled entries, models and plugins are inspected from registry metadata alone.
For core-only datasets, ``info`` is **content first** (``hf-facade-04-streaming-prepare`` ac-006):
what a record carries and which splits exist, sourced from
:attr:`~molhub.loader.builder.DatasetBuilder.info` — the same answer the Python
API gives, rather than a second rendering of the manifest. Roles, filenames,
sizes, digests and locators are transport, and transport moved behind
``--files``. Neither view prints an example record: producing one would cost the
bytes of a whole artifact — tens of GiB to several TiB — to show one molecule,
and ``info`` staying free is worth more. It *is* free for every dataset whose
splits a published derivation states; for the few whose class owns its splits
the count is the dataset's own ``len``, which costs what reading it costs — that
price is :class:`~molhub.loader.builder.DatasetBuilder`'s, stated in its
docstring, and this verb inherits it rather than inventing a second, cheaper
answer.

**That asymmetry is said out loud, before it is spent** (reachability wave,
ruling 7). A docstring is not where a reader finds out that describing a dataset
downloaded a benchmark: ``--help`` says a description can download, and the byte
total reaches **stderr** before anything is fetched — stderr, so a piped report
is unchanged by the warning. The notice itself is now the *library's*
(:class:`~molhub.loader.mapstyle.DownloadNotice`, printed by
:attr:`~molhub.loader.builder.DatasetBuilder.info`), not this module's: a
notebook and a training script call the same describing path and never see a CLI
warning, and two layers stating one sentence is one notice printed twice at the
terminal — which is how a warning becomes noise, and noise is how the real one
gets skipped. ``--home`` joins it for parity with ``cache status`` /
``cache verify``: the split derivation ``info`` reads lives under the cache root,
and ``--home`` writes ``config.home_dir`` and injects that path so a second
cache root does not need an environment variable.

**Byte counts are rendered by the library's own type.**
``download 31041658614 B`` is a number a reader counts digits on; the same line
now leads with :class:`~molhub.loader.info.ByteSize`'s ``28.9 GiB`` and keeps the
raw count in parentheses, because a script greps the number and a human reads the
unit. It is the type :meth:`~molhub.loader.info.DatasetInfo.__str__` prints, not
a second formatter that agrees with it today — the same promotion
``default_ledger_path`` and ``DEFAULT_BUDGET_BYTES`` already had. The stderr
notice renders through the very same type, one layer down, so the number a
reader weighs before the download and the number the report prints after it are
one spelling of one fact.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, Optional

import typer
from typer.core import TyperGroup

from molhub.comparison import FamilyMismatch
from molhub.config import config
from molhub.conveyor import DEFAULT_BUDGET_BYTES, ConveyorError, default_ledger_path
from molhub.coordinate import InvalidCoordinate
from molhub.loader import AmbiguousRevision, SplitTableUnavailable
from molhub.loader.builder import DatasetBuilder
from molhub.loader.info import ByteSize, DatasetInfo
from molhub.loader.naming import DatasetName
from molhub.manifest import InvalidManifest
from molhub.molhub import Molhub
from molhub.project import ProjectError, ProjectFile, ProjectLocker, ProjectManifest
from molhub.project.citation import ProjectCitation
from molhub.project.sync import SyncPlan
from molhub.registry import UnknownArtifact
from molhub.snapshot_errors import SnapshotError
from molhub.sources import BlobStore, Digest, Fetcher, SourceError


class _Commands(TyperGroup):
    """Normalize lifecycle failures at the CLI boundary."""

    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except (
            SnapshotError,
            UnknownArtifact,
            InvalidManifest,
            InvalidCoordinate,
            AmbiguousRevision,
        ) as exc:
            if isinstance(exc, (SnapshotError, UnknownArtifact)):
                typer.echo(str(exc), err=True)
            else:
                code = (
                    "invalid_manifest" if isinstance(exc, InvalidManifest) else "invalid_coordinate"
                )
                typer.echo(f"{code}: {exc}", err=True)
            raise typer.Exit(1) from exc


app = typer.Typer(
    cls=_Commands,
    name="molhub",
    help="Fetch molecular datasets, models, and plugins by coordinate.",
    no_args_is_help=True,
    add_completion=True,
)
cache_app = typer.Typer(name="cache", help="Inspect the local cache, keyed by coordinate and role.")
app.add_typer(cache_app)

_RegistryOption = Annotated[
    Optional[str],
    typer.Option("--registry", help="YAML directory, JSON path or explicit aggregate URL."),
]
_HomeOption = Annotated[
    Optional[Path],
    typer.Option("--home", help="Cache root. Defaults to the process home."),
]

# The conveyor's two tiers, spelled here because the CLI is where a user's
# `--home` becomes a path. Neither tier is under `files/`, which stays the
# cross-client layout the TypeScript client reads. The bookkeeping file and the
# rolling budget are *not* spelled here any more: `molhub.conveyor` states both,
# because a streaming walk writes the same file and two defaults would
# desynchronize the claims `cache coverage` replays.
_RAW_SUBDIR = "conveyor/raw"
_BLOCKS_SUBDIR = "conveyor/blocks"


@app.command()
def init() -> None:
    """Create molhub.toml in this directory without downloading artifacts."""
    try:
        ProjectFile().init()
    except ProjectError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


@app.command()
def add(
    ctx: typer.Context,
    coordinate: str,
    offline: _Offline = False,
    role: Annotated[
        Optional[list[str]],
        typer.Option("--role", help="Repeat for each role. Defaults to all current roles."),
    ] = None,
    registry: _RegistryOption = None,
) -> None:
    """Add a pinned coordinate to molhub.toml without fetching files."""
    _edit_project(coordinate, registry, offline=offline or ctx.obj, roles=role or None)


@app.command()
def remove(
    ctx: typer.Context, coordinate: str, offline: _Offline = False, registry: _RegistryOption = None
) -> None:
    """Remove one pinned coordinate from molhub.toml."""
    _edit_project(coordinate, registry, offline=offline or ctx.obj, remove_pin=True)


def _edit_project(
    coordinate: str,
    registry: str | None,
    *,
    offline: bool = False,
    roles: list[str] | None = None,
    remove_pin: bool = False,
) -> None:
    project = ProjectFile()
    try:
        original = project.read()
        intent = ProjectManifest.parse(original)
        edited = intent.remove(coordinate) if remove_pin else intent.add(coordinate, roles)
        hub = None

        def lookup(pin: str):
            nonlocal hub
            if hub is None:
                hub = Molhub(registry, offline=offline)
            return hub.resolve(pin).artifacts.keys()

        project.write(edited.resolve(lookup), original)
    except ProjectError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    except (SnapshotError, InvalidManifest, OSError, UnicodeError, SourceError) as error:
        typer.echo(f"project_io_error: {error}", err=True)
        raise typer.Exit(1) from error


def _apply_home(home: Path | None) -> Path | None:
    """Write ``config.home_dir`` when ``--home`` is present; leave it when omitted."""
    if home is None:
        return None
    path = Path(home).expanduser()
    config.home_dir = path
    return path


_Offline = Annotated[bool, typer.Option("--offline", help="Forbid registry and artifact requests.")]
registry_app = typer.Typer(name="registry", help="Manage the shared official registry snapshot.")
app.add_typer(registry_app)


@app.callback()
def main(ctx: typer.Context, offline: _Offline = False):
    """Resolve and fetch artifacts or explicitly update the local registry."""
    ctx.obj = offline


def _hub(
    ctx: typer.Context, registry: str | None, *, offline: bool = False, home: Path | None = None
) -> Molhub:
    """Combine global and per-command offline flags."""
    return Molhub(
        registry,
        offline=offline or ctx.obj,
        fetcher=Fetcher(blobs=BlobStore(home)) if home is not None else None,
    )


@registry_app.command("status")
def registry_status(
    ctx: typer.Context,
    check: bool = False,
    registry: _RegistryOption = None,
    home: _HomeOption = None,
    offline: _Offline = False,
):
    """Show local selection as JSON. --check queries the official current revision."""
    _apply_home(home)
    typer.echo(json.dumps(_hub(ctx, registry, offline=offline).snapshots.status(check=check)))


@registry_app.command("update")
def registry_update(
    ctx: typer.Context,
    revision: Optional[str] = None,
    registry: _RegistryOption = None,
    home: _HomeOption = None,
    offline: _Offline = False,
):
    """Update from MOLHUB_REGISTRY_ORIGIN or pin a full commit with --revision.

    The server must return identity encoding. Transient failures retry once."""
    _apply_home(home)
    typer.echo(json.dumps(_hub(ctx, registry, offline=offline).snapshots.update(revision)))


@registry_app.command("rollback")
def registry_rollback(
    ctx: typer.Context,
    revision: str,
    registry: _RegistryOption = None,
    home: _HomeOption = None,
    offline: _Offline = False,
):
    """Restore a committed revision locally, even offline."""
    _apply_home(home)
    typer.echo(json.dumps(_hub(ctx, registry, offline=offline).snapshots.rollback(revision)))


def _describe(hub: Molhub, name: str, home: Path | None) -> DatasetInfo:
    """What *name* contains, from the same authority the Python API reports.

    The argument is accepted in either spelling a user is likely to type — the
    HuggingFace one (``themol/mbis``) and the coordinate one
    (``dataset:themol/mbis@1``) — because the two verbs beside this one have
    always taken the second and the Python API takes the first.
    :class:`~molhub.loader.naming.DatasetName` reads both, the second through
    :meth:`~molhub.coordinate.Coordinate.parse`, so nothing is split here.

    What describing costs is announced on stderr before it is spent — by the
    builder itself, so a notebook calling the same path is warned too, and so
    that one command prints one notice. For a dataset whose splits nobody
    published a table for, the counts are the dataset's own ``len``, and the
    description *is* the download.

    Args:
        hub: The resolved registry.
        name: The dataset name or coordinate, as typed.
        home: Cache root the split derivation is read from; ``None`` uses
            ``config.home_dir``.

    Returns:
        The description — content only, and never a file role.

    Raises:
        typer.Exit: With code 1 when the dataset takes its splits from a
            derivation this machine has not built, has one that does not verify,
            or — for a dataset whose class owns its splits, and whose counts are
            therefore its own — cannot be read. Each of those is something the
            reader can act on, and a traceback would bury it.
    """
    try:
        builder = DatasetBuilder(
            name,
            registry=hub.registry,
            hub=hub,
            home=home,
        )
        return builder.info
    except (SplitTableUnavailable, ConveyorError, SourceError) as error:
        typer.secho(str(error), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from error


_JsonOption = Annotated[bool, typer.Option("--json", help="Emit structured JSON.")]


@app.command()
def search(
    ctx: typer.Context,
    query: Annotated[Optional[str], typer.Argument(help="Substring to look for.")] = None,
    kind: Annotated[
        Optional[str], typer.Option("--kind", help="dataset, model, or plugin.")
    ] = None,
    namespace: Annotated[
        Optional[str], typer.Option("--namespace", help="Exact namespace.")
    ] = None,
    license: Annotated[Optional[str], typer.Option("--license", help="Exact license.")] = None,
    source: Annotated[Optional[str], typer.Option("--source", help="Locator scheme.")] = None,
    format: Annotated[Optional[str], typer.Option("--format", help="Declared file format.")] = None,
    inspectable: Annotated[
        Optional[str], typer.Option("--inspectable", help="direct, derived or unsupported.")
    ] = None,
    target: Annotated[Optional[str], typer.Option("--target", help="Exact target name.")] = None,
    scope: Annotated[
        Optional[str], typer.Option("--scope", help="graph or atom (requires --target).")
    ] = None,
    versions: Annotated[str, typer.Option("--versions", help="all or head.")] = "all",
    as_json: _JsonOption = False,
    registry: _RegistryOption = None,
    offline: _Offline = False,
    home: _HomeOption = None,
) -> None:
    """List pinned artifacts matching QUERY, including profile strings. --json emits pins."""
    # Typer can consume the following option as a missing filter value.
    for name, value in ctx.params.items():
        if name not in {"query", "registry"} and isinstance(value, str) and value.startswith("--"):
            raise typer.BadParameter(f"--{name} requires a value.")
    _apply_home(home)
    hub = _hub(ctx, registry, offline=offline)
    try:
        matches = hub.search(
            kind=kind,
            query=query,
            namespace=namespace,
            license=license,
            source=source,
            format=format,
            inspectable=inspectable,
            target=target,
            scope=scope,
            versions=versions,
        )
    except ValueError as error:
        raise typer.BadParameter(str(error)) from error
    if as_json:
        typer.echo(json.dumps([m.coordinate.canonical for m in matches]))
        return
    if not matches:
        typer.secho("No artifacts matched.", fg=typer.colors.YELLOW, err=True)
        raise typer.Exit(code=1)
    width = max(len(m.coordinate.canonical) for m in matches)
    for manifest in matches:
        typer.echo(
            f"{manifest.coordinate.canonical:<{width}}  {manifest.title}"
            f"{'  ' + manifest.license if manifest.license else ''}"
        )


def _project_failure(exc: ProjectError | SnapshotError | InvalidManifest, structured: bool):
    message = str(exc)
    if structured:
        message = json.dumps({"error": exc.code}, separators=(",", ":"))
    elif isinstance(exc, InvalidManifest):
        message = f"{exc.code}: {exc}"
    typer.echo(message, err=True)


@app.command()
def cite(
    format: Annotated[str, typer.Option("--format", help="plain, bibtex or csl-json.")] = "plain",
    offline: _Offline = False,
):
    """Export citations offline from molhub.lock alone."""
    try:
        text = ProjectCitation(ProjectLocker().read()).render(format)
    except ProjectError as exc:
        _project_failure(exc, False)
        raise typer.Exit(1) from exc
    sys.stdout.buffer.write(text.encode("utf-8"))


@app.command()
def lock(
    ctx: typer.Context,
    refresh: Annotated[
        bool,
        typer.Option(
            "--refresh", help="Accept a new registry revision only if retained evidence agrees."
        ),
    ] = False,
    registry: _RegistryOption = None,
    home: _HomeOption = None,
    offline: _Offline = False,
    structured: _JsonOption = False,
):
    """Write molhub.lock from pinned intent without downloading artifacts."""
    try:
        snapshots = _hub(ctx, registry, offline=offline, home=home).snapshots
        result = ProjectLocker().lock(snapshots, refresh=refresh)
        if structured:
            typer.echo(result.to_json(), nl=False)
    except (ProjectError, SnapshotError, InvalidManifest) as exc:
        _project_failure(exc, structured)
        raise typer.Exit(1) from exc


@app.command()
def sync(
    ctx: typer.Context,
    into: Annotated[
        str | None, typer.Option("--into", help="Copy verified roles under this directory.")
    ] = None,
    home: _HomeOption = None,
    offline: _Offline = False,
    structured: _JsonOption = False,
):
    """Fetch locked roles or use only verified cache files with --offline."""
    if into == "":
        _project_failure(ProjectError("unsafe_destination"), structured)
        raise typer.Exit(1)
    _locked_roles(home, structured, offline=offline or ctx.obj, into=Path(into) if into else None)


@app.command()
def verify(home: _HomeOption = None, offline: _Offline = False, structured: _JsonOption = False):
    """Check every selected cache file offline against molhub.lock."""
    _locked_roles(home, structured, offline=True, verify_only=True)


def _locked_roles(
    home: Path | None,
    structured: bool,
    *,
    offline: bool,
    into: Path | None = None,
    verify_only: bool = False,
):
    def progress(row: dict[str, str]):
        typer.echo(f"{row['coordinate']} {row['role']} {row['state']}", err=True)

    try:
        lock = ProjectLocker().read()
        if lock is None:
            raise ProjectError("lock_missing")
        plan = SyncPlan(lock, BlobStore(home))
        rows = (
            plan.verify()
            if verify_only
            else plan.sync(offline=offline, into=into, progress=None if structured else progress)
        )
    except ProjectError as exc:
        _project_failure(exc, structured)
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(rows, ensure_ascii=False, separators=(",", ":")))
    if any(row["state"] != "verified" for row in rows):
        raise typer.Exit(1)


@app.command()
def status(
    ctx: typer.Context,
    registry: _RegistryOption = None,
    home: _HomeOption = None,
    offline: _Offline = False,
    structured: _JsonOption = False,
):
    """Report intent, locked evidence, local registry and cache state offline as JSON."""
    try:
        snapshots = _hub(ctx, registry, offline=True, home=home).snapshots
        typer.echo(
            json.dumps(
                ProjectLocker().status(snapshots, BlobStore(home)),
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
    except (ProjectError, SnapshotError, InvalidManifest) as exc:
        _project_failure(exc, structured)
        raise typer.Exit(1) from exc


def _catalog_error(
    error: InvalidCoordinate | UnknownArtifact | FamilyMismatch, structured: bool, hub: Molhub
) -> typer.Exit:
    if structured:
        message = json.dumps({"error": error.code})
    elif isinstance(error, UnknownArtifact):
        status = hub.snapshots.status()
        message = f"{error.code}: {error} source={status['source']} revision={status['revision']}"
    else:
        message = str(error)
    typer.echo(message, err=True)
    return typer.Exit(code=1)


@app.command()
def versions(
    ctx: typer.Context,
    offline: _Offline = False,
    family: Annotated[Optional[str], typer.Argument(help="Full kind:namespace/name.")] = None,
    registry: _RegistryOption = None,
    structured: _JsonOption = False,
) -> None:
    """List family heads or all pins for KIND:NAMESPACE/NAME without downloading."""
    hub = _hub(ctx, registry, offline=offline)
    catalog = hub.registry
    try:
        if family is None:
            groups = catalog.families()
            if structured:
                typer.echo(json.dumps([asdict(group) for group in groups]))
            else:
                for group in groups:
                    typer.echo(f"{group.head_coordinate}  ({group.basis})")
            return
        result = catalog.family(family)
    except (InvalidCoordinate, UnknownArtifact) as error:
        raise _catalog_error(error, structured, hub) from error
    if structured:
        typer.echo(json.dumps(asdict(result) if result else None))
    elif result is None:
        typer.echo("No versions registered.")
    else:
        for pin in result.versions:
            state = (
                f"head ({result.basis})"
                if pin.label == result.head
                else "superseded"
                if pin.superseded
                else ""
            )
            typer.echo(f"{pin.coordinate}  {state}".rstrip())


@app.command()
def compare(
    ctx: typer.Context,
    left: str,
    right: str,
    offline: _Offline = False,
    registry: _RegistryOption = None,
    structured: _JsonOption = False,
) -> None:
    """Compare two pinned coordinates in one family without downloading files."""
    hub = _hub(ctx, registry, offline=offline)
    try:
        diff = hub.registry.compare(left, right)
    except (InvalidCoordinate, UnknownArtifact, FamilyMismatch) as error:
        raise _catalog_error(error, structured, hub) from error
    if structured:
        typer.echo(json.dumps(asdict(diff)))
        return
    typer.echo(f"{diff.left} -> {diff.right}")
    for change in diff.changes:
        typer.echo(
            f"{change.operation} {' / '.join(change.path)}  "
            f"{json.dumps(change.before)} -> {json.dumps(change.after)}"
        )


@app.command()
def info(
    ctx: typer.Context,
    name: Annotated[
        str,
        typer.Argument(
            help="Dataset name (themol/mbis), optionally with @version, or a full coordinate."
        ),
    ],
    files: Annotated[
        bool,
        typer.Option("--files", help="Also list the artifact's roles, digests and locators."),
    ] = False,
    registry: _RegistryOption = None,
    offline: _Offline = False,
    home: _HomeOption = None,
) -> None:
    """Show what NAME contains — and, with --files, which files carry it.

    Models and plugins require @version. Profiles print as JSON without downloading.
    With a pinned coordinate and --files, read just the manifest.
    Describing some datasets downloads them: where no split table is published,
    the split counts are the dataset's own and reading them is the only way to
    have them. The byte total is printed to stderr before that happens.
    """
    home = _apply_home(home)
    hub = _hub(ctx, registry, offline=offline)
    described = None
    try:
        requested = DatasetName(name)
        if requested.revision is None and not requested.unversioned.startswith("dataset:"):
            raise InvalidCoordinate(f"{name} requires an explicit @version.")
        coordinate = requested.resolve(hub.registry)
        manifest = hub.registry.get(coordinate.canonical)
        if (
            manifest.profile is None
            and coordinate.kind == "dataset"
            and not hub.offline
            and not (files and requested.revision is not None)
        ):
            described = _describe(hub, name, home)
    except UnknownArtifact as exc:
        raise _catalog_error(exc, False, hub) from exc
    if described is None:
        typer.echo(coordinate.canonical)
        typer.echo(f"  title      {manifest.title}")
        for label, value in (
            ("about", manifest.description),
            ("license", manifest.license),
            ("doi", manifest.doi),
        ):
            if value:
                typer.echo(f"  {label:<10} {value}")
        for level, features in (
            ("graph", manifest.targets.graph_level),
            ("atom", manifest.targets.atom_level),
        ):
            for feature in features:
                typer.echo(f"  feature    {feature}  [{level}]")
        if manifest.profile is not None:
            profile = json.dumps(
                manifest.profile.to_mapping(),
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
            )
            typer.echo(f"  profile    {profile}")
    else:
        typer.echo(described.coordinate.canonical)
        typer.echo(f"  title      {manifest.title}")
        if described.description:
            typer.echo(f"  about      {described.description}")
        if described.license:
            typer.echo(f"  license    {described.license}")
        if described.citation:
            typer.echo(f"  doi        {described.citation}")
        typer.echo(f"  record     {described.record_type}")
        typer.echo(
            f"  download   {ByteSize(described.download_size)} ({described.download_size} B)"
        )
        for feature in described.features:
            units = f"  {feature.units}" if feature.units else ""
            typer.echo(f"  feature    {feature.name}  [{feature.level}]{units}")
        for split in described.splits:
            typer.echo(
                f"  split      {split.name}  {split.num_examples} "
                f"{_plural(split.num_examples, 'record', 'records')}"
            )
        if described.splits:
            typer.echo(f"  splits from {described.splits[0].provenance}")
    if not files:
        return
    for role, artifact in manifest.artifacts.items():
        size = f"  {artifact.size} B" if artifact.size else ""
        typer.echo(f"  [{role}] {artifact.filename}{size}")
        if artifact.digest:
            typer.echo(f"    {artifact.digest}")
        for locator in artifact.locators:
            typer.echo(f"    - {locator}")


@app.command()
def fetch(
    ctx: typer.Context,
    coordinate: Annotated[str, typer.Argument(help="Full or shorthand coordinate.")],
    into: Annotated[
        Optional[Path], typer.Option("--into", help="Also copy the files into this directory.")
    ] = None,
    registry: _RegistryOption = None,
    offline: _Offline = False,
    home: _HomeOption = None,
) -> None:
    """Download COORDINATE's files, checking any published size and digest."""
    home = _apply_home(home)
    hub = _hub(ctx, registry, offline=offline, home=home)
    manifest = hub.resolve(coordinate)
    try:
        paths = hub.fetch(manifest.coordinate)
    except SourceError as error:
        typer.secho(f"all_locators_failed: {error}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from error

    for role, path in paths.items():
        destination = path
        if into is not None:
            into.mkdir(parents=True, exist_ok=True)
            filename = manifest.artifact(role).filename
            if (
                filename in {"", ".", ".."}
                or "/" in filename
                or "\\" in filename
                or "\0" in filename
            ):
                raise SnapshotError("invalid_registry", "Unsafe filename")
            destination = into / filename
            with NamedTemporaryFile(dir=into, delete=False) as tmp:
                try:
                    with path.open("rb") as source:
                        shutil.copyfileobj(source, tmp)
                    tmp.flush()
                    os.replace(tmp.name, destination)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)
        typer.echo(f"{role}\t{destination}")


@cache_app.command("verify")
def cache_verify(
    ctx: typer.Context,
    registry: _RegistryOption = None,
    offline: _Offline = False,
    home: _HomeOption = None,
) -> None:
    """Re-check cached files against the digests their manifests name.

    Files whose manifest records no digest are counted and skipped: the
    platform published nothing to check them against.
    """
    home = _apply_home(home)
    store = BlobStore(home)
    hub = _hub(ctx, registry, offline=offline)

    checked = skipped = stale = 0
    for manifest in hub.search():
        for role, artifact in manifest.artifacts.items():
            path = store.path_for(f"{manifest.coordinate.cache_path()}/{role}")
            if not path.is_file():
                continue
            if artifact.digest is None:
                skipped += 1
                continue
            checked += 1
            actual = Digest.of_file(path, algorithm=artifact.digest.algorithm)
            if not actual.matches(artifact.digest):
                stale += 1
                typer.secho(
                    f"stale  {manifest.coordinate.canonical} [{role}]  {path}",
                    fg=typer.colors.RED,
                    err=True,
                )

    if not checked and not skipped:
        typer.echo(f"Nothing cached under {store.root}.")
        return
    typer.echo(f"{checked} checked, {stale} stale, {skipped} without a published digest.")
    if stale:
        raise typer.Exit(code=1)


@cache_app.command("status")
def cache_status(
    home: _HomeOption = None,
    budget_raw: Annotated[
        int, typer.Option("--budget-raw", help="Byte budget for the raw shard tier.")
    ] = DEFAULT_BUDGET_BYTES,
    budget_blocks: Annotated[
        int, typer.Option("--budget-blocks", help="Byte budget for the sealed block tier.")
    ] = DEFAULT_BUDGET_BYTES,
) -> None:
    """Report how much disk the cache holds, against its byte budget.

    One line per pile of cached files — entries, bytes on disk, bytes budgeted —
    then a summary. Exits 1 when a pile holds more than its byte budget allows:
    that is the bounded-residency invariant failing on disk, and a status verb
    that reported it with exit 0 would be one nothing could gate on.
    """
    # Imported here, not at module scope: `molhub search` should not pay for the
    # conveyor's numpy import.
    from molhub.conveyor import Ledger, TierStore

    home = _apply_home(home)
    root = BlobStore(home).root
    ledger = Ledger(default_ledger_path(root))
    tiers = [
        ("raw", TierStore(root, subdir=_RAW_SUBDIR, budget_bytes=budget_raw, ledger=ledger)),
        (
            "blocks",
            TierStore(root, subdir=_BLOCKS_SUBDIR, budget_bytes=budget_blocks, ledger=ledger),
        ),
    ]
    present = [(name, store) for name, store in tiers if store.directory.is_dir()]
    if not present:
        typer.echo(f"No conveyor tiers under {root}.")
        return

    over = 0
    for name, store in present:
        breach = ""
        if store.resident_bytes > store.budget_bytes:
            over += 1
            breach = "  OVER BUDGET"
        entries = len(store.entries())
        typer.echo(
            f"{name:<7}{entries:>5} {_plural(entries, 'entry', 'entries'):<8}"
            f"{store.resident_bytes} B resident of {store.budget_bytes} B budget{breach}"
        )
    typer.echo(
        f"{len(present)} {_plural(len(present), 'tier', 'tiers')}, "
        f"{sum(store.resident_bytes for _, store in present)} B resident, {over} over budget."
    )
    if over:
        raise typer.Exit(code=1)


@cache_app.command("coverage")
def cache_coverage(
    ctx: typer.Context,
    registry: _RegistryOption = None,
    offline: _Offline = False,
    home: _HomeOption = None,
) -> None:
    """Report what this run has seen, against the corpus the registry declares.

    Replays the conveyor ledger under ``<home>/conveyor/ledger.jsonl`` and
    prints blocks seen, blocks consumed as a share of the corpus, units seen and
    the byte totals. The denominator is the block roster projected from the
    registry's own manifests; without one the verb exits 1 rather than printing
    a coverage number nobody can interpret, which is precisely the implicit
    coverage the strategy's I10 forbids.
    """
    from molhub.conveyor import ConveyorError, CoverageReport, Ledger, ReadyBlocks, TierStore

    home = _apply_home(home)
    hub = _hub(ctx, registry, offline=offline)
    root = BlobStore(home).root
    try:
        total = _corpus_blocks(hub)
        if not total:
            typer.secho(
                "No block roster: this registry publishes none of the collection's pinned "
                "sources, so there is no corpus to measure coverage against. Point --registry "
                "at one that carries them.",
                fg=typer.colors.RED,
                err=True,
            )
            raise typer.Exit(code=1)
        ledger = Ledger(default_ledger_path(root))
        records = ledger.records()
        blocks = TierStore(
            root, subdir=_BLOCKS_SUBDIR, budget_bytes=DEFAULT_BUDGET_BYTES, ledger=ledger
        )
        units_by_block = {item.block_id: item.units for item in ReadyBlocks(blocks).metadata()}
    except ConveyorError as error:
        typer.secho(str(error), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from error

    report = CoverageReport.replay(records, units_by_block=units_by_block)
    typer.echo(
        f"blocks seen {len(report.blocks_seen)}, consumed {len(report.blocks_consumed)} of "
        f"{total} ({report.fraction(total):.1%}), units seen {report.units_seen}"
    )
    typer.echo(
        f"bytes downloaded {report.bytes_downloaded}, prepared {report.bytes_prepared}, "
        f"evicted {report.bytes_evicted}, raw released {report.bytes_raw_released}"
    )


def _plural(count: int, singular: str, plural: str) -> str:
    """The noun *count* takes, so a report does not say "1 entries"."""
    return singular if count == 1 else plural


def _corpus_blocks(hub: Molhub) -> int:
    """How many remote blocks this registry declares for the Class-I collection.

    Args:
        hub: The resolved registry.

    Returns:
        The block count across every collection role whose pinned source this
        registry carries. A coordinate it does not publish is skipped: it is not
        part of this machine's corpus, and guessing a denominator is worse than
        reporting a smaller one.

    Raises:
        RosterError: If a manifest declares shards but cannot honestly be
            projected into a roster — an unsized or undigested shard is a
            defect the coverage number would otherwise hide.
    """
    from molhub.conveyor import BlockRoster, NoShardArtifacts
    from molhub.dataset.universal_class_i import Class1Universal2026

    total = 0
    for role in Class1Universal2026().load().roles:
        for coordinate in role.source_coordinates:
            try:
                manifest = hub.resolve(coordinate)
            except (InvalidCoordinate, UnknownArtifact):
                continue
            try:
                total += len(BlockRoster(manifest, role).blocks())
            except NoShardArtifacts:
                # Whole-artifact sources (OMol25-small, PhAlkEthOH-MM) publish
                # no `shard-N` roles: they are fetched whole on the hot tier and
                # are not part of the byte-bounded rolling corpus. The loud
                # refusal stays for the conveyor pipeline, where an unsharded
                # manifest under a sharded collection is a real defect.
                continue
    return total

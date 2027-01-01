# molhub

[![CI](https://img.shields.io/github/actions/workflow/status/MolCrafts/molhub/test.yml?label=CI)](https://github.com/MolCrafts/molhub/actions/workflows/test.yml)
[![License](https://img.shields.io/badge/license-BSD--3--Clause-blue)](LICENSE)

## Vision

A dataset named in a paper should resolve to the same files when another group
repeats the analysis. molhub gives each published version a stable name that
researchers can use in scripts, notebooks and run records.

## Example

An artifact is addressed by its coordinate. Resolution reads the registry and
uses no network by default. Fetching downloads each file once and returns the cached
path afterwards. Loading returns records made of molpy frames:

```python
import molhub as mh

info = mh.Molhub().resolve("polymer-tg@v1")  # dataset:molcrafts/polymer-tg@v1
print(info.title, info.license, info.doi)
for locator in info.artifact("main").locators:
    print(locator)        # zenodo://14980914/LAMALAB_CURATED_Tg_structured.csv

paths = mh.fetch("polymer-tg@v1")
# paths["main"]: ~/.cache/molhub/files/dataset/molcrafts/polymer-tg@v1/main

ds = mh.load("polymer-tg@v1")                # 7367 records
frame = ds[0][0]                             # molpy.Frame
print(frame.meta["labels.Exp_Tg(K)"])        # 345.15
```

The command line has the same verbs:

```bash
molhub search polymer
molhub versions dataset:molcrafts/polymer-tg
molhub compare polymer-tg@v1 polymer-tg@v7 --json
molhub info polymer-tg@v1 --files
molhub fetch polymer-tg@v1 --into ./data
molhub cache verify
```

## From a coordinate to a dataset

The registry maps a coordinate to a manifest with versioned file locations.
Publishers keep the data at the original host. The manifest lets clients find
a particular release and check the downloaded files before caching them.

Dataset loaders turn those files into records built on
[molpy](https://github.com/MolCrafts/molpy). The same access pattern works for
the polymer data above and for a local dataset.

molhub is under active development and has no tagged release. Public
interfaces may change between minor versions.

## Pin project files

In a new directory, run `molhub init` and `molhub add qm9@v2 --role main`
to record the selection in `molhub.toml`. The [project guide](docs/guides/finding-and-fetching.md#project-intent)
covers Python and Node. Editing intent does not download artifacts or change a lockfile.
Run `molhub lock` to record the evidence in `molhub.lock` and `molhub status` to inspect
local differences offline. Use [sync and verify](docs/guides/finding-and-fetching.md#reproduce-selected-files-offline) to reproduce selected files. Node offers the same commands under `molhub-js`.
Use `molhub cite --format bibtex` to [cite the locked artifacts offline](docs/guides/finding-and-fetching.md#cite-locked-artifacts-offline).

## Building molhub

molhub is installed from a source checkout. The Python package needs Python
3.12 or later and [uv](https://docs.astral.sh/uv/); the TypeScript SDK, the
web application and the API need Node.js 26 with npm.

```bash
git clone https://github.com/MolCrafts/molhub.git
cd molhub
uv sync --extra dev
uv run pytest
npm ci
npm run check
```

`uv sync` installs the package `molhub` and its command into `.venv`; the
extras `huggingface` and `prepare` add Hugging Face upload and PyTorch for a
caller-supplied block writer. `npm run check` builds the SDK
`@molcrafts/molhub` and lints, type-checks and tests every workspace. The web
application reads a registry snapshot built from a
[molhub-registry](https://github.com/MolCrafts/molhub-registry) checkout
placed next to this repository, or from the file named by
`MOLHUB_REGISTRY_JSON`. A `v*` tag publishes the Python package to PyPI and
the SDK to npm through [`release.yml`](.github/workflows/release.yml).

To work on molhub, install `molci` once per machine, and the hooks and the
sibling checkouts (`../molpy`, `../molrec`, `../molhub-registry`) once per
clone:

```bash
uv tool install "molcrafts-ci @ git+https://github.com/MolCrafts/molcrafts-ci@v1"
uvx pre-commit install
molci partners
```

A commit checks its own files. A push runs every check of `.github/ci.toml` that
it can break, to the end. GitHub repeats all of them on Linux, for a pull
request into `master` or from a fork. The scheme is described in
[molcrafts-ci](https://github.com/MolCrafts/molcrafts-ci/blob/dev/docs/ci.md).

## Services

The submission API in [`apps/api`](apps/api) is a Cloudflare Worker backed by
a D1 database. It stores submitted manifests and their review state, and turns
an approved submission into a pull request against molhub-registry.

- `POST /v1/submissions`: submit a manifest
- `GET /v1/submissions/:id`: status of a submission
- `GET /v1/review/submissions`: reviewer queue, with a bearer token
- `POST /v1/submissions/:id/review`: approve or reject, with a bearer token
- `POST /v1/github/webhook`: signed pull-request merge notification
- `GET /health`: health check

The web application in [`apps/web`](apps/web) is prerendered and served from
Cloudflare Pages. [`deploy.yml`](.github/workflows/deploy.yml) deploys the
manual, the API and the web application from the `master` branch, and
rebuilds the web application when molhub-registry publishes a new snapshot.

## Documentation

- [The manual](https://docs.molcrafts.org/molhub/) is built from
  [`docs`](docs/index.md) with Zensical.
- Concepts: [coordinates](docs/concepts/coordinates.md),
  [manifests](docs/concepts/manifests.md),
  [integrity and cache](docs/concepts/integrity-and-cache.md) and
  [repository boundaries](docs/concepts/repository-boundaries.md)
- Guides: [finding and fetching](docs/guides/finding-and-fetching.md),
  [submitting](docs/guides/submitting.md),
  [publishing](docs/guides/publishing.md),
  [adding a source](docs/guides/extending-sources.md) and
  [using TypeScript](docs/guides/using-typescript.md)
- Reference: [Python](docs/reference/python.md),
  [TypeScript](docs/reference/typescript.md),
  [REST API](docs/reference/rest-api.md) and
  [manifest schema](docs/reference/manifest-schema.md)
- [Inspector](docs/inspector/opening-an-artifact.md): opening an artifact,
  properties and selection, derived data
- Operations: [deployment](docs/operations/deployment.md),
  [registry review](docs/operations/registry-review.md) and
  [incident response](docs/operations/incident-response.md)
- [Issue tracker](https://github.com/MolCrafts/molhub/issues)

## Directory organization

- [`src/molhub`](src/molhub): The Python package: coordinates, manifests,
  registry, sources, cache, dataset classes, loader and command line
- [`packages/typescript`](packages/typescript): The TypeScript SDK
  `@molcrafts/molhub`
- [`packages/registry-tools`](packages/registry-tools): Registry validator
  and snapshot builder
- [`apps/web`](apps/web): The web application
- [`apps/api`](apps/api): The submission API and its database migrations
- [`spec`](spec): The manifest and registry schemas and the conformance
  vectors shared by both clients
- [`tests`](tests): Python unit tests and the conformance suite
- [`regressions`](regressions): Scenario scripts for the public interface
- [`scripts`](scripts): Contract synchronization, registry checks and dataset
  conversion scripts
- [`vendor`](vendor): Pinned archives of the MolVis and MolPlot packages used
  by the Inspector
- [`docs`](docs): Sources of the manual

Approved manifests are kept in the separate repository
[molhub-registry](https://github.com/MolCrafts/molhub-registry), which holds
no code.

## Contributing

Changes are submitted as pull requests against the `dev` branch of
<https://github.com/MolCrafts/molhub>. A manifest is proposed for the registry
through the website, as described in the
[submission guide](docs/guides/submitting.md).

## License

molhub is distributed under the [BSD 3-Clause License](LICENSE).

## Capabilities

- Addressing
  - Coordinates `kind:namespace/name@version` for the kinds `dataset`, `model`
    and `plugin`
  - Shorthand: `qm9@v2` for `dataset:molcrafts/qm9@v2`
  - A version is mandatory; no coordinate resolves to "latest"
- Registry
  - Manifests: title, description, license, DOI, declared targets, and one
    entry per file with role, format, media type, digest, size and ordered
    locators
  - Built-in catalog declared in the Python package
  - A directory of YAML manifests, given as a path or through
    `$MOLHUB_REGISTRY`
  - A `registry.json` snapshot for the TypeScript SDK and the web application
- Transport
  - Source schemes: `https`, `zenodo`, `figshare`, `hf`, `molhub`
  - Third-party drivers through the `molhub.sources` entry-point group
  - Fetch contract: status check, stream to a temporary file, check for a
    nonempty body and exact published sizes, then rename atomically
  - Digest cross-check when the manifest records one: MD5, SHA-1, SHA-256,
    SHA-512
  - Cache keyed by coordinate and role under `$MOLHUB_HOME`, shared by the
    Python and TypeScript clients
  - Publishing through the Figshare and Hugging Face drivers
- Datasets (`molhub.dataset`)
  - Protocols: map-style `Dataset` and streaming `IterableDataset`; a record
    is a sequence of molpy `Frame` objects
  - Catalogued datasets: QM9, revMD17, 3BPA, OMol25, THEMol (MBIS, Hessian,
    Hessian relaxation, torsion scan, torsion relaxation), PhAlkEthOH
    MM-small, ZINC typing, LIQWAT, polymer glass-transition temperatures
  - Container readers: CSV, HDF5, LMDB, ASE rows in LMDB, MolRec
  - `InMemoryDataset`, `SubsetDataset`, and published split assignments
    through `assignment`
  - `load` by name, map-style or streaming under a disk budget
  - `prepare`: sealed blocks through a caller-supplied writer
- Command line
  - `molhub`: `search`, `versions`, `compare`, `info`, `fetch`, `cache verify`, `cache status`,
    `cache coverage`
  - `molhub-js`, from the TypeScript SDK: `search`, `versions`, `compare`, `info`, `fetch`
  - Both CLIs support [registry status, update, rollback and offline use](docs/guides/finding-and-fetching.md#registry-snapshots)
- TypeScript SDK (`@molcrafts/molhub`)
  - Browser entry point: resolve, search, browse families and compare pins
  - Node.js entry point: browser operations and fetch
  - Core entry point: coordinates, manifests, registry types and the manifest
    validator
- Web application
  - Registry search and versioned artifact pages
  - Inspector: structures and trajectories rendered by MolVis, property maps
    rendered by MolPlot
  - Manifest submission form
- Contract (`spec`)
  - Schemas: manifest, registry, derived inspection
  - Conformance vectors: coordinate, manifest, registry, digest, locator
    fallback, cache layout
  - Registry validation and snapshot generation in `packages/registry-tools`

molhub never computes a digest of its own: a manifest carries the checksum
the hosting platform publishes, and a file size where it publishes none.

#!/usr/bin/env bash
# `setup` of the checks in ci.toml, on GitHub only: .venv, with ../molpy as a
# wheel. Compiling it takes minutes, so the wheel stays in .ci-cache/ (the
# `cache` in ci.toml) until ../molpy moves.
set -euo pipefail

out=.ci-cache/molpy
key="$(git -C ../molpy rev-parse HEAD) $(git hash-object "$0")"
if [ "$(cat "$out/key" 2>/dev/null)" != "$key" ]; then
  rm -rf "$out"
  # The release profile (codegen-units 1, LTO) is for the published wheel; these
  # tests need its behaviour, not its speed.
  CARGO_PROFILE_RELEASE_LTO=false CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16 \
    uv build --wheel ../molpy/molpy --out-dir "$out"
  echo "$key" > "$out/key"
fi

# Everything but molpy as resolved, then the wheel; UV_NO_SYNC keeps `uv run`
# from building the editable path source over it.
UV_PYTHON=$(python -c 'import sys; print("%d.%d" % sys.version_info[:2])')
export UV_PYTHON
uv sync --extra dev --group docs --no-install-package molcrafts-molpy
uv pip install --no-index --find-links "$out" molcrafts-molpy
echo "UV_NO_SYNC=1" >> "$GITHUB_ENV"

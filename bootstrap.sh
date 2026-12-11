#!/usr/bin/env bash
# invarith's CI step, first part (README.md; invarith's decision D55): fetches a
# pinned uv for this runner, checks it against the SHA-256 listed here, and has it run
# bootstrap.py on a Python 3.15 it installs. Everything it writes is under
# $RUNNER_TEMP/invarith.
#
# uv's version and checksums are from uv's GitHub releases, `uv-<target>.tar.gz.sha256`
# beside each archive. Dependabot doesn't update them: they change by hand, with
# UV_VERSION, and with them the `version` each workflow's setup-uv names and
# pyproject.toml's required-version, which tests/test_workflows.py checks.
set -euo pipefail

UV_VERSION=0.13.7

if [ -z "${RUNNER_TEMP:-}" ] || [ -z "${GITHUB_ACTION_PATH:-}" ]; then
  echo "::error title=invarith::RUNNER_TEMP and GITHUB_ACTION_PATH aren't set: invarith/action runs only in a GitHub Actions job."
  exit 2
fi

case "$(uname -s)-$(uname -m)" in
  Linux-x86_64)
    target=x86_64-unknown-linux-gnu
    sha256=c5221ff41b7892bfc223543883600125f6a47fe845093e0f5bdff4f359196d83
    ;;
  Linux-aarch64 | Linux-arm64)
    target=aarch64-unknown-linux-gnu
    sha256=71279f8d3c67241e807b9d8db872d1bf541579fb9f08b7d1eb1682196d1e57dc
    ;;
  *)
    echo "::error title=invarith::invarith runs on Linux runners, on x86_64 or arm64, and this runner is $(uname -s) on $(uname -m)."
    exit 2
    ;;
esac

home="$RUNNER_TEMP/invarith"
if ! mkdir -p "$home"; then
  echo "::error title=invarith::The step's directory under RUNNER_TEMP couldn't be made; mkdir's message is above."
  exit 2
fi
archive="$home/uv-$target.tar.gz"
url="https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-$target.tar.gz"

if ! curl --proto '=https' --tlsv1.2 --fail --silent --show-error --location \
  --retry 3 --output "$archive" "$url"; then
  echo "::error title=invarith::uv $UV_VERSION couldn't be downloaded from GitHub, or saved under RUNNER_TEMP; curl's message is above."
  exit 2
fi
if ! echo "$sha256  $archive" | sha256sum --check --status; then
  echo "::error title=invarith::uv $UV_VERSION's download doesn't match its SHA-256."
  exit 2
fi
if ! tar --extract --gzip --file "$archive" --directory "$home"; then
  echo "::error title=invarith::uv $UV_VERSION couldn't be unpacked under RUNNER_TEMP; tar's message is above."
  exit 2
fi
uv="$home/uv-$target/uv"

# The job's own PATH, which invarith check runs with, and on which bootstrap.py finds
# the executables the inputs name, since uv puts its own Python first on the PATH of
# what it runs. The python input reaches bootstrap.py as the workflow gave it, so it
# can tell the input left at its default from one the workflow set (invarith's
# decision D86).
export INVARITH_JOB_PATH="$PATH"

export UV_CACHE_DIR="$home/cache"
export UV_PYTHON_INSTALL_DIR="$home/python"
# The uv bootstrap.py installs with.
export UV="$uv"

# bootstrap.py runs on a Python 3.15 that uv installs under $home/python, found by its
# path. Asked only for a version, uv would take one it found first: a virtual
# environment in the checkout, such as the project's .venv, or a Python on the PATH,
# running whatever its site-packages run at startup, such as a dependency's .pth file,
# in the step. The commands that install and find it, which ask about the Pythons uv
# can see, aren't given the job's means of asking for OIDC tokens, nor the job's
# settings that would refuse `--managed-python`, stop the download, or keep it
# outside $home. `--no-bin` keeps the install from writing outside $home too.
if ! (
  unset ACTIONS_ID_TOKEN_REQUEST_URL ACTIONS_ID_TOKEN_REQUEST_TOKEN \
    UV_PYTHON_PREFERENCE UV_PYTHON_DOWNLOADS UV_PYTHON_CACHE_DIR
  "$uv" python install --no-config --no-bin --no-progress 3.15
); then
  echo "::error title=invarith::uv couldn't install Python 3.15; its message is above."
  exit 2
fi
if ! python=$(
  unset ACTIONS_ID_TOKEN_REQUEST_URL ACTIONS_ID_TOKEN_REQUEST_TOKEN UV_PYTHON_PREFERENCE
  "$uv" python find --no-config --no-project --system --managed-python 3.15
); then
  echo "::error title=invarith::uv couldn't find the Python 3.15 it installed; its message is above."
  exit 2
fi
# -I: none of the job's PYTHON variables, such as PYTHONPATH, no user site-packages,
# and not the script's directory, so bootstrap.py imports only the standard library.
exec "$python" -I "$GITHUB_ACTION_PATH/bootstrap.py"

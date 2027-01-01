#!/bin/sh
# Start PortWarren on Linux. The Python environment is kept in your home folder,
# so a project folder shared with Windows does not mix the two.
cd "$(dirname "$0")" || exit 1
export UV_PROJECT_ENVIRONMENT="${UV_PROJECT_ENVIRONMENT:-$HOME/.venvs/portwarren}"
exec uv run --no-dev portwarren "$@"

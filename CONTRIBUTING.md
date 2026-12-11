# Contributing

Thank you for helping. This guide covers setting up a development environment, running the
checks, and submitting a change.

## Before you start

Look for an existing issue, or open one describing the problem or the change you have in mind.
Issues say what a change must deliver; a pull request should deliver one issue.

To report a security problem, do not open an issue. Follow [SECURITY.md](SECURITY.md) instead.

## Set up a development environment

You need:

- **[uv](https://docs.astral.sh/uv/)**, which installs Python 3.13 (the version in the LiteLLM
  image the plug-ins run in) and the locked development tools.
- **Docker**, only for the behaviour tests under `tests/`.

Then, from the repository root:

```sh
uv sync --locked
```

This creates `.venv/` with the package and the tools pinned in `uv.lock`.

`uv.lock` names the public PyPI index. If you point uv at a package mirror with
`UV_DEFAULT_INDEX`, unset it for this repository; otherwise `uv sync --locked` reports that the
lockfile needs updating.

## Run the checks

These are the same checks CI runs on every push and pull request:

```sh
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy
uv run --locked pytest
```

To fix formatting, run `uv run ruff format .`. Unit tests live in `tests/unit/`.

The behaviour tests check the LiteLLM behaviours the design depends on. They run the pinned
LiteLLM image against fake servers on a Docker network with no internet access, so they need no
accounts. CI does not run them; run them after changing the LiteLLM version or the code they
cover:

```sh
./tests/litellm-behaviours/run.sh
./tests/rust-fast-path/run.sh
```

See [tests/litellm-behaviours/README.md](tests/litellm-behaviours/README.md) and
[tests/rust-fast-path/README.md](tests/rust-fast-path/README.md) for what each covers. These two
folders keep their original style and are not checked by ruff.

## Change dependencies

Add or update a dependency with `uv add` (or `uv add --dev` for a development tool), which updates
`pyproject.toml` and `uv.lock` together. Commit both files. Renovate proposes updates once a
release is at least seven days old.

## Submit a change

1. Create a branch from `main`.
2. Keep the change to what the issue asks for. Add or update tests for the behaviour you change,
   and update the documentation it affects.
3. Write commit messages that explain why the change is needed.
4. Open a pull request that links the issue and fill in the template. Write `Part of #12`, or
   `Closes #12` only when the pull request meets every acceptance criterion of the issue, because
   GitHub closes the issue when a pull request with `Closes` is merged.
5. CI must pass before a pull request is merged.

By contributing, you agree that your contribution is licensed under the [MIT License](LICENSE).

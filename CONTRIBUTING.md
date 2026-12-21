# Contributing

## Before you start

Use the [issue chooser](https://github.com/narwhal-inference/Narwhal/issues/new/choose) to report a bug, request a feature, or suggest a documentation fix. Search open issues and pull requests first to avoid duplicates. For a feature or milestone task, wait for maintainer approval on the issue before starting work.

Changes to local GPU fleets, engine launch, KV transfer, placement, and role switching require a [live test](DEVELOPMENT.md#live-tests). Each issue uses `test:` labels for the minimum setup and engine labels for the backends to test. Only pick up an issue if you can run its required tests.

If an issue doesn't have a `test:` label yet, add the one matching your changed paths in the [live tests](DEVELOPMENT.md#live-tests) table. Ask a maintainer if you can't edit labels. Documentation issues don't need one.

To report a security vulnerability, follow the [security policy](SECURITY.md).

## Getting set up

You need Git, Make, and Python 3.11 or newer, installed as `python3`. Fork [Narwhal](https://github.com/narwhal-inference/Narwhal), clone your fork, and run:

```bash
make setup
make docs-setup
.venv/bin/pre-commit install
```

To use another interpreter, pass `PYTHON=<interpreter>` to `make setup`.

### Contributing without a GPU

You can contribute to Narwhal with no GPU hardware:

- **Find starter tasks:** filter open issues by `good first issue` together with either `test: CPU only` or `documentation`.
- **CPU-only paths:** changes under `src/narwhal/serving/`, `src/narwhal/observability/`, `tools/`, `tests/`, and `docs/` do not require GPU tests.
- **Fast local checks:** run targeted tests with `make test TEST_ARGS='tests/tools'`, verify documentation changes with `make links docs-lint docs-build`, and optionally run a two-engine CPU `llama.cpp` check with `make local-e2e`.

## Guides

| Guide | What it covers |
| --- | --- |
| [Development](DEVELOPMENT.md) | Running checks, writing tests, and delivering milestones |
| [Source layout](src/README.md) | Navigating the codebase |
| [Documentation style guide](docs/contribute/style-guide.md) | Writing documentation, pull requests, and release notes |

## Pull requests

Target `integration` for milestone tasks, and `main` for everything else.

Keep each branch focused on one change, and open a draft pull request while working. Before marking it ready for review, run the tests listed in the issue. CI runs `make check` once the PR leaves draft and on every push after that, so don't run it locally. If review feedback calls for more than a small fix, move the PR back to draft until you're done to avoid running CI on every push.

Use a Conventional Commit prefix in the PR title, such as `fix: preserve queued requests`. The title check accepts the types `feat`, `fix`, `perf`, `docs`, `ci`, `build`, `test`, `refactor`, `chore`, and `revert`.

In the PR description:

- Fill out the **Change** and **Checks** sections of the template. For bug fixes, also fill out **Review context**. If the change requires a live test, fill out **Live test results** as well.
- Check the box confirming that you read and followed this guide and the documentation style guide.
- Keep the description under 400 words, excluding fenced code blocks.
- Avoid the filler phrases and generic headings listed under [Checks](docs/contribute/style-guide.md#checks) in the documentation style guide.
- Link to a Narwhal issue for any `feat`, `fix`, `perf`, or breaking change.

Add a release note fragment under `changelog.d/` for every user-visible change. See [changelog.d/README.md](changelog.d/README.md). Use `.breaking.md` for breaking changes and include `!` in the PR title, and use `feat:` when adding `.added.md` fragments.

Strip credentials, network addresses, and private paths from any logs or configuration you share, and keep raw run outputs out of commits, issues, and pull requests. You may share GPU and hardware details (such as GPU model, count, and driver) and public model names in issues and pull requests.

If you use an AI agent, review every line yourself and be ready to explain it. Agents should follow [AGENTS.md](AGENTS.md).

Maintainers squash-merge pull requests once checks pass. If a pull request doesn't follow this guide, a maintainer will return it to draft and close it after 14 days.

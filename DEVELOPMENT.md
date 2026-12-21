# Development

## Common commands

| Command | What it does |
| --- | --- |
| `make check` | Runs all checks. CI runs it when a pull request is marked ready for review and on each push after that |
| `make test TEST_ARGS='-k failover'` | Runs a specific subset of tests |
| `make fix` | Fixes lint and formatting issues |
| `make generate` | Updates generated files |
| `make chart-e2e` | Tests the Helm chart on a local Kubernetes cluster |
| `make local-e2e` | Runs end-to-end tests for a local CPU fleet |
| `make fleet-qualify` | Runs qualification tests on a fleet over SSH |

If you've added new files, stage them with `git add` before running `make check`.

CI runs automatically on pull requests targeting `main` and `integration` once they're marked ready for review, and again on each push. CI skips every job while a pull request is a draft. To stop CI while you make large changes, convert the pull request to a draft with `gh pr ready --undo`, and mark it ready again when you're done. If you change the base branch of a pull request from a fork, close and reopen it to trigger CI.

To trigger CI manually on another branch, run:

```bash
gh workflow run ci.yml --ref <branch>
```

To check a pull request description before CI does, sign in to the GitHub CLI and run `python3 tools/maintenance/check_pull_request.py <number>`. The script reads the pull request from GitHub and skips bot-opened PRs or any PR labeled `guide-exempt`.

## Updating dependencies

To change a development dependency, edit its `name==version` pin in `constraints-dev.txt` (and in `pyproject.toml`, if present). To add a dependency, list it under the `dev` or `docs` extra in `pyproject.toml` and add hash-free `name==version` lines to `constraints-dev.txt` for it and any new transitive dependencies. Then run:

```bash
.venv/bin/python tools/maintenance/hash_constraints.py
make sync
make docs-setup
```

## Writing tests

- Place tests for `src/narwhal/<package>/` in `tests/<package>/`.
- Test through the public interface using real objects and files instead of internal implementation details.
- Put shared setup logic into fixtures in `conftest.py`.
- Use `pytest.mark.parametrize` when testing similar scenarios.
- Prefer `monkeypatch` over `unittest.mock`.
- Keep test names short and direct (for example, `test_empty_chat_completion_returns_200` rather than long sentences with extra articles or `of_the` chains).
- Keep individual tests under 5 seconds. If a test takes longer (up to 30 seconds), mark it as `slow`.

## Fuzzing

`tools/fuzzing/completion_body.py` sends arbitrary request bodies to the router's completion body parser. Every input must parse into a JSON-encodable engine request or return a 4xx status. Any other outcome fails the fuzzer. The `fuzz.yml` workflow runs it for 10 minutes each night and uploads any failing input as the `fuzz-failures` artifact.

The fuzzer needs Atheris, which `make setup` doesn't install. Atheris 3.1.0 has wheels only for Python 3.12 to 3.14 on x86-64 Linux. If `.venv` matches one of those platforms, install the pinned Atheris and run a 10-minute session:

```bash
.venv/bin/python tools/maintenance/install_pinned.py atheris
mkdir -p runs/fuzz/corpus
.venv/bin/python tools/fuzzing/completion_body.py runs/fuzz/corpus tools/fuzzing/seeds/completion_body \
  -max_total_time=600 -artifact_prefix=runs/fuzz/
```

The fuzzer adds new inputs to `runs/fuzz/corpus`, and on a failure it prints the traceback and writes the input to `runs/fuzz/crash-<hash>`. To replay a single input (such as a file from `fuzz-failures`), pass its path instead of the two directories:

```bash
.venv/bin/python tools/fuzzing/completion_body.py runs/fuzz/crash-<hash>
```

When you fix a bug in how the router handles a request body, add that input to `tools/fuzzing/seeds/completion_body/`. `tests/tools/test_fuzzing.py` checks each seed without Atheris.

## Live tests

Live tests run on GPUs. Each `test:` label defines the minimum setup and pass criteria, though any specific requirements in the issue take precedence.

| Label | Changed paths | Minimum setup | Pass criterion |
| --- | --- | --- | --- |
| No label | Only Markdown files or files in `docs/` | No GPU | `make check` passes |
| `test: CPU only` | `serving/`, `observability/`, `redaction.py`, `command_results.py`, `cli_support.py`, and paths outside `src/`, `deploy/`, and `Dockerfile` | No GPU | `make check` passes |
| `test: local fleet on 1 GPU` | `dev/` | One GPU | A local fleet completes a request |
| `test: role switch under load` | `scheduling/` and `runtime/` | Three engines | Engines switch roles under load with zero failed requests |
| `test: deploy and split requests` | `deploy/`, `Dockerfile`, and other paths in `src/` | Two engines per backend, on SSH hosts or Kubernetes | A fresh deployment passes its checks and returns valid output for split requests |
| `test: benchmark before and after` | Any, set by a maintainer | Fleet and load from the issue | Results on the pull request's head meet the issue's target, listed beside the last recorded results for the same fleet and load |

For `test: benchmark before and after`, run the benchmark once on the pull request's head without re-running the base branch. Take the baseline from `Live test results` on the most recent merged PR for the same fleet and load. Two fleets match when they share the same GPU model, GPU count, host count, backend, and engine image. They must also match on model, KV cache type, KV transfer connector, tensor-parallel size, and engine count. For the first benchmark of a fleet and load, list the head results alone.

Additional requirements apply for these areas:

- **KV transfer between hosts**: Use two engine hosts.
- **Engine recovery**: Stop an engine under load and confirm it restarts and rejoins placement.

### Engine labels

Engine labels specify which backends to test. If an issue doesn't have an engine label, pick any one backend to test.

| Label | Changed paths | Backends to test |
| --- | --- | --- |
| `vLLM` | `backends/vllm/` | vLLM |
| `SGLang` | `backends/sglang/` | SGLang |
| `TensorRT-LLM` | `backends/trtllm/` | TensorRT-LLM |
| `llama.cpp` | `backends/llamacpp/` | llama.cpp |
| `all engines` | `backends/vllm/`, `backends/sglang/`, and `backends/trtllm/` | vLLM, SGLang, and TensorRT-LLM |

### Accept live test results

When a pull request requires a live test, the `Check PR description` check passes only when both conditions are met:

- The PR description lists the test results and the tested commit SHA.
- The `test: GPU results accepted` label was added after the latest push.

The author, an agent, or a maintainer adds that label once the description lists passing results and the tested commit SHA. After pushing new commits, remove and re-add the label.

To waive all live tests, a maintainer adds `test: GPU test waived`. Only a maintainer adds this label, because a waiver bypasses live test verification. When that label is present, `live-labels.yml` leaves the pull request's labels untouched.

### Automatic labels

| Workflow | Labels | Source |
| --- | --- | --- |
| `live-labels.yml` | Test and engine labels on a pull request | Changed paths |
| `issue-labels.yml` | Test and engine labels on a new issue | `Package:` or `Packages:` line |
| `issue-labels.yml` | `triage` on an issue | Missing type label or `test:` label |

If an issue's "GPU fleet time" section doesn't start with "None", `issue-labels.yml` won't add `test: CPU only`. Issues labeled `documentation` don't need a `test:` label.

## Docstrings and comments

Add a concise one-line docstring to every module, public class, function, and method. Keep public docstrings to one line rather than expanding them into multi-paragraph blocks, and don't add docstrings to test functions.

| Type | Style | Example |
| --- | --- | --- |
| Module, class, or record | Noun phrase | `"""Decode drift tracker with a health verdict for each engine."""` |
| Function that performs an action | Starts with a verb | `"""Eject an engine from placement."""` |
| Function that returns a value | Describes the returned value | `"""Engines on probation."""` |
| Boolean check (predicate) | Starts with "Whether" | `"""Whether the request fits within the TTFT budget."""` |
| Test module | Starts with "Tests for" plus the behavior | `"""Tests for decode drift windows and health verdicts."""` |
| Fixture | Describes what it provides | `"""Fake clock at t=1000 s."""` |

Save inline comments for context the code can't express on its own, like an external system limit or a non-obvious math invariant. Delete comments that restate adjacent code, constant names, test setup, or error messages.

## CLI help text

- Start command descriptions with a verb.
- Write option descriptions as lowercase noun phrases, like `number of engines, from 2 to 8`.
- Start flag descriptions with a verb.

## Settings

Whenever you add an operator setting, add it to both `FleetConfig` and `config/fleet.example.json`. Always read secrets from environment variables rather than storing them in config files.

## Documentation preview

Run `make docs-setup` once, then start the local documentation server with:

```bash
make docs-serve
```

Then open `http://127.0.0.1:8000/Narwhal/` in your browser. To use a different port, pass `DOCS_PORT=8001`.

## Updating images and packages

Dependabot and a weekly scheduled job open pull requests for most updates automatically. A few items still need to be updated by hand:

| What you're updating | Where to make the change |
| --- | --- |
| Engine image tag | `tested_image` in `src/narwhal/backends/<engine>/__init__.py` and `images.engines` in `deploy/helm/narwhal/values.yaml` |
| HAProxy image tag | `HAPROXY_IMAGE` in `src/narwhal/deployment/spec/release_manifest.py` and `images.haproxy` in `deploy/helm/narwhal/values.yaml` |
| Monitoring image tag | `start/services.py` and `compose.yml` in `src/narwhal/observability/stack/`, and `monitoring.prometheus.image` and `monitoring.grafana.image` in `deploy/helm/narwhal/values.yaml` |
| `pymdown-extensions` | Update both version entries in `constraints-dev.txt`, then run `.venv/bin/python tools/maintenance/hash_constraints.py` |

Run `make generate` after you change an image tag, because the reference pages list the tags.

## Generated files

If you edit any of the sources below, run `make generate` and commit the updated output:

| Source | What gets regenerated |
| --- | --- |
| `src/narwhal/deployment/spec/fleet_resource/` | The Helm chart's CRD and templates |
| `src/narwhal/observability/stack/grafana-narwhal.json` | The Helm chart's Grafana dashboard |
| `tools/maintenance/reference_layouts.py` and `src/narwhal/deployment/spec/deploy_init.py` | The example fleet layouts in `deploy/layouts` |
| Command help, command results, configuration fields, HTTP routes, metrics, alert rules, backends, deployment stages, and `deploy/helm/narwhal/values.yaml` | The pages under `docs/reference/` whose front matter has a `# Generated by` comment |

`make check` fails if a generated file differs from its source.

## Local and private files

Git ignores these paths so local output and sensitive files don't enter version control:

| Contents | Path |
| --- | --- |
| Profiles, journals, and test results | `runs/` |
| Deployment runs | `.narwhal/runs/` |
| Fleet config files | `narwhal-fleet.yaml`, `config/fleet.json`, `config/fleet.yaml`, `config/fleet.*.json`, `config/fleet.*.yaml`, `config/fleet-*.yaml`, and `config/fleet-control.*.json` |
| Secrets | `narwhal-fleet-secrets.yaml` and `config/*-secrets.*` |
| Local Helm values | `config/helm/` |

## Milestone delivery

1. Create a milestone and a tracking issue containing a numbered list of tasks.
2. Open a separate issue for each [milestone task](#milestone-tasks) and add it to the tracking list.
3. Update the `integration` branch from `main`.
4. Branch off `integration` for each task and open its pull request against `integration`.
5. When a task meets its definition of done, close its issue and check it off in the tracking issue.
6. Run the [milestone tests](#milestone-tests).
7. Open a pull request from `integration` into `main`.
8. Close both the tracking issue and the milestone.

Keep credentials, network addresses, private paths, and raw run outputs out of public issues and pull requests. You may include GPU and hardware details (such as GPU model, count, and driver) and public model names when they help explain a task or test result.

## Milestone tasks

Use the [milestone task template](.github/ISSUE_TEMPLATE/milestone-task.md). At the top of the issue, note the task number, the tracking issue, and any prerequisite issues it depends on. Then fill in each section:

| Section | What to include |
| --- | --- |
| Description | What's changing and which packages are affected |
| Triage | Why the task matters, the evidence supporting it, and any major risks |
| Definition of done | Concrete results a reviewer can verify, including docs updates and a `changelog.d/` fragment |
| Testing | Numbered steps that verify each result, including a test that fails without the change |
| Regression tests | Existing behavior that still needs to work, along with the command to verify it |
| GPU fleet time | Which deployments need to be reserved, or "None" with a short explanation |
| Branch | `issue/<issue>-<name>`, targeting `integration` |

If you come across a suspected security vulnerability, follow the [security policy](SECURITY.md) to report it privately, and leave the details out of the task issue.

## Milestone tests

Test the Helm chart:

```bash
gh workflow run chart-e2e.yml --ref integration
```

Compare router performance against `main` on an idle machine:

```bash
.venv/bin/python -m tools.measurement.router_benchmark.cli compare --base-src <main>/src --branch-src src \
  --cpus <list> --rates <rates> --min-ratio <threshold> --out runs/router-benchmark/<name>
```

Replace `<main>` with a local checkout of `main`. To pick `<threshold>`, run five self-comparisons on the same host (`--base-src src --branch-src src`, keeping all other flags identical, using a fresh `--out` directory each time, and omitting `--min-ratio`). Take the five resulting ratios and set the threshold to `lowest - (highest - lowest)`. The command exits with status `3` if the ratio is missing or below threshold, or if any run fails requests, ejects an engine, or fails to drain. Run `.venv/bin/python -m tools.measurement.router_benchmark.cli compare --help` for the full option list.

Run fleet qualification tests for each engine backend:

```bash
make fleet-qualify FLEET=path/to/narwhal-fleet.yaml TRIAL=path/to/trial.json
```

The `make fleet-qualify` `monitoring` check fails on empty dashboard queries, except for ones expected to be empty on a healthy fleet (such as **Fleet events**). Unless `spec.ssh.monitoring.gpuExporterPort` is set, it also ignores empty results in the **GPUs** row and the **Engines** table's **GPU busy** and **GPU power** columns.

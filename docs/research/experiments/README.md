# Archived runner experiments

Research only; not part of the installed runtime or active CI. Original branch tip: `44c5273b14b28d0ade166895c7c7ec3e71ebc0b7`.

- [Source identity probe](runner_source_identity.py): Run [48961941456](https://github.com/agateon/forge/actions/runs/48961941456), job 150592934476, artifact 16611322352, SHA256 ac1d1b77b9bcc79227b790801933f1654365a778f7f003b56fde38cfa7c498b3.
- [Regression discriminability](source_identity_regression.py): Run [48967022339](https://github.com/agateon/forge/actions/runs/48967022339), job 150609027887, artifact 16612639746, SHA256 18b5249e737719e68e727174fd20cc14d9317014951032258425361e6676276a.
- [Archived workflow source](research-runner-probe.workflow.yml.txt) (not executable by GitHub Actions in this location).
- [Unified architecture prototypes](v05_prototypes/): simplified mechanism experiments, not end-to-end acceptance.

The temporary native artifacts have limited retention; the observations and source identities are preserved in [the consolidated report](../professional-engineering-capability-evolution.md). Reproduce in an isolated checkout against the pinned release. Do not merge experiment branches or run with privileged secrets. Formal correction and regression adoption belong to U5-C2 / v0.5.0. No production fix is claimed by archiving.

## Original experiment instructions

# Isolated Runner research experiment

Research only; do not merge this branch. No Goal, release, authority state or production workflow changes. Branch-specific read-only workflow, five-minute maximum, temporary local directories, no external model or secrets. Baseline v0.4.6 release e5c44e3. The probe compares clean release checkout installation with a benign modified source file retaining the same Git HEAD. The experiment records observed outcomes rather than treating an expected negative outcome as a failed CI job. This is a mechanism observation, not a formal product verdict. No actual network isolation is claimed.


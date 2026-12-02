# Headless assessment units

These wrappers preserve the selected research backends and saved circuit evidence.

```bash
python -m workbench.core --help
python -m unittest discover -s workbench/core -p 'test_*.py' -v
```

- `run`: strict versioned requests for known-answer analytic tasks through a pinned unified backend.
- `upload`: existing single-file isolated sampler interface and existing circuit runner; maximum four physical samples.
- `saved-check`: read-only bridge to the independently versioned circuit verifier; no new solver calls.
- `ais`: original AIS mathematical replay and server-summary audit, with separately stated evidence scopes.
- `monitor`: process/heartbeat/artifact observations written outside the original task tree.
- `proposal`: evidence references and frozen-condition checks for proposal metadata; no patch application or adoption.

Pass/fail refers to each check scope. A verifier can support an original physical-failure label. Missing densities, unsupported tasks and unresolved boundaries retain explicit feedback. JSON/Markdown, source identities and raw backend outputs are saved together. See the delivery documentation for frozen revisions and completed evidence paths. Example requests are under `examples/`.

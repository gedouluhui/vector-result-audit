# Current-source validation — v0.2.3

Date: 2026-11-28. This record covers the v0.2.3 release metadata and the world-class source based on parent commit `a02f7ac` on `world-class/v1`. Verification ran locally on Windows with Python 3.12.3 before the release commit; it is not a claim that the final commit has hosted CI results. The published v0.2.2 CI results in [verification.md](verification.md) are historical and do not test this source.

## Source and static checks

```sh
python -B -m unittest discover -s tests -v
python scripts/mutation_check.py
python scripts/check_docs.py
python -m compileall -q vector_result_audit tests scripts integrations examples
python -m scripts.build_demo --out docs/index.html --check
python scripts/ci_evidence.py --out <temporary-output-directory>
git diff --check
```

Results:

- Core suite: **89 tests, 89 passed, 0 skipped**.
- Mutation controls: **11/11 caught** by the intended named assertion, with clean controls passing and no crashes counted as detections.
- CI evidence controls: exit codes `0`, `1`, `1`, and `2` for clean baseline, defective candidate, comparison regression, and incomparable input respectively.
- Workflow YAML parsed successfully. All **6 external Action references** in the one workflow are immutable 40-character lowercase commit SHAs.
- Documentation checker and Python compilation passed.
- `git diff --check` passed; Git reported only the repository's existing CRLF-to-LF normalization warnings.

The initial mutation run exposed three stale anchors after the bounded top-k implementation. The harness was updated to equivalent current behavior without changing its assertion-only acceptance predicate, then all 11 controls passed.

## Distribution and installed artifact

```sh
python -m build --no-isolation --outdir <temporary-artifact-directory>
python scripts/smoke_wheel.py <artifact-directory>/vector_result_audit-0.2.3-py3-none-any.whl
```

- Built `vector_result_audit-0.2.3.tar.gz` and `vector_result_audit-0.2.3-py3-none-any.whl`.
- Inspected the wheel (**18 members**) and sdist (**59 members before this validation document was added to the manifest**); neither contained `.git`, `.superpowers`, bytecode, or `__pycache__` content. The final sdist includes this document and the refreshed demo.
- The repository smoke verifier created a fresh venv outside the checkout, installed the actual wheel with `--no-index --no-deps`, removed `PYTHONPATH`/`PYTHONHOME`, and ran outside the repository.
- Installed results: console clean check `PASS`; module broken check `FAIL`; real comparison recall delta `-0.5`; generated comparison HTML present.
- SHA-256 checksums and final artifact member counts are retained with the local release evidence. The build emitted existing setuptools license-metadata deprecation warnings but succeeded.

## Boundaries

No hosted CI, GitHub Pages, or release-publication result is claimed. Optional Faiss/Qdrant integrations were not run in this core environment because those dependencies are absent. The core package has no runtime dependencies. Artifact checksums establish local file identity, not trust or publication.

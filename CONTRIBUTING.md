# Contributing to tokxray

Thank you for contributing to `tokxray`!

## Development Setup

`tokxray` uses **zero third-party runtime dependencies** (Python 3.10+ stdlib only).

```bash
git clone https://github.com/haonan-ai/tokxray.git
cd tokxray
PYTHONPATH=src python3 -W error -m unittest discover -s tests -v
uvx ruff check src tests
uvx ty check --python-version 3.10 src
```

## Design Guardrails

- **Zero runtime dependencies**: keep `dependencies = []` in `pyproject.toml`.
- **Privacy first**: never store, echo, or serialize user prompt contents or unredacted local paths by default.
- **Strict-CSP offline HTML**: generated reports must keep `connect-src 'none'` and zero external CDN links.

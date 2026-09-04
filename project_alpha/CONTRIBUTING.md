# Contributing to Project Alpha

## Welcome

Thank you for considering contributing to Project Alpha. This document outlines the guidelines for contributions.

## Code of Conduct

This project adheres to a [Code of Conduct](CODE_OF_CONDUCT.md). By participating, you agree to uphold it.

## How to Contribute

### Reporting Bugs

1. Check existing issues to avoid duplicates.
2. Use the bug report template (`.github/ISSUE_TEMPLATE/bug_report.md`).
3. Include:
   - Python version and OS
   - Steps to reproduce
   - Expected vs actual behaviour
   - Full error output (with secrets redacted)

### Feature Requests

1. Use the feature request template (`.github/ISSUE_TEMPLATE/feature_request.md`).
2. Describe the problem and proposed solution clearly.

### Pull Requests

1. Fork the repository.
2. Create a feature branch (`git checkout -b feature/my-feature`).
3. Write tests for your changes.
4. Run the full test suite (`uv run pytest`).
5. Run ruff (`uv run ruff check src/`).
6. Submit a PR using the pull request template.

## Development Setup

```bash
git clone <repo>
cd project-alpha
uv venv
source .venv/bin/activate  # or .venv\Scripts\Activate.ps1 on Windows
uv pip install -e ".[dev]"
cp .env.template .env
# Edit .env if needed
uv run pytest
```

## Coding Guidelines

- Python 3.10+ compatible
- Follow existing code style (ruff E, F, I, N, W, UP, B)
- Pydantic v2 for all data models
- Type hints for all public APIs
- No comments in code unless necessary
- Tests for all new functionality
- No secrets in code or tests
- No live trading credentials in tests

## Testing

```bash
# Run all tests
uv run pytest

# Run with coverage
uv run pytest --cov=alpha

# Run specific test file
uv run pytest tests/cli/

# Run tests matching a keyword
uv run pytest -k "test_safety"
```

## Architecture

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the system architecture.

## Questions

Open a GitHub Discussion or issue for questions.

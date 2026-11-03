# Contributing to ObsidianSurveilance

Thank you for considering a contribution! This guide explains how to set up, develop, test, and submit changes.

## Getting started

### Prerequisites

* Python 3.11+
* `pip` and `venv`
* Docker (optional, for containerised deployment)

### Setup

```bash
# Clone the repository
git clone https://github.com/Dry3ye/ObsidianSurveilance.git
cd ObsidianSurveilance

# Create and activate a virtualenv
python3 -m venv .venv
source .venv/bin/activate

# Install runtime, dev, and test dependencies
pip install -r requirements.txt -r requirements-dev.txt -r requirements-test.txt

# Copy the example environment file
cp .env.example .env
# Review .env and adjust settings as needed
```

### Pre-commit hooks

Install pre-commit to run linting, formatting, and type checks automatically on each commit:

```bash
pre-commit install
```

## Making changes

1. Create a new branch from `main`:
   ```bash
   git checkout -b my-feature main
   ```
2. Make your changes.
3. Run the quality checks:
   ```bash
   ruff check .
   ruff format --check .
   mypy app/
   ```
4. Run the test suite:
   ```bash
   pytest
   ```
5. Commit your changes (pre-commit hooks will run automatically):
   ```bash
   git add -A
   git commit -m "Describe your change"
   ```
6. Push and open a pull request:
   ```bash
   git push origin my-feature
   ```

## Pull request guidelines

* Keep PRs focused on a single concern.
* Include tests for new behavior.
* Update the README and ADRs if your change affects architecture, configuration, or deployment.
* Ensure CI passes (lint, type-check, test, docker-build).

## Code style

* Follow [PEP 8](https://pep8.org/) conventions.
* Use double quotes for strings.
* Type annotate all public functions and methods.
* Write docstrings for public modules, classes, and methods using the numpydoc style where appropriate.
* Keep functions small and single-responsibility.

## Reporting issues

Open a GitHub issue with:

* A clear title and description
* Steps to reproduce (for bugs)
* Expected vs actual behavior
* Your environment (Python version, OS, deployment mode)

## License

By contributing, you agree that your contributions will be licensed under the MIT License (see [LICENSE](LICENSE)).

# Support

Thanks for using Project Alpha! This document explains how to get help,
report bugs, and request new features.

## Table of Contents

1. [Community](#community)
2. [Reporting Bugs](#reporting-bugs)
3. [Feature Requests](#feature-requests)
4. [Security Vulnerabilities](#security-vulnerabilities)
5. [Commercial Support](#commercial-support)

---

## Community

For questions, discussion, and help from the community:

- **GitHub Discussions** — [project-alpha/project-alpha/discussions](https://github.com/project-alpha/project-alpha/discussions)
  is the best place for "how do I...?" questions, strategy ideas, and sharing
  configs.
- Review the [**User Guide**](USER_GUIDE.md) and the docs in [`docs/`](docs/)
  first — most common issues are covered in the [Troubleshooting](USER_GUIDE.md#troubleshooting)
  section.

## Reporting Bugs

Good bug reports help us fix problems quickly. Before opening an issue:

1. **Search existing issues** to make sure it isn't already reported.
2. **Reproduce on the latest version** (`alpha version`) and confirm the issue
   reproduces after a fresh install (see [Installation](README.md#installation)).
3. Gather the information below.

Please **do not** post real credentials. The template will remind you to redact
secrets — never paste `TELEGRAM_BOT_TOKEN`, `ANGEL_ONE_PASSWORD`, TOTP secrets,
or API keys.

### Bug report template

> **Title:** `[Component/Mode] Short summary of the bug`
>
> **Describe the bug**
> A clear description of what went wrong.
>
> **To Reproduce**
> 1. `alpha config validate`
> 2. `alpha paper start`
> 3. See error: `<exact message>`
>
> **Expected behavior**
> What you expected to happen.
>
> **Environment (please complete):**
> - Project Alpha version: `alpha version`
> - Python: `python --version`
> - OS: Windows 10/11, macOS, or Linux distribution
> - Install method: `pip install .` (wheel) or editable from source
>
> **Logs / output (redacted)**
> Paste the relevant output, redacting any tokens/passwords:
> ```
> <output here>
> ```
>
> **Screenshots**
> If applicable, add screenshots to illustrate the problem (especially for GUI issues).

Open the issue at: [project-alpha/project-alpha/issues/new/choose](https://github.com/project-alpha/project-alpha/issues/new/choose)

## Feature Requests

We welcome feature requests via **GitHub Discussions** (under the "Ideas"
category) or as issues labeled `enhancement`. When proposing a feature, please
include:

- **What you're trying to do** and *why* the current behavior is insufficient.
- **A concrete example** (CLI usage, config snippet, or expected output).
- **Your use case** (personal trading, research, commercial).

> Project Alpha prioritizes **safety and correctness** over feature velocity.
> Features that touch live trading, order execution, or risk management go
> through an extra review cycle — this is intentional.

## Security Vulnerabilities

**Do not** report security vulnerabilities on the public issue tracker. Instead:

- Email [security@project-alpha.example](mailto:security@project-alpha.example)
  with a description of the issue, steps to reproduce, and impact assessment.
- You should receive a response within 3 business days.
- If you have a fix, please **do not** attach it to the public issue tracker
  until it has been reviewed.

See also [SECURITY.md](SECURITY.md).

## Commercial Support

The MIT license covers the right to *use* the software but provides **no
warranty** (express or implied) of fitness for trading or merchantability. For:

- a **commercial support agreement**,
- **warranty or indemnity** coverage,
- a **white-label/OEM** license (including a trademark grant),
- **custom development** or integration (broker bridges, data feeds),

contact [support@project-alpha.example](mailto:support@project-alpha.example).
See also the [License Guide](docs/LICENSE_GUIDE.md).

---

## What is **not** covered

- Project Alpha is **research software** — not a financial advice platform.
  Trading decisions and outcomes are your responsibility.
- Support is provided on a **best-effort, community-supported** basis unless you
  purchase a commercial agreement.

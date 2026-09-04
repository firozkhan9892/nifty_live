# License Guide

## Summary

**Project Alpha** is released under the **MIT License** — a permissive license
that allows use, modification, distribution, and sublicensing for both
commercial and non-commercial purposes, provided the license text and
copyright notice are retained.

## What you can do

- ✅ Use Project Alpha for **personal** or **commercial** trading/research.
- ✅ Modify the source and build your own derivative system.
- ✅ Distribute your modified or unmodified copies.
- ✅ Include Project Alpha in a commercial product or service (e.g., a hedge
  fund's internal tools or a hosted SAAS offering).
- ✅ Sell a product that bundles or is built on top of Project Alpha.

## What the license requires

- You **must** keep the original **copyright notice** and **permission notice**
  (i.e., the `LICENSE` file) intact in every copy or substantial portion of the
  software.
- The software is provided **"as is"**, without warranty. The authors are **not
  liable** for any damages or financial losses arising from its use.

## What the license does **not** grant

- It does **not** grant trademark rights. "Project Alpha" and its logo are
  trademarks of the Project Alpha Team. Do not use the name/logo to endorse or
  promote your product without permission.
- It does **not** grant any warranty of fitness for trading, profitability, or
  merchantability. **You bear full responsibility for any trading decisions and
  financial outcomes.**

## Important — trading risk is yours alone

Licensing (the right to *run* the software) is separate from **trading risk**
(the risk of loss when placing real orders). The MIT license explicitly
contains **no warranty that the software will produce profitable results, will
not lose money, or is suitable for any particular purpose**.

- Always **backtest and paper-trade** before committing capital.
- Read [docs/SAFETY.md](SAFETY.md) and [docs/RISK.md](RISK.md).
- Never enable live trading (`enable_live_trading = true`) until you fully
  understand the strategies and have validated them.

## Using Project Alpha in your product

If you distribute a product that includes Project Alpha (in source or compiled
form), include the `LICENSE` file with your distribution, e.g.:

```
your-product/
├── LICENSES/
│   └── PROJECT_ALPHA_LICENSE   ← copy of Project Alpha's LICENSE
└── ...
```

If you modify Project Alpha and distribute the modified version, the modified
files must carry a notice that you changed them (recommended; not strictly
required by MIT but good practice).

## Commercial support / OEM

The MIT license covers the *software*. If you need:

- a **commercial support agreement**,
- **warranty or indemnity** not otherwise provided,
- a **white-label/OEM** license with a trademark grant,

please reach out — see [SUPPORT.md](../SUPPORT.md).

## Full license text

See [`LICENSE`](https://github.com/project-alpha/project-alpha/blob/main/LICENSE)
in the repository root.

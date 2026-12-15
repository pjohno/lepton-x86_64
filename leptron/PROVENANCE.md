# Provenance

Every file in this repository, and where it came from.

- "Original" means it was written for Leptron and is under the MIT licence in
  [LICENSE](LICENSE), Copyright (c) 2026 The Leptron contributors.
- A file derived from another project keeps that project's copyright and
  licence notice in its header. Its row names the source file and revision.

The test suite (`tests/test_self_contained.py`) fails if a file is missing
from this list.

| Path | Origin | Licence |
|---|---|---|
| `.github/workflows/ci.yml` | Original | MIT, The Leptron contributors |
| `.gitignore` | Original | MIT, The Leptron contributors |
| `CHANGELOG.md` | Original | MIT, The Leptron contributors |
| `INSTALL.md` | Original | MIT, The Leptron contributors |
| `LICENSE` | MIT licence text | n/a |
| `PROVENANCE.md` | Original | MIT, The Leptron contributors |
| `README.md` | Original | MIT, The Leptron contributors |
| `VERSION` | Original | MIT, The Leptron contributors |
| `bin/leptron` | Original | MIT, The Leptron contributors |
| `docs/cli.md` | Original | MIT, The Leptron contributors |
| `docs/layout.md` | Original | MIT, The Leptron contributors |
| `docs/runtime-interface.md` | Original | MIT, The Leptron contributors |
| `lib/leptron/__init__.py` | Original | MIT, The Leptron contributors |
| `lib/leptron/__main__.py` | Original | MIT, The Leptron contributors |
| `lib/leptron/cli.py` | Original | MIT, The Leptron contributors |
| `lib/leptron/installer.py` | Original | MIT, The Leptron contributors |
| `lib/leptron/installation.py` | Original | MIT, The Leptron contributors |
| `lib/leptron/runtime.py` | Original. Implements the client side of the `lepton-runtime` interface 1.0 specified in Lepton's `lepton-runtime.md` (lepton-x86_64, MIT) | MIT, The Leptron contributors |
| `lib/leptron/paths.py` | Original | MIT, The Leptron contributors |
| `lib/leptron/status.py` | Original | MIT, The Leptron contributors |
| `scripts/build-dist.py` | Original | MIT, The Leptron contributors |
| `scripts/build-dist.sh` | Original | MIT, The Leptron contributors |
| `scripts/install-preamble.sh` | Original | MIT, The Leptron contributors |
| `tests/fake-runtime/lepton-runtime` | Original | MIT, The Leptron contributors |
| `tests/fixtures/interface/` | Output of `lepton-runtime --json describe` and `verify`, captured from Lepton v0.5.0-separation-storage.1 (lepton-x86_64 commit 2f8de12); the tool folder replaced by a neutral path. Factual interface data, no code | n/a (captured data) |
| `tests/run-tests.py` | Original | MIT, The Leptron contributors |
| `tests/support.py` | Original | MIT, The Leptron contributors |
| `tests/test_cli.py` | Original | MIT, The Leptron contributors |
| `tests/test_status.py` | Original | MIT, The Leptron contributors |
| `tests/test_install.py` | Original | MIT, The Leptron contributors |
| `tests/test_runtime_client.py` | Original | MIT, The Leptron contributors |
| `tests/test_self_contained.py` | Original | MIT, The Leptron contributors |
| `tests/test_terms.py` | Original | MIT, The Leptron contributors |

## Background

Leptron was developed in the `leptron/` folder of
`github.com/pjohno/lepton-x86_64`, the x86_64 port of Valve's Lepton, before
moving to its own repository. Files written there for Leptron are original
Leptron code. When management code moves here from Lepton, it is listed here
with its source path and commit, and keeps Valve's notice (MIT, Copyright (c)
2026 Valve Corporation) or the port contributors' notice, as its source file
carries it.

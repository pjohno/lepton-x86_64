# Library format

Lepton's Library format module is the single authoritative implementation.
Leptron ships a read-only-oriented projection for marker and app-path
validation, the existing journal and candidate names, and the Library's
locking convention. Runtime-specific data, Android
execution, App Profile locking, protection, recovery and migrations are
outside this projection. The paired format tests use the same cases in
`tests/fixtures/library/` and can keep sharing those cases after extraction.

To synchronise, obtain the authoritative module from a reviewed Lepton
commit and supply that standalone Python file to the projection tool.

```sh
python3 scripts/sync-library-format.py /path/to/pinned-format.py
python3 scripts/sync-library-format.py --check /path/to/pinned-format.py
```

Review the generated diff and any new imports or definitions, update the pin
and attribution in [PROVENANCE.md](../PROVENANCE.md), and run the independent
and paired format tests. Earlier fixtures remain readable. Changes to
Runtime behavior take place in Lepton's authoritative code. Settings saved
by Leptron are separate from Library metadata.

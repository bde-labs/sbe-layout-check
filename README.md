# sbe-layout-check

Offline schema validator, layout checker, and hex message decoder for synthetic FIX SBE 1.0 fixtures.

[![Checks](https://github.com/bde-labs/sbe-layout-check/actions/workflows/checks.yml/badge.svg)](https://github.com/bde-labs/sbe-layout-check/actions/workflows/checks.yml) ![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue) ![Zero Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen) ![MIT License](https://img.shields.io/badge/license-MIT-green)

## Quickstart

Run directly with `uvx` or install with `pipx` (Python 3.9+, zero dependencies):

```sh
# Run without installing
uvx --from git+https://github.com/bde-labs/sbe-layout-check sbe-layout-check path/to/schema.xml path/to/case.json

# Or install as a CLI command
pipx install git+https://github.com/bde-labs/sbe-layout-check
sbe-layout-check --json path/to/schema.xml path/to/case.json

# Or clone the repository and run on bundled samples
git clone https://github.com/bde-labs/sbe-layout-check.git && cd sbe-layout-check
python3 -B -m sbe_layout_check --json samples/clean.xml samples/clean.json
```

The bundled synthetic sample exits 0:

```json
{"schema": "samples/clean.xml", "cases": ["samples/clean.json"], "ok": true, "finding_count": 0, "findings": []}
```

## Overview

This offline teaching and regression aid checks synthetic FIX SBE 1.0 schemas and hex-encoded messages. It is not a certified SBE decoder and is not trading advice. It uses only the Python standard library.

Run `python3 -B -m sbe_layout_check [--json] SCHEMA.xml [CASE.json ...]` or `bash check` for the tests. Clean inputs exit 0; schema, layout, decode, or version-skip findings exit 1; invalid XML, JSON, hex, or CLI options exit 2.

The checker validates schema rules (nullValue bounds, range checks, messageHeader, group dimensions, var-data composites, enums, sets, and section ordering), computes layout offsets and block lengths, decodes root fields, repeating groups, and variable-length data with SOFH or raw framing in little- or big-endian byte order, and verifies forward/backward version skips. The four required messageHeader members (`blockLength`, `templateId`, `schemaId`, `version`) must be on the wire, so `presence="constant"` on them is a schema-rules finding. Enum values and set choices with a `sinceVersion` above the active version (the lower of the wire and decoder versions) are not decoded; a message that carries one gets a version-skip finding. Malformed `minValue` or `maxValue` bounds get a schema-rules finding and are not applied while decoding. The FIX SBE MonthYear uint16 nullValue 65536 erratum illustrates why wire limits matter.

This tool covers synthetic test fixtures and core SBE 1.0 layout and decoding checks; it does not implement full FIX session protocols or production wire validation.

## Contributing

Bug reports, edge cases, and pull requests are welcome via [GitHub Issues](https://github.com/bde-labs/sbe-layout-check/issues) and [Discussions](https://github.com/bde-labs/sbe-layout-check/discussions). Run `bash check` before submitting changes.

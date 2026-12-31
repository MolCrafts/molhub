# Manifest schema

The canonical schema is
[`spec/manifest.schema.yaml`](https://github.com/MolCrafts/molhub/blob/master/spec/manifest.schema.yaml).
It validates the authored document; the generated registry envelope has a separate schema.

Required identity fields are kind, namespace, name, version, and title. Each artifact
requires role, filename, at least one locator, and at least one of published digest or size. License and
version DOI are enforced by the shared semantic validator. `format` and `media_type` declare byte
semantics for consumers such as Inspector.

Quote numeric version labels in YAML. For example, `version: "1.10"` names
a distinct pin from `version: "1.1"`. An unquoted number is rejected.
Targets are arrays of strings. YAML core treats `NO` as text, so
`graph_level: [NO]` preserves the chemical label. Quote boolean-like labels
such as `"true"`. File sizes must be positive integer byte counts.
Quoted locator paths retain trailing spaces in registry comparisons.

Run `npm run contract:check` to prove checked-in Python and TypeScript runtime copies match the source.

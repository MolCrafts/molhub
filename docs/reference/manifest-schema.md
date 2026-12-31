# Manifest schema

The canonical schema is
[`spec/manifest.schema.yaml`](https://github.com/MolCrafts/molhub/blob/master/spec/manifest.schema.yaml).
It validates the authored document; the generated registry envelope has a separate schema.

Required identity fields are kind, namespace, name, version, and title. Each artifact
requires role, filename, at least one locator, and at least one of published digest or size. License and
version DOI are enforced by the shared semantic validator. `format` and `media_type` declare byte
semantics for consumers such as Inspector.

Quote numeric version labels in YAML. For example, `version: "1.10"` names
a distinct pin from `version: "1.1"`. An unquoted number is rejected,
including overflow spellings such as `1e999`.
Targets are arrays of strings. YAML core treats `NO` as text, so
`graph_level: [NO]` preserves the chemical label. Quote boolean-like labels
such as `"true"`. Plain dates such as `version: 2026-01-01` are opaque text.
File sizes must be positive integer byte counts. Both `012` and `!!int 012`
mean decimal 12. YAML merges can inherit and override earlier mappings.
An explicit key may occur only once per mapping, including the merge key
`<<`. To combine two anchored mappings, write `<<: [*train, *test]`.
When both declare a size, the first mapping wins. An explicit `size` in
the receiving mapping overrides both. The TypeScript manifest and registry
writers quote ambiguous strings such as `"50e2025"` so they reload as text.

Omit optional fields when their value is unknown. For example, write
`size: 12` and omit `digest` when no checksum is published. Explicit
`digest: null` is invalid in an authored manifest. The aggregate registry
uses null for missing evidence. Python's `Manifest.authored_fields(entry)`
removes these placeholders and the aggregate coordinate when preparing
authored fields. Quoted locator paths retain trailing spaces in comparisons.

TypeScript's `ManifestValidator.parseYaml(text)` uses the same scalar and merge
rules as registry-tools. Pass its result to `new ManifestValidator().validate(...)`
to check the document against the manifest contract.

Run `npm run contract:check` to prove checked-in Python and TypeScript runtime copies match the source.

## HTTP artifact locators

Use a DNS host in ASCII, a dotted IPv4 address or a bracketed IPv6 address.
An explicit port must be a number from 1 through 65535, as in
`https://mirror.example.org:8443/qm9.xyz`. Omit credentials, encode spaces
as `%20`, and avoid backslashes, encoded path separators and `.` or `..`
path segments, including encoded dots. Clients validate these rules locally
before accepting a registry. An invalid locator raises `invalid_registry`
and leaves the current snapshot unchanged.

Pin Hugging Face model, dataset and space file URLs to a commit in the
`resolve/<commit>/` path, just as `hf://team/repo@<commit>/file` requires.
GitHub file URLs require a commit or a versioned release asset. Use 7–64
hexadecimal digits for these upstream commits. A trailing DNS dot or
different hostname capitalization does not change the pinning rules.

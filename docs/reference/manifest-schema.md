# Manifest schema

The canonical schema is
[`spec/manifest.schema.yaml`](https://github.com/MolCrafts/molhub/blob/master/spec/manifest.schema.yaml).
It validates the authored document; the generated registry envelope has a separate schema.

Required identity fields are kind, namespace, name, version, and title. Each artifact
requires role, filename, at least one locator, and at least one of published digest or size. The
version DOI is enforced by the shared semantic validator. `format` and `media_type` declare byte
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

## Kind profiles

An authored manifest and its aggregate entry can omit `profile`. Explicit null is invalid.
When present, the profile must match the enclosing kind and contain only the fields below.
Names must be nonempty. Arrays preserve order. An empty array or parameter map supplies
no evidence. Omit unknown optional values.

For a model with an artifact whose role is `main`, the following section declares the
interface, training sources, checkpoint and a published result.

```yaml
profile:
  kind: model
  framework: torch
  format: pt
  task: energy
  elements: [O, H]
  inputs: [{name: xyz, type: tensor, units: angstrom}]
  outputs: [{name: energy, type: scalar}]
  hyperparameters: {rate: 1e-3, bias: false, code: "007"}
  training_datasets: [dataset:lab/demo@v1]
  checkpoint_roles: [main]
  evaluations: [{metric: MAE, value: 0.2, unit: eV, reference: "doi:10.0000/demo"}]
```

All model fields shown are required. Each input and output needs a name and type.
Units are optional. Both lists must contain at least one item. Checkpoint roles must
be nonempty, unique and present among this manifest's artifacts. An evaluation requires
a metric, a finite number and a published reference. Both clients read large evaluation
values as IEEE 754 binary64, so integers above 9007199254740991 can round. Optional fields are `unit`,
`split` and `dataset`. Training and evaluation dataset references use full, pinned
dataset coordinates. Validation checks syntax and kind locally without looking up the pins.

Hyperparameter names are nonempty strings. Values can be strings, booleans or finite
numbers. Integer values must be within ±9007199254740991. Null, arrays and nested
objects are invalid. In manifest YAML, `on` and `yes` are text, `false` is boolean,
and `1e-3` is numeric. Quote names and values that look numeric or boolean to keep
them as strings, including identifiers with leading zeros. Mapping keys must be strings.
For example, use `{"001": 64, "false": 0.2}` to preserve those parameter names.
Both block and flow mappings support one merge key per mapping. Use `<<: [*a, *b]`
to combine defaults from two anchors. A merge accepts a mapping or an ordered
sequence of mappings. Aliases follow the same rule. A nested sequence such as
`<<: [[O, H]]` is invalid. Earlier sources win conflicts and explicit
fields override inherited values. Sources may themselves use merges. A quoted
`"<<"` is a literal string key. Repeating the merge key is invalid.

Explicit scalar tags follow YAML core rules even for defaults overridden by
another source or an explicit field. `!!int 012` means decimal 12, `0o12` means
octal 12 (decimal 10), and `!!bool 0` is invalid. Quote overflowing numbers such as `"1e999"` to store them as text.
Each artifact role must be a unique, nonempty string.
In Python the artifact mapping key must equal the file's declared role.

- A dataset requires `kind: dataset` and string arrays `domains`, `tasks`, `splits`,
  `roles` and `authors`. The string array `elements` and counts `sample_count` and
  `structure_count` are optional. Counts are integers from 0 to 9007199254740991.
- A plugin requires `kind: plugin`, strings `host`, `host_version` (a version range)
  and `package`, and string arrays `entry_points`, `capabilities` and `permissions`.
  At least one entry point is required. Inspection never installs or runs the package.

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

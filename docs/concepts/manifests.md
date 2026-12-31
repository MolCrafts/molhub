# Manifests

A manifest describes one coordinate and its files. Each artifact has a role, filename, ordered
locators, at least a published digest or byte size, and optional declared `format` and `media_type`.
Inspector support is decided from those byte semantics, never by guessing from the filename.

The digest is optional. When an upstream platform publishes one, copy its algorithm and value
verbatim. MolHub does not download a file merely to invent a digest for the registry.

Write the size in bytes as a positive integer up to 9,007,199,254,740,991
(the largest safe integer in JavaScript). Both SDKs treat `size: 4096.0` and
`size: 4096` as exactly 4096 bytes. Quoted numbers, booleans, nonfinite values
and fractional counts are invalid. Use lowercase `algorithm:hex` for a
digest. Omit unavailable fields in the authored manifest. An empty string or
explicit `null` is invalid there. Generated registry snapshots use `null` for
missing evidence.

Save YAML manifests and JSON registry snapshots as UTF-8. Declare each key
once per object, including inside artifacts and YAML merge sources. A YAML
artifact may inherit fields with `<<: *train` and override an inherited value
with `role: test`. Repeating an explicit key or the merge directive in the
same mapping is invalid. Escaped names such as `"r\u006fle"`
and `"role"` count as the same key. Quote date-shaped versions such as
`version: "2025-02-29"` to keep them as literal labels. A locator needs a
nonblank path after `://`, including for third-party schemes.

Python validates authored YAML before indexing the registry. Use only fields
listed in the schema, including inside each artifact and the `targets` object.
Quote numeric-looking strings such as `version: "1.0"` and `filename: "123"`.
Each target level is a list of strings, for example `graph_level: [energy]`.
Omit optional fields when absent. An unsupported key or malformed declaration
raises `InvalidManifest`. Project edits report `project_io_error` and leave
`molhub.toml` unchanged.

Use the [manifest schema](../reference/manifest-schema.md) and the website manifest builder. Approved
manifests live in `molhub-registry`; generated registry snapshots do not.

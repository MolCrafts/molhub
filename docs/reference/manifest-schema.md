# Manifest schema

The canonical schema is
[`spec/manifest.schema.yaml`](https://github.com/MolCrafts/molhub/blob/master/spec/manifest.schema.yaml).
It validates the authored document; the generated registry envelope has a separate schema.

Required identity fields are kind, namespace, name, version, and title. Each artifact
requires role, filename, at least one locator, and at least one of published digest or size. License and
version DOI are enforced by the shared semantic validator. `format` and `media_type` declare byte
semantics for consumers such as Inspector.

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

# Manifests

A manifest describes one coordinate and its files. Each artifact has a role, filename, ordered
locators, at least a published digest or byte size, and optional declared `format` and `media_type`.
Inspector support is decided from those byte semantics, never by guessing from the filename.

The digest is optional. When an upstream platform publishes one, copy its algorithm and value
verbatim. MolHub does not download a file merely to invent a digest for the registry.

Write a size as a positive integer in bytes, for example `size: 4`. Quoted numbers,
booleans and fractional counts are invalid. Use lowercase `algorithm:hex` for a
digest. Omit unavailable fields in the authored manifest. An empty string or
explicit `null` is invalid there. Generated registry snapshots use `null` for
missing evidence.

Use the [manifest schema](../reference/manifest-schema.md) and the website manifest builder. Approved
manifests live in `molhub-registry`; generated registry snapshots do not.

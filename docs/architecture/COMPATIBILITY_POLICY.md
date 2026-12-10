# integration-core: Compatibility & Versioning Policy

## Versions

There are two version identifiers:

| Identifier | Where | Meaning |
|---|---|---|
| Package version | `packages/integration_core/pyproject.toml`, `integration_core.__version__` | [Semantic Versioning](https://semver.org) for the distribution `integration-core` |
| Public API version | `integration_core.API_VERSION` (currently `"1"`) | Increments only on breaking changes to the public API defined in `PACKAGE_API.md` |

Release tags use the form `integration-core-vX.Y.Z` on the commit whose `pyproject.toml` carries that version.

### While the version is 0.x
- **Patch** (`0.1.x`): bug fixes and security fixes only. No public API changes.
- **Minor** (`0.x.0`): may add new names, fields with defaults, connectors, transforms or capabilities.
  - Breaking changes are allowed only when they are listed in the changelog section of the release notes, together with migration steps, and `API_VERSION` is bumped.
- Reaching `1.0.0` freezes API version `1` under full SemVer rules.

### From 1.0 on
- Breaking changes require a major version and a new `API_VERSION`.
- Deprecations come first: a `DeprecationWarning` is emitted for at least one minor release before removal.

## What is a breaking change

- Removing or renaming a public name, or a field, method or argument of one.
- Changing a default in a way that changes behaviour, for example retry counts, conflict-policy semantics or URL-policy strictness.
- Changing persisted or exchanged data contracts:
  - the `MappingSpec` JSON shape;
  - the `CanonicalRecord` envelope;
  - `ErrorCategory` values;
  - the `make_idempotency_key` derivation (it would break deduplication of in-flight work);
  - `content_hash` / `stable_json` output (it would make every record look changed);
  - the webhook signature format;
  - the `FernetEncryptionProvider` ciphertext / associated-data scheme (it would make stored credentials unreadable).
- Removing or renaming a registered transform op or connector type, or one of its config fields.
- Weakening a security control. This is never done silently; it always needs a release note.

## What is not breaking

- Adding new optional fields with defaults.
- Adding new names, transforms, connectors, capabilities, `ErrorCategory` members or `OutcomeStatus` values. Consumers must handle unknown enum values defensively.
- Changes to internal modules or `_private` names.
- Stricter validation that only rejects input that was already invalid or unsafe, for example closing an SSRF bypass.

## Consumer obligations (Project 2 and others)

1. Pin an exact commit SHA (or the matching release tag plus its SHA) in production. **Never depend on a floating branch.**
   ```
   integration-core @ git+https://github.com/GaurikMehrotra/enterprise-integration-data-migration-platform.git@COMMIT_SHA#subdirectory=packages/integration_core
   ```
2. Import only names listed in `PACKAGE_API.md`.
3. Assert compatibility at startup:
   ```python
   import integration_core
   assert integration_core.API_VERSION == "1", "integration-core API version mismatch"
   ```
4. To upgrade, read the release notes between the pinned and the new version. Then:
   - run your own contract tests (mapping fixtures, idempotency-key fixtures, credential decrypt round-trip);
   - bump the SHA in a dedicated change.
5. Do not monkey-patch core internals. If you need behaviour the core does not offer, extend it through the supported points:
   - custom connectors (subclass + registry / entry point);
   - custom transforms (`TransformRegistry.copy()` + `register`);
   - custom validators (`Validator` protocol);
   - the store protocols (`IdempotencyStore`, `RecordStateStore`, `CursorStore`, `DeadLetterSink`, `AuditSink`, `CredentialResolver`);
   - the `Authorizer` protocol;
   - `MetricsHook` and event listeners.

## Scope guard

The core stays domain-neutral. Contributions that add invoice, approval or payment logic, or any capability that
executes payments, are rejected. Such logic belongs in the consuming application, behind that application's own
approval controls.

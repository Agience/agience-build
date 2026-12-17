"""The release tooling's generic core: state-folder moves, the pipeline's lock files, mail-free
environments, commit-message writing, package versions, read-only git queries with bounded
calls, changelog entries, the public-text scan, the command shell a deployment runs its release steps
through, the bounded runner for every outside call a stage makes, the platform manifest and the
release gate. Nothing here names a deployment's hosts or settings; a
deployment states them once with `deployment.configure`, and a module that needs one before
that raises SettingsError.

A deployment pins one release of this package by version and commit, and imports it as
`platform_release`. `__version__` is the release; the pin is checked against it at import."""

__version__ = "2026.12.1"

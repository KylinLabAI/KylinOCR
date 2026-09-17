# build/ (was dist/)

The single output root is now `build/` (per the app-release-build-script-creator
contract): `scripts/build.py` redirects all build output into
`build/<platform>/<config>/{lib,include,pkg}`, and stages publishable artifacts
under `build/dist/`.

`dist/` is retained only for the standalone `scripts/package.sh` (native core
build) and is gitignored. Prefer `scripts/build.py` for all build/test/package/
publish flows.

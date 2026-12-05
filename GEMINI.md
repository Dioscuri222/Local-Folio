# Local-Folio Project Rules

## Auto Commit, Push & Deploy Rule
- **Always Commit & Push:** After completing and verifying any code, doc, or config change in `Local-Folio`, ALWAYS commit (atomic commits) and push to **GitHub** (`windows` + cherry-pick app changes to `main`) AND deploy to **Hugging Face Spaces** (`python C:\AI\Local-Folio\hf-space\deploy_hf.py`), **unless** the user explicitly says `"jangan push dulu"`.
- **"push" Shortcut:** Whenever the user says `"push"`, treat it as pushing to **both GitHub and Hugging Face Spaces** (plus triggering a new `win-v*` GitHub Release when code/build files changed).

## Auto Windows Release & Versioning Rule
- **Always Publish New Release on Push:** Every push that includes code, asset, dependency, or packaging changes must also bump the version defaults (`local_folio_server.py`, `build_exe.py`, `local_folio.spec`, `packaging/windows/local_folio.iss`) and push a new `win-vX.Y.Z` tag from `windows` so GitHub Releases always stays on the latest build (skip release tagging only for pure docs/rules-only changes or when the user says `"jangan push dulu"`).
- **SemVer Increment Convention (`X.Y.Z`):**
  - **`1.0.0` (Major):** Breaking changes or major architecture/UI overhauls.
  - **`0.1.0` (Secondary):** New user-facing features or multi-component additions.
  - **`0.0.1` (Minor):** Bug fixes, startup/performance optimizations, and small refinements.

# Local-Folio Project Rules

## Auto Commit, Push & Deploy Rule
- **Always Commit & Push:** After completing and verifying any code, doc, or config change in `Local-Folio`, ALWAYS commit (atomic commits) and push to **GitHub** (`windows` + cherry-pick app changes to `main`) AND deploy to **Hugging Face Spaces** (`python C:\AI\Local-Folio\hf-space\deploy_hf.py`), **unless** the user explicitly says `"jangan push dulu"`.
- **"push" Shortcut:** Whenever the user says `"push"`, treat it as pushing to **both GitHub and Hugging Face Spaces**.

# M03 provider discovery and host smoke

Discovery basis: configured `openai-curated` marketplace commit `981b02c0c44058b595f3b4180002c3ae3c806d40`, plus actual installed Daddy/Claude skill manifests. [Provider inventory](provider-inventory.json) enumerates source-specific skills, local MCP registrations and documented connector surfaces with hashes, license evidence, permissions, egress, fallback and unverified boundaries. Proprietary implementations and OAuth material are not copied.

## Observed operations

- `codex plugin add superpowers@openai-curated --json`: exit 0; installed manifest 6.3.0 at cache revision 981b02c0. The separately registered Claude copy is 7.0.2, not the same pin.
- `codex plugin add codex-security@openai-curated --json`: exit 0; manifest 0.1.33, auth policy ON_USE. Installation does not establish scanner activation or account access.
- `codex plugin add openai-developers@openai-curated --json`: exit 0; manifest 1.2.3, auth policy ON_INSTALL. No API key creation, deployment or connector operation was performed.
- Each install result is preserved in its `*-install.json`. Independent inventory compared installed selected hashes and tracked file contents against the marketplace source (Superpowers 73 files, Security 194, Developers 30).
- `gh api repos/cognetheus/daddy-reviews --jq '{full_name,private,default_branch,permissions}'`: exit 0, public repository, main, read access. This checks the current gh identity's access; it is not the SSH identity or write permission. No GitHub connector tools are exposed in this session.
- Claude 2.1.339 was discovered in the editor extension at `~/.vscode/extensions/anthropic.claude-code-2.1.339-darwin-arm64/resources/native-binary/claude`; `--version` and `auth status` succeeded. [Sanitized auth status](claude-auth-status.json) records no identity or credential.
- [Runtime smoke](claude-runtime-smoke.json): actual CLI run in an empty temporary directory, print mode, safe-mode, restricted mode, strict empty MCP configuration, no tools and no persisted session. Prompt: return `DADDY_RUNTIME_READY`. Exit 0; one successful turn, 3,596ms, CLI-reported list-price cost $0.0184738 within a $0.50 cap. Model identified by the runtime as `claude-opus-5-5`. This is host availability proof, not native specialist/challenger review proof. Exact options and token counters are in the artifact.

No new provider tools appeared in the current Codex session after package installs. Use installed instructional skills through available host tools; keep live tool execution explicitly unverified until it is observed. Context7 remains a registered Claude remote integration whose authentication/schema/calls are unverified. Hosted catalogs cannot be fully enumerated from local source.

## Startup boundaries

Superpowers declares no hooks in its Codex manifest. OpenAI Developers' local stdio server registers a confirmation tool and does not create keys at startup; hosted Platform capabilities remain separately permissioned. Codex Security startup can choose a Node runtime, probe SQLite and load native code and compressed bundled JavaScript; its manifest permits broad provider/cloud environment variable names. No scanner server or scan was started in this slice. Before M10 runtime testing use minimized credentials, explicit scope and bounded lifecycle; do not infer safety or scan completion from installation hashes.

M03 status remains **partial**. Full per-capability host tests, hosted catalogs/auth, safe unavailable-tool routing and product-native execution are not yet complete. Current tools enable further M02/M09A work; this evidence does not graduate G1/G3/G4.

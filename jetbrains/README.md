# prodproxy for JetBrains IDEs

A small plugin for IntelliJ IDEA, PyCharm, GoLand, WebStorm and the other JetBrains IDEs (2025.2 and later). It adds
**Tools > Set Up prodproxy**, which:

- finds `uvx` (also where uv's installers put it, since an IDE started from the Dock doesn't see the shell's PATH), and
  if uv is missing, says so with a link to install it;
- adds a `prodproxy` server (`uvx prodproxy mcp`) to the project's `.mcp.json` for Claude Code and
  `.junie/mcp/mcp.json` for Junie, keeping every other server in those files;
- copies the same JSON for AI Assistant, which has no public API for this yet, and opens its Model Context Protocol
  settings to paste it.

On opening a project without prodproxy, it offers setup once. It never writes anything unless you ask.

## Build

```bash
cd jetbrains
./gradlew buildPlugin      # build/distributions/prodproxy-jetbrains-<version>.zip
./gradlew verifyPlugin     # checks it against the recommended IDE versions
```

To try it: Settings > Plugins > the gear > Install Plugin from Disk, and pick the zip. CI builds and verifies it on
every change (`.github/workflows/jetbrains.yml`); the zip is attached to each run.

## Publishing

The plugin is on the JetBrains Marketplace: [https://plugins.jetbrains.com/plugin/37600-prodproxy](https://plugins.jetbrains.com/plugin/37600-prodproxy). Install it from Settings > Plugins > Marketplace,
searching for prodproxy.

The first upload to the Marketplace was made by hand from the zip. After
that, with a Marketplace token saved as the `JETBRAINS_MARKETPLACE_TOKEN` secret, run the *JetBrains plugin* workflow
by hand with *publish* ticked.

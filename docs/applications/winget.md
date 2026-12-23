# `winget` (Windows Package Manager)

> Official Windows package manager used by `mws` to auto-install missing CLI prerequisites (`git`, `gh`, `cloudflared`, `ngrok`) on Windows.

## Application Metadata

| Property | Details |
| :--- | :--- |
| **Category** | Package Manager |
| **Platform** | Windows 10/11 (built-in App Installer) |
| **Install / Prerequisite** | Included with Windows App Installer (`winget` on `PATH`) |
| **Used By (`mcp-win-stdio`)** | `src/mcp_win_stdio/cli.py`, `src/mcp_win_stdio/core/tunnel.py` |

## Commands & Flags Used

| Command / Flag | Attributes & Description |
| :--- | :--- |
| `winget install --id Git.Git -e` | Installs Git for Windows (`mws` setup wizard & `doctor` guidance). |
| `winget install --id GitHub.cli -e` | Installs GitHub CLI (`gh`) (`mws` setup wizard & `doctor` guidance). |
| `winget install --id Cloudflare.cloudflared` | Auto-installs Cloudflare Tunnel CLI in `MwsTunnelManager.try_install_cloudflared()`. |
| `winget install --id Ngrok.Ngrok` | Auto-installs ngrok CLI when `mws tunnel --provider ngrok` cannot find `ngrok`. |


## Full CLI Reference

### `winget --help`

Local snapshot captured from installed Windows Package Manager.

```text
Windows Package Manager v1.30.320
© 2026 Microsoft. All rights reserved.

The winget command line utility enables installing applications and other packages from the command line.

usage: winget  [<command>] [<options>]

The following commands are available:
  install    Installs the given package
  show       Shows information about a package
  source     Manage sources of packages
  search     Find and show basic info of packages
  list       Display installed packages
  upgrade    Shows and performs available upgrades
  uninstall  Uninstalls the given package
  hash       Helper to hash installer files
  validate   Validates a manifest file
  settings   Open settings or set administrator settings
  features   Shows the status of experimental features
  export     Exports a list of the installed packages
  import     Installs all the packages in a file
  pin        Manage package pins
  configure  Configures the system into a desired state
  download   Downloads the installer from a given package
  repair     Repairs the selected package
  dscv3      DSC v3 resource commands
  mcp        MCP information

For more details on a specific command, pass it the help argument. [-?]

The following options are available:
  -v,--version                Display the version of the tool
  --info                      Display general info of the tool
  -?,--help                   Shows help about the selected command
  --wait                      Prompts the user to press any key before exiting
  --logs,--open-logs          Open the default logs location
  --output-locale             Locale to use for the output of this command (BCP47 format)
  --verbose,--verbose-logs    Enables verbose logging for winget
  --nowarn,--ignore-warnings  Suppresses warning outputs
  --disable-interactivity     Disable interactive prompts
  --proxy                     Set a proxy to use for this execution
  --no-proxy                  Disable the use of proxy for this execution

More help can be found at: https://aka.ms/winget-command-help
```

### `winget install --help`

Subcommand used by `mws` to auto-install `git`, `gh`, `cloudflared`, and `ngrok`.

```text
Windows Package Manager v1.30.320
© 2026 Microsoft. All rights reserved.

Installs the selected package, either found by searching a configured source or directly from a manifest. By default, the query must case-insensitively match the id, name, or moniker of the package. Other fields can be used by passing their appropriate option. By default, install command will check package installed status and try to perform an upgrade if applicable. Override with --force to perform a direct install.

usage: winget install [[-q] <query>...] [<options>]

The following command aliases are available:
  add

The following arguments are available:
  -q,--query                           The query used to search for a package

The following options are available:
  -m,--manifest                        The path to the manifest of the package
  --id                                 Filter results by id
  --name                               Filter results by name
  --moniker                            Filter results by moniker
  -v,--version                         Use the specified version; default is the latest version
  -s,--source                          Find package using the specified source
  --scope                              Select install scope (user or machine)
  -a,--architecture                    Select the architecture
  --installer-type                     Select the installer type
  -e,--exact                           Find package using exact match
  -i,--interactive                     Request interactive installation; user input may be needed
  -h,--silent                          Request silent installation
  --locale                             Locale to use (BCP47 format)
  -o,--log                             Log location (if supported)
  --custom                             Arguments to be passed on to the installer in addition to the defaults
  --override                           Override arguments to be passed on to the installer
  -l,--location                        Location to install to (if supported)
  --ignore-security-hash               Ignore the installer hash check failure
  --allow-reboot                       Allows a reboot if applicable
  --skip-dependencies                  Skips processing package dependencies and Windows features
  --dependencies-only                  Installs only the dependencies of the package
  --ignore-local-archive-malware-scan  Ignore the malware scan performed as part of installing an archive type package from local manifest
  --dependency-source                  Find package dependencies using the specified source
  --accept-package-agreements          Accept all license agreements for packages
  --no-upgrade                         Skips upgrade if an installed version already exists
  --header                             Optional Windows-Package-Manager REST source HTTP header
  --authentication-mode                Specify authentication window preference (silent, silentPreferred, or interactive)
  --authentication-account             Specify the account to be used for authentication
  --accept-source-agreements           Accept all source agreements during source operations
  -r,--rename                          The value to rename the executable file (portable)
  --uninstall-previous                 Uninstall the previous version of the package during upgrade
  --force                              Direct run the command and continue with non security related issues
  --ignore-unavailable                 Ignore unavailable packages
  -?,--help                            Shows help about the selected command
  --wait                               Prompts the user to press any key before exiting
  --logs,--open-logs                   Open the default logs location
  --output-locale                      Locale to use for the output of this command (BCP47 format)
  --verbose,--verbose-logs             Enables verbose logging for winget
  --nowarn,--ignore-warnings           Suppresses warning outputs
  --disable-interactivity              Disable interactive prompts
  --proxy                              Set a proxy to use for this execution
  --no-proxy                           Disable the use of proxy for this execution

More help can be found at: https://aka.ms/winget-command-install
```

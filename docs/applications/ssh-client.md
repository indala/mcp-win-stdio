# `ssh` (Local OpenSSH Client)

> Local OpenSSH client binary checked by `mws` diagnostics and `mcp-win-stdio-ssh` CLI setup (runtime SSH transport itself uses Python `paramiko`).

## Application Metadata

| Property | Details |
| :--- | :--- |
| **Category** | Networking & Remote CLI |
| **Platform** | Windows / macOS / Linux |
| **Install / Prerequisite** | Built into Windows 10/11 (OpenSSH Client optional feature), macOS, and most Linux distributions |
| **Used By (`mcp-win-stdio`)** | `src/mcp_win_stdio/cli.py`, `packages/mcp-win-stdio-ssh/src/mcp_win_stdio/ssh/cli.py` |

## Checks & Usage

| Command / Check | Attributes & Description |
| :--- | :--- |
| `shutil.which("ssh")` | Verifies OpenSSH client availability during `mws` doctor/status checks and `mws-ssh` setup. |
| `~/.ssh/config` | Parsed by `paramiko.SSHConfig` for host aliases, ports, users, and identity files. |


## Full CLI Reference

### `ssh -V` & `ssh -?`

Snapshot: `ssh.exe : OpenSSH_for_Windows_9.5p2, LibreSSL 3.8.2`

```text
ssh.exe : unknown option -- ?
At line:7 char:18
+         $text = (& $cmd @argsList 2>&1 | Out-String)
+                  ~~~~~~~~~~~~~~~~~~~~~
    + CategoryInfo          : NotSpecified: (unknown option -- ?:String) [], RemoteException
    + FullyQualifiedErrorId : NativeCommandError
 
usage: ssh [-46AaCfGgKkMNnqsTtVvXxYy] [-B bind_interface] [-b bind_address]
           [-c cipher_spec] [-D [bind_address:]port] [-E log_file]
           [-e escape_char] [-F configfile] [-I pkcs11] [-i identity_file]
           [-J destination] [-L address] [-l login_name] [-m mac_spec]
           [-O ctl_cmd] [-o option] [-P tag] [-p port] [-Q query_option]
           [-R address] [-S ctl_path] [-W host:port] [-w local_tun[:remote_tun]]
           destination [command [argument ...]]
```

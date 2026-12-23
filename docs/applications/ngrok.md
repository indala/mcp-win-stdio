# `ngrok`

> Alternative HTTPS tunnel provider (`--provider ngrok`) with optional custom `--domain` support.

## Tool Metadata

| Property | Details |
| :--- | :--- |
| **Category** | External CLI & Binary |
| **Install / Prerequisite** | `winget install --id Ngrok.Ngrok` (or `brew install ngrok/ngrok/ngrok`) |
| **Used By (`mcp-win-stdio`)** | `src/mcp_win_stdio/core/tunnel.py`, `src/mcp_win_stdio/cli.py`, `src/mcp_win_stdio/core/config.py` |

## Subcommands, Flags & Environment Variables

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| `ngrok http <port> [--domain <domain>]` | `subcommand` · Starts an HTTP/HTTPS tunnel forwarding public traffic to local port (`start_ngrok_tunnel()`). |
| `ngrok --version` (`-v`) | `flag` · Prints installed ngrok CLI version. |
| `ngrok config add-authtoken <token>` | `subcommand` · Saves ngrok authtoken required for tunnel creation. |
| `ngrok tcp <port>` / `ngrok tls` / `ngrok start` | `subcommand` · TCP/TLS tunnels or named tunnels from config. |
| `--config <paths>` | `flag` · Path(s) to ngrok YAML config files. |
| `http://localhost:4040` | `local web UI` · ngrok local inspection & tunnel status interface. |


## Full CLI Reference

### `ngrok version` & `ngrok help`

Snapshot: `ngrok version 3.39.13`

```text
NAME:
  ngrok - tunnel local ports to public URLs and inspect traffic

USAGE:
  ngrok [command] [flags]

DESCRIPTION: 
  ngrok puts network services, apps and APIs online.

  ngrok exposes local networked services behinds NATs and firewalls to the
  public internet over a secure tunnel. Share local websites, build/test
  webhook consumers and self-host personal services.
  Detailed help for each command is available by adding '--help' to any command or with
  the 'ngrok help' command.

  Open https://dashboard.ngrok.com/traffic-inspector to inspect traffic through your endpoints.


EXAMPLES: 
  # forward http traffic from assigned public URL to local port 80
  ngrok http 80

  # choose a URL instead of random assignment
  ngrok http 8080 --url https://baz.ngrok.dev

  # manipulate traffic to your endpoint with a traffic policy file
  ngrok http 8080 --url https://baz.ngrok.dev --traffic-policy-file tp.yml

  # forward to another address on the network instead of a local port
  ngrok http foo.local:3000

  # forward to a local https server
  ngrok http https://localhost:8443

  # forward TCP traffic (e.g. ssh) with an assigned public address
  ngrok tcp 22

  # load balance (in two terminals)
  ngrok http 80 --url https://api.example.com --pooling-enabled
  ngrok http 80 --url https://api.example.com --pooling-enabled

  # privately connect a service to the ngrok cloud.
  # then forward traffic from other endpoints in your account to it
  ngrok http 80 --url https://svc.internal
  ngrok tcp 5432 --url tcp://postgres.internal:5432

  # make your endpoint url addressable only from k8s clusters
  # where you've installed the ngrok k8s operator
  ngrok http 80 --url https://example.namespace --binding kubernetes

  # start multiple endpoints defined in the config file
  ngrok start foo bar baz

COMMANDS:
  api                            use ngrok agent as an api client
  completion                     generates shell completion code for bash or zsh
  config                         update or migrate ngrok's configuration file
  credits                        prints author and licensing information
  diagnose                       diagnose connection issues
  help                           Help about any command
  http                           start an HTTP tunnel
  service                        run and control an ngrok service on a target operating system
  start                          start endpoints or tunnels by name from the configuration file
  tcp                            start a TCP tunnel
  tls                            start a TLS tunnel
  update                         update ngrok to the latest version
  version                        print the version string

OPTIONS:
      --config strings    path to config files; they are merged if multiple
  -h, --help              help for ngrok
      --metadata string   opaque user-defined metadata for the tunnel session
  -v, --version           version for ngrok
```

### `ngrok http --help`

Subcommand flags used by `mws tunnel --provider ngrok`.

```text
NAME:
  http - start an HTTP tunnel

USAGE:
  ngrok http [address:port | port] [flags]

DESCRIPTION: 
  Forward HTTP traffic from an ngrok endpoint URL to a local port, address
  or URL.

  The ngrok agent creates secure TLS connections to the ngrok cloud gateway
  over which it creates an endpoint with a URL and forwards traffic received
  on that URL over the TLS connections to the agent and then on to your local
  service.

  Specify a Traffic Policy to configure the ngrok cloud service to apply auth,
  routing, security or other handling of the incoming HTTP traffic.

  If you are not forwarding traffic to an http(s) server, use
  `ngrok tcp` or `ngrok tls` instead.

EXAMPLES: 
  # forward traffic from a randomly assigned URL to port 8080
  ngrok http 8080

  # forward to another host on the network with a host:port address
  ngrok http servername.local:9000

  # forward to an https server
  ngrok http https://localhost:8443

  # choose your endpoint URL instead of it being assigned
  ngrok http 8080 --url htps://bar.ngrok.dev 80

  # choose an endpoint URL on your own domain (requires a DNS CNAME)
  ngrok http 3000 --url https://api.example.com

  # add Traffic Policy config for auth, security, routing + more
  ngrok http 80 --url https://example.ngrok.app --traffic-policy-file tp.yml

  # load balance between endpoints (run in two terminals)
  ngrok http 8081 --url https://your-api.ngrok.app --pooling-enabled
  ngrok http 8080 --url https://your-api.ngrok.app --pooling-enabled

  # forward to a file URL to serve files from a directory
  ngrok http file:///var/log

OPTIONS:
      --authtoken string                 ngrok.com authtoken identifying a user
      --binding strings                  ingress binding for an agent endpoint
      --config strings                   path to config files; they are merged if multiple
      --description string               user editable description about this endpoint
  -h, --help                             help for http
      --inspect                          enable/disable http introspection (default true)
      --log string                       path to log file, 'stdout', 'stderr' or 'false' (default "false")
      --log-format string                log record format: 'term', 'logfmt', 'json' (default "term")
      --log-level string                 logging level: 'debug', 'info', 'warn', 'error', 'crit' (default "info")
      --metadata string                  metadata about this endpoint
      --name string                      user supplied name for this endpoint
      --pooling-enabled                  whether this endpoint can be pooled
      --traffic-policy-file string       path to traffic policy configuration YAML or JSON file, e.g. './path/to/policy.yml'
      --traffic-policy-url string        URL to traffic policy configuration YAML or JSON file, e.g. 'https://example.com/policy.yml'
      --upstream-proxy-protocol string   version of proxy proto to use with this tunnel, empty if not unused
      --upstream-tls-verify              enables TLS verification of server TLS certificates
      --upstream-tls-verify-cas string   path to CA cert to use to verify server certs
      --url string                       host endpoint on a URL
```

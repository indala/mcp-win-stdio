# `gh (GitHub CLI)`

> Official GitHub CLI used for PRs, issues, CI workflow runs, releases, gists, code search, and GitHub API requests.

## Tool Metadata

| Property | Details |
| :--- | :--- |
| **Category** | External CLI & Binary |
| **Install / Prerequisite** | `winget install --id GitHub.cli -e` |
| **Used By (`mcp-win-stdio`)** | `packages/mcp-win-stdio-git/src/mcp_win_stdio/git/server.py`, `cli.py`, `guide.py`, `src/mcp_win_stdio/cli.py` |

## Subcommands, Flags & Environment Variables

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| `gh auth status` / `gh auth switch` | `subcommand` · Check GitHub login status and switch accounts (`gh_auth_status`, `gh_switch_account`). |
| `gh pr list` / `view` / `diff` / `checkout` | `subcommand` · Inspect and check out Pull Requests (`gh_pr_list`, `gh_pr_view`, `gh_pr_diff`, `gh_pr_checkout`). |
| `gh pr create` / `review` / `merge` / `close` / `reopen` | `subcommand` · Create PRs (`pr_quickstart`) and run lifecycle actions (`gh_pr_action`). |
| `gh pr checks [--watch]` | `subcommand` · Inspect CI/CD check runs and status for a PR (`gh_pr_checks`). |
| `gh issue list` / `view` / `create` / `comment` | `subcommand` · Manage GitHub issues (`gh_issue_list`, `gh_issue_view`, `gh_issue_create`, `gh_issue_comment`, `issue_start_work`). |
| `gh run list` / `gh run view` | `subcommand` · Inspect GitHub Actions workflow runs (`gh_run_status`, `repo_overview`). |
| `gh release list` / `gh release create` | `subcommand` · List and publish releases (`gh_release_list`, `gh_release_create`). |
| `gh gist create` | `subcommand` · Create public/secret GitHub gists (`gh_gist_create`). |
| `gh search` | `subcommand` · Search GitHub repos, issues, PRs, and code (`gh_search`). |
| `gh api <endpoint>` | `subcommand` · Authenticated REST/GraphQL GitHub API calls (`gh_api`, `gh_pr_review_comments`). |
| `GH_PROMPT_DISABLED=1` | `env variable` · Set by `run_gh_command()` to enforce non-interactive execution. |


## Full CLI Reference

### `gh --version` & `gh --help`

Snapshot: `gh version 2.108.0 (2026-12-16)`

```text
Work seamlessly with GitHub from the command line.

USAGE
  gh <command> <subcommand> [flags]

CORE COMMANDS
  auth:          Authenticate gh and git with GitHub
  browse:        Open repositories, issues, pull requests, and more in the browser
  codespace:     Connect to and manage codespaces
  discussion:    Work with GitHub Discussions (preview)
  gist:          Manage gists
  issue:         Manage issues
  org:           Manage organizations
  pr:            Manage pull requests
  project:       Work with GitHub Projects.
  release:       Manage releases
  repo:          Manage repositories
  skill:         Install and manage agent skills (preview)

GITHUB ACTIONS COMMANDS
  cache:         Manage GitHub Actions caches
  run:           View details about workflow runs
  workflow:      View details about GitHub Actions workflows

ALIAS COMMANDS
  co:            Alias for "pr checkout"

ADDITIONAL COMMANDS
  agent-task:    Work with agent tasks (preview)
  alias:         Create command shortcuts
  api:           Make an authenticated GitHub API request
  attestation:   Work with artifact attestations
  completion:    Generate shell completion scripts
  config:        Manage configuration for gh
  copilot:       Run the GitHub Copilot CLI (preview)
  event:         Listen to GitHub events (preview)
  extension:     Manage gh extensions
  gpg-key:       Manage GPG keys
  label:         Manage labels
  licenses:      View third-party license information
  preview:       Execute previews for gh features
  ruleset:       View info about repo rulesets
  search:        Search for repositories, issues, and pull requests
  secret:        Manage GitHub secrets
  ssh-key:       Manage SSH keys
  status:        Print information about relevant issues, pull requests, and notifications across repositories
  variable:      Manage GitHub Actions variables

HELP TOPICS
  accessibility: Learn about GitHub CLI's accessibility experiences
  actions:       Learn about working with GitHub Actions
  environment:   Environment variables that can be used with gh
  exit-codes:    Exit codes used by gh
  formatting:    Formatting options for JSON data exported from gh
  mintty:        Information about using gh with MinTTY
  reference:     A comprehensive reference of all gh commands
  telemetry:     Information about telemetry in gh

FLAGS
  --help[=true|false]      Show help for command
  --version[=true|false]   Show gh version

EXAMPLES
  $ gh issue create
  $ gh repo clone cli/cli
  $ gh pr checkout 321

LEARN MORE
  Use `gh <command> <subcommand> --help` for more information about a command.
  Read the manual at https://cli.github.com/manual
  Learn about exit codes using `gh help exit-codes`
  Learn about accessibility experiences using `gh help accessibility`
```

# An alias with one of these names would break `name() {...}` definitions and would shadow the
# function afterwards, so drop such aliases first and define with the `function` keyword.
unalias toad-claude toad-codex toad-agy toad-grok toad-opencode opencode 2>/dev/null || :
function _toad_acp {
  local agent="$1" title="$2" dir=.
  shift 2
  # A first argument that is not a flag is the project directory; everything after it goes to Toad.
  if (( $# )) && [[ "$1" != -* ]]; then
    [[ -n "$1" ]] && dir="$1"
    shift
  fi
  command toad acp "$agent" -t "$title" "$dir" "$@"
}

function _claude_skills_refresh {
  # A failed or missing refresh must not stop the launch, including under `setopt errexit`.
  if [ -x "$HOME/.claude-skills/bin/refresh" ]; then "$HOME/.claude-skills/bin/refresh" >&2 || :; fi
}

function toad-claude   { _toad_acp "claude-agent-acp" "Claude Code" "$@"; }
function toad-codex    { _toad_acp "codex-acp" "Codex" "$@"; }
function toad-agy      { _toad_acp "agy acp" "Antigravity" "$@"; }
function toad-grok     { _toad_acp "grok agent stdio" "Grok Build" "$@"; }
function toad-opencode { _claude_skills_refresh; _toad_acp "opencode acp" "OpenCode" "$@"; }

# Refresh claude-skills before OpenCode starts a session. Help, version, completions and
# management subcommands start no session, so they skip the refresh.
function opencode {
  local arg refresh=1
  for arg in "$@"; do
    case "$arg" in
      --) break ;;
      -h|--help|-v|--version|--completions|--completions=*) refresh=0; break ;;
    esac
  done
  case "${1:-}" in
    debug|auth|models|stats|plugin|mcp|service|upgrade|update|uninstall|reload|api|session|machine|pair) refresh=0 ;;
  esac
  (( refresh )) && _claude_skills_refresh
  command opencode "$@"
}

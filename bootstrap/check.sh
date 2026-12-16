#!/usr/bin/env zsh
# Assert a configured machine has what the flake promises:
#   ~/skill-issue/bootstrap/check.sh   (or the Mac checkout's path)
# Exits non-zero and names each failure.

# The shell checks need the real shell: an interactive zsh login shell. Started
# any other way (bash, sh, a plain ./check.sh), re-run inside one.
if [ -z "${ZSH_VERSION:-}" ] || ! [[ -o interactive ]]; then
    exec zsh -lic "source '$(cd "$(dirname "$0")" && pwd)/check.sh'"
fi

fails=0
pass() { print -r -- "ok    $1"; }
fail() { print -r -- "FAIL  $1"; fails=$((fails + 1)); }
check() { local name=$1; shift; if "$@" >/dev/null 2>&1; then pass "$name"; else fail "$name"; fi; }

# Every CLI the flake installs. Each must exist and resolve into the Nix store:
# a leftover Homebrew, mise or curl-installed copy earlier on PATH would win in
# every shell without anyone noticing.
tools=(rg fd jq bat eza fzf zoxide starship atuin carapace direnv delta mergiraf
    gh git git-lfs node pnpm bun uv herdr agent-browser ffmpeg forge cast anvil
    linear prek tmux nh nvd claude)
[[ $OSTYPE == darwin* ]] && tools+=(aws bw , nix-locate)
for tool in $tools; do
    check "$tool: installed, from nix" eval '[[ ${commands[$tool]:A} == /nix/store/* ]]'
done

# Wiring that broke before, in the old setup.
check "zsh: compinit ran once, compdef exists" whence -w compdef
check "zsh: atuin owns Ctrl-R" eval '[[ $(bindkey "^R") == *atuin* ]]'
check "zsh: worktree helpers loaded" whence -w wt
check "git: delta is the diff pager" eval '[[ $(git config pager.diff) == *delta* ]]'
check "git: mergiraf merge driver" git config merge.mergiraf.driver
# check-attr needs a repository; the global attributes file applies to any.
check "git: every path merges with mergiraf" eval '_r=$(mktemp -d) && git init -q "$_r" && [[ $(git -C "$_r" check-attr merge -- x.rs) == *mergiraf ]]; _s=$?; rm -rf "$_r"; return $_s'
check "git: gh credential helper" eval '[[ $(git config --get-all credential.https://github.com.helper) == *gh* ]]'
check "git: ~/.gitconfig.local included" eval '[[ $(git config --show-origin --get-all include.path) == *gitconfig.local* ]]'
check "ssh: config.local included" eval 'grep -q "^Include .*~/.ssh/config.local" ~/.ssh/config'
check "ssh: sockets dir" test -d ~/.ssh/sockets
check "rg: config file in use" test -r "$RIPGREP_CONFIG_PATH"
check "repo tools linked" test -x ~/.local/bin/git-id
check "claude: repo skills installed" test -r ~/.claude/skills/bx-boxes/SKILL.md
check "claude: pstack plugin installed" jq -e '.plugins["pstack@cursor-plugins"]' ~/.claude/plugins/installed_plugins.json
check "claude: thermos plugin installed" jq -e '.plugins["thermos@skill-issue"]' ~/.claude/plugins/installed_plugins.json
check "claude: pstack rules linked" test -r ~/.claude/rules/pstack-models.md -a -r ~/.claude/rules/pstack-local.md
if (( $+commands[codex] )); then
    check "codex: pstack plugin installed" grep -qF '[plugins."pstack@cursor-plugins"]' ~/.codex/config.toml
    check "codex: pstack skills user-invoked only" eval '(( $(ls ~/.codex/plugins/cache/cursor-plugins/pstack/*/skills/*/agents/openai.yaml | wc -l) > 50 ))'
    check "codex: global instructions" grep -qxF '# Subagent orchestration' ~/.codex/AGENTS.md
    for profile in ~/.t3/userdata/providers/codex/*/shadow(N/); do
        check "t3code: codex profile ${profile:h:t} has instructions" test -r "$profile/AGENTS.md"
    done
fi
if (( $+commands[agy] )); then
    check "agy: pstack plugin enabled" eval 'agy plugin list | grep -q "pstack (enabled"'
    for profile in ~/.t3/userdata/providers/antigravity/*(N/); do
        check "t3code: antigravity profile ${${profile:t}[1,12]} sees pstack" eval 'GEMINI_HOME=$profile agy plugin list | grep -q "pstack (enabled"'
    done
fi
if [[ $OSTYPE == darwin* ]]; then
    check "claude-artifacts: linked" test -x ~/.local/bin/claude-artifacts
    # headersHelper for the claude.ai connectors registered in ~/.claude.json.
    check "claude-mcp-headers: linked" test -x ~/.local/bin/claude-mcp-headers
    # claude-artifacts and the connectors read CLIProxy's claude.ai token through it.
    check "claude-mcp-headers: resolves a claude.ai token (see claude-mcp-headers --help)" eval '~/.local/bin/claude-mcp-headers | jq -e ".Authorization"'
    # Herdr UI's phone remote and its device list reach this Mac through Tailscale.
    check "tailscale: connected to the tailnet" eval 'tailscale status --json | jq -e ".BackendState == \"Running\""'
    # Runs .herdr/automations/bx-refresh.luau, which keeps the Boat snapshots current.
    check "herdr-automate: daemon running as a service" eval '/Applications/Herdr.app/Contents/MacOS/herdr-automate status --json | jq -e ".daemon.running and .daemon.service"'
    check "herdr-automate: bx-refresh approved" eval '/Applications/Herdr.app/Contents/MacOS/herdr-automate status --json | jq -e "any(.scripts[]; .name == \"bx-refresh\" and .state != \"awaiting-approval\")"'
fi
if [[ $OSTYPE == linux* ]]; then
    check "playwright: browsers outside ~/.cache" eval '[[ $PLAYWRIGHT_BROWSERS_PATH == $HOME/.local/* ]]'
    check "nix: daemon restarts after a Boat restore" systemctl is-enabled nix-after-restore.service
    check "tailscale: installed, from nix" eval '[[ ${commands[tailscale]:A} == /nix/store/* ]]'
    check "omp: installed, from nix" eval '[[ ${commands[omp]:A} == /nix/store/* ]] && omp --version >/dev/null'
    check "bun: 1.4.4 or newer" eval '[[ $(printf "%s\n1.4.4\n" "$(bun --version)" | sort -V | head -1) == 1.4.4 ]]'
    check "tailscaled: enabled with this repo's unit" eval 'systemctl is-enabled tailscaled.service && cmp -s ~/skill-issue/bootstrap/tailscaled.service /etc/systemd/system/tailscaled.service'
    check "earlyoom: running with this repo's config" eval 'systemctl is-active earlyoom.service && cmp -s ~/skill-issue/bootstrap/earlyoom.default /etc/default/earlyoom'
fi

print
if (( fails )); then print -r -- "$fails check(s) failed"; return 1; fi
print -r -- "all checks passed"

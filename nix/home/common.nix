# Everything a macOS client and a Linux dev box share. Platform files
# (darwin.nix, linux.nix) add only what truly differs.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (pkgs.stdenv.hostPlatform) isDarwin;
  repo = config.skillIssue.repo;
in
{
  options.skillIssue.repo = lib.mkOption {
    type = lib.types.str;
    description = "Absolute path of this repository's checkout on the machine. tools/ is linked from it, so edits there are live.";
  };

  options.skillIssue.claudeSettings = lib.mkOption {
    type = lib.types.attrs;
    default = { };
    description = "Settings merged over files/claude-settings.json on this platform only.";
  };

  config = {
    home.stateVersion = "26.05";

    home.packages = with pkgs; [
      # Search and files. Agents call these more than people do.
      ripgrep
      fd
      jq

      # Runtimes and package managers. Project-specific versions belong in the
      # project's own devShell, not here.
      nodejs
      pnpm
      bun
      uv

      # Agents and their tooling. Claude Code from Nix, not its installer or Boat's
      # npm copy: one version on the Mac and every box, so a teleported session
      # resumes on the Claude that wrote it. Anthropic's release binary, pinned in
      # nix/pkgs/default.nix: bump the version and hashes there to update.
      claude-code
      herdr
      agent-browser

      # Everything else in daily use
      tmux
      ffmpeg-headless # full ffmpeg pulls in SDL, GTK and gstreamer
      foundry
      linear-cli
      notion-cli
      gdrive-cli
      cloudflared
      just

      # Git hooks. prek-generated hooks in every repo exec `prek` from PATH, so it
      # cannot live in one repo's devShell.
      prek

      # Nix itself: `nh` switches with a diff, `nvd` diffs two generations.
      nh
      nvd
    ];

    home.sessionVariables = {
      EDITOR = "vim";
      LANG = "en_US.UTF-8";
      CLAUDE_CODE_DISABLE_AUTO_MEMORY = "1";
      # A Nix-installed Claude Code cannot replace itself in the store.
      DISABLE_AUTOUPDATER = "1";
      # ripgrep reads no config file unless this points at one. Exported (not an
      # alias) so the rg that agents and editors spawn picks it up too.
      RIPGREP_CONFIG_PATH = "${config.xdg.configHome}/ripgrep/config";
      # Where `pnpm add -g` links binaries.
      PNPM_HOME = if isDarwin then "$HOME/Library/pnpm" else "${config.xdg.dataHome}/pnpm";
    };
    home.sessionPath = [
      "$HOME/.local/bin"
      "$PNPM_HOME"
    ];

    # --- Shell ----------------------------------------------------------------
    programs.zsh = {
      enable = true;
      # Ubuntu's /etc/zsh/zshrc runs compinit before user config can add its
      # completion paths. This has to be set in .zshenv to keep one user-owned pass.
      envExtra = "skip_global_compinit=1";
      autosuggestion.enable = true;
      syntaxHighlighting.enable = true;
      enableCompletion = true;
      completionInit = ''
        autoload -Uz compinit
        compinit -d "''${XDG_CACHE_HOME:-$HOME/.cache}/zsh/zcompdump-$ZSH_VERSION"
      '';
      shellAliases = {
        cat = "bat";
        ls = "eza";
        ll = "eza -la --git";
        tree = "eza --tree";

        ".." = "cd ..";
        "..." = "cd ../..";
        "...." = "cd ../../..";
        "-" = "cd -";

        gp = "git push origin $(git branch --show-current)";
        gc = "git commit";
        gco = "git checkout";
        gcb = "git checkout -b";

        df = "df -h";
        du = "du -h";

        myip = "curl -s ifconfig.me";
        reload = "exec zsh";
        json = "uv run --no-project python -m json.tool";
        zf = "z $(zoxide query -l | fzf)";
        please = "sudo $(fc -ln -1)";
        starkup = "curl --proto '=https' --tlsv1.2 -sSf https://sh.starkup.sh | sh -s --";
      };
      initContent = lib.mkMerge [
        (builtins.readFile ./zsh/functions.zsh)
        (builtins.readFile ./zsh/worktree.zsh)
        (builtins.readFile ./zsh/completions.zsh)
        # Group header in the completion menu, e.g. "Completing file".
        "zstyle ':completion:*' format $'\\e[2;37mCompleting %d\\e[m'"
      ];
    };

    programs.starship = {
      enable = true;
      settings = lib.importTOML ./files/starship.toml;
    };
    programs.zoxide.enable = true;
    programs.fzf = rec {
      enable = true;
      defaultCommand = "fd --type f --hidden --exclude .git";
      fileWidget = {
        command = defaultCommand;
        options = [ "--preview 'bat --color=always --line-range :200 {}'" ];
      };
      changeDirWidget.options = [ "--preview 'eza --tree --level=2 {}'" ];
      # Atuin owns Ctrl-R: its history is searchable and can sync across machines.
      historyWidget.command = "";
    };
    programs.atuin.enable = true;
    programs.carapace = {
      enable = true;
      # Only zsh's own completions as a fallback; the default also bridges fish and
      # bash, which is slower and was never wanted.
      environment.CARAPACE_BRIDGES = "zsh";
    };
    programs.eza.enable = true;
    programs.bat.enable = true;
    programs.direnv = {
      enable = true;
      nix-direnv.enable = true;
      silent = true;
    };

    # --- Git ------------------------------------------------------------------
    programs.git = {
      enable = true;
      lfs.enable = true;
      ignores = [
        ".DS_Store"
        ".AppleDouble"
        "Thumbs.db"
        "*.swp"
        "*.swo"
        "*~"
        ".idea/"
        ".vscode/"
        "!.vscode/extensions.json"
        ".direnv/"
        ".env.local"
      ];
      settings = {
        core = {
          # Native filesystem watcher and untracked cache: `git status` in a big
          # checkout becomes a query instead of a tree walk.
          fsmonitor = true;
          untrackedCache = true;
        };
        # Most recently committed first.
        branch.sort = "-committerdate";
        column.ui = "auto";
        diff = {
          colorMoved = "default";
          algorithm = "histogram";
        };
        # Shows the common ancestor in conflicts.
        merge.conflictstyle = "zdiff3";
        fetch = {
          prune = true;
          writeCommitGraph = true;
        };
        rebase = {
          autosquash = true;
          autostash = true;
          # Move every branch pointing into the rebased range, so stacks survive.
          updateRefs = true;
        };
        rerere.enabled = true;
        push.autoSetupRemote = true;
        init.defaultBranch = "main";
        credential = lib.mkIf isDarwin { helper = "osxkeychain"; };
        alias = {
          rebase-last-five = ''!b="$(git rev-parse --abbrev-ref HEAD)" ; h="$(git rev-parse $b)" ; echo "Current branch: $b $h" ; c="$(git rev-parse $b~4)" ; echo "Recreating $b branch with initial commit $c ..." ; git checkout --orphan new-start $c ; git commit -C $c ; git rebase --onto new-start $c $b ; git branch -d new-start ; git gc'';
          # Catch up to the default branch, read from origin/HEAD rather than assumed.
          fomo = ''!f() { b=$(git symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null); b=''${b#origin/}; git fetch origin "''${b:=main}" && git rebase "origin/$b" --autostash; }; f'';
        };
      };
      # Identity and signing live in ~/.gitconfig.local, written by `git-id` and never
      # in the Nix store. Included last so it overrides everything above.
      includes = [ { path = "~/.gitconfig.local"; } ];
    };
    programs.delta = {
      enable = true;
      enableGitIntegration = true;
      options = {
        navigate = true;
        line-numbers = true;
        # Matches the starship prompt palette.
        syntax-theme = "gruvbox-dark";
      };
    };
    programs.mergiraf = {
      enable = true;
      enableGitIntegration = true;
    };
    programs.gh = {
      enable = true;
      gitCredentialHelper.enable = true;
      settings = {
        git_protocol = "https";
        aliases.co = "pr checkout";
      };
    };

    # --- SSH client -----------------------------------------------------------
    programs.ssh = {
      enable = true;
      enableDefaultConfig = false;
      # Machine-local Host blocks (work hosts). Included first because ssh keeps
      # the first value it sees for each option.
      includes = [ "~/.ssh/config.local" ];
      settings."*" = {
        # Reuse one authenticated connection per host. %C keeps the socket path
        # under the macOS 104-character limit.
        ControlMaster = "auto";
        ControlPath = "~/.ssh/sockets/%C";
        ControlPersist = "10m";
        ServerAliveInterval = 30;
        ServerAliveCountMax = 3;
        TCPKeepAlive = "yes";
        HashKnownHosts = "yes";
        AddKeysToAgent = "yes";
      }
      // lib.optionalAttrs isDarwin { UseKeychain = "yes"; };
    };
    # ssh creates neither the ControlMaster socket directory nor a missing Include.
    home.activation.sshDirs = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      run mkdir -p "$HOME/.ssh/sockets"
      run chmod 700 "$HOME/.ssh" "$HOME/.ssh/sockets"
      if [ ! -e "$HOME/.ssh/config.local" ]; then
        run install -m 600 /dev/null "$HOME/.ssh/config.local"
      fi
    '';

    # --- Other config files ---------------------------------------------------
    xdg.configFile."ripgrep/config".source = ./files/ripgrep.conf;
    home.file = {
      ".tmux.conf".source = ./files/tmux.conf;
      # Herdr UI is a GUI app without the shell's PATH, and `herdr --remote` probes
      # this path on the other host: both find herdr at its default install location.
      ".local/bin/herdr".source = lib.getExe pkgs.herdr;
      # Claude Code's native installer links its own copy here, ahead of Nix's on PATH,
      # even with DISABLE_AUTOUPDATER set. Owning the path keeps it pointing at Nix's.
      ".local/bin/claude".source = lib.getExe pkgs.claude-code;
    }
    # Repo tools stay live-linked to the checkout, so editing one needs no switch.
    // lib.mapAttrs' (
      name: _:
      lib.nameValuePair ".local/bin/${name}" {
        source = config.lib.file.mkOutOfStoreSymlink "${repo}/tools/${name}";
      }
    ) (builtins.readDir ../../tools)
    # pstack's Claude Code adapter reads its model roles from ~/.claude/rules.
    // lib.genAttrs [ "pstack-models.md" "pstack-local.md" ] (name: {
      target = ".claude/rules/${name}";
      source = config.lib.file.mkOutOfStoreSymlink "${repo}/rules/${name}";
    })
    # The global CLAUDE.md, live-linked so an edit in either place needs no switch.
    // {
      ".claude/CLAUDE.md".source =
        config.lib.file.mkOutOfStoreSymlink "${repo}/nix/home/files/claude-global.md";
      ".codex/AGENTS.md".source =
        config.lib.file.mkOutOfStoreSymlink "${repo}/nix/home/files/codex-global.md";
    };

    # Claude Code rewrites its own settings file, so it cannot be a read-only store
    # link. Each switch copies the repo version over it, keeping the previous one.
    home.activation.claudeSettings =
      let
        # This repo's plugins/ marketplace lives in the checkout, whose path differs per machine.
        localPlugins = {
          extraKnownMarketplaces.skill-issue.source = {
            source = "directory";
            path = "${repo}/plugins";
          };
          enabledPlugins."thermos@skill-issue" = true;
        };
        settings = (pkgs.formats.json { }).generate "claude-settings.json" (
          lib.foldl' lib.recursiveUpdate (lib.importJSON ./files/claude-settings.json) [
            localPlugins
            config.skillIssue.claudeSettings
          ]
        );
      in
      lib.hm.dag.entryAfter [ "writeBoundary" ] ''
        target="$HOME/.claude/settings.json"
        rendered=$(mktemp)
        keys_env="$HOME/.cli-proxy-api/keys.env"
        access_key=""
        if [ -r "$keys_env" ]; then
          access_key=$(${lib.getExe pkgs.gnused} -n 's/^ACCESS_KEY=//p' "$keys_env" | head -n 1)
        fi
        if [ -n "$access_key" ]; then
          ${lib.getExe pkgs.jq} --arg token "$access_key" \
            '.env = ((.env // {}) + {ANTHROPIC_BASE_URL: "http://127.0.0.1:8317", ANTHROPIC_AUTH_TOKEN: $token})' \
            ${settings} > "$rendered"
        else
          cp ${settings} "$rendered"
        fi
        if ! cmp -s "$rendered" "$target"; then
          run mkdir -p "$HOME/.claude"
          [ -e "$target" ] && run cp "$target" "$target.bak"
          run install -m 600 "$rendered" "$target"
        fi
        rm -f "$rendered"
      '';

    # The settings above enable pstack@cursor-plugins and thermos@skill-issue, which do
    # nothing until installed. By store path: activation runs with a fixed PATH, which
    # also lacks the git that `marketplace add` clones with.
    home.extraActivationPath = [ pkgs.git ];
    home.activation.claudePlugins = lib.hm.dag.entryAfter [ "claudeSettings" ] ''
      claude=${lib.getExe pkgs.claude-code}
      if ! ${lib.getExe pkgs.jq} -e '.plugins["pstack@cursor-plugins"]' \
        "$HOME/.claude/plugins/installed_plugins.json" >/dev/null 2>&1; then
        run "$claude" plugin marketplace add cursor/plugins || true
        run "$claude" plugin install pstack@cursor-plugins --scope user \
          || echo "pstack plugin install failed; re-run the switch when online" >&2
      fi
      if ! ${lib.getExe pkgs.jq} -e '.plugins["thermos@skill-issue"]' \
        "$HOME/.claude/plugins/installed_plugins.json" >/dev/null 2>&1; then
        run "$claude" plugin marketplace add ${repo}/plugins || true
        run "$claude" plugin install thermos@skill-issue --scope user \
          || echo "thermos plugin install failed; re-run the switch" >&2
      fi
    '';

    # pstack marks every skill user-invoked only, and no Claude Code setting lifts
    # that for a plugin. Strip the flag from the skills our own skills call, so the
    # model can run them. A plugin update brings it back until the next switch.
    home.activation.pstackModelInvocable = lib.hm.dag.entryAfter [ "claudePlugins" ] ''
      plugins="$HOME/.claude/plugins/installed_plugins.json"
      if [ -r "$plugins" ]; then
        for root in $(${lib.getExe pkgs.jq} -r \
          '.plugins["pstack@cursor-plugins"] // [] | .[].installPath' "$plugins"); do
          for skill in unslop technical-writing; do
            file="$root/skills/$skill/SKILL.md"
            if [ -f "$file" ]; then
              run ${lib.getExe pkgs.gnused} -i \
                '1,/^---$/{/^disable-model-invocation:/d}' "$file"
            fi
          done
        done
      fi
    '';

    # agy loads pstack as a plugin straight from the marketplace checkout above, so
    # `claude plugin marketplace update` updates it for both. T3 Code runs agy with a
    # private GEMINI_HOME per provider instance and links only config/skills into it,
    # so each profile also needs config/plugins. A profile T3 Code creates later gets
    # it on the next switch. A real directory in either place is left alone.
    home.activation.antigravityPlugins = lib.hm.dag.entryAfter [ "claudePlugins" ] ''
      pstack="$HOME/.claude/plugins/marketplaces/cursor-plugins/pstack"
      plugins="$HOME/.gemini/config/plugins"
      link() {
        if [ -e "$2" ] && [ ! -L "$2" ]; then
          echo "antigravity: $2 is not a symlink; leaving it" >&2
        else
          run mkdir -p "$(dirname "$2")"
          run ln -sfn "$1" "$2"
        fi
      }
      if [ -d "$pstack" ] && [ -d "$HOME/.gemini" ]; then
        link "$pstack" "$plugins/pstack"
        for profile in "$HOME"/.t3/userdata/providers/antigravity/*/; do
          [ -d "$profile" ] && link "$plugins" "''${profile}config/plugins"
        done
      fi
    '';

    home.activation.codexProfileInstructions = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      for profile in "$HOME"/.t3/userdata/providers/codex/*/shadow; do
        [ -d "$profile" ] || continue
        if [ ! -e "$profile/AGENTS.md" ] && [ ! -L "$profile/AGENTS.md" ]; then
          run ln -s "$HOME/.codex/AGENTS.md" "$profile/AGENTS.md"
        fi
      done
    '';

    # Codex installs pstack's Claude Code tree from the same marketplace. Its skill
    # parser ignores disable-model-invocation, so every flagged skill sits in each
    # prompt and can fire unasked; an agents/openai.yaml policy per skill stops that,
    # except for the two our skills call (see pstackModelInvocable). Codex comes from
    # the ChatGPT app, not Nix. A plugin update drops the policies until the next switch.
    home.activation.codexPlugins =
      let
        policy = pkgs.writeText "openai.yaml" ''
          policy:
            allow_implicit_invocation: false
        '';
        grep = lib.getExe pkgs.gnugrep;
        sed = lib.getExe pkgs.gnused;
      in
      lib.hm.dag.entryAfter [ "writeBoundary" ] ''
        codex="$HOME/.local/bin/codex"
        if [ -x "$codex" ]; then
          if ! ${grep} -qF '[plugins."pstack@cursor-plugins"]' "$HOME/.codex/config.toml" 2>/dev/null; then
            run "$codex" plugin marketplace add cursor/plugins || true
            run "$codex" plugin add pstack@cursor-plugins \
              || echo "codex pstack plugin install failed; re-run the switch when online" >&2
          fi
          for file in "$HOME"/.codex/plugins/cache/cursor-plugins/pstack/*/skills/*/SKILL.md; do
            [ -f "$file" ] || continue
            skill=$(dirname "$file")
            case "$(basename "$skill")" in unslop | technical-writing) continue ;; esac
            if [ ! -e "$skill/agents/openai.yaml" ] \
              && ${sed} -n '2,/^---$/p' "$file" | ${grep} -q '^disable-model-invocation: true'; then
              run mkdir -p "$skill/agents"
              run cp ${policy} "$skill/agents/openai.yaml"
              run chmod 644 "$skill/agents/openai.yaml"
            fi
          done
        fi
      '';

    # agent-browser drives its own Chrome for Testing, downloaded once per version.
    home.activation.agentBrowserChrome = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      stamp="${config.xdg.stateHome}/agent-browser-chrome"
      want="${pkgs.agent-browser}"
      if [ "$(cat "$stamp" 2>/dev/null)" != "$want" ]; then
        # darwin-rebuild activates under sudo with a PATH that lacks /usr/bin, and
        # the installer shells out to sw_vers.
        PATH="/usr/bin:$PATH" run ${lib.getExe pkgs.agent-browser} install
        run mkdir -p "$(dirname "$stamp")"
        if [ -z "''${DRY_RUN:-}" ]; then echo "$want" > "$stamp"; fi
      fi
    '';
  };
}

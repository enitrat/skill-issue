# macOS client laptops: the home-manager half. System settings and apps are in
# nix/darwin/default.nix.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  # iTerm's own shell integration, pinned. Sourced only inside iTerm.
  itermIntegration = pkgs.fetchurl {
    url = "https://raw.githubusercontent.com/gnachman/iTerm2/v3.6.11/Resources/shell_integration/iterm2_shell_integration.zsh";
    sha256 = "91027c6d5221ee7123609e8e5aa8840ea218f98583e516c3d425d5f8a2b20e7a";
  };
  # Hex dictation vocabulary: term -> spellings the transcript shows instead.
  hexVocabulary = builtins.fromJSON (builtins.readFile ../darwin/files/hex-vocabulary.json);
in
{
  skillIssue.repo = "/Users/msaug/workspace/skill-issue";

  # The Mac holds every secret, so Claude's file tools stay out of the folders that
  # hold keys. Boxes do not: they are throwaway and hold only what bx puts there. The
  # rules cover the Read, Edit and Write tools, not Bash.
  skillIssue.claudeSettings.permissions.deny =
    lib.concatMap
      (dir: [
        "Read(${dir}/**)"
        "Edit(${dir}/**)"
      ])
      [
        "~/.ssh"
        "~/.aws"
        "~/.gnupg"
        "~/.config/op"
        "~/Library/Keychains"
      ];

  # Subagents clear their session scratch folder without a prompt. Claude Code keeps it
  # under /private/tmp/claude-<uid>; 501 is this Mac user's uid.
  skillIssue.claudeSettings.permissions.allow =
    let
      scratch = "/private/tmp/claude-501";
    in
    [
      "Bash(rm -rf ${scratch}/*)"
      "Bash(rm -f ${scratch}/*)"
      "Bash(rm -r ${scratch}/*)"
      "Bash(rm ${scratch}/*)"
      "Edit(/${scratch}/**)"
    ];

  # Node inside Claude Code trusts the Nix-managed system CA bundle on macOS.
  skillIssue.claudeSettings.env.NODE_EXTRA_CA_CERTS = "/etc/ssl/certs/ca-certificates.crt";

  programs.zsh.profileExtra = ''
    # Homebrew provides the casks' CLIs (op, adb). Appended, so a stray Homebrew
    # copy of a tool can never shadow the Nix one.
    path+=(/opt/homebrew/bin)
    # OrbStack's own integration: docker, orb and friends on PATH.
    source ~/.orbstack/shell/init.zsh 2>/dev/null || :
  '';
  # The Boat CLI's own installer and self-updater keep it here.
  home.sessionPath = [ "$HOME/.ascii/bin" ];

  # Mac only: agents on dev boxes do not use them, and every byte a box adds to
  # Boat's base image is downloaded again at each start.
  home.packages = with pkgs; [
    bitwarden-cli
    awscli2
    # macOS has no `timeout`, and agents reach for it constantly. Only GNU timeout
    # goes on PATH, so the rest of coreutils never shadows the BSD tools.
    (runCommand "gnu-timeout" { } ''
      mkdir -p $out/bin
      ln -s ${coreutils}/bin/timeout $out/bin/timeout
    '')
  ];
  # Full-screen reminder one minute before each meeting, from github.com/enitrat/remindmeet.
  # Started at login and restarted if it crashes; "Quit" in its menu stops it
  # until the next login. Calendar access is a one-time macOS prompt, asked again
  # whenever a new build changes the app's signature.
  launchd.agents.remindmeet = {
    enable = true;
    config = {
      ProgramArguments = [ "${pkgs.remindmeet}/Applications/RemindMeet.app/Contents/MacOS/RemindMeet" ];
      KeepAlive.SuccessfulExit = false;
      ProcessType = "Interactive";
    };
  };

  # `, <tool>` runs anything in nixpkgs once without installing it.
  programs.nix-index-database.comma.enable = true;

  # ...and `ssh orb`.
  programs.ssh.includes = [ "~/.orbstack/ssh/config" ];

  # Boat sandboxes. `ssh bx_<id>` looks up the sandbox's current address and host key
  # through the Boat API on every connect, so nothing goes stale after a resume or fork.
  # `ssh bx_<id>.wake` also resumes a stopped sandbox. Mac only: tools/boat-resolve reads
  # its API key from the Keychain.
  # Before "*": ssh keeps the first value it sees, and "*" turns on ControlMaster.
  programs.ssh.settings."bx_*" = lib.hm.dag.entryBefore [ "*" ] {
    User = "user";
    IdentityFile = "~/.ssh/ascii_box_ed25519";
    IdentitiesOnly = "yes";
    ProxyCommand = "~/.local/bin/boat-resolve connect %n";
    # ssh requires an absolute path here; ~ and %d are not expanded.
    KnownHostsCommand = "${config.home.homeDirectory}/.local/bin/boat-resolve hostkey %n %H %I";
    # Trust only the key the API reports, never an old known_hosts line.
    UserKnownHostsFile = "/dev/null";
    StrictHostKeyChecking = "yes";
    UpdateHostKeys = "no";
    # A shared connection would outlive a stop and point at the old machine.
    ControlMaster = "no";
    ControlPath = "none";
  };
  programs.zsh.shellAliases = {
    rebuild = "sudo darwin-rebuild switch --flake ${config.skillIssue.repo}#mac";
    localip = "ipconfig getifaddr en0";
    cpwd = "pwd | pbcopy";
  };

  programs.zsh.initContent = lib.mkAfter ''
    [[ $TERM_PROGRAM == iTerm.app ]] && source ${itermIntegration}

    # Toolchains installed by their own vendor scripts, outside Nix.
    [ -f "$HOME/.starkli/env" ] && . "$HOME/.starkli/env"
    [ -f "$HOME/.vite-plus/env" ] && . "$HOME/.vite-plus/env"
    [ -f "$HOME/.safe-chain/scripts/init-posix.sh" ] && source "$HOME/.safe-chain/scripts/init-posix.sh"
    [ -d "$HOME/.opencode/bin" ] && path=("$HOME/.opencode/bin" $path)
  '';

  home.file = {
    # The Tailscale cask's CLI is its app binary, which works only when run from inside
    # the bundle, so a wrapper rather than a symlink. Herdr UI finds the app itself.
    ".local/bin/tailscale" = {
      executable = true;
      text = ''
        #!/bin/sh
        exec /Applications/Tailscale.app/Contents/MacOS/Tailscale "$@"
      '';
    };
    # Emacs-style word movement in every Cocoa text field.
    "Library/KeyBindings/DefaultKeyBinding.dict".source = ../darwin/files/DefaultKeyBinding.dict;
    # A dynamic profile, so iTerm picks it up without its preferences being edited.
    "Library/Application Support/iTerm2/DynamicProfiles/Hotkey Window.json".source =
      ../darwin/files/iterm-hotkey-window.json;
  };

  # Both edit preference files the apps also write, so they merge rather than own.
  home.activation.editorDefaults = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    run ${pkgs.python3}/bin/python3 ${../darwin/scripts/editor-defaults.py}
  '';
  home.activation.itermKeymap = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    run ${pkgs.python3}/bin/python3 ${../darwin/scripts/iterm-keymap.py}
  '';
  # Hex (Homebrew cask) owns its settings.json; `hex settings apply` merges the
  # declared keys and leaves the rest. Shortcuts carried over from Typeless.
  # The CLI drives the running app only, so a switch with Hex closed skips this.
  # Vocabulary is not a setting: `hex vocabulary add` merges each term and
  # leaves terms Hex learned from corrections. Spellings are misheard forms
  # from dictation history; matching ignores case.
  home.activation.hexSettings = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    if [ -x /opt/homebrew/bin/hex ] && ! /opt/homebrew/bin/hex status >/dev/null 2>&1; then
      echo "Hex is not running; skipping its settings. Open Hex and switch again."
    elif [ -x /opt/homebrew/bin/hex ]; then
      run /opt/homebrew/bin/hex model use parakeet_v3 --language auto \
        || echo "Hex: Parakeet v3 is not installed; language left as is."
      ${lib.concatStringsSep "\n      " (
        lib.mapAttrsToList (
          term: spellings:
          "run /opt/homebrew/bin/hex vocabulary add ${lib.escapeShellArg term}"
          + lib.optionalString (spellings != [ ]) (
            " --sounds-like ${lib.escapeShellArg (lib.concatStringsSep "," spellings)}"
          )
          + " >/dev/null"
        ) hexVocabulary
      )}
      run /opt/homebrew/bin/hex settings apply ${
        pkgs.writeText "hex-settings.json" (
          builtins.toJSON {
            dictation_hotkey = "fn+control";
            paste_last_hotkey = "control+command+v";
            recording_audio_behavior = "mute";
            history_retention = "forever";
          }
        )
      }
    fi
  '';
}

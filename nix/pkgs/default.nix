# Overlay: packages nixpkgs lacks, and release binaries used in place of slow
# local builds. To update one: change `version`, then each hash
# (`nix store prefetch-file <url>` prints it).
final: _:
let
  releaseBinary = final.callPackage ./release-binary.nix { };

  # ClementWalter's single-file uv scripts (PEP 723 deps, resolved by uv on first run).
  # The whole repo is kept, since each script imports its sibling modules.
  # To update: change `rev`, then `nix flake prefetch github:ClementWalter/<repo>/<rev>`.
  uvScriptCli =
    {
      pname,
      bin,
      script,
      rev,
      hash,
      description,
    }:
    final.stdenvNoCC.mkDerivation {
      inherit pname;
      version = "0-unstable-${builtins.substring 0 7 rev}";
      src = final.fetchFromGitHub {
        owner = "ClementWalter";
        repo = pname;
        inherit rev hash;
      };
      nativeBuildInputs = [ final.makeWrapper ];
      installPhase = ''
        runHook preInstall
        mkdir -p $out/share
        cp -r . $out/share/${pname}
        makeWrapper ${final.lib.getExe final.uv} $out/bin/${bin} \
          --add-flags "run --quiet --script $out/share/${pname}/${script}"
        runHook postInstall
      '';
      meta = {
        inherit description;
        homepage = "https://github.com/ClementWalter/${pname}";
        mainProgram = bin;
      };
    };
in
{
  # nixpkgs builds atuin from source, and its macOS build is often not cached.
  atuin =
    let
      version = "18.24.4";
      url =
        triple: "https://github.com/atuinsh/atuin/releases/download/v${version}/atuin-${triple}.tar.gz";
    in
    releaseBinary {
      pname = "atuin";
      inherit version;
      sources = {
        aarch64-darwin = {
          url = url "aarch64-apple-darwin";
          hash = "sha256:edd06294377599bf4d85ca3337abc802256a991262260bdd980d1b649583553d";
        };
        x86_64-linux = {
          url = url "x86_64-unknown-linux-gnu";
          hash = "sha256:d5ed5958ef04a4c20cb876feaa7fbad965f6ccd7b997e7ed54e862adec9ce0fc";
        };
        aarch64-linux = {
          url = url "aarch64-unknown-linux-gnu";
          hash = "sha256:5216c5fc98d46c0f99106699f88f122e4a5332e8151f481fdaac408329e3d0c6";
        };
      };
      meta.description = "Shell history in a searchable database, optionally synced";
    };

  # omp's flake builds from source (Bun, Rust, bun2nix); this is the same release's binary,
  # hashes from its SHA256SUMS.txt. Linux only: on the Mac, Tern manages omp. The binary is a
  # Bun executable that keeps its payload after the ELF image, so no strip, no patchelf: the
  # loader it expects is there on Ubuntu.
  omp =
    let
      version = "18.18.0";
      url = target: "https://github.com/can1357/oh-my-pi/releases/download/v${version}/omp-${target}";
      sources = {
        x86_64-linux = {
          url = url "linux-x64";
          hash = "sha256:ec271e0d7df4c0f57acb6a7a28f8585d46bd050bcef8494f6d33db8a6c0dfbba";
        };
        aarch64-linux = {
          url = url "linux-arm64";
          hash = "sha256:b394bfbf7c0e0ba82e01913defb5fadf14a6ea5a71ee05348070ab5e40187144";
        };
      };
      system = final.stdenvNoCC.hostPlatform.system;
    in
    final.stdenvNoCC.mkDerivation {
      pname = "omp";
      inherit version;
      src = final.fetchurl (sources.${system} or (throw "omp: no release binary for ${system}"));
      dontUnpack = true;
      dontStrip = true;
      dontPatchELF = true;
      installPhase = ''
        runHook preInstall
        install -Dm755 "$src" "$out/bin/omp"
        runHook postInstall
      '';
      meta = {
        description = "Oh My Pi, a terminal coding agent";
        mainProgram = "omp";
        platforms = builtins.attrNames sources;
      };
    };

  # nixpkgs trails Anthropic's releases by days. This is the binary Anthropic's own installer
  # downloads; hashes from <base>/<version>/manifest.json. Bun executable: no strip, no patchelf.
  # To update: `curl <base>/latest`, then copy each platform's checksum from that manifest.
  claude-code =
    let
      version = "2.1.330";
      url =
        platform:
        "https://storage.googleapis.com/claude-code-dist-86c565f3-f756-42ad-8dfa-d59b1c096819/claude-code-releases/${version}/${platform}/claude";
      sources = {
        aarch64-darwin = {
          url = url "darwin-arm64";
          hash = "sha256:f7c5093b9dd6560d08af28bc27b123fb55091deae3180ac39df199522da86815";
        };
        x86_64-linux = {
          url = url "linux-x64";
          hash = "sha256:f390eaa0814e6a1bff74cbb47acb74cb9c89d30ced809fe0af5af00c7bfe8ebb";
        };
        aarch64-linux = {
          url = url "linux-arm64";
          hash = "sha256:6016f90cac783e367fb1aa97c768a2efb94a0128a5b46b70fb3d8fcbbd9dd444";
        };
      };
      system = final.stdenvNoCC.hostPlatform.system;
    in
    final.stdenvNoCC.mkDerivation {
      pname = "claude-code";
      inherit version;
      src = final.fetchurl (sources.${system} or (throw "claude-code: no release binary for ${system}"));
      dontUnpack = true;
      dontStrip = true;
      dontPatchELF = true;
      installPhase = ''
        runHook preInstall
        install -Dm755 "$src" "$out/bin/claude"
        runHook postInstall
      '';
      meta = {
        description = "Anthropic's terminal coding agent";
        mainProgram = "claude";
        license = final.lib.licenses.unfree;
        platforms = builtins.attrNames sources;
      };
    };

  # Not in nixpkgs.
  linear-cli =
    let
      version = "3.1.0";
      url =
        triple:
        "https://github.com/schpet/linear-cli/releases/download/v${version}/linear-${triple}.tar.xz";
    in
    releaseBinary {
      pname = "linear-cli";
      inherit version;
      bin = "linear";
      sources = {
        aarch64-darwin = {
          url = url "aarch64-apple-darwin";
          hash = "sha256:bba81cf3ce19f3486f1ada52cf9841a8d749fca716338ea684e6b3b08a706954";
        };
        x86_64-linux = {
          url = url "x86_64-unknown-linux-gnu";
          hash = "sha256:bf7712097ce6a01e8a379de8357eca66d5748050201d336ba787b6ad3687f3e7";
        };
        aarch64-linux = {
          url = url "aarch64-unknown-linux-gnu";
          hash = "sha256:4b0b15b69464e8b6a665290d702817654be2124cf1d58fad7d7ed5754f9431d7";
        };
      };
      meta.description = "Linear from the command line";
    };

  # nixpkgs builds it from source with Node and webpack; not cached on macOS.
  bitwarden-cli =
    let
      version = "2026.10.1";
      url =
        platform:
        "https://github.com/bitwarden/clients/releases/download/cli-v${version}/bw-${platform}-${version}.zip";
    in
    releaseBinary {
      pname = "bitwarden-cli";
      inherit version;
      bin = "bw";
      sources = {
        aarch64-darwin = {
          url = url "macos-arm64";
          hash = "sha256:4e595f9da80ef8b30abca808d0c78a1560d9589466d1bccd2b3e70f321fb12bf";
        };
        x86_64-linux = {
          url = url "linux";
          hash = "sha256:eb09c3715291c21cf744819b873a255c1247b1b8b45bae138621a644ec7ad8f5";
        };
        aarch64-linux = {
          url = url "linux-arm64";
          hash = "sha256:79ecb3293fb259660961c949d3e32fdab8682b2bcff0f6764ce38a411ca1ac5d";
        };
      };
      meta.description = "Bitwarden password manager CLI";
    };

  # Notion through the user's own web session (token_v2 cookie, imported by `notion connect`):
  # reads whatever the account sees, with no workspace integration or admin approval.
  # Notion's official `ntn` login is disabled in the work workspace.
  notion-cli = uvScriptCli {
    pname = "notion-cli";
    bin = "notion";
    script = "notion_cli.py";
    rev = "6940964818bb3717257efad29612a1059e384855";
    hash = "sha256-ry8DZP9DjuwZiVC75nTWI1Oa/3JQCTPOp2UpNAMwAIE=";
    description = "Notion from the command line, on the web client's session";
  };

  # Drive, Docs, Sheets and Chat with a desktop OAuth client of your own (`gdrive google-setup`).
  gdrive-cli = uvScriptCli {
    pname = "gdrive-cli";
    bin = "gdrive";
    script = "gdrive_cli.py";
    rev = "3a357917f251e228b2a537018fe938959d2e70da";
    hash = "sha256-b4g6IRwjDfnC5Pb+0WRi/FNJPGsykoOxPDdHVZYDXL0=";
    description = "Google Drive, Docs, Sheets and Chat from the command line";
  };

  # Pinned: the testkit requires exactly this version, and nixpkgs moves ahead.
  foundry =
    let
      version = "1.7.1";
      url =
        platform:
        "https://github.com/foundry-rs/foundry/releases/download/v${version}/foundry_v${version}_${platform}.tar.gz";
    in
    releaseBinary {
      pname = "foundry";
      inherit version;
      bin = "forge";
      extraBins = [
        "cast"
        "anvil"
        "chisel"
      ];
      sources = {
        aarch64-darwin = {
          url = url "darwin_arm64";
          hash = "sha256-6s3Gdxj6yFfK2eGcf2cp3YDecx0J34GFY5HQk8/KtUc=";
        };
        x86_64-linux = {
          url = url "linux_amd64";
          hash = "sha256-z35ojtDExIrf/KeItJYHbjEGC2esWv4eQ9u1SZwgyIs=";
        };
        aarch64-linux = {
          url = url "linux_arm64";
          hash = "sha256-yP6PoJrjq6LIG1EMb52jqdRoApuVgOaQskWz8K6mh64=";
        };
      };
      meta.description = "Foundry Ethereum toolkit (forge, cast, anvil, chisel)";
    };
}

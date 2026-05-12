{
  description = "lnprototestv2 sandbox development environment";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs =
    {
      nixpkgs,
      flake-utils,
      ...
    }:
    flake-utils.lib.eachDefaultSystem (
      system:
      let
        pkgs = import nixpkgs { inherit system; };
        clnVersion = "26.04";
        clnPackage = pkgs."core-lightning" or pkgs.clightning;
        pinnedClnPackage =
          if clnPackage.version == clnVersion then
            clnPackage
          else
            throw "lnprototestv2 expects CLN ${clnVersion}, got ${clnPackage.version}";
        ldkSample = pkgs.rustPlatform.buildRustPackage {
          pname = "ldk-sample";
          version = "0-4bc940f";

          src = pkgs.fetchFromGitHub {
            owner = "Psycho-Pirate";
            repo = "ldk-sample";
            rev = "4bc940f3471f23fafda754b4df21dd7357efbe9c";
            hash = "sha256-Ej3OUwTa+FLbyOdVXKDrzJx7QCbH1boc3OrObstE3Cc=";
          };

          cargoHash = "sha256-0P1rm9UEzWsxzVW189mp+4OWrJrsNk0OpSjq1b4s+x4=";
        };
      in
      {
        packages.ldk-sample = ldkSample;

        devShells.default = pkgs.mkShell {
          packages = with pkgs; [
            actionlint
            basedpyright
            bitcoind
            cargo
            clippy
            pinnedClnPackage
            git
            jq
            just
            mypy
            pyright
            python312
            ruff
            rustc
            rustfmt
            rustPlatform.rustLibSrc
            shellcheck
            uv
            ldkSample
          ];
          RUST_SRC_PATH = "${pkgs.rustPlatform.rustLibSrc}";
          shellHook = ''
            export LNPTV2_CLN_VERSION=v${clnVersion}
            export LNPTV2_LDK_SAMPLE_BIN=${ldkSample}/bin/ldk-sample
            export UV_PYTHON=${pkgs.python312}/bin/python3.12
          '';
        };
      }
    );
}

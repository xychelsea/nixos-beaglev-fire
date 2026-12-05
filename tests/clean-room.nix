# Build with --impure --file tests/clean-room.nix --argstr repo "$PWD"
# --argstr publicKeyFile /absolute/path/to/disposable-vm-key.pub
{ repo, publicKeyFile }:
let
  bsp = builtins.getFlake ("git+file://" + repo + "?shallow=1");
  cache = (builtins.fromJSON (builtins.readFile ../release/config.json)).cache;
  vm = bsp.inputs.nixpkgs.lib.nixosSystem {
    system = "x86_64-linux";
    modules = [
      ({ lib, pkgs, modulesPath, ... }: {
        imports = [ "${modulesPath}/virtualisation/qemu-vm.nix" ];
        networking.hostName = "beaglev-release-test";
        virtualisation = {
          memorySize = 8192;
          cores = 4;
          diskSize = 65536;
          graphics = false;
          useNixStoreImage = true;
          mountHostNixStore = false;
          useHostCerts = false;
          sharedDirectories = lib.mkForce {};
          writableStore = true;
          writableStoreUseTmpfs = false;
          forwardPorts = [{ from = "host"; host.address = "127.0.0.1"; host.port = 22222; guest.port = 22; }];
        };
        services.openssh = {
          enable = true;
          settings = { PermitRootLogin = "prohibit-password"; PasswordAuthentication = false; KbdInteractiveAuthentication = false; };
        };
        users.users.root.openssh.authorizedKeys.keys = [ (builtins.readFile publicKeyFile) ];
        nix.settings = {
          experimental-features = [ "nix-command" "flakes" ];
          extra-substituters = [ cache.url ];
          extra-trusted-public-keys = [ cache.publicKey ];
          require-sigs = true;
          max-jobs = 1;
          cores = 4;
        };
        environment.systemPackages = with pkgs; [ git curl jq python3 ];
        system.stateVersion = "26.05";
      })
    ];
  };
in vm.config.system.build.vm

{ pkgs }:
pkgs.runCommand "beaglev-fire-lifecycle-tests" {
  nativeBuildInputs = with pkgs; [ python3 ubootTools dtc gzip util-linux nix ];
} ''
  cp -r ${../packages} packages
  cp -r ${../tools} tools
  cp -r ${./.} tests
  chmod -R u+w packages tools tests
  python3 -m unittest discover -s tests -p 'test_lifecycle.py' -v
  touch "$out"
''

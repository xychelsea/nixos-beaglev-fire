{ linux-src, beagle-src }:
final: _prev: {
  beaglevFire = import ../packages {
    pkgs = final;
    inherit linux-src beagle-src;
  };
}

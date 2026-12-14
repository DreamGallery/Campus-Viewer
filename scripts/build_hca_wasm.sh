#!/bin/sh
# Rebuild the checked-in browser decoder with Zig 0.13.0 and the pinned vgmstream sources.
set -eu
cd "$(dirname "$0")/.."
revision=$(sed -n 's/^revision=//p' scripts/build_vgmstream.sh)
src=${HCA_SOURCE:-tools/vgmstream-src/src/coding/libs}
(cd "$src" && shasum -a 256 -c - <<'HASHES'
4ef480d075acd8da35271aba34a048fc7012fa7a0ca1f014a025080be70043f1  clhca.c
083ee638ed41ecb295423cede35c24a2de3659c35b6f6ea5554d7c2ab96af359  clhca.h
bad3edd920331b506e2d141e115c3638d3ab118b4af1752fcec96e9bd64d542c  clhca_data.h
HASHES
) || { echo "Use vgmstream revision $revision (scripts/build_vgmstream.sh)" >&2; exit 1; }
"${ZIG:-zig}" cc --target=wasm32-wasi -mexec-model=reactor -O3 -ffp-contract=off \
    -Wl,-z,stack-size=262144 -Wl,--strip-all -Wl,--max-memory=0x4000000 -Wl,--export=reserve -Wl,--export=decode \
    -I"$src" scripts/hca_wasm.c "$src/clhca.c" -o src/workbench/hca.wasm
chmod 644 src/workbench/hca.wasm

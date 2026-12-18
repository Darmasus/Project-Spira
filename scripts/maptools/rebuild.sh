#!/bin/sh
# rebuilds the map after curated.csv changes (map-refs.py only needs rerunning when functions.csv changes)
cd "$(dirname "${BASH_SOURCE[0]}")/../../scripts" || exit 1
for s in map-evnative.py map-curated.py map-wrappers.py map-systems.py map-sources.py map-inventory.py map-layout.py; do
  python $s > ${TMPDIR:-/tmp}/ffx-rebuild-$s.log 2>&1 || { echo "FAILED $s"; tail -5 ${TMPDIR:-/tmp}/ffx-rebuild-$s.log; exit 1; }
done
head -1 ${TMPDIR:-/tmp}/ffx-rebuild-map-systems.py.log
grep -E "^- (Named|Known)" ../map/MAP.md
rm -f "$(dirname "${BASH_SOURCE[0]}")/cg.pkl"

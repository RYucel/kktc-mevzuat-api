#!/bin/sh
# Kütüphaneyi derle, sonra verilen (ya da tüm) shard'ları Lean çekirdeğinde
# kontrol et. Bir shard, `lake env lean <shard>` 0 ile çıkınca geçer: içindeki
# her `by decide` teoremi çekirdekte kanıtlanmıştır.
#
#   sh tools/build.sh [-j N] [Gen/a.lean Gen/b.lean ...]
#
# Çıkış kodu yalnızca tüm shard'lar geçerse 0. Her PASS/FAIL satırı yazılır.
set -e
cd "$(dirname "$0")/.."
JOBS=1
if [ "$1" = "-j" ]; then JOBS="$2"; shift 2; fi

# sorry / native_decide yasak (PRD §9)
if grep -rnE '\bsorry\b|native_decide' KKTCLaw Gen 2>/dev/null; then
  echo "YASAK: sorry ya da native_decide bulundu"; exit 1
fi

lake build KKTCLaw

if [ "$#" -eq 0 ]; then set -- Gen/*.lean; fi
[ -e "$1" ] || { echo "shard yok"; exit 0; }

LOG=$(mktemp)
printf '%s\n' "$@" | xargs -P "$JOBS" -I{} sh -c '
  s=$(date +%s)
  if lake env lean "$1" > "$1.log" 2>&1; then echo "PASS $1 $(( $(date +%s) - s ))s"; else echo "FAIL $1"; cat "$1.log"; fi
  rm -f "$1.log"' _ {} | tee "$LOG"
if grep -q '^FAIL' "$LOG"; then echo "DERLEME: HATA VAR"; exit 1; fi
echo "DERLEME: TAMAM ($# shard)"

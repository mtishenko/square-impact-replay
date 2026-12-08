#!/bin/sh
# Impact-cam helper for the Square Golf Home Edition. Runs from RAM (/tmp/sqcam) and changes nothing on the device.
# After each shot (once the shot data has been sent) it briefly pauses the shot program with gdb and asks it to write
# the camera frames around impact from its ring buffers to /tmp/sqcam/shot_N.raw. The PC pulls those files.
#   sqcam.sh watch          watch the log and save every shot
#   sqcam.sh dump S E NAME  save frames S..E (ring positions, mod 256) to NAME
#   sqcam.sh stop           stop every running watcher
OUT=/tmp/sqcam
FRAME=76800          # bytes per frame written (320x240 8-bit; the buffers are 77824)
BEFORE=${BEFORE:-20} # frames kept before the impact window
AFTER=${AFTER:-8}    # frames kept after it (the camera stops ~10 frames after the window)
CAMS=${CAMS:-0}      # which cameras to save: 0, 1 or "0 1"
mkdir -p $OUT

dump() {   # $1 first frame, $2 last frame, $3 output file
  P=$(pidof myhm3dot) || return 1
  cat > $OUT/dump.gdb <<EOF
set \$o = *(long*)0x43d4f0
printf "IDX %d\n", *(int*)(\$o+0x2110)
set \$f = ((void*(*)(char*,char*))fopen)("$3.part","wb")
set \$i = $1
while \$i <= $2
$(for c in $CAMS; do echo "  call ((unsigned long(*)(void*,unsigned long,unsigned long,void*))fwrite)(*(void**)(\$o+$((0x1110 + c * 0x800))+8*(\$i%256)),1,$FRAME,\$f)"; done)
  set \$i = \$i + 1
end
call ((int(*)(void*))fclose)(\$f)
EOF
  gdb -q -n -batch -p $P -x $OUT/dump.gdb > $OUT/gdb.log 2>&1
  mv "$3.part" "$3"
}

case "$1" in
  dump) dump "$2" "$3" "$4" ;;
  stop)
    for d in /proc/[0-9]*; do
      c=$(tr "\0" " " < $d/cmdline 2>/dev/null)
      case "$c" in "/bin/sh $OUT/sqcam.sh watch "*|"tail -n 0 -F /tmp/log/messages"*) kill ${d#/proc/} 2>/dev/null ;; esac
    done
    rm -f $OUT/watch.pid ;;
  watch)
    N=0; BGN=; rm -f $OUT/shot_* $OUT/latest   # fresh start (e.g. after a restart)
    tail -n 0 -F /tmp/log/messages 2>/dev/null | while read -r line; do
      case "$line" in
        *myhm3dot*"fstep("*)
          BGN=${line#*bgn(}; BGN=${BGN%%)*}; END=${line#*end(}; END=${END%%)*}; DATA= ;;
        *myhm3dot*"Ball Speed"*|*myhm3dot*"Launch Angle"*|*myhm3dot*"Launch Dir"*|*myhm3dot*"Spin Rate"*|*myhm3dot*"Spin Axis"*|        *myhm3dot*"Club Path"*|*myhm3dot*"Face Angle"*|*myhm3dot*"Attack Angle"*|*myhm3dot*"Dynamic Loft"*)
          DATA="$DATA;${line#*(T) }" ;;   # the Square's own analysis of the shot
        *myhm3dot*HG_Send_ClubData*)
          if [ -n "$BGN" ]; then
            N=$((N + 1)); S=$((BGN - BEFORE)); E=$((END + AFTER)); [ $S -lt 0 ] && S=$((S + 256)) && E=$((E + 256))
            T0=$(cut -d" " -f1 /proc/uptime)
            dump $S $E $OUT/shot_$N.raw
            T1=$(cut -d" " -f1 /proc/uptime)
            echo "$DATA" > $OUT/shot_$N.dat
            IDX=$(sed -n "s/^IDX //p" $OUT/gdb.log)
            echo "$N $S $E $BGN $END $FRAME $T0 $T1 $CAMS $IDX" > $OUT/shot_$N.txt
            echo "$N" > $OUT/latest
            rm -f $OUT/shot_$((N - 5)).raw $OUT/shot_$((N - 5)).txt $OUT/shot_$((N - 5)).dat
            BGN=
          fi ;;
      esac
    done ;;
esac

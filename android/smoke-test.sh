#!/bin/sh
# Installs the APK on a running emulator, starts it, and checks that Reprise answers inside the app.
set -e
apk="$1"
adb install -r "$apk"
adb shell am start -W -n io.github.exora02.reprise/.MainActivity
adb forward tcp:8765 tcp:8765
ok=""
for i in $(seq 1 90); do
  if curl -sf http://127.0.0.1:8765/health > /dev/null; then ok=1; break; fi
  sleep 2
done
adb logcat -d -s python.stdout python.stderr AndroidRuntime | tail -40
[ -n "$ok" ] || { echo "Reprise did not start in the app"; exit 1; }
curl -sf http://127.0.0.1:8765/ | grep -q "<title>reprise"
curl -sf "http://127.0.0.1:8765/flip?url=hello" | grep -q "not a link Reprise can read"
sleep 3
adb exec-out screencap -p > android-home.png  # kept as a workflow artifact, to look at the real app
# A link shared from another app opens the convert page.
adb shell am start -W -a android.intent.action.SEND -t text/plain --es android.intent.extra.TEXT "hello" \
  -n io.github.exora02.reprise/.MainActivity
sleep 4
adb exec-out screencap -p > android-shared.png
echo "The app starts and serves its pages."

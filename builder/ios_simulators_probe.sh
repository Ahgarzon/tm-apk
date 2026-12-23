#!/bin/bash
# What a free GitHub Mac offers: Xcode, simulators, sound and older iOS systems.
# Only public facts of the machine. Temporary: the real workflow replaces it.
set -uo pipefail
echo "== image ${ImageOS:-} ${ImageVersion:-}"
sw_vers
echo "cpus $(sysctl -n hw.ncpu) memory $(( $(sysctl -n hw.memsize) / 1073741824 )) GB"
df -h / | tail -1
ls /Applications | grep -i xcode
xcodebuild -version
echo '== runtimes'
xcrun simctl list runtimes
echo '== device types'
xcrun simctl list devicetypes | grep -E 'iPhone (SE|Air|1[5-9]|2[0-9])|iPad (Pro|mini|Air|\(A)'
echo '== sound'
system_profiler SPAudioDataType | grep -vE '^\s*$' | head -50
for tool in sox rec ffmpeg SwitchAudioSource xcodes aria2c gtimeout; do echo "$tool: $(command -v "$tool" || echo none)"; done
echo '== older systems Apple offers'
curl --fail --silent --location -o "$RUNNER_TEMP/index.plist" \
  https://devimages-cdn.apple.com/downloads/xcode/simulators/index2.dvtdownloadableindex
python3 - "$RUNNER_TEMP/index.plist" <<'PY'
import plistlib, sys
data = plistlib.load(open(sys.argv[1], 'rb'))
for row in data.get('downloadables', []):
    name = row.get('name', '')
    if name.startswith(('iOS 15', 'iOS 16', 'iOS 17', 'iOS 18')):
        print(name, '|', row.get('contentType'), '|', round(row.get('fileSize', 0) / 1e9, 1), 'GB |', row.get('hostRequirements'))
PY
echo '== install iOS 16.4'
start=$SECONDS
xcodebuild -downloadPlatform iOS -buildVersion 16.4 > "$RUNNER_TEMP/download.log" 2>&1 &
job=$!
while kill -0 $job 2>/dev/null; do
  if (( SECONDS - start > 1200 )); then kill $job; echo 'stopped after 20 minutes'; break; fi
  sleep 5
done
wait $job
echo "exit $? after $(( SECONDS - start )) s"
tail -c 600 "$RUNNER_TEMP/download.log" | tr '\r' '\n' | tail -5
xcrun simctl list runtimes
df -h / | tail -1
echo '== first start of the old iPhone'
runtime="$(xcrun simctl list runtimes | grep -oE 'com\.apple\.CoreSimulator\.SimRuntime\.iOS-16-[0-9]+' | tail -1)"
if [[ -n "$runtime" ]]; then
  start=$SECONDS
  id="$(xcrun simctl create old com.apple.CoreSimulator.SimDeviceType.iPhone-SE-3rd-generation "$runtime")"
  xcrun simctl boot "$id" && xcrun simctl bootstatus "$id" -b | tail -3
  echo "started after $(( SECONDS - start )) s"
  xcrun simctl io "$id" screenshot "$RUNNER_TEMP/old.png" && sips -g pixelWidth -g pixelHeight "$RUNNER_TEMP/old.png"
fi

#!/bin/bash
# Reviewed TourMaps iPhone archive on a free ephemeral GitHub Mac.
#
# The private source keeps its own recipe (tourmaps-ci/ios/build-full-client.sh)
# and every one of its guards. This wrapper only recreates the environment that
# recipe expects. Public logs contain milestones; the IPA and private log leave
# the runner encrypted for the operator. Nothing is uploaded to Apple here.
set -euo pipefail
umask 077
builder="$(cd "$(dirname "$0")" && pwd)"
work="$RUNNER_TEMP/tourmaps-ios"
out="$RUNNER_TEMP/tourmaps-ios-out"
mkdir "$work" "$out"
log="$work/private.log"
: > "$log"
# An Intel Mac archives for the iPhone all the same.
case "$(uname -m)" in
  arm64) brew=/opt/homebrew chip=arm64 flutter_zip=flutter_macos_arm64_3.47.5-stable.zip
    flutter_sha=d4dd908b5f8f65515831b6d68ae33307a813f2b68947dded7a1994ee5ea7cead ;;
  x86_64) brew=/usr/local chip=x64 flutter_zip=flutter_macos_3.47.5-stable.zip
    flutter_sha=a7893bb0feecd8bd066f4f7e850356f896a6fc3b862e6c506d21c76691a66b72 ;;
  *) echo 'STOP: unknown Mac'; exit 1 ;;
esac
openssl3="$brew/opt/openssl@3/bin/openssl"
seal() { "$openssl3" cms -encrypt -binary -stream -aes-256-cbc -outform DER -in "$1" -out "$2" "$builder/ios_recipient.pem"; }
finish() {
  code=$?
  if [[ $code != 0 ]]; then
    echo "STOP: $stage"
    grep -ho 'STOP: [a-z0-9=, -]*' "$log" | tail -3 || true
  fi
  seal "$log" "$out/private-log.cms" || true
  exit "$code"
}
stage=inputs
trap finish EXIT
step() { stage="$1"; echo "$(date -u +%H:%M:%S) $1"; }

[[ "$REQUESTED_SOURCE" =~ ^[0-9a-f]{40}$ && "$BUILD_NUMBER" =~ ^[1-9][0-9]{0,8}$ &&
   "$BUILD_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && "$POD_LOCK_SHA" =~ ^[0-9a-f]{64}$ &&
   "$SWIFT_LOCK_SHA" =~ ^[0-9a-f]{64}$ ]]

step source
branch=codex/ios-map-transfer-integrity-mac-20261027
remote=git@github.com:Ahgarzon/tourmaps-mobile-ios.git
printf '%s\n' "${TOURMAPS_SOURCE_SSH_KEY//$'\r'/}" > "$work/source-key"
unset TOURMAPS_SOURCE_SSH_KEY
export GIT_SSH_COMMAND="ssh -i $work/source-key -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=$builder/github_known_hosts"
[[ "$(git ls-remote "$remote" "refs/heads/$branch" 2>>"$log" | cut -f1)" == "$REQUESTED_SOURCE" ]]
src="$work/source"
git init --quiet "$src"
cd "$src"
git remote add origin "$remote"
git fetch --quiet --depth=1 origin "$REQUESTED_SOURCE" >>"$log" 2>&1
git checkout --quiet --detach FETCH_HEAD
rm "$work/source-key"
unset GIT_SSH_COMMAND

step tools
# Apple accepts the iOS 26 SDK until April 2027 (ITMS-90725); 27.2 matches build 103.
case "$RUNNER_IMAGE" in
  macos-26|macos-26-intel) xcode=26.6 ;;
  xcode-27) xcode=27.2 ;;
  *) exit 1 ;;
esac
sudo xcode-select -s "/Applications/Xcode_$xcode.app"
[[ "$(xcodebuild -version | head -1)" == "Xcode $xcode" ]]
curl --fail --silent --show-error --location --retry 3 -o "$work/flutter.zip" \
  "https://storage.googleapis.com/flutter_infra_release/releases/stable/macos/$flutter_zip"
echo "$flutter_sha  $work/flutter.zip" | shasum -a 256 -c - >>"$log"
unzip -q "$work/flutter.zip" -d "$work"
rm "$work/flutter.zip"
# Flutter gives Xcode one minute to print the settings of a project, tries twice and
# then drops the whole archive. A busy free Mac needs more: wait up to ten minutes.
# Without its stamp the tool builds itself again, with the versions it already pins.
settings="$work/flutter/packages/flutter_tools/lib/src/ios/xcodeproj.dart"
[[ "$(grep -c 'Duration timeout = const Duration(minutes: 1),' "$settings")" == 2 ]]
perl -pi -e 's/Duration timeout = const Duration\(minutes: 1\),/Duration timeout = const Duration(minutes: 10),/' "$settings"
rm "$work/flutter/bin/cache/flutter_tools.stamp"
node_bin="$(ls -d "$RUNNER_TOOL_CACHE"/node/22.*/"$chip"/bin | tail -1)"
python_bin="$(ls -d "$RUNNER_TOOL_CACHE"/Python/3.13.*/"$chip"/bin | tail -1)"
"$python_bin/python3" -m venv "$work/venv"
"$work/venv/bin/pip" install --quiet --disable-pip-version-check codemagic-cli-tools==0.73.3 >>"$log" 2>&1
export GEM_HOME="$work/gems" GEM_PATH="$work/gems"
gem install cocoapods -v 1.16.2 --no-document >>"$log" 2>&1
export PATH="$work/gems/bin:$node_bin:$work/flutter/bin:$work/venv/bin:$PATH"
export PUB_CACHE="$work/pub" COCOAPODS_DISABLE_STATS=true FLUTTER_SUPPRESS_ANALYTICS=true LANG=en_US.UTF-8
[[ "$(pod --version 2>>"$log")" == 1.16.2 && "$(node --version)" == v22.* ]]
flutter --version >>"$log" 2>&1
[[ -s "$work/flutter/bin/cache/flutter_tools.stamp" ]]

step archive
# Same names and values as the reviewed workflow. The recipe refuses to sign or
# archive when any of them disagrees with the source, locks or destinations.
export CM_BUILD_ID="github-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT" CM_BUILD_DIR="$src" CM_COMMIT="$REQUESTED_SOURCE"
export CM_WORKFLOW_NAME='TourMaps full client: App Store eligible internal test'
export TOURMAPS_API_BASE_URL=https://tourmaps-api-62-171-153-218.sslip.io
export TOURMAPS_JARVIS_URL="$TOURMAPS_API_BASE_URL/api/v1/tourist/chat"
export TOURMAPS_IOS_MAP_PROVIDER=apple-mapkit TOURMAPS_IOS_FIREBASE_PROVIDER=native-sdk
export TOURMAPS_IOS_ANDROID_JARVIS_PARITY=true
export TOURMAPS_CLOUD_ACCOUNT_CONFIRMED=true TOURMAPS_CLOUD_NO_PAID_USAGE_CONFIRMED=true
export TOURMAPS_FULL_CLIENT_APPROVED=true TOURMAPS_HOSTED_PROVIDER_AUTHORIZED=true
export TOURMAPS_INTERNAL_TESTFLIGHT_APPROVED=true TOURMAPS_PUBLIC_ELIGIBLE_APPROVED=true
export TOURMAPS_IOS_BUILD_NUMBER="$BUILD_NUMBER" TOURMAPS_IOS_BUILD_NUMBER_CONFIRMED=true
export TOURMAPS_IOS_EXPECTED_COMMIT="$REQUESTED_SOURCE" TOURMAPS_IOS_SOURCE_CONFIRMED=true
export TOURMAPS_IOS_TEAM_ID=5M6876T8DW TOURMAPS_IOS_VERSION="$BUILD_VERSION"
export TOURMAPS_REVIEWED_POD_LOCK_SHA256="$POD_LOCK_SHA" TOURMAPS_REVIEWED_SWIFTPM_LOCK_SHA256="$SWIFT_LOCK_SHA"
bash tourmaps-ci/ios/build-full-client.sh >>"$log" 2>&1 &
recipe=$!
# Public progress: fixed milestone names only, never a private log line.
milestones=('All tests passed!|flutter-tests' 'Pod installation complete|pods' '\*\* TEST SUCCEEDED \*\*|native-tests'
  'Full-client settings checks passed|signing-settings' 'Built .*\.ipa|signed-ipa' 'IPA identity/signature inspected|ipa-inspected')
started=$SECONDS
seen=''
while kill -0 "$recipe" 2>/dev/null; do
  sleep 60
  for item in "${milestones[@]}"; do
    name="${item##*|}"
    if [[ " $seen " != *" $name "* ]] && grep -Eq "${item%|*}" "$log"; then
      seen="$seen $name"
      echo "$(date -u +%H:%M:%S)   $name ($(( (SECONDS - started) / 60 )) min)"
      # From here on nothing uses the simulator of the native tests: leave the Mac to the archive.
      [[ "$name" != signing-settings ]] || xcrun simctl shutdown all >>"$log" 2>&1 || true
    fi
  done
  if (( SECONDS - started > 315 * 60 )); then
    stage=archive-time-limit
    kill "$recipe"
    exit 1
  fi
done
wait "$recipe"

step seal
verified=build/tourmaps-full/verified
[[ "$(ls "$verified" | wc -l | tr -d ' ')" == 2 ]]
tar -cf "$work/archive.tar" -C "$verified" .
seal "$work/archive.tar" "$out/ios-archive.cms"
echo 'Archive signed and inspected. Apple upload, processing and physical checks are separate.'

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FLOW = (ROOT / '.github/workflows/ios-store-archive.yml').read_text()
SCRIPT = (ROOT / 'builder/build_ios_archive.sh').read_text()


class IosArchive(unittest.TestCase):
    def test_only_a_manual_run_of_main_by_the_team_can_sign(self):
        triggers = FLOW.split('permissions:')[0]
        self.assertIn('workflow_dispatch:', triggers)
        for other in ('push:', 'pull_request', 'schedule:', 'issue_comment', 'workflow_run'):
            self.assertNotIn(other, triggers)
        self.assertIn("(github.actor_id == '114458437' || github.actor_id == '340242138') && github.ref == 'refs/heads/main'", FLOW)
        self.assertIn('environment: ios-signing', FLOW)
        self.assertIn('runs-on: ${{ inputs.runner }}\n', FLOW)
        # Only standard images: larger runners are billed even in public repositories.
        options = re.search(r'options:\n((?:          - .*\n)+)', FLOW)[1]
        self.assertEqual(re.findall(r'- (\S+)', options), ['macos-26', 'macos-26-intel', 'xcode-27'])
        self.assertIn('default: macos-26', FLOW)

    def test_inputs_reach_the_shell_only_as_environment(self):
        for block in re.findall(r'run: (?:\|\n(?:          .*\n)+|.*)', FLOW):
            self.assertNotIn('${{', block)

    def test_signing_material_never_meets_the_release_token(self):
        sign, keep = FLOW.split('- name: Publish the encrypted results')
        self.assertNotIn('GH_TOKEN', sign)
        self.assertNotIn('secrets.', keep)
        # Only the sealed files leave the runner; the server fetches them without a GitHub key.
        self.assertIn('files=("$RUNNER_TEMP"/tourmaps-ios-out/*.cms)', keep)
        self.assertIn('--prerelease --latest=false', keep)
        self.assertNotIn('upload-artifact', FLOW)

    def test_private_output_stays_in_the_encrypted_log(self):
        self.assertIn('build-full-client.sh >>"$log" 2>&1 &', SCRIPT)
        self.assertNotRegex(SCRIPT, r'\b(?:tail|cat|sed|head|less|more)\s[^\n|]*"\$log"')

    def test_the_script_stops_before_the_job_so_the_log_is_sealed(self):
        minutes = int(re.search(r'timeout-minutes: (\d+)', FLOW)[1])
        self.assertLess(int(re.search(r'SECONDS - started > (\d+) \* 60', SCRIPT)[1]) + 15, minutes)
        self.assertLessEqual(minutes, 360)
        self.assertNotIn('set -x', SCRIPT)
        self.assertIn('BEGIN CERTIFICATE', (ROOT / 'builder/ios_recipient.pem').read_text())
        self.assertNotIn('PRIVATE KEY', (ROOT / 'builder/ios_recipient.pem').read_text())

    def test_both_kinds_of_mac_use_a_checked_flutter_and_no_path_of_the_other(self):
        machines = re.search(r'case "\$\(uname -m\)" in\n(.*?)esac', SCRIPT, re.S)[1]
        self.assertEqual(re.findall(r'^  (\w+)\) brew=(\S+) chip=(\S+) flutter_zip=(\S+)$', machines, re.M), [
            ('arm64', '/opt/homebrew', 'arm64', 'flutter_macos_arm64_3.47.5-stable.zip'),
            ('x86_64', '/usr/local', 'x64', 'flutter_macos_3.47.5-stable.zip')])
        self.assertEqual(len(set(re.findall(r'flutter_sha=([0-9a-f]{64}) ;;', machines))), 2)
        rest = SCRIPT.replace(machines, '')
        self.assertIn('echo "$flutter_sha  $work/flutter.zip" | shasum -a 256 -c -', rest)
        for only in ('arm64', 'x64', '/opt/homebrew', '/usr/local'):
            self.assertNotIn(only, rest)

    def test_a_slow_mac_gets_time_to_answer_before_the_archive_is_dropped(self):
        # Run 51315408169: 75 minutes lost because Xcode took over a minute to print its settings.
        unzip, limit, stamp, tool = (SCRIPT.index(x) for x in (
            'unzip -q', "perl -pi -e 's/Duration timeout", 'rm "$work/flutter/bin/cache/flutter_tools.stamp"',
            'flutter --version >>"$log"'))
        self.assertTrue(unzip < limit < stamp < tool)
        # Another Flutter with other limits stops here, not after an hour.
        self.assertIn("""[[ "$(grep -c 'Duration timeout = const Duration(minutes: 1),' "$settings")" == 2 ]]""", SCRIPT)
        self.assertIn('[[ -s "$work/flutter/bin/cache/flutter_tools.stamp" ]]', SCRIPT[tool:])
        self.assertIn('[[ "$name" != signing-settings ]] || xcrun simctl shutdown all', SCRIPT)

    def test_two_kinds_of_mac_can_race_but_never_two_of_the_same(self):
        self.assertIn('group: tourmaps-ios-store-archive-${{ inputs.runner }}\n      cancel-in-progress: false', FLOW)

    @unittest.skipIf(os.name == 'nt', 'needs the perl of a Mac or Linux')
    def test_the_longer_wait_changes_both_limits_and_nothing_else(self):
        line = next(x for x in SCRIPT.splitlines() if x.startswith('perl -pi -e'))
        before = ('a({\n    Duration timeout = const Duration(minutes: 1),\n  })\n'
                  'b({\n    Duration timeout = const Duration(minutes: 1),\n    Duration other = const Duration(minutes: 1),\n  })\n')
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder, 'xcodeproj.dart')
            file.write_text(before)
            subprocess.run(['bash', '-c', line], env={**os.environ, 'settings': str(file)}, check=True)
            self.assertEqual(file.read_text(), before.replace('timeout = const Duration(minutes: 1)', 'timeout = const Duration(minutes: 10)'))

    def test_does_not_upload_to_apple(self):
        for word in ('altool', 'app-store-connect', 'APP_STORE_CONNECT'):
            self.assertNotIn(word, SCRIPT + FLOW)

    @unittest.skipIf(os.name == 'nt', 'Windows may resolve bash to WSL')
    def test_script_parses(self):
        subprocess.run(['bash', '-n', 'builder/build_ios_archive.sh'], cwd=ROOT, check=True)


if __name__ == '__main__':
    unittest.main()

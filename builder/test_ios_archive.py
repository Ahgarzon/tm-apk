import os
import re
import subprocess
import unittest
from pathlib import Path

from ios_simulators import FLUTTER

ROOT = Path(__file__).resolve().parents[1]
FLOW = (ROOT / '.github/workflows/ios-store-archive.yml').read_text()
SCRIPT = (ROOT / 'builder/build_ios_archive.sh').read_text()


class IosArchive(unittest.TestCase):
    def test_only_a_manual_run_of_main_by_the_owner_can_sign(self):
        triggers = FLOW.split('permissions:')[0]
        self.assertIn('workflow_dispatch:', triggers)
        for other in ('push:', 'pull_request', 'schedule:', 'issue_comment', 'workflow_run'):
            self.assertNotIn(other, triggers)
        self.assertIn("github.actor_id == '114458437' && github.ref == 'refs/heads/main'", FLOW)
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

    def test_every_mac_uses_the_reviewed_flutter(self):
        # The same two files that the simulators use, each one with its own digest.
        for archive, digest in FLUTTER.values():
            self.assertRegex(SCRIPT, rf'flutter={re.escape(archive)}\n\s+flutter_sha={digest} ;;')
        self.assertIn('echo "$flutter_sha  $work/flutter.zip" | shasum -a 256 -c -', SCRIPT)

    def test_does_not_upload_to_apple(self):
        for word in ('altool', 'app-store-connect', 'APP_STORE_CONNECT'):
            self.assertNotIn(word, SCRIPT + FLOW)

    @unittest.skipIf(os.name == 'nt', 'Windows may resolve bash to WSL')
    def test_script_parses(self):
        subprocess.run(['bash', '-n', 'builder/build_ios_archive.sh'], cwd=ROOT, check=True)


if __name__ == '__main__':
    unittest.main()

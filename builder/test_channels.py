import os
import unittest
import tempfile
import json
from pathlib import Path
from unittest.mock import patch
import build
from channels import CHANNELS, identity, next_number, version_name, verified_pair
from source_gate import verify_dedicated_api_source
from realtime_config import android_realtime_defines


class Channels(unittest.TestCase):
    def test_duplicate_guard_scans_past_drafts_and_checks_only_latest_pair(self):
        def row(channel, number):
            tag, apk = identity(channel, '1.0.1', number)
            meta = {'source_commit': 'a'*40, 'version': '1.0.1', 'build_number': number,
                    'channel': channel+'-not-Play-Store', 'realtime_authority': 'v2',
                    'clean_tree_at_build': True, 'qa': {'native_runtime_smoke': True},
                    'artifact': {'filename': apk, 'bytes': 13, 'sha256': 'e'*64},
                    'signing': {'signature_verified': True, 'certificate_sha256': CHANNELS[channel]['cert']}}
            return {'tag_name': tag, 'draft': False, 'assets': [
                {'name': 'tourmaps-release.json', 'proof': meta},
                {'name': apk, 'state': 'uploaded', 'size': 13, 'digest': 'sha256:'+'e'*64}]}
        def check(rows, source='a'*40):
            return verified_pair(rows, source, lambda asset: asset['proof'])
        drafts = [{'draft': True, 'tag_name': 'v1.0.1-tourmaps-store'+str(i)} for i in range(110)]
        old = {'tag_name': 'v1.0.0-tourmaps-pilot57', 'draft': False, 'assets': []}
        one, two = row('pilot', 58), row('original', 58)
        rows = drafts + [old, two, one]
        self.assertTrue(check(rows))
        self.assertFalse(check(rows, 'b'*40))
        self.assertFalse(check(drafts))
        with self.assertRaisesRegex(ValueError, 'Partial'):
            check([one])
        with self.assertRaisesRegex(ValueError, 'Partial'):
            check([two, row('pilot', 59)])
        one['assets'][1]['digest'] = 'sha256:'+'f'*64
        with self.assertRaisesRegex(ValueError, 'Unverified'):
            check(rows)

    def test_android_release_uses_the_same_firebase_event_authority_as_ios(self):
        config = {
            'project_info': {
                'project_id': 'tourmapspopayan',
                'firebase_url': 'https://tourmapspopayan-default-rtdb.firebaseio.com',
            },
            'client': [{
                'client_info': {'android_client_info': {'package_name': 'com.gopluss.tourmapsgo'}},
                'api_key': [{'current_key': 'AIza' + 'a' * 35}],
            }],
        }
        defines = android_realtime_defines(config)
        self.assertIn('--dart-define=TOURMAPS_REALTIME_AUTHORITY_MODE=v2', defines)
        self.assertIn('--dart-define=TOURMAPS_TOURIST_EVENT_V2=true', defines)
        self.assertIn('--dart-define=TOURMAPS_FIREBASE_PROJECT_ID=tourmapspopayan', defines)
        self.assertIn('--dart-define=TOURMAPS_FIREBASE_DATABASE_URL=https://tourmapspopayan-default-rtdb.firebaseio.com', defines)
        self.assertIn('--dart-define=TOURMAPS_FIREBASE_API_KEY=' + 'AIza' + 'a' * 35, defines)
        source = (Path(__file__).parent / 'build.py').read_text()
        command = source[source.index("run('apk-build'"):source.index('SOURCE_DIR, env)', source.index("run('apk-build'"))]
        self.assertIn('*realtime_defines', command)
        for name, bad_value in [('project_id', 'another-project'), ('firebase_url', 'http://tourmapspopayan-default-rtdb.firebaseio.com')]:
            broken = json.loads(json.dumps(config))
            broken['project_info'][name] = bad_value
            with self.assertRaises(ValueError):
                android_realtime_defines(broken)
        config['client'][0]['api_key'][0]['current_key'] = 'invalid'
        with self.assertRaises(ValueError):
            android_realtime_defines(config)

    def test_native_permission_regression_is_required_before_compilation(self):
        code = (Path(__file__).parent / 'build.py').read_text()
        self.assertIn("run('microphone-policy-compile'", code)
        self.assertIn("run('microphone-policy-tests'", code)
        self.assertLess(code.index("run('microphone-policy-tests'"), code.index("run('apk-build'"))
        self.assertIn("'native_permission_policy': 'passed'", code)

    def test_release_uses_the_dedicated_api_instead_of_a_legacy_default(self):
        for name, step in (('build.py', "run('apk-build'"), ('build_store_bundle.py', "run('store-bundle-build'")):
            code = (Path(__file__).parent / name).read_text(encoding='utf-8')
            command = code[code.index(step):code.index('SOURCE_DIR,', code.index(step))]
            self.assertIn('app_defines()', command, name)
        self.assertIn('--dart-define=TOURMAPS_API_BASE_URL=https://tourmaps-api-62-171-153-218.sslip.io',
                      build.app_defines())

    def test_boro_is_the_guide_and_jarvis_comes_back_only_when_asked(self):
        with patch.dict(os.environ):
            os.environ.pop('TOURMAPS_GUIDE', None)
            self.assertIn('--dart-define=TOURMAPS_BORO=true', build.app_defines())
            os.environ['TOURMAPS_GUIDE'] = 'Jarvis'
            self.assertIn('--dart-define=TOURMAPS_BORO=false', build.app_defines())
            os.environ['TOURMAPS_GUIDE'] = 'Nadia'
            with self.assertRaises(ValueError):
                build.app_defines()

    def test_no_build_is_kept_without_the_guide_on_the_map(self):
        code = (Path(__file__).parent / 'build.py').read_text(encoding='utf-8')
        smoke = code[code.index('def native_smoke('):code.index('def list_releases(')]
        self.assertLess(smoke.index('guide_present(adb, env, activity, channel)'), smoke.index("'native_runtime_smoke': True"))

    def test_release_rejects_source_that_ignores_the_https_setting(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            adapter = root / 'lib/services/tourmaps_api_config.dart'
            adapter.parent.mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, 'select the dedicated'):
                adapter.write_text('const old = "http://94.72.117.162:3001";')
                verify_dedicated_api_source(root)
            adapter.write_text("const api = 'TOURMAPS_API_BASE_URL'; const fallback = 'https://tourmaps-api-62-171-153-218.sslip.io';")
            other = root / 'lib/old.dart'
            other.write_text("const old = 'http://94.72.117.162:3001';")
            with self.assertRaisesRegex(ValueError, 'retired cleartext'):
                verify_dedicated_api_source(root)
            other.write_text('const current = 1;')
            verify_dedicated_api_source(root)

    def test_signature_channels_are_not_interchangeable(self):
        self.assertNotEqual(CHANNELS['pilot']['cert'], CHANNELS['original']['cert'])
        self.assertEqual(CHANNELS['pilot']['compatible_with'], 54)
        self.assertEqual(CHANNELS['original']['compatible_with'], 55)

    def test_numbers_consider_both_channels_and_drafts(self):
        self.assertEqual(next_number([]), 57)
        self.assertEqual(next_number([{'tag_name': 'v1.0.35-tourmaps-original59', 'draft': True},
                                     {'tag_name': 'v1.0.34-tourmaps-pilot58'},
                                     {'tag_name': 'v1.0.32-original56'}]), 60)

    def test_version_tracks_source_baseline_and_candidate(self):
        self.assertEqual(version_name('name: app\nversion: 1.0.30+54\n', 57), '1.0.33')
        for value, number in [('version: 1.0.30', 57), ('version: 1.0.30+54', 54)]:
            with self.assertRaises(ValueError):
                version_name(value, number)

    def test_fixed_tag_identity_rejects_unknown_channel(self):
        self.assertEqual(identity('original', '1.0.33', 57),
                         ('v1.0.33-tourmaps-original57', 'TourMaps-Go-1.0.33+57-original.apk'))
        with self.assertRaises(ValueError):
            identity('../private', '1.0.33', 57)

    def test_both_native_gates_precede_drafts_and_original_is_existing(self):
        code = (Path(__file__).parent / 'build.py').read_text()
        self.assertIn("[('pilot', apk), ('original', original_apk)]", code)
        self.assertLess(code.index('qa = native_smoke(candidate'), code.index("run('release-draft-"))
        self.assertLess(code.index("hashlib.sha256(original_cert.stdout)"), code.index("run('sign-existing-original'"))
        self.assertNotIn('VERSION', code)
        self.assertIn("avd = 'TourMaps_Cloud_'+channel", code)

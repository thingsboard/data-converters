import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

import data_converters_validator as v


def write(path, content=''):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as f:
        f.write(content)


def make_tree(root, script_lang='TBEL'):
    base = os.path.join(root, 'VENDORS', 'Acme')
    write(os.path.join(base, 'logo.svg'), '<svg/>')
    write(os.path.join(base, 'info.json'), json.dumps({'description': 'd', 'url': 'https://acme.example'}))
    write(os.path.join(base, 'M1', 'info.json'), json.dumps({'url': 'u', 'label': 'l', 'description': 'd'}))
    write(os.path.join(base, 'M1', 'photo.png'), 'png')
    conv = os.path.join(base, 'M1', 'TTN', 'uplink')
    write(os.path.join(conv, 'converter.json'), json.dumps({'configuration': {'scriptLang': script_lang}}))
    for name in ('metadata', 'payload', 'result'):
        write(os.path.join(conv, name + '.json'), '{}')
    return 'VENDORS/Acme/M1/TTN/uplink'


class ValidatorRulesTest(unittest.TestCase):
    def test_js_converter_refused(self):
        msg = v.tbel_violation({"configuration": {"scriptLang": "JS"}}, "VENDORS/A/B/TTN/uplink")
        self.assertEqual(msg, "VENDORS/A/B/TTN/uplink: converters are accepted only in TBEL; "
                              "rewrite this converter in TBEL (JS is no longer accepted)")

    def test_missing_script_lang_refused(self):
        self.assertIsNotNone(v.tbel_violation({"configuration": {}}, "d"))

    def test_tbel_converter_accepted(self):
        self.assertIsNone(v.tbel_violation({"configuration": {"scriptLang": "TBEL"}}, "d"))

    def test_static_check_has_no_tb_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(tmp)
            with mock.patch.object(v, 'RestClient') as rest:
                self.assertTrue(v.static_check_tree(tmp))
            rest.assert_not_called()

    def test_deleted_converter_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(tmp)
            list_file = os.path.join(tmp, 'list.txt')
            write(list_file, 'VENDORS/Acme/Gone/TTN/uplink\n')
            client = mock.Mock()
            out = io.StringIO()
            with redirect_stdout(out):
                ok = v.check_listed_converters(client, tmp, list_file)
            self.assertTrue(ok)
            self.assertIn('skipped (deleted): VENDORS/Acme/Gone/TTN/uplink', out.getvalue())
            self.assertEqual(client.mock_calls, [])

    def test_js_converter_in_list_fails_without_tb_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            rel = make_tree(tmp, script_lang='JS')
            list_file = os.path.join(tmp, 'list.txt')
            write(list_file, rel + '\n')
            client = mock.Mock()
            out = io.StringIO()
            with redirect_stdout(out):
                ok = v.check_listed_converters(client, tmp, list_file)
            self.assertFalse(ok)
            self.assertIn('accepted only in TBEL', out.getvalue())
            self.assertEqual(client.mock_calls, [])

    def test_messages_show_paths_relative_to_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            rel = make_tree(tmp)
            os.remove(os.path.join(tmp, rel, 'metadata.json'))
            list_file = os.path.join(tmp, 'list.txt')
            write(list_file, rel + '\n')
            out = io.StringIO()
            with redirect_stdout(out), mock.patch.object(v, 'DISPLAY_ROOT', tmp):
                v.check_listed_converters(mock.Mock(), tmp, list_file)
            self.assertIn('Validation failed for ' + rel + ': metadata.json is missing.', out.getvalue())
            self.assertNotIn(tmp, out.getvalue())

    def test_downlink_routed_by_last_component_with_uplink_in_root(self):
        with tempfile.TemporaryDirectory(prefix='uplink-x') as tmp:
            rel = make_tree(tmp).replace('uplink', 'downlink')
            conv = os.path.join(tmp, rel)
            write(os.path.join(conv, 'converter.json'), json.dumps({'configuration': {'scriptLang': 'TBEL'}}))
            for name in ('metadata', 'payload', 'result'):
                write(os.path.join(conv, name + '.json'), '{}')
            client = mock.Mock()
            client.converter_controller.test_down_link_converter.return_value = {'output': '{}', 'error': ''}
            with mock.patch.object(v.time, 'sleep'), redirect_stdout(io.StringIO()):
                ok = v.check_converter_on_tb(client, conv)
            self.assertTrue(ok)
            client.converter_controller.test_down_link_converter.assert_called_once()
            client.converter_controller.test_up_link_converter.assert_not_called()

    def test_failing_call_reported_and_next_converter_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = make_tree(tmp)
            second = 'VENDORS/Acme/M1/TTN/downlink'
            for name in ('metadata', 'payload', 'result'):
                write(os.path.join(tmp, second, name + '.json'), '{}')
            write(os.path.join(tmp, second, 'converter.json'), json.dumps({'configuration': {'scriptLang': 'TBEL'}}))
            list_file = os.path.join(tmp, 'list.txt')
            write(list_file, first + '\n' + second + '\n')
            client = mock.Mock()
            client.converter_controller.test_up_link_converter.side_effect = RuntimeError('boom')
            client.converter_controller.test_down_link_converter.return_value = {'output': '{}', 'error': ''}
            out = io.StringIO()
            with mock.patch.object(v.time, 'sleep'), redirect_stdout(out):
                ok = v.check_listed_converters(client, tmp, list_file)
            self.assertFalse(ok)
            self.assertIn('Validation failed for', out.getvalue())
            self.assertIn('boom', out.getvalue())
            client.converter_controller.test_down_link_converter.assert_called_once()

    def test_invalid_json_reported_not_raised(self):
        with tempfile.TemporaryDirectory() as tmp:
            rel = make_tree(tmp)
            write(os.path.join(tmp, rel, 'converter.json'), '{not json')
            list_file = os.path.join(tmp, 'list.txt')
            write(list_file, rel + '\n')
            out = io.StringIO()
            with redirect_stdout(out):
                ok = v.check_listed_converters(mock.Mock(), tmp, list_file)
            self.assertFalse(ok)
            self.assertIn('Validation failed for', out.getvalue())

    def test_main_without_existing_converters_skips_login(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(tmp)
            list_file = os.path.join(tmp, 'list.txt')
            write(list_file, 'VENDORS/Acme/Gone/TTN/uplink\n')
            out = io.StringIO()
            with mock.patch.object(v, 'RestClient') as rest, redirect_stdout(out):
                code = v.main(['--root', tmp, '--converters', list_file])
            self.assertEqual(code, 0)
            rest.assert_not_called()
            self.assertIn('No converters to check on ThingsBoard.', out.getvalue())

    def test_main_login_failure_exits_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            rel = make_tree(tmp)
            list_file = os.path.join(tmp, 'list.txt')
            write(list_file, rel + '\n')
            out = io.StringIO()
            with mock.patch.object(v, 'RestClient') as rest, redirect_stdout(out):
                rest.return_value.login.side_effect = ConnectionError('refused')
                code = v.main(['--root', tmp, '--converters', list_file])
            self.assertEqual(code, 1)
            self.assertIn('Login to ThingsBoard', out.getvalue())


class UnwrapAuthTest(unittest.TestCase):
    def test_unwrap_call_uses_api_key_form(self):
        with tempfile.TemporaryDirectory() as root:
            directory = os.path.join(root, 'uplink')
            write(os.path.join(directory, 'converter.json'), json.dumps({
                'converterVersion': 2, 'integrationType': 'CHIRPSTACK',
                'configuration': {'scriptLang': 'TBEL', 'tbelDecoder': 'return {};'}}))
            write(os.path.join(directory, 'metadata.json'), '{}')
            write(os.path.join(directory, 'payload.json'), '{}')
            write(os.path.join(directory, 'result.json'), '{}')
            client = mock.MagicMock()
            client.api_client.call_api.return_value = ({'payload': {}, 'metadata': {}},)
            client.converter_controller.test_up_link_converter.return_value = {'outputMsg': {}}
            with redirect_stdout(io.StringIO()):
                v.validate_uplink_downlink(client, directory)
            call = client.api_client.call_api.call_args
            self.assertEqual(call.args[0], '/api/converter/unwrap/CHIRPSTACK')
            self.assertEqual(call.kwargs['auth_settings'], ['ApiKeyForm'])


if __name__ == '__main__':
    unittest.main()

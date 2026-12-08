import os
import json
import base64
import time
from tb_rest_client.rest_client import RestClient
import re
import argparse
import sys

TBEL_ONLY_MESSAGE = "{directory}: converters are accepted only in TBEL; rewrite this converter in TBEL (JS is no longer accepted)"

ALLOWED_INTEGRATION_DIRECTORIES = {'SIGFOX', 'THINGPARK', 'TPE', 'CHIRPSTACK', 'PARTICLE', 'HTTP', 'MQTT', 'PUB_SUB',
                                   'AWS_IOT', 'AWS_SQS', 'AWS_KINESIS', 'IBM_WATSON_IOT', 'TTN', 'TTI',
                                   'AZURE_EVENT_HUB', 'OPC_UA', 'CUSTOM', 'UDP', 'TCP', 'KAFKA', 'AZURE_IOT_HUB',
                                   'APACHE_PULSAR', 'RABBITMQ', 'LORIOT', 'COAP', 'TUYA', 'AZURE_SERVICE_BUS', 'KPN'}

# Paths in messages are shown relative to --root, so logs read VENDORS/<vendor>/...
DISPLAY_ROOT = None


def shown(path):
    return os.path.relpath(path, DISPLAY_ROOT) if DISPLAY_ROOT else path


def find_payload_and_result_pairs(directory):
    payloads = sorted([f for f in os.listdir(directory) if re.match(r'payload(_\d+)?\.json', f)])
    results = sorted([f for f in os.listdir(directory) if re.match(r'result(_\d+)?\.json', f)])

    pairs = []

    if 'payload.json' in payloads and 'result.json' in results:
        pairs.append(('payload.json', 'result.json'))
    elif 'payload.json' in payloads and 'result.json' not in results:
        print(f"Validation failed for {shown(directory)}: payload.json is present, but result.json is missing.")
    elif 'result.json' in results and 'payload.json' not in payloads:
        print(f"Validation failed for {shown(directory)}: result.json is present, but payload.json is missing.")

    for payload_file in payloads:
        if re.match(r'payload_\d+\.json', payload_file):
            suffix = re.search(r'_(\d+)\.json', payload_file).group(1)
            result_file = f"result_{suffix}.json"
            if result_file in results:
                pairs.append((payload_file, result_file))
            else:
                print(f"Validation failed for {shown(directory)}: {payload_file} is present, but {result_file} is missing.")

    for result_file in results:
        if re.match(r'result_\d+\.json', result_file):
            suffix = re.search(r'_(\d+)\.json', result_file).group(1)
            payload_file = f"payload_{suffix}.json"
            if payload_file not in payloads:
                print(f"Validation failed for {shown(directory)}: {result_file} is present, but {payload_file} is missing.")

    return pairs


def tbel_violation(converter, directory):
    configuration = converter.get('configuration') or {}
    if configuration.get('scriptLang') != 'TBEL':
        return TBEL_ONLY_MESSAGE.format(directory=shown(directory))
    return None


def check_converter_files(directory):
    """File presence checks of a converter directory; no ThingsBoard call."""
    converter_file = os.path.join(directory, 'converter.json')
    metadata_file = os.path.join(directory, 'metadata.json')

    if not os.path.exists(converter_file):
        print(f"Validation failed for {shown(directory)}: converter.json is missing.")
        return False
    if os.path.getsize(converter_file) == 0:
        print(f"Validation failed for {shown(directory)}: converter.json is empty.")
        return False

    if not os.path.exists(metadata_file):
        print(f"Validation failed for {shown(directory)}: metadata.json is missing.")
        return False
    if os.path.getsize(metadata_file) == 0:
        print(f"Validation failed for {shown(directory)}: metadata.json is empty.")
        return False

    if not find_payload_and_result_pairs(directory):
        print(f"Validation failed for {shown(directory)}: No valid payload-result pairs found.")
        return False

    return True


def validate_uplink_downlink(client, directory):
    if not check_converter_files(directory):
        return False

    converter_file = os.path.join(directory, 'converter.json')
    metadata_file = os.path.join(directory, 'metadata.json')

    with open(converter_file) as f:
        converter = json.load(f)
    with open(metadata_file) as f:
        metadata = json.load(f)

    configuration = converter.get('configuration')
    script_lang = configuration.get('scriptLang')
    version = converter.get('converterVersion')
    integration_type = converter.get('integrationType')
    is_dedicated = version == 2 and integration_type in ALLOWED_INTEGRATION_DIRECTORIES

    payload_result_pairs = find_payload_and_result_pairs(directory)

    success = True

    for payload_file, result_file in payload_result_pairs:
        request = {
            "metadata": metadata,
        }

        if not os.path.exists(os.path.join(directory, payload_file)):
            print(f"Validation failed for {shown(directory)}: {payload_file} is missing.")
            success = False
            continue
        if os.path.getsize(os.path.join(directory, payload_file)) == 0:
            print(f"Validation failed for {shown(directory)}: {payload_file} is empty.")
            success = False
            continue

        if not os.path.exists(os.path.join(directory, result_file)):
            print(f"Validation failed for {shown(directory)}: {result_file} is missing.")
            success = False
            continue
        if os.path.getsize(os.path.join(directory, result_file)) == 0:
            print(f"Validation failed for {shown(directory)}: {result_file} is empty.")
            success = False
            continue

        with open(os.path.join(directory, payload_file)) as pf:
            payload = json.load(pf)
        with open(os.path.join(directory, result_file)) as rf:
            expected_result = json.load(rf)

        direction = os.path.basename(os.path.normpath(directory))
        if direction == 'uplink':
            if is_dedicated :
                request["payload"] = payload
                unwrap_response = client.api_client.call_api('/api/converter/unwrap/' + integration_type,
                                                             'POST',
                                                             body=request,
                                                             async_req=False,
                                                             auth_settings = ['ApiKeyForm'],
                                                             response_type='JsonNode')[0]
                request["payload"] = unwrap_response["payload"]
                request["metadata"] = unwrap_response["metadata"]
            else :
                encoded_payload = base64.b64encode(json.dumps(payload).encode('utf-8')).decode('utf-8')
                request["payload"] = encoded_payload

            decoder = configuration.get("decoder") if script_lang == "JS" else configuration.get("tbelDecoder")
            request["decoder"] = decoder
            request["converter"] = converter

            result_value = client.converter_controller.test_up_link_converter(
                body=request, script_lang=script_lang)
        elif direction == 'downlink':
            encoder = configuration.get("encoder") if script_lang == "JS" else configuration.get("tbelEncoder")
            request["encoder"] = encoder
            request["msg"] = json.dumps(payload)
            request["msgType"] = "POST_TELEMETRY_REQUEST"
            request["integrationMetadata"] = {}
            result_value = client.converter_controller.test_down_link_converter(
                body=request, script_lang=script_lang)
        else:
            raise ValueError(f"Directory '{shown(directory)}' is not recognized as 'uplink' or 'downlink'.")

        if is_dedicated:
            output = result_value.get('outputMsg')
        else:
            output = result_value.get('output')
            if not output:
                raise ValueError(f"No 'output' field for converter from {shown(directory)} with payload {payload_file} and result {result_value}.")
            output = json.loads(output)
        error = result_value.get('error')

        if error != '':
            success = False
            result_message = f"Validation failed for {shown(directory)} with payload {payload_file} and result {result_file} with error: {error}\n"
        elif output == expected_result:
            result_message = f"Validation passed for {shown(directory)} with payload {payload_file} and result {result_file}\n"
        else:
            success = False
            result_message = (
                f"Validation failed for {shown(directory)} with payload {payload_file} and result {result_file}. Expected output does not match.\n"
                f"Expected:\n{json.dumps(expected_result, indent=2)}\n"
                f"Actual:\n{json.dumps(output, indent=2)}\n"
            )

        print(result_message)

        time.sleep(1)

    return success


def validate_device_files(device_path):
    required_files = {'info.json', 'photo.png'}
    found_files = set(file for file in os.listdir(device_path) if os.path.isfile(os.path.join(device_path, file)))
    missing_files = required_files - found_files

    if missing_files:
        print(f"Validation failed: Missing required files {', '.join(missing_files)} in {shown(device_path)}")
        return False

    info_path = os.path.join(device_path, 'info.json')
    if os.path.getsize(info_path) == 0:
        print(f"Validation failed: {info_path} is empty.")
        return False

    with open(info_path, 'r', encoding='utf-8') as info_file:
        info_data = json.load(info_file)

    required_keys = {'url', 'label', 'description'}
    missing_keys = required_keys - info_data.keys()
    if missing_keys:
        print(f"Validation failed: Missing keys {', '.join(missing_keys)} in {info_path}")
        return False

    empty_keys = [
        key for key in required_keys
        if not isinstance(info_data[key], str) or not info_data[key].strip()
    ]
    if empty_keys:
        print(f"Validation failed: Keys {', '.join(empty_keys)} in {info_path} have empty or invalid values.")
        return False

    if empty_keys:
        print(f"Validation failed: Keys {', '.join(empty_keys)} in {info_path} have empty values.")
        return False

    return True


def validate_company_files(company_path):
    required_files = ['logo.svg', 'info.json']
    all_present = True

    for file in required_files:
        file_path = os.path.join(company_path, file)
        if not os.path.exists(file_path):
            print(f"Validation failed: Missing '{file}' in {shown(company_path)}")
            all_present = False

    if "info.json" in required_files:
        info_path = os.path.join(company_path, "info.json")
        if os.path.exists(info_path):
            with open(info_path, 'r') as f:
                try:
                    data = json.load(f)
                except json.JSONDecodeError:
                    print(f"Validation failed: 'info.json' in {shown(company_path)} is not valid JSON")
                    return False

            allowed_keys = {"description", "url"}
            if set(data.keys()) != allowed_keys:
                print(f"Validation failed: 'info.json' in {shown(company_path)} contains invalid keys. Allowed keys are {allowed_keys}.")
                return False

            for key in allowed_keys:
                if not data[key] or not isinstance(data[key], str):
                    print(f"Validation failed: '{key}' in 'info.json' in {shown(company_path)} is missing or empty.")
                    return False

    return all_present

def static_check_tree(root):
    root_dir = os.path.join(root, 'VENDORS')
    all_success = True

    for company in os.listdir(root_dir):
        company_path = os.path.join(root_dir, company)

        if not os.path.isdir(company_path):
            continue

        if not validate_company_files(company_path):
            all_success = False
            continue

        for device in os.listdir(company_path):
            device_path = os.path.join(company_path, device)

            if not os.path.isdir(device_path):
                continue

            if not validate_device_files(device_path):
                all_success = False
                continue

            integrations = [item for item in os.listdir(device_path) if os.path.isdir(os.path.join(device_path, item))]
            if not integrations:
                print(f"Validation failed: No integration directories found in {shown(device_path)}")
                all_success = False
                continue

            for integration in integrations:
                if integration not in ALLOWED_INTEGRATION_DIRECTORIES:
                    print(f"Validation failed: Integration directory '{integration}' is not recognized.")
                    all_success = False
                    continue

                integration_path = os.path.join(device_path, integration)

                if not os.path.isdir(integration_path):
                    continue

                uplink_path = os.path.join(integration_path, 'uplink')
                downlink_path = os.path.join(integration_path, 'downlink')

                if not os.path.exists(uplink_path) and not os.path.exists(downlink_path):
                    print(f"Validation failed: Both 'uplink' and 'downlink' are missing in {shown(integration_path)}")
                    all_success = False

                if os.path.exists(uplink_path):
                    success = check_converter_files(uplink_path)
                    if not success:
                        all_success = False

                if os.path.exists(downlink_path):
                    success = check_converter_files(downlink_path)
                    if not success:
                        all_success = False

    return all_success


def check_converter_on_tb(client, directory):
    converter_file = os.path.join(directory, 'converter.json')
    if os.path.exists(converter_file) and os.path.getsize(converter_file) > 0:
        with open(converter_file) as f:
            message = tbel_violation(json.load(f), directory)
        if message:
            print(message)
            return False
    return validate_uplink_downlink(client, directory)


def check_listed_converters(client, root, list_file):
    all_success = True
    for rel in read_listed_converters(list_file):
        directory = os.path.join(root, rel)
        if not os.path.isdir(directory):
            print(f"skipped (deleted): {rel}")
            continue
        try:
            ok = check_converter_on_tb(client, directory)
        except Exception as e:
            print(f"Validation failed for {shown(directory)}: {e}")
            ok = False
        if not ok:
            all_success = False
    return all_success


def read_listed_converters(list_file):
    with open(list_file) as f:
        return [line.strip() for line in f if line.strip()]


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', required=True, help='directory that contains VENDORS')
    parser.add_argument('--converters', required=True, help='file with one converter directory per line')
    args = parser.parse_args(argv)
    global DISPLAY_ROOT
    DISPLAY_ROOT = args.root

    all_success = static_check_tree(args.root)

    listed = read_listed_converters(args.converters)
    if any(os.path.isdir(os.path.join(args.root, rel)) for rel in listed):
        tb_url = os.getenv("TB_URL", "http://localhost:8080")
        client = RestClient(base_url=tb_url)
        try:
            client.login(username=os.getenv("TB_USERNAME", "tenant@thingsboard.org"),
                         password=os.getenv("TB_PASSWORD", "tenant"))
        except Exception as e:
            print(f"Login to ThingsBoard at {tb_url} failed: {e}")
            return 1
        if not check_listed_converters(client, args.root, args.converters):
            all_success = False
    else:
        print("No converters to check on ThingsBoard.")

    if all_success:
        print("All converters data validated successfully.")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())

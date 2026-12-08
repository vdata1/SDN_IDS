import os
import json
import uuid

from traffic import validate_scenario, ATTACK_TYPES

ALLOWED_ATTACKERS = {"h1", "h2"}
ALLOWED_SERVERS = {"python", "php", "java", "nodejs", "deno", "bun"}

def validate_and_parse_scenario(raw_data):
    attacker = raw_data.get("attacker", "h1")
    target_server = raw_data.get("target_server", "python")
    duration_s = raw_data.get("duration_s", raw_data.get("duration"))

    assert duration_s is not None, "[!] Fandango Constraint Error: Missing duration_s"
    assert attacker in ALLOWED_ATTACKERS, \
        f"[!] Python Safety Error: attacker {attacker!r} not in {ALLOWED_ATTACKERS}"
    assert target_server in ALLOWED_SERVERS, \
        f"[!] Python Safety Error: target_server {target_server!r} not in {ALLOWED_SERVERS}"

    normalized = dict(raw_data)
    normalized["duration"] = duration_s
    normalized["attacker"] = attacker
    normalized["target_server"] = target_server

    attack_type = validate_scenario(normalized)
    normalized["attack_type"] = attack_type

    scenario_id = raw_data.get("id") or f"scenario_{uuid.uuid4().hex[:8]}"
    normalized["id"] = scenario_id

    return normalized

def save_scenario_to_json(scenario_data, output_path="scenarios/scenario_0001.json"):
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, 'w') as f:
        json.dump(scenario_data, f, indent=2)
    return output_path

import hashlib
import json


def normalize(value):
    """Drop null members and turn whole-number floats into integers."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: normalize(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [normalize(v) for v in value]
    return value


def canonical_parameters(parameters: dict) -> str:
    return json.dumps(normalize(parameters), sort_keys=True,
                      separators=(",", ":"), ensure_ascii=True)


def parameters_hash(parameters: dict) -> str:
    return hashlib.sha256(canonical_parameters(parameters).encode("ascii")).hexdigest()

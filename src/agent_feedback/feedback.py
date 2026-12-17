"""Never persist raw feedback or include it in diagnostics."""

import json
from copy import deepcopy

from .contract import ASSESSMENT, FEEDBACK, canonical, validate


def schema(refs, calls):
    spec = deepcopy(FEEDBACK)
    ids = sorted(set(refs) | set(calls))
    if ids:
        spec["properties"]["assessments"]["items"]["properties"]["id"]["enum"] = ids
    else:
        spec["properties"]["assessments"]["maxItems"] = 0
    return spec


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate_field")
    return result


def parse(value, refs, calls):
    try:
        if isinstance(value, (str, bytes)):
            if len(value if isinstance(value, bytes) else value.encode()) > 8192:
                return [], "invalid", 1
            value = json.loads(value, object_pairs_hook=_object)
        if type(value) is not dict or set(value) != {"assessments"}:
            return [], "invalid", 1
        entries = value["assessments"]
        if type(entries) is not list or len(entries) > 8 or len(canonical(value).encode()) > 8192:
            return [], "invalid", 1
        by_target = {}
        rejected = 0
        for entry in entries:
            try:
                validate(ASSESSMENT, entry)
                target = (entry["target"], entry["id"])
                if target[1] not in (refs if target[0] == "ref" else calls):
                    raise ValueError("not_eligible")
                if target in by_target and by_target[target] != entry:
                    by_target[target] = None
                    rejected += 1
                else:
                    by_target[target] = entry.copy()
            except (ValueError, TypeError):
                rejected += 1
        clean = [entry for entry in by_target.values() if entry]
        if rejected:
            return clean, "partial" if clean else "invalid", rejected
        return clean, "valid" if clean else "empty", 0
    except Exception:
        return [], "invalid", 1

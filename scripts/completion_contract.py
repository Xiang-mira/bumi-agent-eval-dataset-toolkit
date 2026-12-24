"""Compile the same minimum tool obligations for open review and v3 projection."""
from copy import deepcopy

from check_dependencies import automatic_checks, policy


def effective(case, batch):
    """Never replace user goals, add group IDs, or turn optional calls into required calls."""
    original = case.get('completion', {})
    result = deepcopy(original)
    required = result.get('required_checks') if isinstance(result, dict) else None
    if (batch.get('schema') != 'v3' or not isinstance(required, list)
            or not any(result.get(k) for k in ('required_checks', 'required_branches', 'verification_turns'))):
        # Missing/empty and malformed declarations still fail source validation.
        return result
    for n, t in enumerate(case['turns'], 1):
        if policy(t).get('mode') not in ('required', 'optional', 'forbidden'):
            continue
        # V7 applies scoring groups *after* resolving task completion. Bind the
        # original policy and its arguments even if the grouping changes.
        for identity in automatic_checks(t, n, batch):
            if identity not in required:
                required.append(identity)
    return result

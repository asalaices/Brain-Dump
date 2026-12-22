# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Creative Software Development
"""Bounded public failure receipts; subprocess output and exception text stay private."""
import re
import subprocess
import uuid

MESSAGES = {
    'runtime_unsupported': 'Installed Brain runtime is unsupported; use the reviewed release.',
    'authorization_denied': 'Brain authorization was denied or unavailable.',
    'contract_error': 'Brain input or output did not satisfy its contract.',
    'filesystem_error': 'Brain could not access a required local artifact.',
    'timeout': 'Brain operation timed out; inspect retained state before retrying.',
    'process_error': 'Brain subprocess did not complete successfully.',
    'operation_error': 'Brain operation failed; inspect the retained original.',
}

class OperationFailure(ValueError):
    def __init__(self, receipt):
        self.receipt = receipt
        super().__init__(receipt['error'])

def identity_fields(value):
    """Retain only validated immutable identity, never arbitrary child metadata."""
    if not isinstance(value, dict): return {}
    result = {}
    try:
        entry = value.get('entry_id')
        if isinstance(entry, str) and str(uuid.UUID(entry)) == entry: result['entry_id'] = entry
    except ValueError: pass
    for key, pattern in [('sha256', r'[0-9a-f]{64}'), ('commit', r'[0-9a-f]{40}'),
                         ('path', r'records/[0-9]{4}/[0-9]{2}/[A-Za-z0-9_.-]+[.]json')]:
        item = value.get(key)
        if isinstance(item, str) and len(item) <= 256 and re.fullmatch(pattern, item): result[key] = item
    return result

def failure(exc, operation, child=None, retained=False):
    """Classify safely without publishing exception messages, argv, stdout or stderr."""
    if isinstance(exc, OperationFailure):
        receipt = dict(exc.receipt)
        receipt['error_details'] = dict(receipt['error_details'], boundary=operation)
        if retained: receipt['retained'] = True
        return receipt
    text = str(exc).lower() if not isinstance(exc, subprocess.SubprocessError) else ''
    if isinstance(exc, subprocess.TimeoutExpired): code = 'timeout'
    elif 'runtime' in text and 'unsupported' in text: code = 'runtime_unsupported'
    elif isinstance(exc, PermissionError) or any(s in text for s in ('authoriz', 'denied', 'grant', 'authenticated')): code = 'authorization_denied'
    elif isinstance(exc, OSError): code = 'filesystem_error'
    elif isinstance(exc, subprocess.SubprocessError): code = 'process_error'
    elif isinstance(exc, (ValueError, TypeError)): code = 'contract_error'
    else: code = 'operation_error'
    # Trusted classification is bounded; child error strings are never copied.
    return {'ok': False, 'error': MESSAGES[code], 'error_type': type(exc).__name__,
            'error_details': {'schema_version': 1, 'code': code, 'operation': operation,
                              'retryable': code in ('timeout', 'process_error'),
                              'outcome_unknown': code == 'timeout'},
            **identity_fields(child), **({'retained': True} if retained else {})}

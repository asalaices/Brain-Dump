# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Creative Software Development
"""Sanitized structured operator errors; never carries child stdout/stderr."""
import re
import subprocess
import uuid

SCHEMA_VERSION = 1
_TOKEN = re.compile(r'[a-z][a-z0-9_]{0,63}')
_RETRYABLE = {'framework_timeout', 'git_command_timeout', 'source_changed', 'framework_failed', 'git_command_failed'}


def token(value):
    """Return a child-supplied code/stage only when it is a short safe identifier."""
    return value if isinstance(value, str) and _TOKEN.fullmatch(value) else None


_IDENTITY={'sha256':re.compile(r'[0-9a-f]{64}'),'commit':re.compile(r'[0-9a-f]{40}'),'path':re.compile(r'records/[0-9]{4}/[0-9]{2}/[A-Za-z0-9_.-]{1,200}[.]json')}


def identity_fields(value):
    """Allowlist immutable record identity from a child receipt; anything else is dropped."""
    if not isinstance(value,dict):return {}
    result={}
    entry=value.get('entry_id')
    try:
        if isinstance(entry,str) and str(uuid.UUID(entry))==entry:result['entry_id']=entry
    except ValueError:pass
    for key,pattern in _IDENTITY.items():
        item=value.get(key)
        if isinstance(item,str) and pattern.fullmatch(item):result[key]=item
    return result


class OperatorError(ValueError):
    """ValueError subclass so existing handlers keep working; adds stable metadata."""

    def __init__(self, message, code, stage, *, exit_code=None, timeout=None, retryable=None, child_code=None, child_stage=None, child_identity=None):
        super().__init__(message)
        self.code = code
        self.stage = stage
        self.exit_code = exit_code if type(exit_code) is int else None
        self.timeout = timeout
        self.retryable = code in _RETRYABLE if retryable is None else bool(retryable)
        self.child_code = token(child_code)
        self.child_stage = token(child_stage)
        self.child_identity = identity_fields(child_identity)


def describe(exc, stage=None):
    """Top-level metadata for any exception; `error` stays a nonempty string."""
    timed_out = isinstance(exc, subprocess.TimeoutExpired) or getattr(exc, 'code', '').endswith('_timeout')
    message = 'Operation timed out; no result reported' if isinstance(exc, subprocess.TimeoutExpired) else str(exc) or type(exc).__name__
    meta = {
        'error': message,
        'error_schema_version': SCHEMA_VERSION,
        'error_type': type(exc).__name__,
        'error_code': 'operation_timeout' if isinstance(exc, subprocess.TimeoutExpired) else getattr(exc, 'code', 'operation_failed'),
        'stage': getattr(exc, 'stage', stage or 'cli'),
        'child_exit_code': getattr(exc, 'exit_code', None),
        'retryable': True if isinstance(exc, subprocess.TimeoutExpired) else bool(getattr(exc, 'retryable', False)),
        'timed_out': timed_out,
        'timeout_seconds': getattr(exc, 'timeout', None) if not isinstance(exc, subprocess.TimeoutExpired) else exc.timeout,
    }
    child = getattr(exc, 'child_code', None)
    if child:
        meta['child_error_code'] = child
    child_stage = getattr(exc, 'child_stage', None)
    if child_stage:
        meta['child_stage'] = child_stage
    identity = getattr(exc, 'child_identity', None)
    if identity:
        meta['child_identity'] = identity
    return meta


def run_child(command, stage, timeout, code='framework_timeout', **kwargs):
    """subprocess.run that converts timeouts into structured errors without leaking output."""
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired as exc:
        raise OperatorError('Operation timed out; no result reported', code, stage, timeout=timeout) from exc

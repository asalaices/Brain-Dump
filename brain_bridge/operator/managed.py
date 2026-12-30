# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Creative Software Development
"""Managed CLI adapters and explicit operator promotion; no private-project imports."""
from pathlib import Path
import json
import re
import subprocess
from .errors import OperatorError, describe, identity_fields, run_child, token

PROFILE_PATH='.brain-bridge/managed-runtime.json'
TIMEOUT=300
MINIMUM=(0,8,0)
SUPPORTED_FAMILY=(0,8)


def _version(value):
    if not isinstance(value,str) or not re.fullmatch(r'\d+\.\d+\.\d+',value):raise ValueError('Managed runtime requires an exact supported version')
    return tuple(int(p) for p in value.split('.'))


def profile(root,control_json):
    value,commit=control_json(root,'origin/main',PROFILE_PATH)
    keys={'schema_version','cli','identity_repo','source_repo','source','cache_dir','minimum_version'}
    if not isinstance(value,dict) or set(value)!=keys or type(value['schema_version']) is not int or value['schema_version']!=1:raise OperatorError('Reviewed committed managed runtime profile is missing or invalid','profile_invalid','profile')
    for key in ('cli','identity_repo','source_repo','cache_dir'):
        if not isinstance(value[key],str) or not Path(value[key]).is_absolute() or any(c in value[key] for c in '\r\n\0'):raise OperatorError('Managed runtime profile paths must be explicit absolute paths','profile_invalid','profile')
    if not isinstance(value['source'],str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*',value['source']) or _version(value['minimum_version'])<MINIMUM or _version(value['minimum_version'])[:2]!=SUPPORTED_FAMILY:raise OperatorError('Managed profile requires a named source and reviewed minimum runtime','profile_invalid','profile')
    version=runtime_check(value)
    return {**value,'profile_commit':commit,'runtime_version':version}


def runtime_check(c):
    result=run_child([c['cli'],'--version'],'runtime_check',30)
    match=re.fullmatch(r'brain-bridge (\d+\.\d+\.\d+)',result.stdout.strip())
    if result.returncode or not match or _version(match[1])<_version(c['minimum_version']) or _version(match[1])[:2]!=SUPPORTED_FAMILY:raise OperatorError('Installed managed Brain runtime is unsupported; install the reviewed release before cutover','runtime_unsupported','runtime_check',exit_code=result.returncode)
    return match[1]


def invoke(c,action,*options):
    runtime_check(c)
    command=[c['cli'],action,'--identity-repo',c['identity_repo'],'--repo',c['source_repo'],*options,'--json']
    stage='framework_'+action.replace('-','_')
    result=run_child(command,stage,TIMEOUT)
    try:value=json.loads(result.stdout)
    except ValueError as exc:raise OperatorError('Managed framework returned no valid receipt','framework_no_receipt',stage,exit_code=result.returncode) from exc
    if result.returncode or not isinstance(value,dict) or 'error' in value:
        child=value.get('error_code') if isinstance(value,dict) else None
        denied=isinstance(value,dict) and token(child) in ('denied','access_denied','unauthorized','forbidden')
        raise OperatorError('Managed framework denied or failed the operation; no fallback is permitted','framework_denied' if denied else 'framework_failed',stage,exit_code=result.returncode,retryable=False if denied or token(child)=='record_agent_unsupported' else None,child_code=child,child_stage=value.get('stage') if isinstance(value,dict) else None,child_identity=value)
    return value


def named(c,action,*options):
    return invoke(c,action,'--source',c['source'],*options)


def read(c,action):
    if action=='status' or action=='validate':
        value=named(c,'status','--cache-dir',c['cache_dir'])
        return {**value,'valid':True} if action=='validate' else value
    return named(c,action)


def synchronize(c):
    result=invoke(c,'managed-sync','--cache-dir',c['cache_dir'])
    status=read(c,'status')
    if status['source']['commit']!=result['commit']:raise OperatorError('Source changed during managed synchronization; retry','source_changed','managed_sync')
    return {**result,'source':status['source']}


def create(c,path,output,execute=False,yes=False):
    if not output:raise ValueError('Managed create requires --output outside source/identity repositories')
    options=['--entry',str(path),'--output',str(output)]
    if execute:options+=['--execute']
    if yes:options+=['--yes']
    return named(c,'create',*options)


def check_record(c,path):
    read(c,'status') # Match the explicit source alias before publisher planning.
    return invoke(c,'publish','--record',str(path))


def publish(root,path,c,initial,refresh_route,gh,execute=False,yes=False):
    """Explicit operator may merge; the ordinary publisher remains PR-only."""
    if execute and not yes:raise OperatorError('Managed publication execution requires --yes','invalid_request','publish_plan')
    pending={'ok':False,'status':'pending','original_draft':str(path),'published':False,'canonical_verified':False}
    if initial['mode']=='paused':return {**pending,'reason':'publisher_paused','retained':True}
    if initial['mode']!='managed':raise OperatorError('Managed publisher route is not active','route_inactive','publish_plan')
    planned=check_record(c,path)
    if not execute:return {**planned,'executed':False,'route_generation':initial['generation']}
    pending.update(identity_fields(planned))
    receipt=None
    try:
        refresh_route(initial)
        synchronize(c)
        receipt=invoke(c,'publish','--record',str(path),'--push','--yes')
        if receipt.get('source')!=c['source']:raise OperatorError('Managed publisher source alias changed','source_alias_changed','publish_verify')
        if any(receipt.get(key)!=planned.get(key) for key in ('entry_id','path','sha256')):raise OperatorError('Original draft identity or bytes changed after planning','draft_identity_changed','publish_verify')
        pending.update({k:receipt[k] for k in ('entry_id','path','sha256','branch','publication_commit','pull_request') if k in receipt})
        if not receipt.get('published'):
            if receipt.get('status')!='pending_review' or not receipt.get('remote_verified'):raise OperatorError('Managed publication is not independently remote verified','publication_unverified','publish_verify')
            url=receipt.get('pull_request','');tip=receipt.get('publication_commit','');status=read(c,'status');slug=status['source']['repository']
            if not re.fullmatch('https://github\\.com/'+re.escape(slug)+r'/pull/[1-9][0-9]*',url) or not re.fullmatch('[0-9a-f]{40}',tip):raise OperatorError('Unexpected managed publication identity','publication_identity_mismatch','publish_verify')
            pr=json.loads(gh('gh','pr','view',url,'--repo',slug,'--json','state,headRefOid,headRefName,baseRefName,files'))
            files=pr.get('files',[])
            if pr.get('state')!='OPEN' or pr.get('headRefOid')!=tip or pr.get('headRefName')!=receipt.get('branch') or pr.get('baseRefName')!=status['source']['branch'] or len(files)!=1 or files[0].get('path')!=receipt['path'] or files[0].get('deletions')!=0:raise OperatorError('Managed review is not the exact one-record publication','publication_identity_mismatch','publish_verify')
            refresh_route(initial) # Fresh committed generation immediately before normal merge.
            gh('gh','pr','merge',url,'--repo',slug,'--merge','--match-head-commit',tip)
        synchronize(c)
        verified=invoke(c,'publish','--record',str(path),'--push','--yes')
        if not verified.get('published') or not verified.get('canonical_verified') or any(verified.get(key)!=receipt.get(key) for key in ('entry_id','path','sha256')):raise OperatorError('Canonical retry did not verify the original record identity and bytes','canonical_unverified','publish_canonical')
        exported=named(c,'export')
        if exported['source']['commit']!=verified['commit'] or sum(e.get('id')==verified['entry_id'] for e in exported['entries'])!=1:raise OperatorError('Canonical entry uniqueness or source snapshot differs','canonical_unverified','publish_canonical')
        return {**verified,'ok':True,'executed':True,'route_generation':initial['generation'],'original_draft':str(path),'source_operator_merged':bool(receipt.get('status')=='pending_review'),'checks':'advisory; normal repository merge policy remains enforced'}
    except (ValueError,OSError,RuntimeError,subprocess.SubprocessError,json.JSONDecodeError) as exc:
        return {**pending,**describe(exc,'publish'),'retained':True,'receipt':receipt}

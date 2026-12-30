# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Creative Software Development
"""Structured, sanitized operator errors; synthetic data only."""
import contextlib
import io
import json
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from brain_bridge import operator as op
from brain_bridge.__main__ import main
from brain_bridge.operator import managed, routing
from brain_bridge.operator.errors import OperatorError, describe

C={'cli':'/synthetic/brain-bridge','identity_repo':'/synthetic/id','source_repo':'/synthetic/src','source':'synthetic','cache_dir':'/synthetic/cache','minimum_version':'0.8.0'}
SECRET='SYNTHETIC-SECRET-STDERR'


def child(code=0,out='{}',err=''):
    return SimpleNamespace(returncode=code,stdout=out,stderr=err)


class FrameworkErrorTests(unittest.TestCase):
    def invoke(self,result=None,exc=None):
        with patch.object(managed,'runtime_check'),patch.object(managed,'run_child',return_value=result,side_effect=exc):
            with self.assertRaises(OperatorError) as ctx:managed.invoke(C,'status')
        return ctx.exception

    def test_authorization_denial_is_structured_not_retryable_and_unleaked(self):
        e=self.invoke(child(2,json.dumps({'error':SECRET,'error_code':'access_denied'}),SECRET))
        meta=describe(e)
        self.assertEqual((meta['error_code'],meta['stage'],meta['child_exit_code'],meta['retryable'],meta['child_error_code']),('framework_denied','framework_status',2,False,'access_denied'))
        self.assertNotIn(SECRET,json.dumps(meta))

    def test_unsafe_child_code_is_dropped(self):
        meta=describe(self.invoke(child(1,json.dumps({'error':'x','error_code':'bad code; rm'}))))
        self.assertNotIn('child_error_code',meta);self.assertEqual(meta['error_code'],'framework_failed');self.assertTrue(meta['retryable'])

    def test_invalid_receipt_keeps_exit_code(self):
        meta=describe(self.invoke(child(7,'not json',SECRET)))
        self.assertEqual((meta['error_code'],meta['child_exit_code']),('framework_no_receipt',7));self.assertNotIn(SECRET,json.dumps(meta))

    def test_timeout_is_marked_with_stage_and_budget(self):
        with patch.object(managed,'runtime_check'),patch.object(managed.subprocess,'run',side_effect=subprocess.TimeoutExpired('x',300,output=SECRET)):
            with self.assertRaises(OperatorError) as ctx:managed.invoke(C,'managed-sync')
        meta=describe(ctx.exception)
        self.assertEqual((meta['error_code'],meta['stage'],meta['timed_out'],meta['timeout_seconds'],meta['retryable']),('framework_timeout','framework_managed_sync',True,300,True))
        self.assertNotIn(SECRET,json.dumps(meta))

    def test_unsupported_runtime_and_git_failure(self):
        with patch.object(managed,'run_child',return_value=child(0,'brain-bridge 0.7.0')):
            with self.assertRaises(OperatorError) as ctx:managed.runtime_check(C)
        self.assertEqual(describe(ctx.exception)['error_code'],'runtime_unsupported')
        with patch.object(routing,'run_child',return_value=child(128,'',SECRET)):
            with self.assertRaises(OperatorError) as ctx:routing.run('git','status')
        meta=describe(ctx.exception);self.assertEqual((meta['error_code'],meta['child_exit_code']),('git_command_failed',128));self.assertNotIn(SECRET,json.dumps(meta))

    def test_filesystem_error_gets_generic_metadata_with_nonempty_error(self):
        meta=describe(FileNotFoundError('missing synthetic path'))
        self.assertEqual((meta['error_code'],meta['error_type'],meta['retryable']),('operation_failed','FileNotFoundError',False));self.assertTrue(meta['error'])


class CreateBoundaryTests(unittest.TestCase):
    def test_create_denial_preserves_stage_codes_and_exit_without_raw_output(self):
        receipt=json.dumps({'error':SECRET,'error_code':'source_denied','stage':'create'})
        with patch.object(managed,'runtime_check'),patch.object(managed,'run_child',return_value=child(1,receipt,SECRET)) as run:
            with self.assertRaises(OperatorError) as ctx:managed.create(C,'/synthetic/entry.json','/synthetic/out')
        meta=describe(ctx.exception)
        self.assertEqual((meta['stage'],meta['error_code'],meta['child_error_code'],meta['child_stage'],meta['child_exit_code']),('framework_create','framework_failed','source_denied','create',1))
        self.assertNotIn(SECRET,json.dumps(meta));self.assertIn('--output',run.call_args.args[0])


class ProducerProfileFailureTests(unittest.TestCase):
    def test_unsupported_producer_keeps_safe_actionable_code_and_is_not_retryable(self):
        from brain_bridge.contract import UnsupportedPublishingAgent
        inner = describe(UnsupportedPublishingAgent('Reviewed producer compatibility required'))
        self.assertEqual(inner['error_code'], 'record_agent_unsupported')
        self.assertFalse(inner['retryable'])
        inner['error'] = SECRET
        with patch.object(managed, 'runtime_check'), patch.object(managed, 'run_child', return_value=child(1, json.dumps(inner), SECRET)):
            with self.assertRaises(OperatorError) as error:
                managed.create(C, '/synthetic/entry.json', '/synthetic/original.json')
        outer = describe(error.exception)
        self.assertEqual(outer['stage'], 'framework_create')
        self.assertEqual(outer['child_error_code'], 'record_agent_unsupported')
        self.assertEqual(outer['child_stage'], 'record_validation')
        self.assertFalse(outer['retryable'])
        self.assertNotIn(SECRET, json.dumps(outer))


class PendingPublicationTests(unittest.TestCase):
    def publish(self,**kw):
        planned={'entry_id':'e1','path':'p','sha256':'h','source':'synthetic'}
        state={'mode':'managed','generation':1}
        with patch.object(managed,'check_record',return_value=planned),patch.object(managed,'synchronize'),patch.object(managed,'invoke',**kw):
            return managed.publish(Path('/r'),'/draft/original.json',C,state,lambda s:None,lambda *a:'',True,True)

    def test_timeout_during_publication_is_pending_retained_with_stable_draft(self):
        first=self.publish(side_effect=OperatorError('Operation timed out; no result reported','framework_timeout','framework_publish',timeout=300))
        second=self.publish(side_effect=OperatorError('Operation timed out; no result reported','framework_timeout','framework_publish',timeout=300))
        for r in (first,second):
            self.assertEqual((r['ok'],r['status'],r['retained'],r['published'],r['canonical_verified']),(False,'pending',True,False,False))
            self.assertEqual((r['error_code'],r['timed_out'],r['retryable'],r['original_draft']),('framework_timeout',True,True,'/draft/original.json'))
        self.assertEqual(first,second)

    def test_changed_draft_bytes_withhold_completion(self):
        r=self.publish(return_value={'source':'synthetic','entry_id':'e1','path':'p','sha256':'changed','published':False})
        self.assertEqual((r['error_code'],r['published'],r['retained']),('draft_identity_changed',False,True));self.assertTrue(r['error'])


class IdentityAllowlistTests(unittest.TestCase):
    ENTRY='123e4567-e89b-42d3-a456-426614174000'

    def test_child_failure_keeps_only_validated_identity(self):
        receipt=json.dumps({'error':SECRET,'entry_id':self.ENTRY,'sha256':'a'*64,'commit':'b'*40,'path':'records/2026/12/x.json','branch':SECRET,'token':SECRET})
        with patch.object(managed,'runtime_check'),patch.object(managed,'run_child',return_value=child(1,receipt,SECRET)):
            with self.assertRaises(OperatorError) as ctx:managed.invoke(C,'publish')
        meta=describe(ctx.exception)
        self.assertEqual(meta['child_identity'],{'entry_id':self.ENTRY,'sha256':'a'*64,'commit':'b'*40,'path':'records/2026/12/x.json'})
        self.assertNotIn(SECRET,json.dumps(meta))

    def test_untrusted_identity_values_are_dropped(self):
        receipt=json.dumps({'error':'x','entry_id':'not-a-uuid','sha256':'A'*64,'commit':'b'*39,'path':'../../etc/passwd'})
        with patch.object(managed,'runtime_check'),patch.object(managed,'run_child',return_value=child(1,receipt)):
            with self.assertRaises(OperatorError) as ctx:managed.invoke(C,'publish')
        self.assertNotIn('child_identity',describe(ctx.exception))

    def test_planned_identity_survives_failure_before_any_publish_receipt(self):
        planned={'entry_id':self.ENTRY,'path':'records/2026/12/x.json','sha256':'a'*64,'source':'synthetic'}
        with patch.object(managed,'check_record',return_value=planned),patch.object(managed,'synchronize',side_effect=OperatorError('Operation timed out; no result reported','framework_timeout','framework_managed_sync',timeout=300)):
            r=managed.publish(Path('/r'),'/draft/original.json',C,{'mode':'managed','generation':1},lambda s:None,lambda *a:'',True,True)
        self.assertEqual((r['entry_id'],r['sha256'],r['retained'],r['published'],r['original_draft']),(self.ENTRY,'a'*64,True,False,'/draft/original.json'))


class CliContractTests(unittest.TestCase):
    def run_cli(self,exc):
        out=io.StringIO()
        with patch('brain_bridge.__main__.operator_dispatch',side_effect=exc),contextlib.redirect_stdout(out):
            code=main(['operator','--project-repo','/synthetic','status'])
        return code,json.loads(out.getvalue())

    def test_cli_keeps_string_error_and_adds_top_level_metadata(self):
        code,doc=self.run_cli(OperatorError('Managed framework denied or failed the operation; no fallback is permitted','framework_denied','framework_status',exit_code=3))
        self.assertEqual(code,1)
        self.assertTrue(isinstance(doc['error'],str) and doc['error'])
        self.assertEqual((doc['error_schema_version'],doc['error_code'],doc['stage'],doc['child_exit_code'],doc['retryable'],doc['timed_out']),(1,'framework_denied','framework_status',3,False,False))

    def test_cli_plain_timeout_and_value_error_remain_nonempty(self):
        code,doc=self.run_cli(subprocess.TimeoutExpired('x',9))
        self.assertEqual((code,doc['timed_out'],doc['error_code'],doc['error']),(1,True,'operation_timeout','Operation timed out; no result reported'))
        _,doc=self.run_cli(ValueError('bad option'))
        self.assertEqual((doc['error'],doc['error_code']),('bad option','operation_failed'))


if __name__=='__main__':unittest.main()

# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Creative Software Development
"""Synthetic failure receipts must be useful without revealing child data."""
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from brain_bridge.errors import OperationFailure, failure
from brain_bridge.operator import managed as m
from brain_bridge.__main__ import main

SECRET = 'token=synthetic-private-value /private/sensitive/path'
IDENTITY = {'entry_id':'11111111-1111-4111-8111-111111111111','path':'records/2026/12/original.json','sha256':'a'*64}

class ErrorTests(unittest.TestCase):
    def invoke(self, output, code=1):
        with patch.object(m,'runtime_check'), patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess(['private',SECRET],code,output,SECRET)):
            with self.assertRaises(OperationFailure) as raised:m.invoke({'cli':'synthetic','identity_repo':'i','source_repo':'s'},'create')
        receipt=raised.exception.receipt
        self.assertNotIn(SECRET,json.dumps(receipt));return receipt

    def test_authorization_receipt_retains_only_valid_identity(self):
        value={**IDENTITY,'error':'Authorization denied '+SECRET,'stderr':SECRET,'arbitrary':SECRET}
        receipt=self.invoke(json.dumps(value))
        self.assertEqual(receipt['error_details']['code'],'authorization_denied')
        for key,value in IDENTITY.items():self.assertEqual(receipt[key],value)
        self.assertNotIn('stderr',receipt)

    def test_child_structured_classification_is_forwarded_but_message_is_not(self):
        receipt=self.invoke(json.dumps({'error':SECRET,'error_details':{'schema_version':1,'code':'filesystem_error','operation':SECRET,'unexpected':SECRET}}))
        self.assertEqual(receipt['error_details']['code'],'filesystem_error')
        self.assertEqual(receipt['error_details']['operation'],'create')
        self.assertNotIn('unexpected',receipt['error_details'])

    def test_untrusted_identity_is_not_forwarded(self):
        receipt=self.invoke(json.dumps({'error':'bad','entry_id':SECRET,'path':'../../'+SECRET,'sha256':SECRET}))
        for key in IDENTITY:self.assertNotIn(key,receipt)

    def test_malformed_and_nonobject_json_are_contract_errors(self):
        for output in [SECRET,'[]','null']:
            with self.subTest(output=output):self.assertEqual(self.invoke(output)['error_details']['code'],'contract_error')

    def test_false_ok_is_failure_even_with_zero_exit(self):
        self.assertEqual(self.invoke('{"ok":false}',0)['ok'],False)

    def test_success_receipt_is_unchanged(self):
        value={'published':True,'extra':'allowed success data'}
        with patch.object(m,'runtime_check'),patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(value),'')):
            self.assertEqual(m.invoke({'cli':'x','identity_repo':'i','source_repo':'s'},'publish'),value)

    def test_filesystem_and_timeout_keep_safe_classification(self):
        for exc,code in [(FileNotFoundError(SECRET),'filesystem_error'),(PermissionError(SECRET),'authorization_denied'),(subprocess.TimeoutExpired([SECRET],300,output=SECRET,stderr=SECRET),'timeout')]:
            with self.subTest(code=code),patch.object(m,'runtime_check'),patch.object(m.subprocess,'run',side_effect=exc):
                with self.assertRaises(OperationFailure) as raised:m.invoke({'cli':'x','identity_repo':'i','source_repo':'s'},'create')
                receipt=raised.exception.receipt
                self.assertEqual(receipt['error_details']['code'],code);self.assertNotIn(SECRET,json.dumps(receipt))
                self.assertEqual(receipt['error_details']['outcome_unknown'],code=='timeout')

    def test_cli_operator_boundary_redacts_exceptions(self):
        out=io.StringIO()
        with patch('brain_bridge.__main__.operator_dispatch',side_effect=PermissionError(SECRET)),contextlib.redirect_stdout(out):
            self.assertEqual(main(['operator','--project-repo','synthetic','create','--entry','entry','--output','draft']),1)
        value=json.loads(out.getvalue());self.assertNotIn(SECRET,out.getvalue())
        self.assertEqual(value['error_details']['code'],'authorization_denied')

    def test_direct_create_and_publish_cli_failures_are_safe(self):
        for action, target, extra in [('create','managed_create',['--source','primary','--entry','entry','--output','draft']),('publish','propose_record',['--record','draft'])]:
            out=io.StringIO()
            with self.subTest(action=action),patch('brain_bridge.__main__.'+target,side_effect=FileNotFoundError(SECRET)),contextlib.redirect_stdout(out):
                self.assertEqual(main([action,'--identity-repo','identity','--repo','source',*extra]),1)
            value=json.loads(out.getvalue());self.assertNotIn(SECRET,out.getvalue())
            self.assertEqual(value['error_details']['code'],'filesystem_error')
            self.assertEqual(value['error_details']['operation'],action)

    def test_failed_plan_retains_original_and_can_retry_same_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'original.json';path.write_bytes(b'immutable original')
            initial={'mode':'managed','generation':2}
            denied=OperationFailure(failure(PermissionError(SECRET),'publish',IDENTITY))
            with patch.object(m,'check_record',side_effect=denied):
                result=m.publish(Path(directory),path,{},initial,lambda _:None,lambda *_:None)
            self.assertEqual(result['status'],'pending');self.assertTrue(result['retained'])
            for key,value in IDENTITY.items():self.assertEqual(result[key],value)
            self.assertEqual(path.read_bytes(),b'immutable original');self.assertNotIn(SECRET,json.dumps(result))
            with patch.object(m,'check_record',return_value={**IDENTITY,'status':'plan'}):
                retry=m.publish(Path(directory),path,{},initial,lambda _:None,lambda *_:None)
            for key,value in IDENTITY.items():self.assertEqual(retry[key],value)
            self.assertEqual(path.read_bytes(),b'immutable original')

if __name__=='__main__':unittest.main()

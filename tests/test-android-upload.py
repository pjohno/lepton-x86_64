#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Production Android upload/session/recovery code against real child processes."""
import contextlib
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import signal
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile

ROOT=Path(__file__).resolve().parents[1];TOOLS=ROOT/'compat_tool/tools'
sys.path.insert(0,str(TOOLS))
# Allows the same real-process regression to prove the published source defect.
SOURCE=Path(os.environ.get('LEPTON_TEST_RUNTIME_SOURCE',str(TOOLS/'android-library-runtime')))
sys.path.insert(0,str(SOURCE.resolve().parent))
loader=importlib.machinery.SourceFileLoader('real_upload_runtime',str(SOURCE))
runtime=importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name,loader));loader.exec_module(runtime)
PEER=ROOT/'tests/fixtures/android-package-process.py'

class PeerAndroid(runtime.Android):
    def __init__(self,path):
        super().__init__('test');self.path=path;self.timeout=2
    def argv(self,*args,stdin=False):
        return [sys.executable,'-B',str(PEER),str(self.path),*args]

class UploadTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.file=self.root/'pm.json'
        self.data=dict(counter=0,sessions={},abandoned=[],app=None,versions={},mode='ok')
        self.save();self.android=PeerAndroid(self.file)
        self.receipt=dict(installed=None,pending=None);self.saved=[]
        self.account=self.root/'account-save';self.account.write_bytes(b'preserve player account and game data')
    def save(self):self.file.write_text(json.dumps(self.data))
    def read(self):return json.loads(self.file.read_text())
    def mode(self,value):self.data=self.read();self.data['mode']=value;self.save()
    def source(self,name='base.apk',version=1,size=2**20+123):
        path=self.root/(str(version)+'-'+name)
        with path.open('wb') as stream:
            for _ in range(size//4096):stream.write(bytes([version])*4096)
            stream.write(bytes([version])*(size%4096))
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        self.data=self.read();self.data['versions'][digest]=version;self.save()
        @contextlib.contextmanager
        def opener():
            with path.open('rb') as file:
                class Bounded:
                    def read(inner,count):
                        self.assertGreater(count,0);self.assertLessEqual(count,runtime.CHUNK)
                        return file.read(count)
                yield Bounded()
        return name,size,digest,opener
    def target(self,sources,version):
        return dict(code=dict(version_code=version,base=sources[0][2],splits=sorted(s[2] for s in sources[1:])),label='test')
    def record(self):self.saved.append(copy.deepcopy(self.receipt))
    def finish(self,sources,version):
        live=self.android.installed('org.example.game')
        return runtime.finish_install(self.android,self.receipt,self.target(sources,version),sources,'org.example.game',self.record,live)
    def recover(self):return runtime.reconcile(self.android,self.receipt,'org.example.game',self.record)
    def assert_data(self):self.assertEqual(self.account.read_bytes(),b'preserve player account and game data')

    def test_fresh_apk_real_process(self):
        source=self.source(size=1024)
        self.assertEqual(self.finish([source],1),'installed')
        self.assertEqual(self.read()['sessions'],{})
        self.assertEqual(self.receipt['installed']['code']['base'],source[2]);self.assert_data()

    def test_streaming_duplex_large_diagnostics(self):
        source=self.source(size=4*runtime.CHUNK+7);self.mode('noisy')
        self.assertEqual(self.finish([source],1),'installed');self.assert_data()

    def test_apkm_splits_and_existing_app_update(self):
        self.finish([self.source(size=1234)],1)
        old=self.read()['app']
        archive=self.root/'update.apkm'
        blobs={'base.apk':b'updated-base','split_config.x86_64.apk':b'updated-split'}
        with zipfile.ZipFile(archive,'w') as out:
            for name,data in blobs.items():out.writestr(name,data)
        hashes={name:hashlib.sha256(data).hexdigest() for name,data in blobs.items()}
        self.data=self.read();self.data['versions'][hashes['base.apk']]=2;self.save()
        sources=runtime.install_sources(dict(format='.apkm',apks=hashes),archive)
        self.assertEqual(self.finish(sources,2),'installed')
        self.assertNotEqual(self.read()['app']['directory'],old['directory'])
        self.assertEqual(self.read()['app']['hashes'],hashes);self.assert_data()

    def test_failed_update_broken_pipe_reports_diagnostics_abandons_and_retries(self):
        self.finish([self.source(size=1234)],1);old=self.read()['app']
        source=self.source(version=2);self.mode('broken')
        with self.assertRaisesRegex(ValueError,'deliberate fixture failure'):self.finish([source],2)
        self.assertEqual(self.read()['app'],old);self.assertEqual(self.read()['sessions'],{})
        self.mode('ok');self.recover();self.assertEqual(self.finish([source],2),'installed');self.assert_data()

    def test_timeouts_cover_blocked_input_output_and_inherited_pipes(self):
        # Each scenario owns its PM file, receipt, data directory and process
        # group. Parallelise only these independent peers; retain every real
        # two-second deadline, assertion and cleanup/recovery operation.
        def scenario(mode):
            case=UploadTests()
            case.setUp()
            try:
                source=case.source(size=3*runtime.CHUNK)
                case.mode(mode);start=time.monotonic()
                with case.assertRaises(subprocess.TimeoutExpired):case.finish([source],1)
                case.assertLess(time.monotonic()-start,5)
                case.assertEqual(case.read()['sessions'],{})
                case.mode('ok');case.recover();case.assert_data()
            finally:
                if not case.doCleanups():raise AssertionError('Timeout scenario fixture cleanup failed')
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures={pool.submit(scenario,mode):mode for mode in ('stall-input','stall-output','child-holds-pipes')}
            for future in as_completed(futures):
                with self.subTest(mode=futures[future]):future.result()

    def test_source_interrupt_digest_and_size_failure_preserve_old_data(self):
        self.finish([self.source(size=321)],1);old=self.read()['app']
        source=self.source(version=2)
        @contextlib.contextmanager
        def interrupted():
            class Broken:
                calls=0
                def read(inner,count):
                    inner.calls+=1
                    if inner.calls>1:raise KeyboardInterrupt('interrupted upload')
                    return b'x'*runtime.CHUNK
            yield Broken()
        cases=[(*source[:3],interrupted),(source[0],source[1],'0'*64,source[3]),
               (source[0],source[1]+1,source[2],source[3])]
        for item in cases:
            with self.subTest(item=item[:3]):
                with self.assertRaises((KeyboardInterrupt,ValueError)):self.finish([item],2)
                self.assertEqual(self.read()['sessions'],{});self.assertEqual(self.read()['app'],old)
                self.recover();self.assert_data()

    def test_hard_killed_host_recovers_journaled_session(self):
        source=self.source();self.mode('stall-input')
        receipt=self.root/'receipt.json'
        driver = """
import hashlib,json,runpy,sys
from pathlib import Path
fixture=runpy.run_path(sys.argv[1],run_name='upload_child_fixture')
runtime=fixture['runtime'];android=fixture['PeerAndroid'](Path(sys.argv[2]));android.timeout=30
apk=Path(sys.argv[3]);receipt=Path(sys.argv[4]);digest=hashlib.sha256(apk.read_bytes()).hexdigest()
state=dict(installed=None,pending=None)
target=dict(code=dict(version_code=1,base=digest,splits=[]),label='test')
runtime.finish_install(android,state,target,[('base.apk',apk.stat().st_size,digest,lambda:apk.open('rb'))],
 'org.example.game',lambda:runtime.core.atomic_json(receipt,state))
"""
        worker=subprocess.Popen([sys.executable,'-B','-c',driver,str(Path(__file__).resolve()),
                                 str(self.file),str(self.root/'1-base.apk'),str(receipt)],
                                stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        peer=None
        try:
            end=time.monotonic()+5
            while time.monotonic()<end:
                try:
                    state=json.loads(receipt.read_text());peer=self.read().get('upload_pid')
                    if state.get('session') and peer:break
                except (OSError,ValueError):pass
                time.sleep(.02)
            self.assertIsNotNone(peer)
            worker.kill();worker.wait(timeout=3)
            self.receipt=json.loads(receipt.read_text())
            self.assertTrue(self.read()['sessions'])
            self.mode('ok');self.recover()
            worker.communicate(timeout=3)
            self.assertEqual(self.read()['sessions'],{})
            self.assertEqual(self.finish([source],1),'installed');self.assert_data()
        finally:
            if peer:
                with contextlib.suppress(ProcessLookupError):os.killpg(peer,signal.SIGKILL)
            if worker.poll() is None:worker.kill()
            worker.wait()
            worker.stdout.close();worker.stderr.close()

    def test_commit_refusal_and_uncertain_commit_recover(self):
        self.finish([self.source(size=1234)],1);old=self.read()['app']
        source=self.source(version=2);self.mode('reject')
        with self.assertRaises(runtime.Rejected):self.finish([source],2)
        self.assertEqual(self.read()['app'],old);self.assertEqual(self.read()['sessions'],{})
        self.mode('ok');self.recover();self.mode('commit-interrupted')
        with self.assertRaises(subprocess.TimeoutExpired):self.finish([source],2)
        self.mode('ok');self.recover()
        self.assertEqual(self.receipt['installed']['code']['version_code'],2)
        self.assertEqual(self.read()['sessions'],{});self.assert_data()

    def test_abandon_ignores_only_missing_matching_session(self):
        self.mode('abandon-unknown');self.android.abandon('7')
        self.mode('abandon-foreign')
        with self.assertRaisesRegex(ValueError,'99999'):self.android.abandon('7')
        self.mode('abandon-failure')
        with self.assertRaisesRegex(ValueError,'Permission denied'):self.android.abandon('7')

    def test_android14_ambiguous_missing_or_denied_session_needs_inventory(self):
        # Android reports the same exception for absent and inaccessible sessions.
        self.android.abandon('7')  # complete empty active inventory proves absence
        self.data=self.read();self.data['sessions']['7']={};self.save()
        self.mode('abandon-ambiguous')
        with self.assertRaisesRegex(ValueError,'no access'):self.android.abandon('7')
        self.assertIn('7',self.read()['sessions'])
        self.data=self.read();self.data['sessions']={};self.save()
        for mode in ('inventory-unavailable','inventory-malformed'):
            self.mode(mode)
            with self.assertRaisesRegex(ValueError,'no access'):self.android.abandon('7')
        self.mode('ok');self.android.abandon('7')

    def test_failed_abandon_keeps_journal_and_retry_cleans_session(self):
        source=self.source();self.mode('abandon-failure')
        bad=(source[0],source[1],'0'*64,source[3])
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            with self.assertRaises(ValueError):self.finish([bad],1)
        self.assertIn('cleanup deferred',errors.getvalue())
        self.assertIn('session',self.receipt);self.assertTrue(self.read()['sessions'])
        with self.assertRaisesRegex(ValueError,'Permission denied'):self.recover()
        self.mode('ok');self.recover();self.assertEqual(self.read()['sessions'],{});self.assert_data()

if __name__=='__main__':unittest.main()

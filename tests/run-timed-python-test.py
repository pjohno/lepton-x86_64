#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Run an unchanged unittest script and measure whole test cases, including fixtures."""
import json
import os
from pathlib import Path
import runpy
import sys
import time
import unittest

suite=Path(sys.argv[1]).resolve();sys.argv=[str(suite),*sys.argv[2:]]
output=os.environ['LEPTON_TEST_CASE_TIMINGS']
original_start=unittest.TestResult.startTest
original_stop=unittest.TestResult.stopTest
starts={}
process_counts={}
phases={}
current=[None]
def audit(event,args):
    if event=='subprocess.Popen' and current[0] is not None:
        process_counts[current[0]]=process_counts.get(current[0],0)+1
sys.addaudithook(audit)
def start(result,test):
    starts[id(test)]=time.perf_counter()
    current[0]=id(test)
    process_counts[id(test)]=0
    phases[id(test)]={}
    return original_start(result,test)
def stop(result,test):
    elapsed=time.perf_counter()-starts.pop(id(test),time.perf_counter())
    with open(output,'a') as stream:
        stream.write(json.dumps(dict(suite=suite.name,test=test.id(),seconds=elapsed,direct_child_processes=process_counts.pop(id(test),0),phases=phases.pop(id(test),{})))+'\n')
    current[0]=None
    return original_stop(result,test)
def phase(original,label):
    def measured(test,*args,**kwargs):
        begin=time.perf_counter()
        try:return original(test,*args,**kwargs)
        finally:
            values=phases.get(id(test))
            if values is not None:values[label]=values.get(label,0)+time.perf_counter()-begin
    return measured
for name,label in (('_callSetUp','setup'),('_callTestMethod','body'),('_callTearDown','teardown'),('_callCleanup','cleanup')):
    if hasattr(unittest.TestCase,name):
        setattr(unittest.TestCase,name,phase(getattr(unittest.TestCase,name),label))
unittest.TestResult.startTest=start
unittest.TestResult.stopTest=stop
runpy.run_path(str(suite),run_name='__main__')

"""Install one explicit wheel into a new venv and exercise it outside the repo."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import venv


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=True, allow_nan=False) + '\n',
                    encoding='utf-8', newline='\n')


def verify(wheel):
    wheel=wheel.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='vector-audit-wheel-') as temp:
        work=Path(temp)
        envdir=work/'venv'
        venv.EnvBuilder(with_pip=True).create(envdir)
        bindir=envdir/('Scripts' if os.name=='nt' else 'bin')
        python=bindir/('python.exe' if os.name=='nt' else 'python')
        console=bindir/('vector-audit.exe' if os.name=='nt' else 'vector-audit')
        env=dict(os.environ);env.pop('PYTHONPATH',None);env.pop('PYTHONHOME',None)
        def call(args,expected):
            p=subprocess.run(list(map(str,args)),cwd=work,env=env,capture_output=True,text=True,encoding='utf-8',timeout=120)
            if p.returncode!=expected:
                raise RuntimeError(f'wheel command expected {expected}, got {p.returncode}: {p.stderr}')
            return p
        call([python,'-m','pip','install','--no-index','--no-deps',wheel],0)
        call([console,'demo','--out','demo'],0)
        passed=call([console,'check','demo/clean.json'],0)
        failed=call([python,'-m','vector_result_audit','check','demo/broken.json'],1)
        baseline=json.loads((work/'demo/clean.json').read_text())
        baseline['min_recall']=None
        (work/'before.json').write_text(json.dumps(baseline),encoding='utf-8')
        baseline['queries'][0]['results']=[{'id':'tie-east','score':1},{'id':'tie-west','score':1}]
        (work/'after.json').write_text(json.dumps(baseline),encoding='utf-8')
        changed=call([console,'compare','before.json','after.json','--html','delta.html'],1)
        report=json.loads(changed.stdout)
        if report['queries'][0]['recall_delta']!=-0.5 or not (work/'delta.html').is_file():
            raise RuntimeError('installed wheel did not produce a real comparison')
        clean=json.loads((work/'demo/clean.json').read_text())
        candidate=copy.deepcopy(clean)
        candidate['queries'][0]['results'][1]['id']='tie-west'
        write_json(work/'pass-before.json',clean);write_json(work/'pass-after.json',candidate)
        call([console,'capture-manifest','pass-before.json','pass-after.json','manifest.json',
              '--captured-at','2026-01-01T00:00:00Z','--producer','wheel-smoke'],0)
        code='''
import json
from pathlib import Path
from vector_result_audit import compare_snapshots, promote_artifact
from vector_result_audit.capture import load_manifest, json_text
manifest, digest = load_manifest('manifest.json')
before = json.loads(Path('pass-before.json').read_text())
after = json.loads(Path('pass-after.json').read_text())
comparison = compare_snapshots(before, after)
comparison.update(manifest_sha256=digest,
    baseline_input_sha256=manifest['baseline']['sha256'],
    candidate_input_sha256=manifest['candidate']['sha256'],
    baseline_capture=manifest['baseline']['capture'], candidate_capture=manifest['candidate']['capture'])
artifact = dict(schema_version=1, artifact_type='pytest_retrieval_gate', status='PASS',
    manifest_sha256=digest, provenance={s: manifest[s]['capture'] for s in ('baseline','candidate')},
    inputs={s: {k: manifest[s][k] for k in ('path','sha256')} for s in ('baseline','candidate')},
    comparison=comparison, error=None)
Path('gate.json').write_text(json_text(artifact), encoding='utf-8', newline='\\n')
receipt = promote_artifact('gate.json', 'manifest.json', 'promoted')
assert receipt['status'] == 'PASS'
assert Path('promoted/retrieval-regression.html').is_file()
'''
        call([python,'-c',code],0)
        raw=(work/'pass-after.json').read_bytes();(work/'pass-after.json').write_bytes(raw+b' ')
        mutated=call([console,'promote','gate.json','--manifest','manifest.json','--out','rejected'],2)
        if json.loads(mutated.stdout)['status']!='ERROR':
            raise RuntimeError('installed wheel accepted a one-byte candidate mutation')
        return {'status':'PASS','wheel':wheel.name,'sha256':hashlib.sha256(wheel.read_bytes()).hexdigest(),
                'isolated_venv':True,'cwd_outside_repo':True,'runtime_dependency_installation':False,
                'console_clean':json.loads(passed.stdout)['status'], 'module_broken':json.loads(failed.stdout)['status'],
                'comparison_delta':report['queries'][0]['recall_delta'],
                'capture_manifest':'PASS','promotion':'PASS','one_byte_mutation':'ERROR'}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('wheel',type=Path)
    args=parser.parse_args()
    print(json.dumps(verify(args.wheel),indent=2))

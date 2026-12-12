"""Fast syntax and policy checks; no upstream fetch or native build."""
import subprocess
import sys
from pathlib import Path
import yaml
from scripts.ci.workflow import canonical_matrix
from scripts.upstream import patchsets


def main():
    files=subprocess.check_output(['git','ls-files','-z']).split(b'\0')
    for name in filter(None,files):
        p=Path(name.decode())
        if p.parts[0]=='archive':continue
        if p.suffix=='.py':compile(p.read_bytes(),str(p),'exec')
        if p.suffix=='.sh':subprocess.run(['bash','-n',str(p)],check=True)
        if p.parts[0]=='.github' and p.suffix in ('.yml','.yaml'):yaml.safe_load(p.read_text())
    canonical_matrix()
    for p in Path('patchsets').glob('*/patchset.json'):patchsets.verify(p.parent.name)
    # Catch hosted environment leakage before the expensive Linux matrix.
    subprocess.run([sys.executable, '-m', 'scripts.build.linux_ci_contract'], check=True)
    subprocess.run([sys.executable, '-m', 'unittest', 'scripts.ci.contracts.test_shared_worker',
                    'scripts.ci.contracts.test_release_priority', 'scripts.ci.contracts.test_dag_audit',
                    'scripts.ci.contracts.test_fault_injection',
                    'scripts.build.macos_arm64_contract.MacWorkflowContract'], check=True)
    print('CIF syntax, reviewed matrix, active patch integrity, Linux entry contracts: PASS')

if __name__=='__main__':main()

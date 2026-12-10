"""Fast syntax and policy checks; no upstream fetch or native build."""
import subprocess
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
    print('CIF syntax, reviewed matrix, active patch integrity: PASS')

if __name__=='__main__':main()

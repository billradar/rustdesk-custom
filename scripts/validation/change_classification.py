#!/usr/bin/env python3
"""Conservative repository change classification and complete event diffs."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]
SHA = re.compile(r'[0-9a-f]{40}')


def rules():
    data = json.loads((ROOT/'metadata/ci/impact-rules.json').read_text())
    if data.get('schema') != 'cif-impact-v1':
        raise ValueError('invalid CIF impact policy')
    return data


def is_non_functional(path):
    return path in rules()['documentation']


def changed_paths(base, head, event='pull_request', cwd=None):
    """None means no trustworthy diff. Include both sides of renames/copies."""
    if event not in {'pull_request','push'} or not all(
            isinstance(s,str) and SHA.fullmatch(s) and s!='0'*40 for s in (base,head)):
        return None
    try:
        spec = [f'{base}...{head}'] if event=='pull_request' else [base,head]
        raw = subprocess.run(['git','diff','--name-status','-z','--find-renames',*spec,'--'],
                             cwd=cwd,check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE).stdout
        fields=raw.split(b'\0')
        if fields.pop()!=b'':return None
        paths=[];i=0
        while i<len(fields):
            status=fields[i].decode('ascii');i+=1
            if not re.fullmatch(r'[ACDMRTUXB]\d*',status):return None
            n=2 if status[0] in 'RC' else 1
            if i+n>len(fields):return None
            for field in fields[i:i+n]:
                if not field:return None
                paths.append(field.decode('utf-8'))
            i+=n
        return sorted(set(paths))
    except (OSError,subprocess.CalledProcessError,UnicodeError,ValueError):
        return None


def classify(event,force_rebuild):
    base=os.environ.get('GITHUB_BASE_SHA') if event=='pull_request' else os.environ.get('GITHUB_EVENT_BEFORE')
    head=os.environ.get('GITHUB_HEAD_SHA') if event=='pull_request' else os.environ.get('GITHUB_SHA')
    paths=changed_paths(base,head,event)
    docs=not force_rebuild and bool(paths) and all(is_non_functional(p) for p in paths)
    return ('DOCS_ONLY' if docs else 'FUNCTIONAL',paths or [],
            'all paths explicitly safe' if docs else 'functional, forced, or unavailable diff')


def main():
    p=argparse.ArgumentParser();p.add_argument('--github-output',action='store_true');p.add_argument('--force-rebuild',action='store_true');a=p.parse_args()
    kind,paths,reason=classify(os.environ.get('GITHUB_EVENT_NAME',''),a.force_rebuild)
    print(json.dumps(dict(change_class=kind,paths=paths,reason=reason)))
    if a.github_output and os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'],'a') as f:f.write(f"change_class={kind}\ndocs_only={'true' if kind=='DOCS_ONLY' else 'false'}\n")
    return 0

if __name__=='__main__':raise SystemExit(main())

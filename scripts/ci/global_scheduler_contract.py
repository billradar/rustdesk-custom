"""Repository-level structural contract: no new unclassified CI/CD root."""
from pathlib import Path
import json
import yaml
from scripts.ci.global_scheduler import GROUP

RELEASE_GROUP = 'rustdesk-nightly-release-write'
RELEASE_JOBS = {'tag.yml': {'draft-preflight', 'draft'}, 'nightly.yml': {'draft'}, 'publish-stable.yml': {'publish'}}
RELEASE_LOCK = {'group': RELEASE_GROUP, 'queue': 'max', 'cancel-in-progress': 'false'}


def require(ok, message):
    if not ok:
        raise ValueError('CGS_POLICY: '+message)


def check(workflows, policy):
    keys=('root','dual_use','reusable','control')
    require(set(policy)=={'schema','group','queue',*keys} and policy['schema']=='cgs-policy-v1'
            and policy['group']==GROUP and policy['queue']=='max','invalid policy')
    require(all(isinstance(policy[k],list) and all(isinstance(n,str) and n.endswith(('.yml','.yaml')) and '/' not in n for n in policy[k]) for k in keys),'invalid workflow inventory')
    all_names=[n for k in keys for n in policy[k]]
    require(len(all_names)==len(set(all_names)) and set(all_names)==set(workflows),'unclassified or duplicate workflow')
    graph={}
    for category in keys:
        for name in policy[category]:
            w=yaml.load(workflows[name],Loader=yaml.BaseLoader)
            require(isinstance(w,dict) and isinstance(w.get('on'),dict) and isinstance(w.get('jobs'),dict),'invalid workflow '+name)
            events=set(w['on']);lock=w.get('concurrency',{});jobs=w['jobs']
            if category=='root':
                require('workflow_call' not in events and lock=={'group':GROUP,'queue':'max','cancel-in-progress':'false'},'missing root lease '+name)
            elif category=='dual_use':
                expected=("${{ startsWith(github.workflow_ref, format('{0}/.github/workflows/"+name+"@', github.repository)) "
                          "&& '"+GROUP+"' || format('cgs-child-"+name+"-{0}', github.run_id) }}")
                require(events=={'workflow_call','workflow_dispatch'} and lock=={'group':expected,'queue':'max','cancel-in-progress':'false'},'invalid dual-use lease '+name)
            elif category=='reusable':
                require(events=={'workflow_call'} and GROUP not in str(lock),'reusable global lease '+name)
            else:
                require('workflow_call' not in events and GROUP not in str(lock),'controller global lease '+name)
            require(RELEASE_GROUP not in str(lock), 'release write lease must be job-local '+name)
            protected=RELEASE_JOBS.get(name,set())
            require(protected <= set(jobs), 'missing publication job '+name)
            edges=[]
            for jid, job in jobs.items():
                require(isinstance(job,dict) and GROUP not in str(job.get('concurrency',{})),'nested global lease '+name+'/'+jid)
                job_lock=job.get('concurrency',{})
                if name in RELEASE_JOBS:
                    permissions=job.get('permissions',w.get('permissions',{}))
                    app_write=any(isinstance(step,dict) and isinstance(step.get('with'),dict)
                                  and step['with'].get('permission-contents')=='write'
                                  for step in job.get('steps',[]))
                    write=permissions=='write-all' or (isinstance(permissions,dict) and permissions.get('contents')=='write') or app_write
                    require(not write or jid in protected,'unclassified release writer '+name+'/'+jid)
                if category=='control' or jid in protected:
                    require(job_lock==RELEASE_LOCK,'missing protected release queue '+name+'/'+jid)
                else:
                    require(RELEASE_GROUP not in str(job_lock),'unexpected release queue '+name+'/'+jid)
                uses=job.get('uses','')
                if isinstance(uses,str) and uses.startswith('./.github/workflows/'):
                    target=uses.removeprefix('./.github/workflows/')
                    require(target in set(policy['reusable'])|set(policy['dual_use']),'unapproved local reusable workflow '+target)
                    require(category!='control','control-plane workflow must not call build DAG '+name)
                    edges.append(target)
            graph[name]=edges
    def visit(name, ancestors):
        require(name not in ancestors,'recursive workflow call '+name)
        for child in graph[name]:visit(child,ancestors|{name})
    for n in graph:visit(n,set())
    return len(workflows)


def main():
    root=Path(__file__).resolve().parents[2]
    policy=json.loads((root/'metadata/ci/global-scheduler-policy.json').read_text())
    workflows={p.name:p.read_text() for p in (root/'.github/workflows').iterdir() if p.suffix in ('.yml','.yaml') and p.is_file()}
    print('CGS repository workflow policy: PASS ('+str(check(workflows,policy))+' workflows)')

if __name__=='__main__':main()

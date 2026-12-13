"""Read-only upstream changelog. Previous snapshots never authorize a build."""
import json
import os
from pathlib import Path
import re

from scripts.upstream.resolve import api, OFFICIAL

WORKFLOW = 'upstream-main-compatibility.yml'
LINK = 'https://github.com/' + OFFICIAL
SHA = re.compile('[0-9a-f]{40}')


def previous(repo, number):
    runs = api(f'repos/{repo}/actions/workflows/{WORKFLOW}/runs?branch=main&per_page=100')['workflow_runs']
    for run in sorted(runs,key=lambda r:r['run_number'],reverse=True):
        if (run['run_number'] >= number or run['event'] not in ('schedule','workflow_dispatch')
                or run.get('head_branch') != 'main' or (run.get('head_repository') or {}).get('full_name') != repo):
            continue
        rid = int(run['id'])
        rows = api(f'repos/{repo}/actions/runs/{rid}/artifacts?per_page=100')['artifacts']
        entries = []
        for a in rows:
            m = re.fullmatch(fr'upstream-history-{rid}-([1-9][0-9]*)-([0-9a-f]{{40}})',a['name'])
            if m and not a.get('expired'):
                entries.append((int(m[1]),m[2]))
        if entries:
            return max(entries)[1]
    return None


def changes(base, head):
    if not SHA.fullmatch(head) or (base and not SHA.fullmatch(base)):
        raise ValueError('Invalid upstream history SHA')
    result = dict(repository=OFFICIAL,base=base,head=head,commits=[],files=[],status='initial',
                  compare=f'{LINK}/commit/{head}',truncated=False)
    if not base:
        commits = api(f'repos/{OFFICIAL}/commits?sha={head}&per_page=20')
    else:
        result['compare']=f'{LINK}/compare/{base}...{head}'
        if base == head:
            return dict(result,status='identical')
        commits=[]
        for page in range(1, 11):
            data=api(f'repos/{OFFICIAL}/compare/{base}...{head}?per_page=100&page={page}')
            if page == 1:
                result.update(status=data['status'],ahead=data['ahead_by'],behind=data['behind_by'],
                              total_commits=data['total_commits'])
                result['files']=[{k:f.get(k) for k in ('filename','previous_filename','status','additions','deletions')}
                                 for f in data.get('files',[])]
            commits.extend(data['commits'])
            if len(commits) >= result['total_commits'] or not data['commits']:
                break
        result['truncated']=len(commits)<result['total_commits'] or len(result['files'])>=300
        commits.reverse()
    for item in commits:
        if not SHA.fullmatch(item['sha']):
            raise ValueError('Invalid commit SHA')
        commit=item['commit']
        result['commits'].append(dict(sha=item['sha'],author=commit['author']['name'],
            date=commit['author']['date'],message=commit['message'],url=f"{LINK}/commit/{item['sha']}"))
    return result


def cell(value):
    text=' '.join(str(value).split())[:180]
    return ''.join(c if c.isalnum() or c==' ' else f'&#{ord(c)};' for c in text)


def summary(data):
    head,base=data['head'],data['base']
    rows=['## RustDesk 上游变更',f"[{head[:12]}]({LINK}/commit/{head})"]
    if not base:
        rows.append('首次记录或历史快照已过期。展示最近 20 条提交，不统计基线差异。')
    elif base == head:
        rows.append('上游没有新提交。')
    else:
        rows.append(f"[对比 {base[:12]} 和 {head[:12]}]({data['compare']}) · {cell(data['status'])} · +{data['ahead']} / −{data['behind']} 个提交")
        rows.append(f"文件列表包含 {len(data['files'])} 项。摘要最多展示 30 条提交和 50 个文件，更多内容见 JSON。")
    if data['truncated']:
        rows.append('比较结果可能达到 API 上限，请查看完整比较链接。')
    if data['commits']:
        rows.extend(['','| 提交 | 日期 UTC | 作者 | 说明 |','|---|---|---|---|'])
        for c in data['commits'][:30]:
            rows.append(f"| [{c['sha'][:10]}]({c['url']}) | {cell(c['date'][:10])} | {cell(c['author'])} | {cell(c['message'].partition(chr(10))[0])} |")
    if data['files']:
        rows.extend(['','| 文件 | 状态 | 新增 | 删除 |','|---|---|---:|---:|'])
        for f in data['files'][:50]:
            rows.append('| '+' | '.join(cell(f[k]) for k in ('filename','status','additions','deletions'))+' |')
    return '\n'.join(rows)+'\n'


def main():
    e=os.environ
    data=changes(previous(e['GITHUB_REPOSITORY'],int(e['GITHUB_RUN_NUMBER'])),e['UPSTREAM_SHA'])
    out=Path('.work/history')
    out.mkdir(parents=True,exist_ok=True)
    (out/'history.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
    report=summary(data)
    (out/'history.md').write_text(report)
    with open(e['GITHUB_STEP_SUMMARY'],'a') as f:
        f.write(report)


if __name__=='__main__':
    main()

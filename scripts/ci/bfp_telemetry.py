"""Report optional cache observations without implying time savings or PASS."""
from __future__ import annotations
import os
import re


def observations(env):
    def hit(key):
        return {'true':'hit','false':'miss'}.get(env.get(key),'not observed')
    def seconds(key):
        value=env.get(key,'')
        return value+' s' if re.fullmatch(r'[0-9]{1,6}(\.[0-9]{1,3})?',value) else 'not observed'
    return {
        'Flutter archive':hit('SDK_REUSED') if env.get('SDK_RESULT')=='success' else 'original setup / unavailable',
        'Flutter archive verification and extraction':seconds('SDK_SECONDS'),
        'Paired SOS SDK re-extraction':seconds('SOS_SDK_SECONDS'),
        'Cargo download cache':hit('CRATES_HIT'),
        'vcpkg archive cache':hit('VCPKG_HIT'),
        'Gradle download cache':hit('GRADLE_HIT'),
    }


def main():
    rows=observations(os.environ)
    summary='## BFP cache observations\n\n| Resource | Observed |\n|---|---|\n'+''.join(f'| {k} | {v} |\n' for k,v in rows.items())
    summary+='\nCache hits are not evidence of successful compilation or billed-time savings.\n'
    observed = [v for v in rows.values() if v in ('hit', 'miss')]
    if observed:
        summary += f"\nObserved cache hits **{observed.count('hit')} / {len(observed)}** (unreported resources excluded).\n"
    print(summary)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a',encoding='utf-8') as out:out.write(summary)


if __name__=='__main__':main()

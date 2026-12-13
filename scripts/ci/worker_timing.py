"""Observed native work by attempt. No pricing or cache-hit inference."""
from scripts.ci.worker_labels import CI, worker_names
from scripts.validation.build_reliability import seconds


def aliases(targets):
    names = {}
    for legacy in (True, False):
        entries, pairs = worker_names(CI, targets, legacy=legacy)
        for name, (tid, _) in entries.items():
            names[name.split(' / ')[-1]] = [tid]
        for name, ids in pairs.items():
            names[name.split(' / ')[-1]] = ids
    for t in targets:
        platform, arch, variant = t['platform'], t['arch'], t['variant']
        ids = [t['id']]
        names[t['id']] = ids
        names[f'{platform} · {arch} · {variant}'] = ids
        if platform == 'windows':
            names['build/windows-' + ('' if arch == 'x86_64' else arch+'-') + variant] = ids
        if platform == 'android':
            names[f'{arch} · {variant}'] = ids
    return names


def timing(jobs, targets):
    names = aliases(targets)
    slots = {t['id']: [] for t in targets}
    workers, slow, intervals = [], [], {}
    for job in jobs:
        ids = names.get(job['name'].split(' / ')[-1])
        if not ids or job.get('conclusion') == 'skipped':
            continue
        jid = job['id']
        for tid in ids:
            slots[tid].append(jid)
        start, end = job.get('started_at'), job.get('completed_at')
        attempt = job.get('run_attempt')
        elapsed = seconds(start, end)
        if elapsed and attempt:
            intervals.setdefault(attempt, []).extend([(start, 1), (end, -1)])
        steps = []
        for step in job.get('steps', []):
            if step.get('conclusion') == 'skipped':
                continue
            duration = seconds(step.get('started_at'), step.get('completed_at'))
            row = dict(name=step['name'], seconds=duration, result=step.get('conclusion'))
            steps.append(row)
            if duration is not None and duration >= 600:
                slow.append(dict(job=jid, **row))
        workers.append(dict(job=jid, targets=ids, attempt=attempt, labels=job.get('labels'),
                            result=job.get('conclusion'), start=start, end=end, seconds=elapsed,
                            created_to_start_s=seconds(job.get('created_at'), start), steps=steps))
    groups = {}
    for attempt, events in intervals.items():
        active = peak = 0
        for _, delta in sorted(events):
            active += delta
            peak = max(peak, active)
        groups[str(attempt)] = dict(peak=peak, span_s=seconds(min(events)[0], max(events)[0]),
                                    worker_s=sum(w['seconds'] or 0 for w in workers
                                                 if w['attempt'] == attempt))
    return dict(target_jobs=slots, workers=workers, observed_by_attempt=groups,
                slow_steps=sorted(slow, key=lambda r: -r['seconds']))

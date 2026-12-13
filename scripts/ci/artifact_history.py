"""Read-only historical ACF inventory and bounded metadata migration staging."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import tempfile
from urllib.parse import urlencode
import zipfile

from scripts.ci import artifact_cleanup as acf

MAX_RUNS = 20
MAX_ARCHIVE = 2 * 1024**3
MAX_TOTAL = 4 * 1024**3
MAX_METADATA = 4 * 1024**2
MAX_ENTRIES = 20000
MAX_STAGE = 32 * 1024**2


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def parse_ids(value):
    if not value:
        return []
    ids = value.split(',')
    acf.require(len(ids) <= MAX_RUNS and all(re.fullmatch('[1-9][0-9]{0,19}', i) for i in ids)
                and len(set(ids)) == len(ids), 'INVALID_RUN_IDS')
    return [int(i) for i in ids]


def discover(get, limit):
    """Bounded recent scan, not a claim of complete historical coverage."""
    acf.require(type(limit) is int and 1 <= limit <= MAX_RUNS, 'INVALID_SCAN_LIMIT')
    rows = {}
    for path in acf.policy()['workflows']:
        stem = path.rsplit('/', 1)[-1]
        data = get('/actions/workflows/' + stem + '/runs?' + urlencode(
            dict(status='completed', event='workflow_dispatch', per_page=limit)))
        batch = data['workflow_runs']
        acf.require(isinstance(batch, list) and len(batch) <= limit, 'INVALID_RUN_PAGE')
        for row in batch:
            rid = row['id']
            acf.require(acf.positive(rid) and rid not in rows, 'DUPLICATE_RUN')
            rows[rid] = row['created_at']
    return sorted(rows, key=lambda rid: (rows[rid], rid), reverse=True)[:limit]


def download_archive(artifact, destination, *, limit=MAX_ARCHIVE):
    """Stream to a private temporary file, never extract an archive to disk."""
    size = artifact['size_in_bytes']
    digest = artifact.get('digest', '')
    acf.require(artifact.get('expired') is False and 0 < size <= limit
                and re.fullmatch(r'sha256:[0-9a-f]{64}', digest or ''), 'UNVERIFIED_ARCHIVE')
    h = hashlib.sha256()
    count = 0
    with subprocess.Popen(['gh', 'api', 'repos/' + acf.REPO + '/actions/artifacts/'
                           + str(artifact['id']) + '/zip'], stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        try:
            with destination.open('xb') as stream:
                while True:
                    chunk = proc.stdout.read(1024 * 1024)
                    if not chunk:
                        break
                    count += len(chunk)
                    acf.require(count <= size, 'ARCHIVE_TOO_LARGE')
                    h.update(chunk)
                    stream.write(chunk)
            acf.require(proc.wait(timeout=30) == 0, 'ARCHIVE_DOWNLOAD_FAILED')
        finally:
            if proc.poll() is None:
                proc.kill()
    acf.require(count == size and 'sha256:' + h.hexdigest() == digest, 'ARCHIVE_DIGEST_MISMATCH')


def metadata(name, archive):
    """Copy only explicitly known report/checksum members; never execute content."""
    if name.startswith('channel-validation-'):
        required = {'channel-validation.json'}
        optional = set()
    elif name.startswith('nightly-qualification-'):
        required = {'nightly.json', 'SHA256SUMS'}
        optional = {'aggregate.json'}
    elif name.startswith('platform-aggregate-'):
        required = {'aggregate.json', 'SHA256SUMS'}
        optional = set()
    else:
        raise ValueError('UNSUPPORTED_MIXED_ARTIFACT')
    result = {}
    with zipfile.ZipFile(archive) as z:
        infos = z.infolist()
        acf.require(len(infos) <= MAX_ENTRIES and len({i.filename for i in infos}) == len(infos),
                    'AMBIGUOUS_ARCHIVE')
        for i in infos:
            p = PurePosixPath(i.filename)
            acf.require(not p.is_absolute() and '..' not in p.parts
                        and '\\' not in i.filename and not stat.S_ISLNK(i.external_attr >> 16),
                        'UNSAFE_ARCHIVE_MEMBER')
            if i.filename not in required | optional:
                continue
            acf.require(not i.is_dir() and 0 < i.file_size <= MAX_METADATA
                        and not i.flag_bits & 1, 'INVALID_METADATA_MEMBER')
            raw = z.read(i)
            if i.filename.endswith('.json'):
                acf.require(isinstance(json.loads(raw), dict), 'INVALID_METADATA_JSON')
            else:
                lines = raw.decode('utf-8').splitlines()
                acf.require(bool(lines) and all(re.fullmatch(r'[0-9a-fA-F]{64}  .+', l)
                                              for l in lines), 'INVALID_CHECKSUMS')
            result[i.filename] = raw
    acf.require(required <= result.keys(), 'MISSING_METADATA')
    return result


def snapshot(rid, directory, get=acf.api):
    report = acf.clean(rid, None, directory / 'preview.json', get=get)
    root = '/actions/runs/' + str(rid)
    run = get(root)
    identity = list(acf.run_identity(run, rid, acf.policy()))
    rows = acf.inventory(root + '/artifacts', 'artifacts', get)
    items = {a['id']: a for a in rows}
    acf.require(set(items) == {a['id'] for a in report['artifacts']}
                and run['run_attempt'] == report['run_attempt']
                and run['head_sha'] == report['head_sha'], 'PREVIEW_CHANGED')
    entries = []
    for item in report['artifacts']:
        a = items[item['id']]
        ident = list(acf.artifact_identity(a, run))
        acf.require(ident[:3] == [item['id'], item['name'], item['size']], 'PREVIEW_CHANGED')
        entries.append(dict(identity=ident, decision=item['decision'], expired=a['expired']))
    acf.require(list(acf.run_identity(get(root), rid, acf.policy())) == identity, 'RUN_CHANGED')
    return dict(run=identity, artifacts=sorted(entries, key=lambda a: a['identity'][0])), items


def prepare(ids, directory, *, migrate=False, get=acf.api, download=download_archive):
    """Create a deterministic, digest-bound plan. No DELETE or release API."""
    acf.require(0 < len(ids) <= MAX_RUNS and len(set(ids)) == len(ids), 'INVALID_RUN_IDS')
    directory.mkdir(parents=True, exist_ok=False)
    plan = dict(schema='acf-history-plan-v1', runs=[], failures=[], metadata_bytes=0,
                migration_requested=migrate)
    downloaded = 0
    with tempfile.TemporaryDirectory(prefix='acf-preview-') as tmp:
        for rid in ids:
            try:
                record, rows = snapshot(rid, Path(tmp), get)
            except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
                plan['failures'].append(dict(run_id=rid, error=type(exc).__name__))
                continue
            for entry in record['artifacts']:
                if entry['decision'] != 'HOLD_LEGACY_MIXED' or not migrate:
                    continue
                aid, name, size, digest = entry['identity']
                try:
                    acf.require(downloaded + size <= MAX_TOTAL, 'MIGRATION_BUDGET')
                    downloaded += size
                    live = get('/actions/artifacts/' + str(aid))
                    run = get('/actions/runs/' + str(rid))
                    acf.require(list(acf.run_identity(run, rid, acf.policy())) == record['run']
                                and list(acf.artifact_identity(live, run)) == entry['identity'],
                                'MIGRATION_IDENTITY_CHANGED')
                    archive = Path(tmp) / (str(aid) + '.zip')
                    try:
                        download(live, archive)
                        extracted = metadata(name, archive)
                    finally:
                        archive.unlink(missing_ok=True)
                    acf.require(plan['metadata_bytes'] + sum(map(len, extracted.values())) <= MAX_STAGE,
                                'METADATA_BUDGET')
                    evidence = {}
                    for filename, raw in sorted(extracted.items()):
                        relative = f'metadata/{rid}/{aid}/{filename}'
                        dest = directory / relative
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_bytes(raw)
                        evidence[relative] = sha(raw)
                        plan['metadata_bytes'] += len(raw)
                    entry['migration'] = evidence
                except (ValueError, OSError, KeyError, TypeError, RuntimeError,
                        subprocess.SubprocessError, zipfile.BadZipFile) as exc:
                    entry['migration_error'] = type(exc).__name__
            plan['runs'].append(record)
    raw = (json.dumps(plan, sort_keys=True, indent=2) + '\n').encode()
    acf.require(len(raw) <= MAX_METADATA, 'PLAN_TOO_LARGE')
    (directory / 'plan.json').write_bytes(raw)
    return plan

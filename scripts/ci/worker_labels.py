"""Pure native worker label mapping for read-only timing and audit."""
CI = '.github/workflows/ci.yml'
DRF = '.github/workflows/dry-run-manual.yml'
PREFIX = {CI: 'native / ', DRF: 'Full 15-target native Dry-run (CI only) / '}


def worker_names(path, targets, *, legacy=False):
    """Exact reviewed leaf labels and report names for timing and audit only."""
    prefix = PREFIX[path]; entries = {}; pairs = {}
    for t in targets:
        platform,arch,variant = t['platform'],t['arch'],t['variant']; tid=t['id']
        if platform=='linux':
            leaf=f'Reuse the same formal source pair for planned Linux targets / Real DEB/RPM Linux {arch} {variant} (no publication)'
            artifact=f'v4-linux-deb-rpm-{arch}-{variant}-smoke-report'
        elif platform=='windows' and arch=='aarch64':
            leaf=f'Supplemental Windows ARM64 {variant} (no publication)';artifact=f'supplemental-windows-arm64-{variant}-report'
        else:
            leaf=f'Fixture {platform} {arch} {variant} (no publication)';artifact=f'v4-fixture-{tid}-report'
        # Keep historical runs readable while the new labels roll out.
        current = (f'Linux / DEB + RPM · {arch} · {variant}' if platform == 'linux'
                   else f'{platform} · {arch} · {variant}')
        if not legacy: leaf=current
        entries[prefix+leaf]=(tid,artifact)
        if platform in ('windows','macos'):
            if not legacy:
                pairs.setdefault(prefix+current.removesuffix(variant)+'Standard + SOS',[]).append(tid)
                continue
            pairs.setdefault(prefix+leaf.replace(' '+variant+' (no publication)',' Standard + SOS (no publication)'),[]).append(tid)
    return entries, {k:sorted(v) for k,v in pairs.items() if len(v)==2}



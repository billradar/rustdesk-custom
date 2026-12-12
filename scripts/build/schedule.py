"""Project a reviewed target list onto workers without changing its coverage."""


def project(rows, platforms):
    groups = {}
    for row in rows:
        key = (row['platform'], row['arch'])
        groups.setdefault(key, []).append(row)
    result = []
    for row in rows:
        peers = groups[row['platform'], row['arch']]
        paired = (row['platform'] in platforms and len(peers) == 2
                  and {r['variant'] for r in peers} == {'standard','sos'}
                  and len({r['runner'] for r in peers}) == 1
                  and not any(r.get('build_flavor') for r in peers))
        if not paired or row['variant'] == 'standard':
            result.append(dict(row, paired=paired))
    return result

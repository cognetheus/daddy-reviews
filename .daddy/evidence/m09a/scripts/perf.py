"""Large commit: N full rewrites of 300-line files (reviewer scenario f19b), commit mode."""
import resource, subprocess, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, 'src')
from daddy_reviews.review_scope import review_scope
for count in (4000, 12000):
    root = Path(tempfile.mkdtemp(dir=None))
    g = lambda *a: subprocess.run(['git', '-C', str(root), '-c', 'user.name=p', '-c', 'user.email=p@p', *a],
                                  check=True, capture_output=True)
    g('init', '-q')
    for i in range(count):
        (root / f'f{i:05d}.py').write_text(''.join(f'value_{j} = {j}\n' for j in range(300)))
    g('add', '-A'); g('commit', '-qm', 'base')
    for i in range(count):
        (root / f'f{i:05d}.py').write_text(''.join(f'value_{j} = {j + 1}\n' for j in range(300)))
    g('add', '-A'); g('commit', '-qm', 'rewrite')
    start = time.monotonic()
    with review_scope(root, 'commit') as (_, patch, provenance):
        reasons = {}
        for row in provenance['excluded_changes']:
            reasons[row['reason']] = reasons.get(row['reason'], 0) + 1
        print(f'files={count} seconds={time.monotonic() - start:.1f} patch_bytes={len(patch)} '
              f'coverage={provenance["coverage"]} excluded={reasons} '
              f'maxrss_mb={resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20:.0f}')
    subprocess.run(['rm', '-rf', str(root)])

# Reviewer scenario N8: 85 changed ~880 KB text files with heavy line reordering
# (each under MAX_FILE_BYTES); previously aborted at the 120 s budget with ~1.1 GB RSS.
import random
root = Path(tempfile.mkdtemp())
g = lambda *a: subprocess.run(['git', '-C', str(root), '-c', 'user.name=p', '-c', 'user.email=p@p', *a],
                              check=True, capture_output=True)
g('init', '-q')
rng = random.Random(1)
lines = [f'row_{j:06d} = "{j * 7919 % 100000:05d}"\n' for j in range(36000)]
for i in range(85):
    (root / f'd{i:02d}.py').write_text(''.join(lines))
g('add', '-A'); g('commit', '-qm', 'base')
for i in range(85):
    shuffled = list(lines)
    rng.shuffle(shuffled)
    (root / f'd{i:02d}.py').write_text(''.join(shuffled))
g('add', '-A'); g('commit', '-qm', 'reorder')
start = time.monotonic()
with review_scope(root, 'commit') as (_, patch, provenance):
    reasons = {}
    for row in provenance['excluded_changes']:
        reasons[row['reason']] = reasons.get(row['reason'], 0) + 1
    print(f'reordered_files=85 file_bytes={len("".join(lines))} seconds={time.monotonic() - start:.1f} '
          f'patch_bytes={len(patch)} coverage={provenance["coverage"]} excluded={reasons} '
          f'maxrss_mb={resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20:.0f}')
subprocess.run(['rm', '-rf', str(root)])

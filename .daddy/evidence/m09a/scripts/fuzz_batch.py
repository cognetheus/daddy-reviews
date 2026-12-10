import random, subprocess, tempfile, sys
from pathlib import Path
sys.path.insert(0, 'src')
from daddy_reviews import git_review_scope as s
alphabet = ['a', 'b', '', ' ', '\t', '    pass', 'def f():', '}', '{', '\\ No newline', '@@ -1 +1 @@',
            'diff --git a/0000001 b/0000001', '+x', '-y', 'é', '中文', '\r', 'x' * 300]
total = mismatched = omitted = 0
for seed in range(10):
    rng = random.Random(seed)
    root = Path(tempfile.mkdtemp())
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    texts = []
    for _ in range(150):
        lines = [rng.choice(alphabet) for _ in range(rng.randint(0, 60))]
        new = list(lines)
        for _ in range(rng.randint(1, 10)):
            p = rng.randint(0, len(new))
            if new and rng.random() < .5: new.pop(min(p, len(new) - 1))
            else: new.insert(p, rng.choice(alphabet))
        a = '\n'.join(lines) + ('\n' if rng.random() < .7 else '')
        b = '\n'.join(new) + ('\n' if rng.random() < .7 else '')
        texts.append((a, b if a != b else b + 'z'))
    blob = '\n'.join(t for pair in texts for t in pair)
    oids = []
    for a, b in texts:
        o = [subprocess.run(['git', '-C', str(root), 'hash-object', '-w', '--stdin'], input=t.encode(),
                            capture_output=True, check=True).stdout.decode().strip() for t in (a, b)]
        oids.append(tuple(o))
    s.DIFF_BATCH = rng.choice([1, 7, 64, 2000])
    deadline = s.monotonic() + 120
    with s._object_repository(root, 40, deadline) as repo:
        batched = s._batch_hunks(repo, oids, deadline, limit=rng.choice([None, 4000, 20000]))
        batched = {i: h for i, h in batched.items()}
        for i, pair in enumerate(oids):
            total += 1
            if not isinstance(batched.get(i), list):  # a disclosed reason: patch_size_limit or diff_time_limit
                omitted += 1
                continue
            out = s._git(repo, ['--attr-source=' + s.EMPTY_TREES[40], 'diff', *s.DIFF_OPTIONS, *pair],
                         s.MAX_PATCH_BYTES, deadline).decode().split('\n')
            if out and out[-1] == '':
                out.pop()
            if batched[i] != s._hunks_from(out):
                mismatched += 1
print(f'pairs={total} mismatched={mismatched} disclosed_single_pair_limits={omitted}')
sys.exit(1 if mismatched else 0)

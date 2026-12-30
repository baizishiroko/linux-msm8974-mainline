"""Native Windows full-file hashes; no devices, links, mounts or image writes."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat


def identity(s):
    # Windows stat and fstat disagree on legacy st_ctime semantics in some
    # Python versions. Compare native file identity, length and write time.
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def inventory(root, excluded):
    files, links = {}, []
    for base, directories, names in os.walk(root, followlinks=False):
        keep = []
        for name in directories:
            p = Path(base)/name
            s = p.lstat()
            if p == excluded:
                continue
            if s.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                links.append(p.relative_to(root).as_posix())
            else:
                keep.append(name)
        directories[:] = sorted(keep)
        for name in sorted(names):
            p = Path(base)/name
            s = p.lstat()
            key = p.relative_to(root).as_posix()
            if s.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                links.append(key)
            elif stat.S_ISREG(s.st_mode):
                files[key] = identity(s)
            else:
                links.append(key)
    return files, links


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    root, out = args.root.resolve(strict=True), args.out.resolve()
    if os.name != 'nt' or not out.is_relative_to(root) or out == root:
        parser.error('native Windows and a new output directory inside root required')
    out.mkdir(parents=True, exist_ok=False)
    started = datetime.now(timezone.utc).isoformat()
    before, links = inventory(root, out)
    errors, groups, total = [], Counter(), 0
    with (out/'files.csv').open('x', encoding='utf-8', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['path', 'bytes', 'mtime_ns', 'inode', 'sha256', 'state'])
        for index, (name, expected) in enumerate(sorted(before.items()), 1):
            path, digest, state = root/name, '', 'error'
            try:
                if identity(path.lstat()) != expected:
                    raise ValueError('changed before open')
                with path.open('rb') as source:
                    if identity(os.fstat(source.fileno())) != expected:
                        raise ValueError('identity changed on open')
                    digest = hashlib.file_digest(source, 'sha256').hexdigest()
                    if identity(os.fstat(source.fileno())) != expected:
                        raise ValueError('changed while reading')
                if identity(path.lstat()) != expected:
                    raise ValueError('path changed after reading')
                state = 'hashed'
                groups[name.split('/')[0]] += 1
                total += expected[2]
            except (OSError, ValueError) as exc:
                errors.append({'path': name, 'error_type': type(exc).__name__,
                               'detail': str(exc) if isinstance(exc, ValueError) else 'file access failed'})
            writer.writerow([name, expected[2], expected[3], expected[1], digest, state])
            stream.flush()
            if index % 250 == 0:
                print('hashed', index, '/', len(before), 'errors', len(errors), flush=True)
    after, after_links = inventory(root, out)
    drift = sorted(n for n in before.keys() | after.keys() if before.get(n) != after.get(n))
    with (out/'files.csv').open('rb') as source:
        table_sha = hashlib.file_digest(source, 'sha256').hexdigest()
    result = {'scope': 'All regular files below the named root, each freshly hashed. Reparse points excluded and listed. Content integrity is not semantic or deployment acceptance.',
              'root': str(root), 'started_utc': started, 'ended_utc': datetime.now(timezone.utc).isoformat(),
              'files': len(before), 'hashed_files': sum(groups.values()), 'bytes_hashed': total,
              'groups': dict(groups), 'errors': errors, 'changed_during_scan': drift,
              'reparse_or_special': links, 'reparse_inventory_changed': links != after_links,
              'stable_inventory': not errors and not drift and links == after_links,
              'table_sha256': table_sha, 'full_audit_passed': False, 'deployment_approved': False}
    (out/'summary.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({k: result[k] for k in ('files','hashed_files','bytes_hashed','stable_inventory','full_audit_passed')}), flush=True)
    return 0 if result['stable_inventory'] else 2


if __name__ == '__main__':
    raise SystemExit(main())

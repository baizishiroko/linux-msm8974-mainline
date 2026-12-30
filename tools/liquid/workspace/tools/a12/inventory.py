"""Offline Android 12 inventory. Do not invoke binaries from the inspected filesystem."""
from pathlib import Path
import json
import os
import re
import stat
import sys
import xml.etree.ElementTree as ET
import zipfile

from prepare_candidate import ROOT, digest, require
sys.path.insert(0, str(ROOT / 'audit'))
from inspect_android import resolve, write_csv, inspect_elfs


def snapshot(root):
    records = {}
    for directory, dirs, files in os.walk(root, onerror=lambda e: (_ for _ in ()).throw(e)):
        for name in sorted(dirs + files):
            p = Path(directory) / name
            s = p.lstat()
            kind = stat.S_IFMT(s.st_mode)
            require(kind in (stat.S_IFREG, stat.S_IFDIR, stat.S_IFLNK), 'unexpected inode: ' + str(p))
            target = os.readlink(p) if stat.S_ISLNK(s.st_mode) else None
            attrs = {key: os.getxattr(p, key, follow_symlinks=False).hex()
                     for key in sorted(os.listxattr(p, follow_symlinks=False))}
            records[p.relative_to(root).as_posix()] = {
                'inode': s.st_ino, 'mode': s.st_mode, 'uid': s.st_uid, 'gid': s.st_gid,
                'nlink': s.st_nlink, 'xattrs': attrs, 'target': target,
                'sha256': digest(p) if stat.S_ISREG(s.st_mode) else None}
    return records


def inspect(root, records, out):
    files = sorted(root / n for n, r in records.items() if r['sha256'])
    links = [(n, r['target']) for n, r in records.items() if r['target'] is not None]
    apex = {}
    services, sensitive, hals, packages = [], [], [], []
    docs = 0
    for p in files:
        if p.name == 'apex_manifest.pb':
            blob = p.read_bytes()
            require(blob[0] == 10 and blob[1] < 128, str(p))
            name = blob[2:2+blob[1]].decode()
            require(name not in apex, 'duplicate APEX ' + name)
            apex[name] = p.parent.relative_to(root).as_posix()
    require({'com.android.adbd', 'com.android.art', 'com.android.runtime', 'com.android.vndk.v30'} <= apex.keys(), 'runtime APEX set')
    write_csv(out / 'apex.csv', ('name', 'directory'), sorted(apex.items()))
    dangling = [(n, l, resolve(root, n, apex).exists()) for n, l in sorted(links)]
    write_csv(out / 'symlinks.csv', ('link', 'target', 'resolved_with_flattened_apex'), dangling)
    forbidden = re.compile(r'phh-su|phhsu_daemon|tcp\.port|adbd_system|sudaemon|rw-system\.sh|twrp\.sh|phh-remotectl|install-recovery|flash_recovery|qemu-adb|setenforce\s+0')
    for p in files:
        rel = p.relative_to(root).as_posix()
        if p.suffix in {'.apex', '.capex', '.apk', '.jar'}:
            try:
                with zipfile.ZipFile(p) as z:
                    bad = z.testzip()
                    packages.append((rel, len(z.infolist()), 'ok' if bad is None else 'bad CRC: ' + bad))
            except (OSError, RuntimeError, zipfile.BadZipFile, NotImplementedError) as exc:
                packages.append((rel, 0, str(exc)))
        if p.suffix == '.xml' and 'vintf' in p.parts:
            doc = ET.parse(p).getroot()
            docs += 1
            for hal in doc.findall('hal'):
                hals.append((rel, doc.tag, doc.get('type'), hal.findtext('name'), hal.findtext('transport'),
                             '|'.join(t.text or '' for t in hal.findall('version')), '|'.join(t.text or '' for t in hal.findall('fqname'))))
        if p.suffix not in ('.rc', '.sh') and not p.name.startswith('fstab.'):
            continue
        for i, raw in enumerate(p.read_text(errors='replace').splitlines(), 1):
            line = raw.split('#', 1)[0].strip()
            if not line:
                continue
            if p.suffix == '.rc':
                require(not forbidden.search(line), f'unexpected startup action {rel}:{i}')
                words = line.split()
                if words[0] == 'service' and len(words) >= 3:
                    exe = words[2]
                    present = 'dynamic' if '$' in exe else resolve(root, exe, apex).is_file()
                    services.append((rel, i, words[1], exe, present))
            if re.search(r'/dev/block|/persist\b|/efs\b|reboot|mount_all|remount|sys\.usb\.config=adb|ro\.vndk|ro\.zygote|\b(dd|applypatch|resize2fs|format|insmod|mkfs|setenforce)\b', line):
                sensitive.append((rel, i, line))
    write_csv(out / 'services.csv', ('file', 'line', 'service', 'executable', 'found_with_apex'), services)
    write_csv(out / 'review.csv', ('file', 'line', 'directive'), sensitive)
    write_csv(out / 'vintf.csv', ('file', 'document', 'type', 'name', 'transport', 'versions', 'fqnames'), hals)
    write_csv(out / 'packages.csv', ('file', 'members', 'zip_crc_not_signature'), packages)
    adb = [s for s in services if s[2] == 'adbd']
    require(len(adb) == 2 and all(s[3] == '/apex/com.android.adbd/bin/adbd' and s[4] is True for s in adb), 'APEX adbd declarations')
    for name in ('/init', '/system/bin/bootstrap/linker', '/system/bin/linker', '/system/bin/app_process',
                 '/system/bin/servicemanager', '/system/bin/hwservicemanager', '/system/bin/apexd',
                 '/apex/com.android.art/bin/dalvikvm32', '/apex/com.android.adbd/bin/adbd'):
        target = resolve(root, name, apex)
        with target.open('rb') as f:
            header = f.read(20)
        require(header[:6] == b'\x7fELF\x01\x01' and header[18:] == b'\x28\x00' and target.stat().st_mode & 0o111, name)
    require(not any(p.stat().st_mode & 0o6000 for p in files), 'unexpected setuid/setgid executable')
    summary = {'regular_files': len(files), 'symlinks': len(links), 'unresolved_links': sum(not d[2] for d in dangling),
               'flattened_apex': len(apex), 'packages': len(packages), 'zip_errors': [n for n, _, state in packages if state != 'ok'],
               'services': len(services), 'missing_service_paths': [s[3] for s in services if s[4] is False],
               'sensitive_directives': len(sensitive), 'vintf_xml': docs, 'hal_rows': len(hals),
               'vendor_files': sum(n.startswith('vendor/') and bool(r['sha256']) for n, r in records.items()),
               'file_capabilities': [n for n, r in records.items() if 'security.capability' in r['xattrs']],
               'elf': inspect_elfs(root, out, files)}
    (out / 'files.json').write_text(json.dumps(records, sort_keys=True, indent=1) + '\n')
    return summary

import re
p = r'G:\msm8974\audit\prev-turn-extract.txt'
s = open(p, 'rb').read().decode('utf-8', 'replace')
for m in re.finditer(r'9025|大容量|flash boot|flash system|fastboot boot', s):
    start = max(0, m.start() - 400)
    end = min(len(s), m.end() + 400)
    # only print near end of file (last 60k chars)
    if m.start() > len(s) - 90000:
        print('=== POS', m.start(), '===')
        print(s[start:end].replace('\x00', ''))

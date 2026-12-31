#!/usr/bin/env python3
"""Keep USB diagnostics available during the first minutes of an A12 trial."""
import argparse
from pathlib import Path

from display_trial import SERIAL_MODE, USB
from liquid_vintf import stage_patch

# The charger is not a reliable indicator of an attached serial host on LIQUID.
# A bounded partial wake lock lets the screen sleep without losing the console.
# Report only schema versions/flags for three failed upgrades, never row data.
TRIAL = '''    if [ -w /sys/power/wake_lock ]; then
        echo 'liquid_serial 900000000000' > /sys/power/wake_lock &&
            echo LQ_SERIAL_WINDOW=900 > /dev/kmsg
    fi
    schema() {
        [ -f "$2" ] && [ ! -L "$2" ] || return 0
        result=$(timeout 3 /system/bin/sqlite3 -readonly -init /dev/null "$2" \\
            "PRAGMA trusted_schema=OFF; PRAGMA user_version; SELECT count(*) FROM sqlite_master WHERE type='table' AND name='$3';" 2>/dev/null) || result=error
        set -- "$1" $result
        case "$2:$3" in
            *[!0-9:]*) echo "LQ_SCHEMA $1 unavailable" > /dev/kmsg ;;
            *) echo "LQ_SCHEMA $1 version=$2 has_table=$3" > /dev/kmsg ;;
        esac
    }
    for mode in user_de user; do
        base=/data/$mode/0
        schema phone_$mode "$base/com.android.providers.telephony/databases/telephony.db" siminfo
        schema contacts_$mode "$base/com.android.providers.contacts/databases/contacts2.db" raw_contacts
        schema clock_$mode "$base/com.android.deskclock/databases/alarms.db" alarm_templates
    done
'''


def add_serial_window(text):
    if text.count(SERIAL_MODE) != 1 or 'LQ_SERIAL_WINDOW' in text:
        raise ValueError('expected the original LIQUID serial mode')
    return text.replace(SERIAL_MODE, SERIAL_MODE.replace('    exit 0', TRIAL + '    exit 0'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('helper', type=Path)
    args = parser.parse_args()
    stage_patch(args.source, args.output, args.helper, ((USB, add_serial_window),))

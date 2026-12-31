#!/system/bin/sh
# Used only by synchronous post-fs-data actions on the requested trial boot.
# Run with the package UID, before zygote, without printing application data.
set -eu
umask 077
case "$1" in
    phone) db=/data/user_de/0/com.android.providers.telephony/databases/telephony.db ;;
    clock) db=/data/user_de/0/com.android.deskclock/databases/alarms.db ;;
    *) exit 2 ;;
esac
[ -f "$db" ] && [ ! -L "$db" ] && [ "$(realpath "$db")" = "$db" ] || exit 0
[ "$(stat -c %u "$db")" = "$(id -u)" ] || exit 0
readonly_sql() {
    /system/bin/sqlite3 -batch -bail -init /dev/null -readonly "$db" "PRAGMA trusted_schema=OFF; $1" 2>/dev/null
}
echo "LQ_LEGACY $1 owner_checked"
version=$(readonly_sql 'PRAGMA user_version;')
case "$1:$version" in
    phone:524296)
        [ "$(readonly_sql "SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN ('carriers','siminfo');")" = 1 ] || exit 0
        [ "$(readonly_sql "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='carriers';")" = 1 ] || exit 0
        ;;
    clock:5)
        # Enabled alarms need scheduled instances. Leave those to DeskClock.
        [ "$(readonly_sql 'SELECT NOT EXISTS(SELECT 1 FROM alarms WHERE enabled IS NOT 0);')" = 1 ] || exit 0
        [ "$(readonly_sql "SELECT count(*) FROM sqlite_master WHERE name IN ('alarm_templates','alarm_instances');")" = 0 ] || exit 0
        ;;
    *) exit 0 ;;
esac
# Never replace a backup, even if a prior migration was interrupted.
echo "LQ_LEGACY $1 eligible"
check_backup() {
    [ -f "$1" ] && [ ! -L "$1" ] && [ "$(stat -c %u "$1")" = "$(id -u)" ] &&
        [ "$(/system/bin/sqlite3 -readonly -init /dev/null "$1" \
            'PRAGMA trusted_schema=OFF; PRAGMA quick_check; PRAGMA user_version;' 2>/dev/null)" = "ok
$version" ]
}
original=$db.liquid-before-a12
if [ -e "$original" ] || [ -L "$original" ]; then
    check_backup "$original" || exit 1
    echo "LQ_LEGACY $1 original_verified"
fi
# Reserve a private, unique location even when retrying after a partial run.
backup_dir=$(mktemp -d "$db.liquid-before-a12.XXXXXX") || exit 1
backup=$backup_dir/original.db
/system/bin/sqlite3 -batch -bail -init /dev/null -readonly "$db" ".backup '$backup'" 2>/dev/null
check_backup "$backup" || exit 1
echo "LQ_LEGACY $1 backup_verified"
sql() {
    # mksh redirects here-documents via /data/local, unwritable by app UIDs.
    # Pass only fixed SQL as an argument; row values stay inside SQLite.
    /system/bin/sqlite3 -batch -bail -init /dev/null "$db" "$1" 2>/dev/null
}
if [ "$1" = phone ]; then
    # Android 12 queries _id before rebuilding siminfo with the full schema.
    sql "PRAGMA trusted_schema=OFF;
BEGIN IMMEDIATE;
CREATE TABLE siminfo (_id INTEGER PRIMARY KEY AUTOINCREMENT);
COMMIT;"
else
    # Keep the old table intact. v7 -> v8 remains the provider's responsibility.
    sql "PRAGMA trusted_schema=OFF;
BEGIN IMMEDIATE;
CREATE TABLE alarm_templates (
    _id INTEGER PRIMARY KEY, hour INTEGER NOT NULL, minutes INTEGER NOT NULL,
    daysofweek INTEGER NOT NULL, enabled INTEGER NOT NULL, vibrate INTEGER NOT NULL,
    label TEXT NOT NULL, ringtone TEXT, delete_after_use INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE alarm_instances (
    _id INTEGER PRIMARY KEY, year INTEGER NOT NULL, month INTEGER NOT NULL,
    day INTEGER NOT NULL, hour INTEGER NOT NULL, minutes INTEGER NOT NULL,
    vibrate INTEGER NOT NULL, label TEXT NOT NULL, ringtone TEXT,
    alarm_state INTEGER NOT NULL,
    alarm_id INTEGER REFERENCES alarm_templates(_id) ON UPDATE CASCADE ON DELETE CASCADE
);
INSERT INTO alarm_templates (_id, hour, minutes, daysofweek, enabled, vibrate, label, ringtone)
SELECT _id, hour, minutes, daysofweek, enabled, vibrate, coalesce(message, ''),
       CASE alert WHEN 'silent' THEN '' WHEN '' THEN NULL ELSE alert END FROM alarms;
PRAGMA user_version=7;
COMMIT;"
fi
echo "LQ_LEGACY $1 prepared"

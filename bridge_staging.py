"""Remove only the current wizard-owned installation tree after health verification."""
import json,re,shlex
from core import require,save

def cleanup_stage(device,stage,active_sha,folder):
    require(bool(re.fullmatch(r'/data/opt/(?:wizard-app-[0-9a-f]{32}|quasar-bridge/act-upgrade-[0-9a-f]{32})',stage)),'Неверный каталог установки Bridge.')
    require(bool(re.fullmatch(r'[0-9a-f]{64}',active_sha)),'Неизвестная контрольная сумма Bridge.')
    require(json.loads(device.run('wget -q -T 6 -O - http://127.0.0.1:8443/healthz')).get('status')=='ok','Bridge не готов; установочные файлы оставлены.')
    require(device.run('sha256sum /data/opt/quasar-bridge/app/bin/quasar-bridge').decode().split()[0]==active_sha,'Bridge изменился; установочные файлы оставлены.')
    require(device.run('fw_printenv -n boot_to_recovery').strip()==b'0','Во время recovery очистка установки запрещена.')
    p=shlex.quote(stage);mapped=shlex.quote('/bkupgrade'+stage)
    script=f'''set -eu
if test ! -e {p}; then echo STAGE_ABSENT; exit 0; fi
test -d {p} && test ! -L {p}
resolved=$(readlink -f {p})
{{ test "$resolved" = {p} || test "$resolved" = {mapped}; }}
test ! -e {p}/bridge.previous
test -z "$(find {p} -type l -print)"
for proc in /proc/[0-9]*/exe /proc/[0-9]*/fd/[0-9]* /proc/[0-9]*/cwd; do
 target=$(readlink "$proc" 2>/dev/null || true)
 case "$target" in "$resolved"|"$resolved"/*) exit 1;; esac
done
if grep -F -l -e {p} -e {mapped} /etc/init.d/* >/dev/null 2>&1; then exit 1; fi
test "$(sha256sum /data/opt/quasar-bridge/app/bin/quasar-bridge | cut -d ' ' -f1)" = {active_sha}
test "$(fw_printenv -n boot_to_recovery)" = 0
rm -rf -- {p}
test ! -e {p}
echo STAGE_REMOVED
'''
    result=device.run(script,timeout=60)
    require(b'STAGE_REMOVED' in result or b'STAGE_ABSENT' in result,'Очистка установочного каталога Bridge не подтверждена.')
    record={'stage':stage,'removed':b'STAGE_REMOVED' in result,'already_absent':b'STAGE_ABSENT' in result,'active_sha256':active_sha}
    save(folder/'staging-cleanup.json',record);return record

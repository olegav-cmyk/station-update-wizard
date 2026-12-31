"""Remove only the current wizard-owned installation tree after health verification."""
import json,re,shlex
from core import require,save
from core import WizardError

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

def cleanup_installers(app,host,device,active_sha,folder):
    """Sweep known earlier installer copies too; archive verified files on the PC."""
    from cleanup import preview,clean
    require(json.loads(device.run('wget -q -T 6 -O - http://127.0.0.1:8443/healthz')).get('status')=='ok','Bridge не готов; автоматическая очистка установщиков отложена.')
    require(device.run('sha256sum /data/opt/quasar-bridge/app/bin/quasar-bridge').decode().split()[0]==active_sha,'Bridge изменился; автоматическая очистка установщиков отложена.')
    reports=[];categories={'Неиспользуемая копия программы','Установочный архив Bridge','Файлы распакованного установщика Bridge'}
    try:
        for _ in range(10):
            info={**device.identity(),'host':host};plan=preview(device,info,list(app.coordinator.jobs.values()))
            selected=[f['path'] for f in plan['files'] if f['category'] in categories]
            if not selected:save(folder/'installer-sweep.json',{'complete':True,'batches':reports});return reports
            app.event('application',{'host':host,'message':'Bridge проверен. Сохранение на ПК и удаление прежних установочных остатков…'})
            report=clean(app,host,plan['id'],selected);reports.append(report)
            save(folder/'installer-sweep.json',{'complete':False,'batches':reports})
            require(report.get('removed',0)>0,'Остались занятые установочные файлы.')
        raise WizardError('Слишком много установочных остатков; очистка требует повторной проверки.')
    except Exception as error:
        # The verified Bridge stays installed; the failed sweep is a warning the user can retry.
        reason=str(error).strip().rstrip('.') or type(error).__name__
        try:save(folder/'installer-sweep.json',{'complete':False,'batches':reports,'reason':reason})
        except Exception:pass
        warning='Bridge установлен и проверен, но автоматическая очистка установочных остатков не завершена: '+reason+'. Непроверенные файлы оставлены; резервные копии находятся на ПК.'
        previous=getattr(app,'warning','')
        app.warning=((previous+' ') if isinstance(previous,str) and previous else '')+warning
        app.event('application',{'host':host,'message':warning})
        return reports

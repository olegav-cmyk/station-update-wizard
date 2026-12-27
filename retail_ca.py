"""Factory-only CA change for Plum/Bergamot; never format or write block images."""
import contextlib,hashlib,re,ssl,uuid
from pathlib import Path
from core import require,save,WizardError
from model_adapters import marker_paths

AAA_FINGERPRINT='d7a7a0fb5d7e2731d771e9484ebcdef71d5f0c3e0a2948782bc83ee0ea699ef4'
from paths import PACKAGE
AAA_PATH=PACKAGE/'vendor/root/aaa-certificate-services.pem'

def certificates(data):
 blocks=re.findall(br'-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----',data,re.S)
 require(blocks,'CA-файл не содержит сертификатов.')
 try:return [ssl.PEM_cert_to_DER_cert(b.decode('ascii')) for b in blocks]
 except (ValueError,UnicodeError):raise WizardError('Повреждён CA-файл; запись запрещена.') from None

def append_aaa(original,aaa):
 old=certificates(original);root=certificates(aaa)
 require(len(root)==1 and hashlib.sha256(root[0]).hexdigest()==AAA_FINGERPRINT,'Отпечаток AAA не совпал с закреплённым источником.')
 if root[0] in old:return original
 patched=original+(b'' if original.endswith(b'\n') else b'\n')+aaa
 require(certificates(patched)==old+root,'Новый CA должен содержать все исходные сертификаты и только один добавленный AAA.')
 return patched

def system_mtd(raw):
 matches=re.findall(r'^mtd(\d+):\s+[0-9a-fA-F]+\s+[0-9a-fA-F]+\s+"system"\s*$',raw,re.M)
 require(matches==['3'],'Разметка отличается от документированной: нужен единственный system=mtd3. Номер не подставляется наугад.')
 return 3

@contextlib.contextmanager
def mounted(a):
 system_mtd(a.shell('cat /proc/mtd').decode());point='/mnt/wizard-retail-'+uuid.uuid4().hex
 def devices():
  text=a.shell('for p in /sys/class/ubi/ubi[0-9]*; do case "$p" in *_*) continue;; esac; if test -f "$p/mtd_num"; then echo "${p##*/}:$(cat "$p/mtd_num")"; fi; done').decode()
  return re.findall(r'^ubi(\d+):3$',text,re.M)
 indices=devices();attached=False;mounted_ok=False
 try:
  if not indices:
   require(b'ATTACHED' in a.shell('set -eu; ubiattach /dev/ubi_ctrl -m 3; echo ATTACHED'),'UBI system не подключился.')
   attached=True;indices=devices()
  require(len(indices)==1,'Неоднозначный UBI для system; запись запрещена.');index=indices[0]
  volumes=a.shell('for p in /sys/class/ubi/ubi'+index+'_*/name; do if test -f "$p"; then cat "$p"; fi; done').decode().splitlines()
  require(volumes.count('rootfs')==1,'Не найден единственный UBI rootfs.')
  require(b'MOUNTED_RO' in a.shell('set -eu; mkdir '+point+'; mount -t ubifs -o ro ubi'+index+':rootfs '+point+'; echo MOUNTED_RO'),'Не подтверждено подключение retail только для чтения.');mounted_ok=True
  # Select the physical target, never a link that escapes into factory rootfs.
  path=a.shell('for p in '+point+'/system/vendor/quasar/certs/ca-certificates.crt '+point+'/system/vendor/quasar/ca-certificates.crt; do if test -f "$p"; then readlink -f "$p"; break; fi; done').decode().strip()
  require(path in [point+'/system/vendor/quasar/certs/ca-certificates.crt',point+'/system/vendor/quasar/ca-certificates.crt'],'CA отсутствует или ссылка выходит из retail.')
  yield point,path
 finally:
  if mounted_ok:
   require(b'UNMOUNTED' in a.shell('set -eu; sync; mount -o remount,ro '+point+'; umount '+point+'; rmdir '+point+'; echo UNMOUNTED'),'Размонтирование retail не подтверждено. Не перезагружайте станцию.')
  if attached:
   # Detach only our own attachment, after every mount has been removed.
   require(b'DETACHED' in a.shell('set -eu; ubidetach /dev/ubi_ctrl -m 3; echo DETACHED'),'Не подтверждено отключение созданного UBI attachment.')

def prepare(manager,host):
 p=manager.target(host,True);facts=manager.probe(host);require(facts['ca_ready'],'Нужен Root ADB именно factory выбранной Лайт 2 или Мини 3.')
 a=manager.adb(host);folder=manager.app.private/'retail-ca-backups'/uuid.uuid4().hex;folder.mkdir(parents=True)
 with mounted(a) as (point,path):
  original=a.shell('cat '+path);remote_sha=a.shell('sha256sum '+path).decode().split()[0]
  require(hashlib.sha256(original).hexdigest()==remote_sha,'Исходный CA прочитан с изменением байтов. Запись запрещена.')
  version=a.shell('cat '+point+'/system/vendor/quasar/version_full').decode().strip();require(re.fullmatch(r'[0-9][A-Za-z0-9_.-]{4,159}',version),'Не прочитана версия retail.')
  options=a.shell('for p in '+point+'/system/vendor/quasar/adb_options.inc '+point+'/system/vendor/quasar/activate_adb.sh; do if test -f "$p"; then cat "$p"; fi; done').decode()
  markers=marker_paths(options);require(markers,'Не определены маркеры обычной прошивки.')
  target=path[len(point):]
 patched=append_aaa(original,AAA_PATH.read_bytes());(folder/'ca.original.pem').write_bytes(original);(folder/'ca.patched.pem').write_bytes(patched)
 plan={'id':folder.name,'probe_id':facts['probe_id'],'retail_version':version,'target':target,'original_sha256':hashlib.sha256(original).hexdigest(),'patched_sha256':hashlib.sha256(patched).hexdigest(),'certificates_before':len(certificates(original)),'certificates_after':len(certificates(patched)),'markers':markers,'applied':False}
 save(folder/'plan.PRIVATE.json',{'facts':facts,**plan});manager.set(host,ca_folder=str(folder),ca_plan=plan,phase='ca_prepared',message='CA сохранён на ПК. Показаны версия retail и SHA-256. Изменение выполняется только после отдельного подтверждения.');return plan

def apply(manager,host,confirmation,ack,restore=False):
 p=manager.target(host,True);s=manager.sessions.get(host,{});plan=s.get('ca_plan',{})
 require(ack is True and confirmation==plan.get('id'),'Подтвердите подготовленный план CA.')
 facts=manager.probe(host);require(facts['ca_ready'] and facts['probe_id']==plan['probe_id'],'Factory/загрузка изменились. Подготовьте план заново.')
 folder=Path(s['ca_folder']);require(folder.resolve().parent==(manager.app.private/'retail-ca-backups').resolve(),'Неверный каталог собственной копии CA.')
 data=(folder/('ca.original.pem' if restore else 'ca.patched.pem')).read_bytes();expected=plan['patched_sha256'] if restore else plan['original_sha256'];digest=hashlib.sha256(data).hexdigest()
 require(digest==(plan['original_sha256'] if restore else plan['patched_sha256']),'Копия CA на ПК изменилась.')
 a=manager.adb(host);stage='/data/local/tmp/wizard-ca-'+plan['id'];a.shell('umask 077; mkdir -p /data/local/tmp');a.put(folder/('ca.original.pem' if restore else 'ca.patched.pem'),stage)
 with mounted(a) as (point,path):
  require(path==point+plan['target'] and a.shell('cat '+point+'/system/vendor/quasar/version_full').decode().strip()==plan['retail_version'],'Изменились retail-путь или версия.')
  require(a.shell('sha256sum '+path).decode().split()[0]==expected,'CA уже отличается от ожидаемого. Чужие изменения не перезаписываются.')
  command='set -eu; mount -o remount,rw '+point+'; cp '+stage+' '+path+'.wizard-new; chmod 644 '+path+'.wizard-new; chown 0:0 '+path+'.wizard-new; test "$(sha256sum '+path+'.wizard-new | cut -d " " -f 1)" = '+digest+'; mv '+path+'.wizard-new '+path+'; sync; echo CA_WRITTEN'
  require(b'CA_WRITTEN' in a.shell(command),'Изменение CA требует проверки. Не перезагружайте станцию.')
  require(a.shell('sha256sum '+path).decode().split()[0]==digest,'Записанный CA не совпал с проверенной копией.')
 plan.update(applied=not restore);manager.set(host,ca_plan=plan,phase='ca_restored' if restore else 'ca_applied',message='Исходный CA восстановлен.' if restore else 'CA проверен после записи. Теперь отдельно подтвердите обычную загрузку; SSH в factory RAM не устанавливается.')

def boot_retail(manager,host,confirmation,ack):
 p=manager.target(host,True);s=manager.sessions.get(host,{});plan=s.get('ca_plan',{})
 require(ack is True and confirmation==plan.get('id') and plan.get('applied'),'Сначала примените и подтвердите свой план CA.')
 facts=manager.probe(host);require(facts['ca_ready'] and facts['probe_id']==plan['probe_id'],'Состояние factory изменилось.')
 a=manager.adb(host)
 with mounted(a) as (point,path):require(a.shell('sha256sum '+path).decode().split()[0]==plan['patched_sha256'],'CA перед обычной загрузкой не совпал.')
 wifi=a.shell('if test -f /data/wpa_supplicant.conf; then cat /data/wpa_supplicant.conf; fi')
 require(re.search(br'network\s*=\s*{',wifi) and re.search(br'\bssid\s*=',wifi),'В /data нет сохранённой сети Wi-Fi. Завершите настройку приложением, затем повторите проверку.')
 require(re.search(br'(?m)^update_config=[01]$',wifi),'Неизвестный формат Wi-Fi: нужен update_config=0 или 1. Настройте Wi-Fi приложением.')
 folder=Path(s['ca_folder']);(folder/'wpa_supplicant.original.PRIVATE').write_bytes(wifi)
 require(a.shell('readlink -f /data').strip() in [b'/data',b'/bkupgrade/data'],'Неизвестный путь постоянных данных.')
 upgrade=a.shell('fw_printenv -n upgrade_step').decode().strip();recovery=a.shell('fw_printenv -n boot_to_recovery').decode().strip()
 require(upgrade in ['1','2'] and recovery in ['0','1'],'Неизвестные переменные загрузки; значения не угадываются.')
 save(folder/'boot-env.PRIVATE.json',{'upgrade_step':upgrade,'boot_to_recovery':recovery})
 markers='\n'.join('mkdir -p '+m.rsplit('/',1)[0]+'; test -e '+m+' || touch '+m for m in plan['markers'])
 script='set -eu\n'+markers+'\nsed -i "s/^update_config=1$/update_config=0/" /data/wpa_supplicant.conf\nchmod 600 /data/wpa_supplicant.conf\nfw_setenv upgrade_step 1\nfw_setenv boot_to_recovery 0\ntest "$(fw_printenv -n upgrade_step)" = 1\ntest "$(fw_printenv -n boot_to_recovery)" = 0\nsync\necho RETAIL_READY\n'
 (folder/'boot-retail.sh').write_text(script,encoding='utf-8',newline='\n');remote='/data/local/tmp/wizard-retail-'+plan['id']+'.sh';a.put(folder/'boot-retail.sh',remote)
 require(b'RETAIL_READY' in a.shell('sh '+remote),'Обычная загрузка не подготовлена. Сохранены исходные переменные; перезагрузка не выполнялась.')
 manager.set(host,phase='retail_booting',message='Подготовлена обычная загрузка с сохранённым Wi-Fi. После перезагрузки проверьте Root ADB и только затем закрепляйте SSH. Сервер ADB пока не останавливать.')
 a.shell('sync; reboot',timeout=15)

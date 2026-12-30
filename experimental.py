"""Explicit tester operations for non-stable models; rollback images are opt-in with per-model warnings."""
import base64,hashlib,json,os,re,threading,time,urllib.request,urllib.error,uuid,zlib
from pathlib import Path
import paramiko
from Crypto.PublicKey import RSA
from Crypto.Util.asn1 import DerInteger,DerSequence
from core import ADB,Device,Q,WizardError,require,save,sha,disable_launch
from model_adapters import MODELS,catalog,collect,ota_disabled,summarize
from root_diagnostics import download_asset,network_failure
from paths import PACKAGE

def rsa_public_pem(key):
 body=DerSequence([DerInteger(key.n),DerInteger(key.e)]).encode();encoded=base64.b64encode(body).decode();lines='\n'.join(encoded[i:i+64] for i in range(0,len(encoded),64))
 return ('-----BEGIN RSA PUBLIC KEY-----\n'+lines+'\n-----END RSA PUBLIC KEY-----\n').encode()

def probe_snapshot(raw):
 return {k:(v.decode('utf-8','replace') if isinstance(v,bytes) else v) for k,v in raw.items()}

class ExperimentalModels:
 def __init__(self,app):
  self.app=app;self.path=app.private/'experimental-models.PRIVATE.json';self.sessions=json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {};self.watchers={};self.watchers_lock=threading.Lock()
 def public(self):
  from rooting import CATALOG
  return {'models':catalog(),'rollback':CATALOG.get('rollback',{}),'sessions':{host:{k:v for k,v in s.items() if k in ['facts','message','phase','ca_plan','manual_dns']} for host,s in self.sessions.items()}}
 def set(self,host,**values):
  self.sessions.setdefault(host,{}).update(values);save(self.path,self.sessions)
  if values.get('message'):self.app.event('experimental',{'host':host,'message':values['message']})
 def target(self,host,consent=False):
  p=self.app.coordinator.profiles.get(host,{})
  require(p.get('experimental_adapter') in MODELS,'Сначала сохраните экспериментальную модель в настройках станции.')
  require(re.fullmatch(r'[A-Za-z0-9_-]{4,80}',p.get('device_id','')),'Укажите настоящий идентификатор станции.')
  if consent:require(p.get('experimental_consent') is True,'Подтвердите участие в испытании выбранной модели в настройках.')
  return p
 def adb(self,host):
  a=ADB(self.app.settings['adb'],host);a.diagnostics_path=self.app.private/'diagnostics'/('experimental-adb-'+uuid.uuid4().hex+'.PRIVATE.json')
  try:a.shell('id -u',timeout=8)
  except WizardError:a.call('connect',a.serial,timeout=12)
  return a
 def _initial_root_active(self,host):
  root=getattr(self.app,'rooting',None)
  if not root:return False
  sessions=getattr(root,'sessions',{})
  if isinstance(sessions,dict) and sessions.get(host,{}).get('phase')=='stopped':return False
  public=getattr(root,'public',None)
  if not callable(public):return False
  try:observed=public()
  except Exception:return False
  return isinstance(observed,dict) and bool(observed.get(host,{}).get('listening'))
 def _adb_root_uid(self,host):
  try:exe=self.app.settings.get('adb')
  except Exception:return False
  if not isinstance(exe,str) or not exe:return False
  try:
   a=ADB(exe,host)
   try:uid=a.shell('id -u',timeout=6).strip()
   except WizardError:a.call('connect',a.serial,timeout=8);uid=a.shell('id -u',timeout=6).strip()
   return uid==b'0'
  except Exception:return False
 def _wait_for_adb(self,host,interval=2):
  while True:
   time.sleep(interval)
   if not self._initial_root_active(host):return
   session=self.sessions.get(host,{})
   if session.get('phase')=='probed' and session.get('facts',{}).get('probe_id'):return
   if not self._adb_root_uid(host):continue
   try:self.probe(host)
   except Exception:
    if self.sessions.get(host,{}).get('phase')=='probe_rejected':return
   else:return
 def watch_adb(self,host):
  if not self._initial_root_active(host):return
  with self.watchers_lock:
   thread=self.watchers.get(host)
   if thread and thread.is_alive():return
   thread=threading.Thread(target=self._wait_for_adb,args=(host,),daemon=True,name='initial-root-adb-'+host);self.watchers[host]=thread;thread.start()
 def probe(self,host):
  p=self.target(host);self.set(host,message='Чтение UID, модели, версии, разметки и маркеров. Ничего не записывается на станцию.')
  try:a=self.adb(host);raw=collect(a.shell)
  except WizardError as error:
   model=MODELS[p['experimental_adapter']]
   hint='Сначала в шаге 1 нажмите «Подготовить ADB без прошивки», настройте DNS и подключите колонку через приложение.' if model['route'] in ['dns','dns-usb','ca','android-dns'] else 'Сначала выполните отдельный начальный ADB-маршрут этой модели по инструкции в карточке.'
   message='ADB пока не подтверждён. '+hint+' Предварительно открывать порт 5555 для подготовки сервера не нужно.'
   self.set(host,phase='waiting_adb',message=message);self.watch_adb(host);raise WizardError(message) from error
  if p['experimental_adapter']=='max':
   uid=raw.get('uid','');android=raw.get('android','')
   require(uid in ['0','2000'] and android in ['yandexstation_2','yandexstation_2_zigbee'],'ADB не подтвердил Android-платформу Станции Макс.')
   facts={'adapter':'max','android':True,'android_device':android,'uid':uid,'root':uid=='0','ssh_ready':False,'ca_ready':False,'voice':True,'firmware':raw.get('firmware',''),'architecture':raw.get('architecture',''),'reasons':['Android-маршрут: мастер не выполняет постоянный Root/SSH/Bridge для Макса'+(', доступен только shell ADB uid 2000.' if uid!='0' else '; ADB уже с UID 0, но установка программ не выполняется.')]}
   facts['probe_id']=hashlib.sha256(repr(sorted(facts.items())).encode()).hexdigest()
   self.set(host,facts=facts,phase='probed',message='ADB Android подтверждён (uid '+uid+'). Это shell, не Root; дальнейший Root делается отдельным kernel-эксплойтом под точную сборку.')
   folder=self.app.private/'experimental-probes';folder.mkdir(exist_ok=True);save(folder/(facts['probe_id']+'.PRIVATE.json'),probe_snapshot(raw));return facts
  if p['experimental_adapter']=='station1':
   from android_root import probe as station1_probe
   try:facts=station1_probe(self,host,a)
   except WizardError as error:
    self.set(host,phase='probe_rejected',message=str(error),facts={'adapter':'station1','ssh_ready':False,'ca_ready':False,'reasons':[str(error)]});raise
   if self.sessions.get(host,{}).get('backup_path') and Path(self.sessions[host]['backup_path']).is_file():facts['restore_available']=True
   message='Root boot Станции 1 уже активен.' if facts['root_ready'] else ('Исходный boot совпадает с проверенным; можно записать root boot.' if facts['stock_boot'] else 'Текущий boot не совпадает с точным исходным образом: автоматическая запись запрещена.')
   self.set(host,facts=facts,phase='probed',message=message)
   folder=self.app.private/'experimental-probes';folder.mkdir(exist_ok=True);save(folder/(facts['probe_id']+'.PRIVATE.json'),facts);return facts
  try:facts=summarize(raw,p['experimental_adapter'],p['device_id'])
  except WizardError as error:
   self.set(host,phase='probe_rejected',message=str(error),facts={'adapter':p['experimental_adapter'],'firmware':raw.get('firmware','')[:160],'architecture':raw.get('architecture','')[:30],'root':raw.get('uid')=='0','android':bool(raw.get('android')),'ssh_ready':False,'ca_ready':False,'reasons':[str(error)],'compatible_tokens':[t for t in raw.get('compatible','').split('\x00') if re.fullmatch(r'(?:yandex|amlogic),[a-z0-9._-]{1,60}',t)]});raise
  message='Проверка модели завершена. '+('Доступен экспериментальный установщик SSH.' if facts['ssh_ready'] else ' '.join(facts['reasons']))
  if facts.get('ca_ready') and MODELS[p['experimental_adapter']]['route']=='ca':message='Root ADB подтверждён (factory). Подготовьте CA: чтение и копия на ПК; SSH в factory не устанавливается.'
  self.set(host,facts=facts,phase='probed',message=message)
  folder=self.app.private/'experimental-probes';folder.mkdir(exist_ok=True);save(folder/(facts['probe_id']+'.PRIVATE.json'),probe_snapshot(raw))
  return facts
 def confirmed(self,host,confirmation,ack):
  p=self.target(host,True);old=self.sessions.get(host,{}).get('facts',{})
  require(ack is True and confirmation==old.get('probe_id'),'Подтвердите изменение именно проверенной модели и версии.')
  fresh=self.probe(host);require(fresh['probe_id']==confirmation,'Состояние станции изменилось. Проверьте новые сведения и подтвердите заново.')
  return p,fresh
 def prepare_server(self,host,lan_ip,manual_dns=False,stop_ics=False):
  require(isinstance(stop_ics,bool),'Неверное подтверждение остановки ICS.')
  require(isinstance(manual_dns,bool),'Неверный способ настройки DNS.')
  from rooting import CATALOG,extract_checked
  from core import validate_host
  validate_host(host);p=self.target(host,True);model=MODELS[p['experimental_adapter']]
  lan_ip=validate_host(lan_ip.strip() if isinstance(lan_ip,str) else lan_ip,'этого ПК')
  require(model['route'] in ['dns','dns-usb','ca','android-dns'],'У этой модели отдельный внешний/Android-маршрут; локальный сервер мастера не запускается.')
  require(lan_ip!=host,'В поле адреса компьютера указан адрес колонки. Укажите отдельный LAN IPv4-адрес ПК.')
  require(lan_ip in [n.get('address') for n in self.app.networks],'Мастер не подтвердил этот адрес на сетевом интерфейсе ПК. Заполните настройки автоматически или укажите LAN IPv4 этого компьютера.')
  require(not any(s.get('listening') or s.get('streaming') for s in self.app.rooting.public().values()),'Сначала остановите другой локальный сервер настройки.')
  require(not any(s.get('status') in ['applying','configured','restore_required'] for s in self.app.router_dns.sessions.values()),'Сначала верните прежний DNS другой операции.')
  require(not any(s.get('ics',{}).get('restore_required') for s in self.app.rooting.public().values()),'Сначала восстановите ICS предыдущей операции.')
  folder=self.app.private/'root'/uuid.uuid4().hex;folder.mkdir(parents=True);kit=folder/'kit';archive=folder/'lite-kit.zip'
  self.set(host,message='Подготовка закреплённого сервера ADB. Выдача любых прошивок запрещена.')
  download_asset(CATALOG['lite_kit_url'],archive,5*1024*1024,'загрузка Root-kit')
  extract_checked(archive,kit);helper=folder/'lite-kit-oauth.py'
  download_asset(CATALOG['oauth_url'],helper,128*1024,'загрузка OAuth-посредника')
  require(sha(helper)==CATALOG['oauth_sha256'],'Изменилась закреплённая версия посредника.')
  s={'session_id':folder.name,'host':host,'station_ip':host,'device_id':p['device_id'],'platform':p['experimental_adapter'],'mode':'adb-only','version':'adb-only','lan_ip':lan_ip,'manual_dns':manual_dns,'directory':str(folder),'kit':str(kit),'phase':'prepared','approved_factory':'','message':'Только активация ADB; выдача прошивок запрещена.'}
  save(folder/'session.json',s);self.app.rooting.sessions[host]=s
  if not Path(self.app.settings['adb']).is_file():
   try:self.app.install_tools()
   except (urllib.error.URLError,TimeoutError) as error:raise network_failure(folder,error,'загрузка Android Platform Tools','https://dl.google.com/android/repository/platform-tools-latest-windows.zip') from error
  try:
   if stop_ics:self.app.rooting.start(host,stop_ics=True)
   else:self.app.rooting.start(host)
   if not manual_dns:self.app.router_dns.check(host);self.app.router_dns.apply(host)
  except (urllib.error.URLError,TimeoutError) as error:raise network_failure(folder,error,'подготовка роутера','http://'+self.app.settings.get('router',{}).get('address','')) from error
  self.set(host,manual_dns=manual_dns,phase='server_ready',message='Сервер ADB готов без выдачи прошивки. '+('Назначьте DNS '+lan_ip+' только этой станции.' if manual_dns else 'DNS выбранной станции настроен.')+' Настройте станцию через приложение по шагам в шаге 3. Мастер сам дождётся Root ADB и проверит модель.'+(' Для Android-маршрута это включит только сетевой ADB (uid 2000), не Root.' if model['route']=='android-dns' else ''))
  if model['route'] in ['dns','ca']:self.watch_adb(host)
 def prepare_rollback(self,host,lan_ip,manual_dns=False,stop_ics=False,ack=False):
  require(isinstance(stop_ics,bool),'Неверное подтверждение остановки ICS.')
  require(isinstance(manual_dns,bool),'Неверный способ настройки DNS.')
  from rooting import CATALOG,extract_checked,download_image
  from core import validate_host
  validate_host(host);p=self.target(host,True);key=p['experimental_adapter']
  rb=CATALOG.get('rollback',{}).get(key);model=MODELS.get(key,{})
  require(rb and rb.get('version'),'Для выбранной модели закреплённый образ отката не задан.')
  require(model.get('route') in ['dns','dns-usb','ca'],'Локальный сервер отката недоступен для этого маршрута модели.')
  warning=rb.get('warning') or 'Откат меняет прошивку колонки и может повредить её; проверенного восстановления нет.'
  require(ack is True,warning+' Подтвердите риск, чтобы продолжить.')
  if rb.get('requires_root'):require(self._adb_root_uid(host),'Откат этой модели разрешён только при уже доступном Root ADB (uid 0).')
  lan_ip=validate_host(lan_ip.strip() if isinstance(lan_ip,str) else lan_ip,'этого ПК')
  require(lan_ip!=host,'В поле адреса компьютера указан адрес колонки. Укажите отдельный LAN IPv4-адрес ПК.')
  require(lan_ip in [n.get('address') for n in self.app.networks],'Мастер не подтвердил этот адрес на сетевом интерфейсе ПК. Заполните настройки автоматически или укажите LAN IPv4 этого компьютера.')
  require(not any(s.get('listening') or s.get('streaming') for s in self.app.rooting.public().values()),'Сначала остановите другой локальный сервер настройки.')
  require(not any(s.get('status') in ['applying','configured','restore_required'] for s in self.app.router_dns.sessions.values()),'Сначала верните прежний DNS другой операции.')
  require(not any(s.get('ics',{}).get('restore_required') for s in self.app.rooting.public().values()),'Сначала восстановите ICS предыдущей операции.')
  folder=self.app.private/'root'/uuid.uuid4().hex;folder.mkdir(parents=True);kit=folder/'kit';archive=folder/'lite-kit.zip'
  title=rb.get('title') or ('Откат '+model.get('name',key)+' на '+rb['version'])
  self.set(host,message='Подготовка: '+title+'. '+warning)
  download_asset(CATALOG['lite_kit_url'],archive,5*1024*1024,'загрузка Root-kit')
  extract_checked(archive,kit);helper=folder/'lite-kit-oauth.py'
  download_asset(CATALOG['oauth_url'],helper,128*1024,'загрузка OAuth-посредника')
  require(sha(helper)==CATALOG['oauth_sha256'],'Изменилась закреплённая версия посредника.')
  fw=kit/'firmware'/key/(rb['version']+'.zip');fw.parent.mkdir(parents=True,exist_ok=True)
  download_image(fw,key,rb,host,self.app.event,verify=False)
  crc=0
  with fw.open('rb') as f:
   while chunk:=f.read(1024*1024):crc=zlib.crc32(chunk,crc)
  save(fw.parent/'manifest.json',{'platform':key,'version':rb['version'],'filename':fw.name,'size':rb['bytes'],'sha256':rb['sha256'],'crc32':crc&0xffffffff})
  run_dir=kit/'run';run_dir.mkdir(exist_ok=True);(run_dir/'downgrade').touch();(run_dir/'no_downgrade').unlink(missing_ok=True)
  s={'session_id':folder.name,'host':host,'station_ip':host,'device_id':p['device_id'],'platform':key,'mode':'rollback','version':rb['version'],'lan_ip':lan_ip,'manual_dns':manual_dns,'directory':str(folder),'kit':str(kit),'phase':'prepared','approved_factory':'','rollback_ack':True,'rollback_title':title,'rollback_warning':warning,'message':title+' подготовлен. Внимание: '+warning}
  save(folder/'session.json',s);self.app.rooting.sessions[host]=s
  if not Path(self.app.settings['adb']).is_file():
   try:self.app.install_tools()
   except (urllib.error.URLError,TimeoutError) as error:raise network_failure(folder,error,'загрузка Android Platform Tools','https://dl.google.com/android/repository/platform-tools-latest-windows.zip') from error
  try:
   if stop_ics:self.app.rooting.start(host,stop_ics=True)
   else:self.app.rooting.start(host)
   if not manual_dns:self.app.router_dns.check(host);self.app.router_dns.apply(host)
  except (urllib.error.URLError,TimeoutError) as error:raise network_failure(folder,error,'подготовка роутера','http://'+self.app.settings.get('router',{}).get('address','')) from error
  self.set(host,manual_dns=manual_dns,phase='rollback_ready',message='Сервер запущен: '+title+'. ВНИМАНИЕ: '+warning+' Сбросьте '+model.get('name',key)+' в factory и подключите её через приложение; мастер сам дождётся Root ADB и проверит модель.'+(' Назначьте DNS '+lan_ip+' только этой станции.' if manual_dns else ' DNS выбранной станции настроен.'))
  self.watch_adb(host)
 def install_ssh(self,host,confirmation,ack):
  from rooting import ASSETS,CATALOG
  p,facts=self.confirmed(host,confirmation,ack);require(facts['ssh_ready'],' '.join(facts['reasons']))
  orion=facts['adapter']=='orion';a=self.adb(host);folder=self.app.private/'experimental-backups'/uuid.uuid4().hex;folder.mkdir(parents=True);stage='/data/opt/wizard-experimental-'+folder.name
  ssh_init_asset='orion/S99zdropbear' if orion else 'S99zdropbear.fixed'
  paths={'launch':Q+'/launch.json','ota-key':Q+'/ota_script.pub','ota-script':Q+'/device_ota_update.sh','ssh-init':'/etc/init.d/S99zdropbear','authorized':'/data/dropbear-pkg/.ssh/authorized_keys' if orion else '/root/.ssh/authorized_keys'}
  originals={}
  for name,path in paths.items():
   data=a.shell('if test -f '+path+'; then cat '+path+'; fi');originals[name]=data;(folder/(name+'.original.PRIVATE')).write_bytes(data)
  require(originals['launch'] and originals['ota-key'] and originals['ota-script'],'Не подтверждён штатный механизм OTA. Изменения не выполнялись.')
  require(not originals['ssh-init'] or hashlib.sha256(originals['ssh-init']).hexdigest()==sha(ASSETS/ssh_init_asset),'Обнаружен другой SSH-hook. Используйте существующий SSH или разберите автозапуск вручную.')
  require(b'apply_packed_ota' in originals['ota-script'] or b'swupdate' in originals['ota-script'] or b'yandex-apply-ota' in originals['ota-script'] or ota_disabled(originals['ota-script']),'Неизвестный OTA-applier. SSH/OTA не изменялись.')
  launch=disable_launch(originals['launch']);blocked=rsa_public_pem(RSA.generate(2048))
  config=self.app.configuration.data['default_ssh'];key=Path(os.path.expandvars(os.path.expanduser(config.get('key') or str(self.app.private/'station-client-key'))))
  if not key.is_file():
   key=self.app.private/'station-client-key';paramiko.RSAKey.generate(3072).write_private_key_file(str(key));config['key']=str(key)
  public=paramiko.PKey.from_path(key);line=public.get_name()+' '+public.get_base64()
  existing=originals['authorized'].decode();authorized=existing.rstrip()+'\n' if existing else ''
  if not any(x.split()[:2]==line.split() for x in existing.splitlines()):authorized+=line+' station-wizard\n'
  require(sha(ASSETS/ssh_init_asset)==CATALOG['assets_sha256'][ssh_init_asset],'Изменился комплект SSH-hook.')
  payload={'authorized_keys':authorized.encode(),'launch.json':launch,'ota_script.pub':blocked,'device_ota_update.sh':b'#!/bin/sh\nexit 1\n','S99zdropbear':(ASSETS/ssh_init_asset).read_bytes()}
  if orion:
   raw_passwd=a.shell('cat /etc/passwd').decode(errors='replace').splitlines();found=False;lines=[]
   for row in raw_passwd:
    parts=row.split(':')
    if len(parts)>=7 and parts[0]=='root':parts[5]='/data/dropbear-pkg';found=True
    lines.append(':'.join(parts))
   require(found,'В /etc/passwd не найден root. Установка отменена.')
   payload['passwd']=('\n'.join(lines)+'\n').encode()
   for rel in ['dropbear','dropbearkey','ld-musl-aarch64.so.1','libutmps.so.0.1','libskarnet.so.2.15','libz.so.1']:
    require(sha(ASSETS/'orion'/rel)==CATALOG['assets_sha256']['orion/'+rel],'Изменился комплект Orion SSH: '+rel);payload[rel]=(ASSETS/'orion'/rel).read_bytes()
  else:
   for name in ['dropbear','dropbearkey']:
    require(sha(ASSETS/name)==CATALOG['assets_sha256'][name],'Изменился комплект SSH.');payload[name]=(ASSETS/name).read_bytes()
  save(folder/'manifest.PRIVATE.json',{'facts':facts,'stage':stage,'original_sha256':{n:hashlib.sha256(v).hexdigest() for n,v in originals.items()},'payload_sha256':{n:hashlib.sha256(v).hexdigest() for n,v in payload.items()}})
  for name in ['dropbear','dropbearkey']:
   dest=('/data/dropbear-pkg/bin/' if orion else '/data/opt/bin/')+name;current=a.shell('if test -f '+dest+'; then sha256sum '+dest+'; fi').decode().split()
   require(not current or current[0]==hashlib.sha256(payload[name]).hexdigest(),'Установлен другой '+name+'. Автоматическая замена запрещена.')
  a.shell('umask 077; mkdir -p '+stage)
  for name,data in payload.items():(folder/name).write_bytes(data);a.put(folder/name,stage+'/'+name)
  if orion:
   abi='set -eu; chmod 755 '+stage+'/dropbear '+stage+'/dropbearkey '+stage+'/ld-musl-aarch64.so.1; ln -sf ld-musl-aarch64.so.1 '+stage+'/libc.musl-aarch64.so.1; '+stage+'/ld-musl-aarch64.so.1 --library-path '+stage+' '+stage+'/dropbearkey -t ed25519 -f '+stage+'/abi-test.key >/dev/null 2>&1; '+stage+'/ld-musl-aarch64.so.1 --library-path '+stage+' '+stage+'/dropbear -h 2>&1 | grep -F Dropbear >/dev/null; echo ABI_OK'
  else:
   abi='set -eu; chmod 755 '+stage+'/dropbear '+stage+'/dropbearkey; '+stage+'/dropbearkey -t ed25519 -f '+stage+'/abi-test.key >/dev/null 2>&1; '+stage+'/dropbear -h 2>&1 | grep -F Dropbear >/dev/null; echo ABI_OK'
  require(b'ABI_OK' in a.shell(abi),'Комплектный Dropbear не запускается с этим ABI. Система не менялась.')
  guards='\n'.join('test "$(sha256sum '+path+' | cut -d " " -f 1)" = '+hashlib.sha256(originals[name]).hexdigest() for name,path in paths.items() if originals[name])
  marker_commands='\n'.join('test -e '+m+' || touch '+m+'; chattr +i '+m for m in facts['markers'])
  if orion:
   script=f'''set -eu
test "$(id -u)" = 0
test "$(cat /proc/sys/kernel/random/boot_id)" = {facts['boot_id']}
test "$(cat {Q}/version_full)" = {facts['firmware']}
{guards}
trap 'sync; mount -o remount,ro / || true' EXIT
mkdir -p /data/quasar /data/dropbear-pkg/bin /data/dropbear-pkg/lib /data/dropbear-pkg/etc /data/dropbear-pkg/.ssh
chmod 700 /data/dropbear-pkg/.ssh
{marker_commands}
cp {stage}/dropbear /data/dropbear-pkg/bin/dropbear; chmod 755 /data/dropbear-pkg/bin/dropbear
cp {stage}/dropbearkey /data/dropbear-pkg/bin/dropbearkey; chmod 755 /data/dropbear-pkg/bin/dropbearkey
cp {stage}/ld-musl-aarch64.so.1 /data/dropbear-pkg/lib/ld-musl-aarch64.so.1; chmod 755 /data/dropbear-pkg/lib/ld-musl-aarch64.so.1
ln -sf ld-musl-aarch64.so.1 /data/dropbear-pkg/lib/libc.musl-aarch64.so.1
for lib in libutmps.so.0.1 libskarnet.so.2.15 libz.so.1; do cp {stage}/$lib /data/dropbear-pkg/lib/$lib; chmod 755 /data/dropbear-pkg/lib/$lib; done
cp {stage}/passwd /data/dropbear-pkg/etc/passwd; chmod 644 /data/dropbear-pkg/etc/passwd
cp {stage}/authorized_keys /data/dropbear-pkg/.ssh/authorized_keys; chmod 600 /data/dropbear-pkg/.ssh/authorized_keys
if test ! -s /data/dropbear-pkg/etc/hk_ed25519; then /data/dropbear-pkg/lib/ld-musl-aarch64.so.1 --library-path /data/dropbear-pkg/lib /data/dropbear-pkg/bin/dropbearkey -t ed25519 -f /data/dropbear-pkg/etc/hk_ed25519; fi
mount -o remount,rw /
cp {stage}/S99zdropbear /etc/init.d/S99zdropbear; chmod 755 /etc/init.d/S99zdropbear
cp {stage}/launch.json {Q}/launch.json
cp {stage}/ota_script.pub {Q}/ota_script.pub
cp {stage}/device_ota_update.sh {Q}/device_ota_update.sh; chmod 755 {Q}/device_ota_update.sh
sync; mount -o remount,ro / || true
/etc/init.d/S99zdropbear start
echo EXPERIMENTAL_SSH_WRITTEN
'''
  else:
   script=f'''set -eu
test "$(id -u)" = 0
test "$(cat /proc/sys/kernel/random/boot_id)" = {facts['boot_id']}
test "$(cat {Q}/version_full)" = {facts['firmware']}
{guards}
trap 'sync; mount -o remount,ro / || true' EXIT
mkdir -p /data/quasar /data/opt/bin /data/opt/etc/dropbear
{marker_commands}
for f in dropbear dropbearkey; do
 if test ! -f /data/opt/bin/$f; then cp {stage}/$f /data/opt/bin/$f; chmod 755 /data/opt/bin/$f; fi
done
if test ! -s /data/opt/etc/dropbear/hk_ed25519; then /data/opt/bin/dropbearkey -t ed25519 -f /data/opt/etc/dropbear/hk_ed25519; fi
mount -o remount,rw /
mkdir -p /root/.ssh; chmod 700 /root/.ssh
cp {stage}/authorized_keys /root/.ssh/authorized_keys; chmod 600 /root/.ssh/authorized_keys
cp {stage}/S99zdropbear /etc/init.d/S99zdropbear; chmod 755 /etc/init.d/S99zdropbear
cp {stage}/launch.json {Q}/launch.json
cp {stage}/ota_script.pub {Q}/ota_script.pub
cp {stage}/device_ota_update.sh {Q}/device_ota_update.sh; chmod 755 {Q}/device_ota_update.sh
sync; mount -o remount,ro / || true
/etc/init.d/S99zdropbear start
echo EXPERIMENTAL_SSH_WRITTEN
'''
  (folder/'setup.sh').write_text(script,encoding='utf-8',newline='\n');a.put(folder/'setup.sh',stage+'/setup.sh')
  self.set(host,phase='writing',message='Закрепление SSH и блокировка OTA. Оригиналы и SHA-256 сохранены на ПК.')
  require(b'EXPERIMENTAL_SSH_WRITTEN' in a.shell('sh '+stage+'/setup.sh',timeout=90),'Изменения требуют проверки; сохранены оригиналы на ПК.')
  if orion:output=a.shell('/data/dropbear-pkg/lib/ld-musl-aarch64.so.1 --library-path /data/dropbear-pkg/lib /data/dropbear-pkg/bin/dropbearkey -y -f /data/dropbear-pkg/etc/hk_ed25519').decode()
  else:output=a.shell('/data/opt/bin/dropbearkey -y -f /data/opt/etc/dropbear/hk_ed25519').decode()
  host_line=next((x for x in output.splitlines() if x.startswith('ssh-ed25519 ')),'');require(host_line,'Не получен host key через проверенный Root ADB.')
  alias='station-'+facts['device_id'];known=self.app.private/'station-known_hosts';keys=paramiko.HostKeys(str(known)) if known.is_file() else paramiko.HostKeys();hostkey=paramiko.Ed25519Key(data=base64.b64decode(host_line.split()[1]))
  require(not keys.lookup(alias) or keys.lookup(alias).get('ssh-ed25519')==hostkey,'SSH host key изменился. Старая привязка сохранена; проверьте сброс и ключ отдельно.')
  keys.add(alias,'ssh-ed25519',hostkey);keys.save(str(known));p.update(key=str(key),known_hosts=str(known),alias=alias,port=2222,username='root');self.app.coordinator.profile(p)
  with Device(p) as d:require(d.run('id -u').strip()==b'0','Новый SSH не подтвердил Root.')
  self.set(host,phase='rebooting',expected_boot_id=facts['boot_id'],expected_ota_key=hashlib.sha256(blocked).hexdigest(),message='SSH подключён по ключу. Контрольная перезагрузка; питание не отключать.')
  a.shell('sync; reboot',timeout=15);self.verify_boot(host,wait=True)
 def disable_ota(self,host,confirmation,ack):
  p,facts=self.confirmed(host,confirmation,ack);require(facts.get('ota_ready'),'Нужен подтверждённый Root с постоянным корнем ext4/ubifs в RO.')
  a=self.adb(host);folder=self.app.private/'experimental-backups'/uuid.uuid4().hex;folder.mkdir(parents=True);stage='/data/opt/wizard-ota-'+folder.name
  paths={'launch':Q+'/launch.json','ota-key':Q+'/ota_script.pub','ota-script':Q+'/device_ota_update.sh'};originals={}
  for name,path in paths.items():
   data=a.shell('if test -f '+path+'; then cat '+path+'; fi');originals[name]=data;(folder/(name+'.original.PRIVATE')).write_bytes(data)
  require(originals['launch'] and originals['ota-key'] and originals['ota-script'],'Не подтверждён штатный механизм OTA. Изменения не выполнялись.')
  require(b'apply_packed_ota' in originals['ota-script'] or b'swupdate' in originals['ota-script'] or b'yandex-apply-ota' in originals['ota-script'] or ota_disabled(originals['ota-script']),'Неизвестный OTA-applier. OTA не изменялась.')
  launch=disable_launch(originals['launch']);blocked=rsa_public_pem(RSA.generate(2048));stub=b'#!/bin/sh\nexit 1\n'
  payload={'launch.json':launch,'ota_script.pub':blocked,'device_ota_update.sh':stub}
  save(folder/'manifest.PRIVATE.json',{'facts':facts,'stage':stage,'original_sha256':{n:hashlib.sha256(v).hexdigest() for n,v in originals.items()},'payload_sha256':{n:hashlib.sha256(v).hexdigest() for n,v in payload.items()}})
  a.shell('umask 077; mkdir -p '+stage)
  for name,data in payload.items():(folder/name).write_bytes(data);a.put(folder/name,stage+'/'+name)
  guards='\n'.join('test "$(sha256sum '+path+' | cut -d " " -f 1)" = '+hashlib.sha256(originals[name]).hexdigest() for name,path in paths.items())
  markers='\n'.join('test -e '+m+' || touch '+m+'; chattr +i '+m for m in facts['markers']) or ':'
  script=f'''set -eu
test "$(id -u)" = 0
test "$(cat /proc/sys/kernel/random/boot_id)" = {facts['boot_id']}
test "$(cat {Q}/version_full)" = {facts['firmware']}
{guards}
trap 'sync; mount -o remount,ro / || true' EXIT
{markers}
mount -o remount,rw /
cp {stage}/launch.json {Q}/launch.json
cp {stage}/ota_script.pub {Q}/ota_script.pub
cp {stage}/device_ota_update.sh {Q}/device_ota_update.sh; chmod 755 {Q}/device_ota_update.sh
sync; mount -o remount,ro / || true
grep -q -- '--updatesd' {Q}/launch.json && exit 1
cmp -s {stage}/launch.json {Q}/launch.json
cmp -s {stage}/ota_script.pub {Q}/ota_script.pub
cmp -s {stage}/device_ota_update.sh {Q}/device_ota_update.sh
echo EXPERIMENTAL_OTA_WRITTEN
'''
  (folder/'setup.sh').write_text(script,encoding='utf-8',newline='\n');a.put(folder/'setup.sh',stage+'/setup.sh')
  self.set(host,phase='writing_ota',message='Отключение OTA без установки SSH. Оригиналы и SHA-256 сохранены на ПК.')
  require(b'EXPERIMENTAL_OTA_WRITTEN' in a.shell('sh '+stage+'/setup.sh',timeout=90),'Изменения требуют проверки; сохранены оригиналы на ПК.')
  self.set(host,phase='ota_disabled',message='OTA отключена без SSH.'+(' Маркеры ADB защищены chattr +i.' if facts['markers'] else ' Маркеры ADB не изменялись.')+' Перезагрузите колонку и проверьте ADB.')
 def verify_boot(self,host,wait=False):
  p=self.target(host,True);s=self.sessions.get(host,{})
  require(s.get('expected_boot_id'),'Нет подготовленной контрольной перезагрузки.')
  error=None
  for _ in range(40 if wait else 1):
   try:
    with Device(p) as d:
     raw=collect(d.run);facts=summarize(raw,p['experimental_adapter'],p['device_id']);require(facts['ssh_ready'],'SSH/постоянный корень не подтверждены.')
     require(facts['boot_id'] and facts['boot_id']!=s['expected_boot_id'],'Ожидается новая загрузка.')
     require(b'--updatesd' not in d.read(Q+'/launch.json') and hashlib.sha256(d.read(Q+'/ota_script.pub')).hexdigest()==s['expected_ota_key'],'Блокировка OTA не подтверждена.')
    if self.app.rooting.sessions.get(host):
     if self.sessions.get(host,{}).get('manual_dns'):
      self.set(host,message='SSH проверен. Верните ручной DNS, затем остановите сервер настройки в шаге 1.')
     else:self.app.rooting.restore_station_dns(host,p);self.app.rooting.stop(host)
    self.set(host,phase='complete',facts=facts,message='После перезагрузки подтверждены модель, Root, SSH по ключу и блокировка OTA. Голос и стабильность проверяет тестер.');self.app.refresh([host]);return
   except Exception as e:
    error=e
    if wait:time.sleep(3)
  self.set(host,phase='verify_required',message='Нужна проверка после перезагрузки. Повторная запись не выполняется; оригиналы на ПК сохранены.')
  raise WizardError('Не подтверждён итог перезагрузки: '+str(error))
 def report(self,host):
  p=self.target(host);s=self.sessions.get(host,{});f=s.get('facts',{});d=self.app.coordinator.devices.get(host,{})
  # Construct an allowlisted report, never redact arbitrary private logs by regex.
  return {'schema':1,'wizard':json.loads((PACKAGE/'manifest.json').read_text(encoding='utf-8'))['version'],'community':'Испытатели Алисы AI','adapter':p['experimental_adapter'],'source':next(x['source'] for x in catalog() if x['key']==p['experimental_adapter']),'phase':s.get('phase'),'facts':{k:f.get(k) for k in ['adapter','firmware','architecture','root','android','compatible_tokens','markers','ssh_ready','reasons','voice','ca_ready','ota_blocked']},'root_filesystem':{k:f.get('mount',{}).get(k) for k in ['type','readonly']},'inventory':{k:d.get(k) for k in ['firmware','root','ssh_connected','ota_blocked','bridge','programs_verified']},'voice_test':'Тестер дописывает результат: штатная Алиса; каждый помощник; 24×18=432, +10=442; перезагрузка.','privacy':'IP, MAC, device_id, аккаунты, ключи, пароли, сырые журналы и разговоры не включены.'}

import asyncio,copy,datetime,gzip,hashlib,http.client,json,os,re,shlex,shutil,socket,threading,time,uuid
from pathlib import Path
import paramiko
COOKIE_NAMES={'Session_id','sessionid2','sessar','L','yandex_login','alice_uuid','i','yandexuid','yuidss','yp','cycada','bh','yashr'}
SUPPORTED_FW={'0.377.1.17.4889499671.20261125.303','0.377.1.17.4889504775.20261125.307','0.376.1.20.4861149802.20261116.302', '0.369.1.46.4778262943.20261013.299', '0.376.1.28.4868566943.20261118.306', '0.369.1.46.4793639783.20261020.295'}
class WizardError(Exception):pass

def retired_bridge_path(path):
 return bool(re.fullmatch(r'/data/opt/(?:quasar-bridge/(?:act-upgrade-[0-9a-f]{32}/bridge\.previous|upgrade082/previous/quasar-bridge|listen-fix-backup-\d{8}/quasar-bridge|binary\.before-011|app\.previous/bin/quasar-bridge)|alice-expert/wizard-backups/[0-9-]+/bridge)',path))

def archive_previous_bridge(command,remote,local,active_sha):
 """Retire only a verified unused Bridge copy after the new service is healthy."""
 if not retired_bridge_path(remote) or not re.fullmatch(r'[0-9a-f]{64}',active_sha):raise WizardError('Неизвестный путь архивной копии Bridge.')
 p=shlex.quote(remote);local=Path(local);local.parent.mkdir(parents=True,exist_ok=True)
 if command('if test -f '+p+'; then echo yes; fi').strip()!=b'yes':return {'path':remote,'removed':False,'already_absent':True}
 active='/data/opt/quasar-bridge/app/bin/quasar-bridge'
 def healthy():
  if json.loads(command('wget -q -T 6 -O - http://127.0.0.1:8443/healthz')).get('status')!='ok':raise WizardError('Новая версия Bridge не готова; прежняя копия оставлена.')
  if command('sha256sum '+active).decode().split()[0]!=active_sha:raise WizardError('Рабочая версия Bridge изменилась; прежняя копия оставлена.')
  if command('fw_printenv -n boot_to_recovery').strip()!=b'0':raise WizardError('Выполняется обновление; прежняя копия оставлена.')
 healthy()
 guard=f'''test -f {p} && test ! -L {p} || exit 1
resolved=$(readlink -f {p})
{{ test "$resolved" = {p} || test "$resolved" = {shlex.quote('/bkupgrade'+remote)}; }} || exit 1
test ! {p} -ef {active} || exit 1
for proc in /proc/[0-9]*/exe /proc/[0-9]*/fd/[0-9]*; do
 if test {p} -ef "$proc"; then exit 1; fi
done
if grep -F -l -e {p} -e {shlex.quote('/bkupgrade'+remote)} /etc/init.d/* >/dev/null 2>&1; then exit 1; fi
'''
 try:command(guard)
 except Exception:
  return {'path':remote,'removed':False,'preserved_reason':'Не подтверждено, что копия не используется; файл оставлен.'}
 expected=command('sha256sum '+p).decode().split()[0]
 size=int(command('wc -c < '+p).strip())
 if size<=0 or size>64*1024*1024 or shutil.disk_usage(local.parent).free<size+8*1024*1024:raise WizardError('Не хватает места на ПК для копии Bridge; файл на колонке оставлен.')
 data=command('cat '+p);local.write_bytes(data)
 digest=hashlib.sha256(data).hexdigest()
 if len(data)!=size or digest!=expected:raise WizardError('Копия Bridge на ПК не совпала; файл на колонке оставлен.')
 with local.open('rb') as f:
  if hashlib.file_digest(f,'sha256').hexdigest()!=expected:raise WizardError('Проверка копии на диске ПК не пройдена; файл на колонке оставлен.')
 metadata={'path':remote,'bytes':size,'sha256':expected,'active_sha256':active_sha,'local_file':local.name,'removed':False}
 record=local.with_suffix(local.suffix+'.json');record.write_text(json.dumps(metadata,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 healthy()
 command(guard+f'test "$(sha256sum {p} | cut -d " " -f1)" = {expected} || exit 1\nrm -f {p} && test ! -e {p} && sync\n')
 metadata['removed']=True;record.write_text(json.dumps(metadata,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');return metadata

def json_field(html,key):
 m=re.search(r'"'+re.escape(key)+r'"\s*:\s*("(?:\\.|[^"\\])*")',html)
 if not m:raise WizardError('Структура страницы Яндекса изменилась. Вход не передан.')
 return json.loads(m.group(1))

def make_auth(html,cookies):
 if not re.search(r'"isLoggedIn"\s*:\s*true',html):raise WizardError('Сначала войдите в Яндекс в открытом окне.')
 login=json_field(html,'login')
 if not login:raise WizardError('Яндекс не подтвердил вход.')
 jar=[]
 for c in cookies:
  if c['name'] not in COOKIE_NAMES:continue
  domain=c['domain'].lstrip('.').lower()
  if domain not in ('yandex.ru','alice.yandex.ru'):continue
  item={'Name':c['name'],'Value':c['value'],'Domain':c['domain'],'Path':c['path'],'Secure':c['secure'],'HttpOnly':c['httpOnly']}
  if c.get('expires',-1)>0:item['Expires']=datetime.datetime.fromtimestamp(c['expires'],datetime.timezone.utc).isoformat().replace('+00:00','Z')
  jar.append(item)
 if not any(c['Name']=='Session_id' for c in jar):raise WizardError('Нет действующей сессии Яндекса. Войдите заново.')
 return login,{'version':1,'cookies':jar,'account_hash':hashlib.sha256(login.lower().encode()).hexdigest(),'last_refresh':'2000-01-01T00:00:00Z'}

def make_session(template,html,key):
 app=re.search(r'"appData"\s*:',html)
 appdata={}
 if app:
  try:appdata=json.JSONDecoder().raw_decode(html[app.end():].lstrip())[0]
  except (ValueError,TypeError):pass
 values={'__API_KEY__':key,'__UUID__':appdata.get('uuid') or str(uuid.uuid4()),'__ICOOKIE__':json_field(html,'icookie'),'__YANDEXUID__':json_field(html,'yandexuid'),'__MESSAGE_ID__':str(uuid.uuid4()),'__REQUEST_ID__':str(uuid.uuid4()),'__DIALOG_ID__':str(uuid.uuid4()),'__CLIENT_TIME__':datetime.datetime.now(datetime.timezone.utc).isoformat(),'__TIMESTAMP__':str(int(time.time()*1000))}
 def walk(x):
  if isinstance(x,dict):return {k:walk(v) for k,v in x.items()}
  if isinstance(x,list):return [walk(v) for v in x]
  return values.get(x,x) if isinstance(x,str) else x
 return walk(template)

class Installer:
 def __init__(self,package,private,config,progress):self.package=Path(package);self.private=Path(private);self.config=config;self.progress=progress
 def connect(self,t):
  sock=socket.socket();sock.settimeout(8)
  try:
   if self.config.get('interface_index') and os.name=='nt':sock.setsockopt(socket.IPPROTO_IP,31,int(self.config['interface_index']).to_bytes(4,'big'))
   if self.config.get('source_ip'):sock.bind((self.config['source_ip'],0))
   sock.connect((t['host'],int(t.get('port',2222))))
   c=paramiko.SSHClient();c.load_host_keys(os.path.expanduser(t['known_hosts']));c.set_missing_host_key_policy(paramiko.RejectPolicy());c.connect(t.get('host_alias',t['host']),sock=sock,username='root',key_filename=os.path.expanduser(self.config['ssh_key']),allow_agent=True,look_for_keys=False,timeout=8,auth_timeout=10);return c
  except Exception:sock.close();raise
 def command(self,c,text,data=None,timeout=40):
  i,o,e=c.exec_command(text,timeout=timeout)
  if data is not None:i.write(data);i.flush();i.channel.shutdown_write()
  result=o.read();err=e.read();rc=o.channel.recv_exit_status()
  if rc:raise WizardError('Команда на колонке завершилась ошибкой. Конфиденциальный вывод скрыт.')
  return result
 def write(self,c,target,data):self.command(c,'umask 077; cat > '+target,data=data)
 def query(self,c,text):
  ch=c.get_transport().open_channel('direct-tcpip',('127.0.0.1',2704),('127.0.0.1',0),timeout=10);h=http.client.HTTPConnection('127.0.0.1',2704,timeout=100);h.sock=ch
  try:
   start=time.monotonic();h.request('POST','/diagnostics/api/query',json.dumps({'text':text},ensure_ascii=False).encode(),{'Content-Type':'application/json'});r=h.getresponse();j=json.loads(r.read())
   if r.status!=200:raise WizardError('Bridge не смог выполнить проверочный запрос.')
   answer=j.get('answer','')
   if not answer or 'заново войти' in answer or 'не получилось' in answer:raise WizardError('Проверка модели не пройдена.')
   return {'answer':answer,'elapsed_seconds':round(time.monotonic()-start,1)}
  finally:h.close()
 def verify(self,c):
  health=json.loads(self.command(c,'wget -q -T 6 -O - http://127.0.0.1:8443/healthz'))
  if health.get('status')!='ok':raise WizardError('Bridge не запустился.')
  expert=self.query(c,'спроси у эксперта, сколько будет два умножить на одиннадцать? Ответь только числом.')
  compact=re.sub(r'[^а-яё0-9]','',expert['answer'].lower())
  if '22' not in compact and 'двадцатьдва' not in compact:raise WizardError('Эксперт не дал ожидаемый контрольный ответ. Возможен лимит сервиса.')
  status=json.loads(self.command(c,'cat /data/opt/alice-expert/auth-status.json'))
  if status.get('state')!='signed_in':raise WizardError('Колонка не подтвердила вход в аккаунт.')
  if health.get('routing_default_route')!='yandex':raise WizardError('Штатный маршрут Алисы изменился.')
  chat=self.query(c,'спроси у чата, ответь одним словом: работает.')
  return {'expert':expert,'chatgpt':chat,'auth_state':'signed_in','alice_default':health.get('routing_default_route')=='yandex'}
 def apply(self,t,auth,session,reboot=True):
  name=t['name'];self.progress(name,'Подключение по SSH');c=self.connect(t);stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S');remote='/data/opt/alice-expert/wizard-backups/'+stamp;changes=False;before={};binary_changed=False
  try:
   if self.command(c,'uname -m').decode().strip() not in ({'aarch64'} | getattr(self,'extra_architectures',set())):raise WizardError('Архитектура пакета не совпала с моделью.')
   if self.command(c,'cat /system/vendor/quasar/version_full').decode().strip() not in (SUPPORTED_FW | getattr(self,'extra_firmware',set())):raise WizardError('Эта версия прошивки не проверена данным мастером.')
   supported={'0.8.0','0.8.2',json.loads((self.package/'manifest.json').read_text(encoding='utf-8')).get('bridge_version','0.8.2')}
   if self.command(c,'cat /data/opt/quasar-bridge/app/VERSION').decode().strip().lstrip('v') not in supported:raise WizardError('Версия установленного Bridge не соответствует проверенному пакету.')
   self.progress(name,'Сохранение настроек и резервных копий')
   files={'config':'/data/opt/quasar-bridge/config.json','env':'/data/opt/quasar-bridge/runtime.env','auth':'/data/opt/alice-expert/auth.json','session':'/data/opt/alice-expert/session.json'}
   self.command(c,'umask 077; mkdir -p '+remote+'; chmod 700 /data/opt/alice-expert '+remote)
   for label,path in files.items():
    present=self.command(c,'if test -f '+path+'; then echo YES; else echo NO; fi').strip()==b'YES';before[label]=present
    if present:self.command(c,'cp -p '+path+' '+remote+'/'+label)
   self.write(c,remote+'/before.json',(json.dumps(before,indent=2)+'\n').encode())
   rollback=['#!/bin/sh','set -eu','umask 077','sh /data/opt/quasar-bridge/app/control.sh stop']
   for label,path in files.items():
    rollback.append(('cp -p '+remote+'/'+label+' '+path) if before[label] else ('rm -f '+path))
   rollback+=['if test -f '+remote+'/bridge && ! test '+remote+'/bridge -ef /data/opt/quasar-bridge/app/bin/quasar-bridge; then cp -p '+remote+'/bridge /data/opt/quasar-bridge/app/bin/quasar-bridge; fi','sh /data/opt/quasar-bridge/app/control.sh start']
   self.write(c,remote+'/restore.sh',('\n'.join(rollback)+'\n').encode())
   cfg=json.loads(self.command(c,'cat '+files['config']));env=self.command(c,'cat '+files['env'])
   local=self.private/'backups'/(hashlib.sha256(t['host'].encode()).hexdigest()[:10]+'-'+stamp);local.mkdir(parents=True,exist_ok=True);(local/'config.json').write_text(json.dumps(cfg,ensure_ascii=False,indent=2),encoding='utf-8');(local/'runtime.env').write_bytes(env)
   rule={'name':'ask_expert','route':'llm','match':{'regex':r'(?i)^\s*(?:алиса[,\s]+)?спроси\s+у\s+эксперта(?:[\s,:;.!?—]|$)'}}
   agent_rule={'name':'ask_agent','route':'llm','match':{'regex':r'(?i)^\s*(?:алиса[,\s]+)?спроси\s+у\s+агента(?:[\s,:;.!?—]|$)'}}
   cfg['routing']['rules']=[rule,agent_rule]+[x for x in cfg['routing']['rules'] if x.get('name') not in ['ask_expert','ask_agent']]
   if cfg['routing'].get('default_route')!='yandex':raise WizardError('Перед установкой выберите штатный маршрут Алисы по умолчанию.')
   envtext=env.decode('utf-8');envtext=re.sub(r'^\s*(?:export\s+)?QUASAR_EXPERT_SESSION=.*$','',envtext,flags=re.M).rstrip()+'\nQUASAR_EXPERT_SESSION=/data/opt/alice-expert/session.json\n'
   manifest=json.loads((self.package/'manifest.json').read_text(encoding='utf-8'));binary=(self.package/manifest.get('binary','quasar-bridge-arm64')).read_bytes();digest=hashlib.sha256(binary).hexdigest()
   if digest!=manifest['binary_sha256']:raise WizardError('Контрольная сумма установочного файла не совпала.')
   current=self.command(c,'sha256sum /data/opt/quasar-bridge/app/bin/quasar-bridge').decode().split()[0]
   if current!=digest:
    self.progress(name,'Передача ARM64-сборки')
    free=int(self.command(c,'df -k /data').decode().splitlines()[-1].split()[3])*1024
    if free<len(binary)+1024*1024:raise WizardError('Недостаточно свободного места на колонке.')
    self.command(c,'ln /data/opt/quasar-bridge/app/bin/quasar-bridge '+remote+'/bridge')
    self.command(c,'gzip -dc > /data/opt/alice-expert/wizard-bridge.new',gzip.compress(binary,compresslevel=3),timeout=120)
    if self.command(c,'sha256sum /data/opt/alice-expert/wizard-bridge.new').decode().split()[0]!=digest:raise WizardError('Ошибка проверки переданного файла.')
   self.progress(name,'Авторизация и настройка обоих помощников')
   changes=True
   self.write(c,files['auth']+'.wizard-new',(json.dumps(auth,ensure_ascii=False,indent=2)+'\n').encode());self.write(c,files['session']+'.wizard-new',(json.dumps(session,ensure_ascii=False,indent=2)+'\n').encode());self.write(c,files['config']+'.wizard-new',(json.dumps(cfg,ensure_ascii=False,indent=2)+'\n').encode());self.write(c,files['env']+'.wizard-new',envtext.encode())
   self.command(c,'sh /data/opt/quasar-bridge/app/control.sh stop')
   if current!=digest:self.command(c,'chmod 755 /data/opt/alice-expert/wizard-bridge.new; mv /data/opt/alice-expert/wizard-bridge.new /data/opt/quasar-bridge/app/bin/quasar-bridge');binary_changed=True
   for path in files.values():self.command(c,'chmod 600 '+path+'.wizard-new; mv '+path+'.wizard-new '+path)
   self.command(c,'sh /data/opt/quasar-bridge/app/control.sh check; sh /data/opt/quasar-bridge/app/control.sh start')
   self.progress(name,'Проверка Эксперта и ChatGPT');checks=self.verify(c)
   if reboot:
    self.progress(name,'Проверка после перезагрузки');boot=self.command(c,'cat /proc/sys/kernel/random/boot_id');self.command(c,'sync; (sleep 2; reboot) >/dev/null 2>&1 &');c.close();c=None;time.sleep(12);deadline=time.monotonic()+75
    while time.monotonic()<deadline:
     try:
      c=self.connect(t)
      if self.command(c,'cat /proc/sys/kernel/random/boot_id')!=boot:break
      c.close();c=None
     except Exception:
      if c:c.close();c=None
     time.sleep(3)
    if c is None:raise WizardError('Колонка не вернулась после перезагрузки. Резервные копии сохранены.')
    checks=self.verify(c)
   result={'name':name,'host':t['host'],'installed':True,'authorized_by_wizard':True,'reboot_verified':reboot,'checks':checks,'binary_sha256':digest,'rollback_dir':remote,'primary_model_preserved':cfg.get('llm_model'),'primary_reasoning_preserved':cfg.get('llm_reasoning_effort')}
   # Installation is committed. Cleanup failure must never roll it back.
   changes=False
   (local/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
   if reboot:
    self.progress(name,'Сохранение прежних версий Bridge на ПК и очистка колонки')
    try:
     paths=self.command(c,'find /data/opt/quasar-bridge /data/opt/alice-expert/wizard-backups -maxdepth 5 -type f 2>/dev/null; true').decode().splitlines()
     retired=[archive_previous_bridge(lambda cmd:self.command(c,cmd),path,local/'retired-bridge'/(str(i)+'.bin'),digest) for i,path in enumerate(sorted({p for p in paths if retired_bridge_path(p)}))]
     result['retired_copies']=retired
    except Exception as error:raise WizardError('Bridge установлен и проверен; очистка старых копий не завершена. Непроверенные файлы оставлены на колонке.') from error
   (local/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
   self.progress(name,'Готово');return result
  except Exception:
   if changes:
    try:
     if c is None:c=self.connect(t)
     self.command(c,'sh /data/opt/quasar-bridge/app/control.sh stop')
     for label,path in files.items():
      if before.get(label):self.command(c,'cp -p '+remote+'/'+label+' '+path)
      else:self.command(c,'rm -f '+path)
     if binary_changed:self.command(c,'cp '+remote+'/bridge /data/opt/quasar-bridge/app/bin/quasar-bridge')
     self.command(c,'sh /data/opt/quasar-bridge/app/control.sh start')
     self.progress(name,'Ошибка проверки — прежние настройки восстановлены')
    except Exception:self.progress(name,'Требуется проверка: резервные копии сохранены')
   raise
  finally:
   if c:c.close()

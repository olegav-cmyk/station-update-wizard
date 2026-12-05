"""Preview and archive a strict set of unused files; never recursively clean /data."""
import hashlib,json,re,shlex,shutil,time,uuid
from pathlib import Path,PurePosixPath
from core import Device,Q,WizardError,require,save,sha,free_bytes,archival_binary,unused_binary_check,canonical_paths

BLOCKING={'installing','waiting','recovering','interrupted','verify_failed','error','preparing'}
FINISHED={'complete','prepare_failed','upload_failed','native_failed'}

def category(path,info,jobs):
    if not isinstance(path,str) or str(PurePosixPath(path))!=path or '..' in PurePosixPath(path).parts:return None
    if archival_binary(path) and not path.startswith('/data/opt/codex-root-stage/'):return 'Неиспользуемая копия программы'
    if re.fullmatch(r'/data/opt/(?:quasar-bridge|amneziawg)/service\.log\.[1-9][0-9]?(?:\.gz)?',path):return 'Старый журнал'
    if re.fullmatch(r'/data/quasar/daemons_logs/[A-Za-z0-9_-]+\.log\.[1-9][0-9]?(?:\.gz)?',path):return 'Старый журнал системной службы'
    if re.fullmatch(r'/data/opt/wizard-app-[0-9a-f]{32}/release\.tar\.gz',path):return 'Установочный архив Bridge'
    if re.fullmatch(r'/data/opt/wizard-app-[0-9a-f]{32}/(?:install\.sh|package/(?:ARCH|VERSION|LICENSE|NOTICE|THIRD_PARTY_NOTICES|SOURCE\.md|S96quasar-bridge|config\.device\.example\.json|(?:start|control|install|setup|uninstall|firmware)\.sh|docs/[A-Za-z0-9_./-]+))',path):return 'Файлы распакованного установщика Bridge'
    m=re.fullmatch(r'/data/opt/pc-ota-([0-9a-f]{32})/update\.swu(?:\.partial)?',path)
    if m:
        job=next((j for j in jobs if j.get('id')==m[1]),{})
        if job.get('device_id')==info.get('device_id') and job.get('host')==info.get('host') and job.get('phase') in FINISHED:return 'Пакет завершённого или остановленного задания OTA'
    return None

def preview(d,info,jobs,paths=None):
    if paths is None:paths=d.run('find /data/opt /data/quasar/daemons_logs -maxdepth 5 -type f 2>/dev/null; true').decode().splitlines()
    installers={'Неиспользуемая копия программы','Установочный архив Bridge','Файлы распакованного установщика Bridge'}
    eligible=sorted({p for p in paths if category(p,info,jobs)},key=lambda p:(category(p,info,jobs) not in installers,p))[:100]
    files=[]
    if eligible:
        commands=[]
        for path in eligible:
            p=shlex.quote(path)
            canonical=' || '.join('test "$resolved" = '+shlex.quote(x) for x in canonical_paths(path))
            commands.append(f'resolved=$(readlink -f {p}); if test -f {p} && test ! -L {p} && {{ {canonical}; }}; then printf "%s\\t" {p}; ls -lni {p}; fi')
        # Dropbear rejects large exec requests. Keep every metadata batch bounded.
        rows=[];batch=[];used=0
        for command in commands:
            size=len(command.encode('utf-8'))+1
            require(size<=2800,'Слишком длинный путь установочного остатка; проверьте его вручную.')
            if batch and used+size>2800:
                rows.extend(d.run('\n'.join(batch)).decode().splitlines());batch=[];used=0
            batch.append(command);used+=size
        if batch:rows.extend(d.run('\n'.join(batch)).decode().splitlines())
        for row in rows:
            try:
                path,values=row.split('\t');parts=values.split();inode,links,size=int(parts[0]),int(parts[2]),int(parts[5]);mtime=' '.join(parts[6:9])
                if path not in eligible or size<=0:continue
                files.append({'path':path,'bytes':size,'mtime':mtime,'inode':inode,'links':links,'category':category(path,info,jobs)})
            except (ValueError,TypeError):continue
    identity={'device_id':info.get('device_id'),'firmware':info.get('firmware'),'files':files}
    return {'id':hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest(),'files':files,'bytes':sum(f['bytes'] for f in files)}

def guards(d,c,host):
    require(not any(j.get('host')==host and j.get('phase') in BLOCKING for j in c.jobs.values()),'Сначала завершите установку или восстановление; очистка пока запрещена.')
    require(d.run('id -u').strip()==b'0','Для очистки нужен Root по SSH.')
    require(d.run('fw_printenv -n boot_to_recovery').strip()==b'0','Очистка запрещена во время recovery.')
    require(b'--updatesd' not in d.read(Q+'/launch.json'),'Сначала отключите автоматическое OTA. Очистка при работающем обновлении запрещена.')
    processes=d.run('ps w').decode()
    require(not re.search(r'--updatesd|(?:^|[ /])(?:swupdate|apply_packed_ota|device_ota_update\.sh|install\.sh)(?:\s|$)',processes,re.M),'Обнаружена установка или обновление. Очистка не запускалась.')

def file_guard(path):
    p=shlex.quote(path)
    canonical=' || '.join('test "$resolved" = '+shlex.quote(x) for x in canonical_paths(path))
    grep=' '.join('-e '+shlex.quote(x) for x in canonical_paths(path))
    return unused_binary_check(path)+f'''resolved=$(readlink -f {p})
{{ {canonical}; }} || exit 1
if grep -F -l {grep} /etc/init.d/* /data/opt/quasar-bridge/app/start.sh >/dev/null 2>&1; then exit 1; fi
for fd in /proc/[0-9]*/fd/[0-9]*; do
 if test {p} -ef "$fd"; then exit 1; fi
done
'''

def clean(app,host,plan_id,selected):
    require(isinstance(selected,list) and 0<len(selected)<=100 and all(isinstance(p,str) for p in selected) and len(set(selected))==len(selected),'Выберите файлы для очистки.')
    c=app.coordinator;require(host in c.profiles,'Сначала сохраните подключение.')
    with Device(c.profiles[host]) as d:
        guards(d,c,host);info={**d.identity(),'host':host};plan=preview(d,info,list(c.jobs.values()))
        require(plan['id']==plan_id,'Список файлов изменился. Дождитесь автоматической проверки и откройте очистку заново.')
        allowed={f['path']:f for f in plan['files']};require(all(p in allowed for p in selected),'Список содержит файл вне разрешённой очистки.')
        folder=app.private/'space-archives'/('cleanup-'+uuid.uuid4().hex);folder.mkdir(parents=True)
        require(shutil.disk_usage(folder).free>=sum(allowed[p]['bytes'] for p in selected)+10*1024*1024,'На ПК недостаточно места для резервных копий.')
        manifest={'device_id':info['device_id'],'firmware':info['firmware'],'host':host,'created':time.time(),'before_free_bytes':free_bytes(d),'files':[]};save(folder/'manifest.json',manifest)
        for i,path in enumerate(selected):
            item=allowed[path];entry={**item,'removed':False,'local_file':str(i)+'.bin'};manifest['files'].append(entry)
            try:d.run(file_guard(path))
            except WizardError:
                entry['skipped']='Файл используется процессом или изменился.';save(folder/'manifest.json',manifest);continue
            app.event('cleanup',{'host':host,'message':'Копирование на ПК: '+path,'received':0,'total':item['bytes']})
            local=folder/entry['local_file'];_,out,err=d.client.exec_command('cat '+shlex.quote(path),timeout=180);received=0
            with local.open('wb') as f:
                while chunk:=out.read(1024*1024):
                    f.write(chunk);received+=len(chunk);app.event('cleanup',{'host':host,'message':'Копирование на ПК: '+path,'received':received,'total':item['bytes']})
            err.read();require(out.channel.recv_exit_status()==0 and received==item['bytes'],'Копия не завершена; исходный файл оставлен на колонке.')
            digest=sha(local);entry['sha256']=digest;save(folder/'manifest.json',manifest)
            # Revalidate current identity, OTA state, inode use and SHA before each unlink.
            guards(d,c,host);actual=d.identity();require(actual['device_id']==info['device_id'] and actual['firmware']==info['firmware'],'Идентичность или прошивка станции изменилась.')
            p=shlex.quote(path)
            command=file_guard(path)+f'test "$(sha256sum {p} | cut -d " " -f1)" = {digest} || exit 1\nrm -f {p}\ntest ! -e {p}\n'
            try:d.run(command)
            except WizardError:
                entry['skipped']='Файл изменился или занят; копия сохранена, удаление не подтверждено.';save(folder/'manifest.json',manifest);continue
            entry['removed']=True;save(folder/'manifest.json',manifest)
        d.run('sync');manifest['after_free_bytes']=free_bytes(d);manifest['freed_bytes']=max(0,manifest['after_free_bytes']-manifest['before_free_bytes']);save(folder/'manifest.json',manifest)
        return {'freed_bytes':manifest['freed_bytes'],'removed':sum(f['removed'] for f in manifest['files']),'skipped':sum(not f['removed'] for f in manifest['files']),'archive_directory':str(folder)}

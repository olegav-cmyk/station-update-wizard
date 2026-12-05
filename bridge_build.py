"""Build upstream releases with the pinned integration patch, never an unmodified fallback."""
import copy,hashlib,io,json,os,platform,re,shlex,shutil,subprocess,tarfile,time,urllib.parse,urllib.request,uuid,xml.etree.ElementTree as ET,zipfile
from pathlib import Path
from core import Device,WizardError,require,save,sha,free_bytes

PACKAGE=Path(__file__).resolve().parent;BUNDLE=PACKAGE/'vendor/expert';REPO='https://github.com/skrashevich/quasar-bridge';PATCH='quasar-bridge-v0.8.2-expert.patch'

def semver(value):
    m=re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)',str(value));require(m is not None,'Нужна стабильная версия Bridge вида v0.8.2.');return tuple(map(int,m.groups()))

def fetch(url,path,limit,expected=None):
    parsed=urllib.parse.urlsplit(url)
    require(parsed.scheme=='https' and parsed.hostname in ['github.com','codeload.github.com','go.dev','dl.google.com'] and not parsed.username,'Неизвестный источник сборки.')
    total=0
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'StationWizard-Builder'}),timeout=60) as response,path.open('wb') as out:
        require(urllib.parse.urlsplit(response.url).hostname in ['github.com','codeload.github.com','go.dev','dl.google.com'],'Неожиданное перенаправление скачивания.')
        while data:=response.read(1024*1024):
            total+=len(data);require(total<=limit,'Архив превышает допустимый размер.');out.write(data)
    if expected:require(sha(path)==expected,'SHA-256 скачанного инструмента не совпал.')
    return total

def extract_zip(archive,dest,strip_root=True):
    dest=Path(dest).resolve();dest.mkdir(parents=True,exist_ok=True);total=0;count=0;roots=set()
    with zipfile.ZipFile(archive) as z:
        for item in z.infolist():
            parts=item.filename.split('/');roots.add(parts[0]);total+=item.file_size;count+=1
            require(count<15000 and total<500*1024*1024 and '\\' not in item.filename and ':' not in item.filename and '..' not in parts and not item.filename.startswith('/') and '.git' not in parts and (item.external_attr>>16)&0o170000!=0o120000,'Небезопасный или слишком большой ZIP сборки.')
            relative=Path(*parts[1:]) if strip_root else Path(*parts)
            target=(dest/relative).resolve();require(target.is_relative_to(dest),'Путь ZIP выходит за каталог сборки.')
            if item.is_dir():target.mkdir(parents=True,exist_ok=True)
            elif str(relative)!='.':target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(z.read(item))
    if strip_root:require(len(roots)==1,'У исходного архива несколько корневых каталогов.')

def selected_package(private,device_id):
    if not private or not device_id:return None
    root=Path(private)/'bridge-builds';index=root/'active.json'
    try:
        candidate=json.loads(index.read_text(encoding='utf-8')).get(device_id);require(re.fullmatch(r'[0-9a-f]{32}',candidate or ''),'')
        folder=root/candidate;pkg=folder/'package';m=json.loads((pkg/'manifest.json').read_text(encoding='utf-8'));proof=json.loads((folder/('tested-'+hashlib.sha256(device_id.encode()).hexdigest()[:16]+'.json')).read_text(encoding='utf-8'))
        require(proof.get('device_id')==device_id and proof.get('binary_sha256')==m['binary_sha256'] and proof.get('tests_passed') and sha(pkg/'quasar-bridge-arm64')==m['binary_sha256'],'')
        bundled=json.loads((BUNDLE/'manifest.json').read_text(encoding='utf-8'))
        same_base=all(m.get(key) and m[key]==bundled.get(key) for key in ['bridge_version','upstream_commit'])
        if same_base and m.get('patch_sha256')!=bundled.get('patch_sha256'):return None
        return pkg
    except Exception:return None

def require_current_integration(package):
    manifest=json.loads((Path(package)/'manifest.json').read_text(encoding='utf-8'))
    bundled=json.loads((BUNDLE/'manifest.json').read_text(encoding='utf-8'))
    require(manifest.get('patch_sha256')==bundled.get('patch_sha256') and all(isinstance(manifest.get(key),int) and manifest[key]>=bundled.get(key,0) for key in ['act_support_revision','api_providers_revision','expert_chat_revision','chatgpt_chat_revision']),
            'Выбранная локальная сборка Bridge содержит прежние дополнения. Пересоберите её текущим мастером и выполните проверку сборки на станции. Автоматическая замена другой версии upstream не выполняется.')

class BridgeBuilder:
    def __init__(self,app):
        self.app=app;self.root=app.private/'bridge-builds';self.root.mkdir(exist_ok=True);self.state={};self.path=self.root/'state.json'
        if self.path.exists():
            try:self.state=json.loads(self.path.read_text(encoding='utf-8'))
            except ValueError:pass
        if self.state.get('phase') in ['downloading','building','testing']:self.state.update(phase='interrupted',message='Предыдущая сборка прервана. Рабочие файлы Станции не заменялись.')
    def public(self):return copy.deepcopy(self.state)
    def status(self,phase,message,**extra):
        self.state.update(phase=phase,message=message,**extra);save(self.path,self.state);self.app.event('build',{'message':message})
    def active_for(self,host):return selected_package(self.app.private,self.app.coordinator.profiles.get(host,{}).get('device_id'))
    def check(self):
        try:
            request=urllib.request.Request(REPO+'/releases.atom',headers={'User-Agent':'StationWizard-Builder'})
            with urllib.request.urlopen(request,timeout=15) as response:raw=response.read(1024*1024)
            feed=ET.fromstring(raw);tags=[]
            for entry in feed.findall('{http://www.w3.org/2005/Atom}entry'):
                link=entry.find('{http://www.w3.org/2005/Atom}link');tag=urllib.parse.unquote(link.attrib.get('href','').rsplit('/',1)[-1]) if link is not None else ''
                if re.fullmatch(r'v?\d+\.\d+\.\d+',tag):tags.append(tag)
            require(tags,'Не найдены стабильные релизы Bridge.');tag=max(tags,key=semver);bundled=json.loads((BUNDLE/'manifest.json').read_text(encoding='utf-8')).get('bridge_version','0.8.2')
            self.state.update(latest_tag=tag,new_version=semver(tag)>semver(bundled),checked=time.time(),check_error='');self.status(self.state.get('phase') if self.state.get('phase') in ['compiled','installed'] else 'checked','Доступен новый Bridge '+tag+'.' if semver(tag)>semver(bundled) else 'Последний стабильный upstream Bridge: '+tag+'.')
        except Exception:
            self.state.update(check_error='Не удалось проверить GitHub. Повторите проверку при доступном интернете.');save(self.path,self.state)
        return self.public()
    def run(self,args,cwd,env=None,timeout=900):
        with (cwd.parent/'build.PRIVATE.log').open('ab') as log:
            result=subprocess.run([str(x) for x in args],cwd=cwd,env=env,stdout=log,stderr=log,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        require(result.returncode==0,'Этап сборки не пройден. Рабочий Bridge сохранён; подробности в приватном build.PRIVATE.log.')
    def go_tool(self,required):
        configured=self.app.settings.get('bridge_build',{}).get('go_path');go=Path(configured) if configured else Path(shutil.which('go') or self.root/'toolchain/go/bin/go.exe')
        if not go.is_file():
            require(os.name=='nt','Установите Go и укажите путь к нему в настройках сборки.')
            with urllib.request.urlopen('https://go.dev/dl/?mode=json',timeout=20) as response:releases=json.load(response)
            architecture='arm64' if platform.machine().lower() in ['arm64','aarch64'] else 'amd64';choice=None
            for release in releases:
                if not release.get('stable') or tuple(map(int,release['version'][2:].split('.'))) < required:continue
                choice=next((f for f in release['files'] if f['os']=='windows' and f['arch']==architecture and f['kind']=='archive'),None)
                if choice:break
            require(choice is not None,'На go.dev нет подходящего Go. Укажите установленный компилятор вручную.')
            archive=self.root/'go-toolchain.zip';self.status('downloading','Скачивание и проверка официального Go…');fetch('https://go.dev/dl/'+choice['filename'],archive,300*1024*1024,choice['sha256']);extract_zip(archive,self.root/'toolchain',strip_root=False);go=self.root/'toolchain/go/bin/go.exe'
        result=subprocess.run([str(go),'version'],capture_output=True,text=True,timeout=15,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0);m=re.search(r'go(\d+)\.(\d+)\.(\d+)',result.stdout)
        require(m and tuple(map(int,m.groups()))>=required,'Версия Go слишком стара для этих исходников.');return go
    def build(self):
        if not self.state.get('latest_tag'):self.check()
        tag=self.state.get('latest_tag');semver(tag);git=shutil.which('git');require(git,'Установите Git for Windows для проверяемого применения патча.')
        candidate=uuid.uuid4().hex;folder=self.root/candidate;folder.mkdir();source=folder/'source';self.status('downloading','Получение исходников '+tag+' по точному коммиту…',candidate_id=candidate,version=tag.lstrip('v'),tests_passed=False)
        try:
            refs=subprocess.run([git,'ls-remote','--tags',REPO+'.git','refs/tags/'+tag,'refs/tags/'+tag+'^{}'],capture_output=True,text=True,timeout=45,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            pairs=[line.split() for line in refs.stdout.splitlines()];pairs.sort(key=lambda p:p[1].endswith('^{}'));commit=pairs[-1][0] if pairs else '';require(re.fullmatch('[0-9a-f]{40}',commit),'Не подтверждён коммит выбранного релиза.')
            archive=folder/'upstream.zip';fetch('https://codeload.github.com/skrashevich/quasar-bridge/zip/'+commit,archive,40*1024*1024);extract_zip(archive,source)
            patch=BUNDLE/PATCH;manifest=json.loads((BUNDLE/'manifest.json').read_text(encoding='utf-8'));require(sha(patch)==manifest['patch_sha256'],'Изменился проверенный патч Expert/Действуй.')
            self.status('building','Проверка совместимости и применение патча Эксперт/Действуй и дополнительных API…',upstream_commit=commit)
            self.run([git,'-c','core.autocrlf=false','apply','--check',patch],source);self.run([git,'-c','core.autocrlf=false','apply',patch],source)
            match=re.search(r'^go\s+(\d+)\.(\d+)(?:\.(\d+))?',(source/'go.mod').read_text(),re.M);require(match,'Не определена версия Go.');required=tuple(int(x or 0) for x in match.groups());go=self.go_tool(required)
            env=os.environ.copy();env.update(GOOS='linux',GOARCH='arm64',CGO_ENABLED='0',GOTOOLCHAIN='local',GOWORK='off',GOENV='off',GOFLAGS='',GOSUMDB='sum.golang.org',GOPROXY='https://proxy.golang.org,direct',GOINSECURE='',GONOSUMDB='')
            if self.app.settings.get('bridge_build',{}).get('module_cache'):env['GOMODCACHE']=self.app.settings['bridge_build']['module_cache']
            self.status('building','Компиляция проверок и ARM64 Bridge. Станции не изменяются…')
            self.run([go,'test','-mod=readonly','-c','-o',folder/'main.test','./cmd/quasar-bridge'],source,env)
            pkg=folder/'package';shutil.copytree(BUNDLE,pkg,ignore=shutil.ignore_patterns('__pycache__'))
            self.run([go,'build','-mod=readonly','-trimpath','-ldflags=-s -w -X quasarbridge/internal/update.Version='+tag.lstrip('v'),'-o',pkg/'quasar-bridge-arm64','./cmd/quasar-bridge'],source,env)
            with tarfile.open(BUNDLE/'bridge-arm64.tar.gz') as original,tarfile.open(pkg/'bridge-arm64.tar.gz','w:gz') as output:
                for item in original:
                    data=(pkg/'quasar-bridge-arm64').read_bytes() if item.name=='bin/quasar-bridge' else (tag.lstrip('v')+'\n').encode() if item.name=='VERSION' else original.extractfile(item).read() if item.isfile() else None
                    if data is not None:item.size=len(data);output.addfile(item,io.BytesIO(data))
                    else:output.addfile(item)
            with zipfile.ZipFile(pkg/'corresponding-source.zip','w',zipfile.ZIP_DEFLATED) as output:
                for f in source.rglob('*'):
                    if f.is_file() and '.git' not in f.parts:output.write(f,'source/'+f.relative_to(source).as_posix())
            manifest.update(bridge_version=tag.lstrip('v'),package_version='local-'+tag.lstrip('v')+'-'+sha(patch)[:8],upstream_commit=commit,binary_sha256=sha(pkg/'quasar-bridge-arm64'),install_archive_sha256=sha(pkg/'bridge-arm64.tar.gz'),corresponding_source_sha256=sha(pkg/'corresponding-source.zip'))
            save(pkg/'manifest.json',manifest);save(folder/'build.json',{'tag':tag,'commit':commit,'patch_sha256':sha(patch),'binary_sha256':manifest['binary_sha256'],'test_sha256':sha(folder/'main.test'),'upstream_zip_sha256':sha(archive)})
            self.status('compiled','Сборка готова. Перед установкой требуются ARM64-тесты на выбранной Станции.',binary_sha256=manifest['binary_sha256'])
        except Exception as error:
            self.status('error','Сборка остановлена: '+str(error));raise
    def install(self,host,candidate):
        require(re.fullmatch('[0-9a-f]{32}',candidate or ''),'Неизвестная сборка.');folder=self.root/candidate;pkg=folder/'package';build=json.loads((folder/'build.json').read_text(encoding='utf-8'));m=json.loads((pkg/'manifest.json').read_text(encoding='utf-8'))
        require(sha(pkg/'quasar-bridge-arm64')==build['binary_sha256']==m['binary_sha256'] and sha(folder/'main.test')==build['test_sha256'],'Файлы сборки изменились.');profile=self.app.coordinator.profiles[host];stage='/data/opt/wizard-build-test-'+uuid.uuid4().hex
        self.status('testing','Проверка сборки на ARM64 Станции. Рабочий Bridge пока сохраняется…')
        with Device(profile) as d:
            identity=d.identity();require(d.run('id -u').strip()==b'0' and d.run('uname -m').strip()==b'aarch64' and d.run('fw_printenv -n boot_to_recovery').strip()==b'0','Нужна ARM64 Станция с Root без незавершённого OTA.')
            require(b'--updatesd' not in d.read('/system/vendor/quasar/launch.json'),'Перед тестированием отключите OTA.')
            require(free_bytes(d)>(folder/'main.test').stat().st_size+6*1048576,'Не хватает места для проверочного бинарника. Рабочий Bridge не заменялся.')
            d.run('umask 077; mkdir '+stage)
            try:
                d.put(folder/'main.test',stage+'/main.test');result=d.run('chmod 700 '+stage+'/main.test; GOMAXPROCS=1 GOMEMLIMIT=64MiB '+stage+"/main.test -test.v -test.run='Test(APIProvider|Expert|Act|Dual|ChatGPTPersistent)' -test.timeout=100s",timeout=115)
                (folder/'tests.PRIVATE.txt').write_bytes(result);require(all(name in result for name in [b'TestAPIProviderProtocols',b'TestActProtocolBothModesAndFallbackRefused',b'TestExpertAuthRenewalPersists',b'TestChatGPTPersistentNewSessionAndRestart']) and b'PASS' in result,'Не подтверждено выполнение обязательных тестов.')
            finally:d.run('rm -f '+stage+'/main.test; rmdir '+stage)
            device_id=identity['device_id'];env=d.read('/data/opt/quasar-bridge/runtime.env').decode();present=d.run('if test -s /data/opt/alice-expert/auth.json && test -s /data/opt/alice-expert/session.json; then echo yes; fi').strip()==b'yes';modes=re.findall(r'^\s*(?:export\s+)?QUASAR_EXPERT_MODE=(expert|act)\s*$',env,re.M)
        from applications import install_act_support
        install_act_support(self.app,host,(modes[-1] if modes else 'expert') if present else None,package_override=pkg)
        proof={'device_id':device_id,'binary_sha256':m['binary_sha256'],'tests_passed':True};save(folder/('tested-'+hashlib.sha256(device_id.encode()).hexdigest()[:16]+'.json'),proof)
        active=json.loads((self.root/'active.json').read_text(encoding='utf-8')) if (self.root/'active.json').exists() else {};active[device_id]=candidate;save(self.root/'active.json',active)
        self.status('installed','Сборка проверена и установлена на выбранную Станцию.',tests_passed=True)

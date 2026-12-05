"""Rebuild the experimental Street package from the pinned corresponding source."""
import argparse,copy,gzip,hashlib,io,json,os,struct,subprocess,tarfile,tempfile,zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parent.parent
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def package(binary,output,go_version,test_binary,host_tested=False):
 base=ROOT/'vendor/expert';manifest=json.loads((base/'manifest.json').read_text(encoding='utf-8'));output=Path(output);output.mkdir(parents=True,exist_ok=True)
 data=Path(binary).read_bytes()
 if data[:4]!=b'\x7fELF' or data[4]!=1 or struct.unpack('<H',data[18:20])[0]!=40:raise ValueError('Expected Linux ELF32 ARM binary')
 (output/'quasar-bridge-armv7').write_bytes(data)
 target=output/'bridge-armv7.tar.gz'
 with target.open('wb') as raw,gzip.GzipFile(fileobj=raw,mode='wb',filename='',mtime=0) as compressed,tarfile.open(fileobj=compressed,mode='w') as dest,tarfile.open(base/'bridge-arm64.tar.gz') as source:
  for original in source:
   item=copy.copy(original)
   value=data if item.name=='bin/quasar-bridge' else b'armv7\n' if item.name=='ARCH' else source.extractfile(original).read() if original.isfile() else None
   if value is not None:item.size=len(value);dest.addfile(item,io.BytesIO(value))
   else:dest.addfile(item)
 manifest.update(modified=manifest.get('modified','2026-12-05'),package_version=manifest['package_version']+'-armv7',architecture='linux-armv7',binary='quasar-bridge-armv7',archive='bridge-armv7.tar.gz',binary_sha256=digest(output/'quasar-bridge-armv7'),install_archive_sha256=digest(target),source_archive='../expert/corresponding-source.zip',hardware_tested=False,host_fixture_tests_passed=True)
 test_data=Path(test_binary).read_bytes();test_archive=output/'provider-tests-armv7.gz'
 with test_archive.open('wb') as raw,gzip.GzipFile(fileobj=raw,mode='wb',filename='',mtime=0) as compressed:compressed.write(test_data)
 manifest.update(host_fixture_tests_passed=host_tested,test_fixture='provider-tests-armv7.gz',test_fixture_sha256=digest(test_archive),test_binary_sha256=hashlib.sha256(test_data).hexdigest(),test_binary_bytes=len(test_data),test_fixture_compiled=True)
 manifest['build'].update(go=go_version,GOARCH='arm',GOARM='7')
 (output/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 return manifest

def build(go,cache=None):
 base=ROOT/'vendor/expert';m=json.loads((base/'manifest.json').read_text());archive=base/'corresponding-source.zip'
 if digest(archive)!=m['corresponding_source_sha256']:raise ValueError('Source archive hash mismatch')
 version=subprocess.check_output([str(go),'version'],text=True).strip()
 env=os.environ.copy();env.update(CGO_ENABLED='0',GOTOOLCHAIN='local',GOWORK='off',GOENV='off',GOFLAGS='',GOSUMDB='sum.golang.org',GOPROXY='https://proxy.golang.org,direct',GOINSECURE='',GONOSUMDB='')
 if cache:env['GOMODCACHE']=str(cache)
 with tempfile.TemporaryDirectory(prefix='station-armv7-') as tmp:
  folder=Path(tmp)
  with zipfile.ZipFile(archive) as z:
   for entry in z.infolist():
    path=(folder/entry.filename).resolve()
    if not path.is_relative_to(folder.resolve()):raise ValueError('Unsafe source path')
    if entry.is_dir():path.mkdir(parents=True,exist_ok=True)
    else:path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(z.read(entry))
  native=dict(env)
  for key in ['GOOS','GOARCH','GOARM']:native.pop(key,None)
  host_tested=False
  if os.name!='nt':
   subprocess.run([str(go),'test','-trimpath','-mod=readonly','./cmd/quasar-bridge','-run','Test(APIProvider|Expert|Act|Dual|ChatGPTPersistent)'],cwd=folder/'source',env=native,check=True);host_tested=True
  env.update(GOOS='linux',GOARCH='arm',GOARM='7');binary=folder/'bridge-armv7'
  subprocess.run([str(go),'build','-mod=readonly','-trimpath','-ldflags=-s -w -X quasarbridge/internal/update.Version=0.8.2','-o',str(binary),'./cmd/quasar-bridge'],cwd=folder/'source',env=env,check=True)
  tests=folder/'provider-tests-armv7'
  subprocess.run([str(go),'test','-trimpath','-mod=readonly','-c','-o',str(tests),'./cmd/quasar-bridge'],cwd=folder/'source',env=env,check=True)
  return package(binary,ROOT/'vendor/armv7',version,tests,host_tested)

if __name__=='__main__':
 parser=argparse.ArgumentParser();parser.add_argument('--go',type=Path,required=True);parser.add_argument('--module-cache',type=Path);args=parser.parse_args()
 result=build(args.go,args.module_cache);print(json.dumps({'architecture':result['architecture'],'binary_sha256':result['binary_sha256'],'archive_sha256':result['install_archive_sha256']}))

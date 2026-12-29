"""Build shipped helpers from source; no Java/Go installation is needed at runtime."""
import argparse,hashlib,json,os,subprocess,tempfile
from pathlib import Path

ROOT=Path(__file__).resolve().parent
def main():
    p=argparse.ArgumentParser()
    for option in ['java','ecj','r8','json_jar','go']:p.add_argument('--'+option.replace('_','-'),required=True,type=Path)
    p.add_argument('--go-cache',type=Path);a=p.parse_args()
    def run(args,**kw):subprocess.run([str(x) for x in args],check=True,**kw)
    with tempfile.TemporaryDirectory(prefix='station-phone-build-') as tmp:
        tmp=Path(tmp);classes=tmp/'classes';dex=tmp/'dex';classes.mkdir();dex.mkdir()
        run([a.java,'-jar',a.ecj,'-1.8','-proc:none','-classpath',a.json_jar,'-d',classes,ROOT/'PhoneBridge.java',ROOT/'BridgeSession.java'])
        run([a.java,'-cp',a.r8,'com.android.tools.r8.D8','--min-api','26','--lib',a.json_jar,'--output',dex,*sorted(classes.glob('*.class'))])
        (ROOT/'phone-bridge.dex').write_bytes((dex/'classes.dex').read_bytes())
    env=dict(os.environ,GOTOOLCHAIN='local')
    if a.go_cache:env['GOMODCACHE']=str(a.go_cache)
    run([a.go,'test','./...'],cwd=ROOT/'relay',env=env)
    for arch in ['amd64','arm64']:
        run([a.go,'build','-trimpath','-ldflags','-s -w','-o',ROOT/('phone-relay-windows-'+arch+'.exe'),'.'],cwd=ROOT/'relay',env=dict(env,GOOS='windows',GOARCH=arch,CGO_ENABLED='0'))
    files=['phone-bridge.dex','phone-relay-windows-amd64.exe','phone-relay-windows-arm64.exe']
    manifest={'schema':1,'version':'6','android_tested':'Vivo X200 Pro / Android 17 (API 37), shell UID 2000','root_flash_hardware_tested':False,'go':'1.27.5','r8':'9.5.34','ecj':'3.46.100','sha256':{f:hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in files}}
    (ROOT/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'built':files,'manifest':'vendor/phone/manifest.json'}))
if __name__=='__main__':main()

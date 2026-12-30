"""Build the standalone Windows executable from the current source tree."""
import argparse,hashlib,os,shutil,ssl,subprocess,sys,tempfile
from pathlib import Path

ROOT=Path(__file__).resolve().parent.parent

def ssl_compat_data():
    source=getattr(ssl,'__file__',None)
    if not source:return []
    pem=Path(source).with_name('codex-rejected-cas.pem')
    return [str(pem)+os.pathsep+'.'] if pem.is_file() else []

def build(output=None,keep=False):
    output=Path(output or ROOT/'dist'/'StationUpdateWizard.exe');output.parent.mkdir(parents=True,exist_ok=True)
    work=Path(tempfile.mkdtemp(prefix='station-wizard-exe-'));dist=work/'dist';build_dir=work/'build'
    cmd=[sys.executable,'-m','PyInstaller','--noconfirm','--onefile','--console','--name','StationUpdateWizard',
         '--distpath',str(dist),'--workpath',str(build_dir),'--specpath',str(work),
         '--paths',str(ROOT),'--exclude-module','playwright','--exclude-module','tkinter',
         '--add-data',str(ROOT/'web')+os.pathsep+'web',
         '--add-data',str(ROOT/'vendor')+os.pathsep+'vendor',
         '--add-data',str(ROOT/'keys')+os.pathsep+'keys',
         '--add-data',str(ROOT/'manifest.json')+os.pathsep+'.',
         '--add-data',str(ROOT/'config.example.json')+os.pathsep+'.',
         '--add-data',str(ROOT/'start-root.ps1')+os.pathsep+'.',
         '--add-data',str(ROOT/'root-ics.ps1')+os.pathsep+'.']+sum([['--add-data',item] for item in ssl_compat_data()],[])+[
         str(ROOT/'wizard_exe.py')]
    try:
        subprocess.run(cmd,cwd=ROOT,check=True)
        built=dist/'StationUpdateWizard.exe'
        if not built.is_file():raise RuntimeError('PyInstaller не создал StationUpdateWizard.exe')
        shutil.copy2(built,output)
        digest=hashlib.sha256(output.read_bytes()).hexdigest()
        print(str(output));print(output.stat().st_size);print(digest)
        return output,digest
    finally:
        if not keep:shutil.rmtree(work,ignore_errors=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path);parser.add_argument('--keep',action='store_true');args=parser.parse_args();build(args.output,args.keep)

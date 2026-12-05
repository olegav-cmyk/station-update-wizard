"""Create a public ZIP from an explicit, reviewed file allowlist."""
import argparse,hashlib,json,re,zipfile
from pathlib import Path

def package(root,output):
    root=Path(root).resolve();output=Path(output).resolve()
    version=json.loads((root/'manifest.json').read_text(encoding='utf-8'))['version']
    html=(root/'web/index.html').read_text(encoding='utf-8')
    match=re.search(r'window\.WIZARD_VERSION\s*=\s*("[^"]+")\s*;',html)
    if not match or json.loads(match[1])!=version:raise ValueError('Frontend version differs from release manifest')
    names=json.loads((root/'PUBLIC_FILES.json').read_text(encoding='utf-8'))
    if not isinstance(names,list) or len(set(names))!=len(names):raise ValueError('Invalid public file list')
    files=[]
    for name in names:
        path=(root/name).resolve()
        if not path.is_relative_to(root) or not path.is_file() or any(x in name for x in ['PRIVATE','private-access','__pycache__']):raise ValueError('Unsafe or missing public file: '+name)
        files.append((name,path))
    checks={name:hashlib.sha256(path.read_bytes()).hexdigest() for name,path in files if name!='SHA256SUMS.txt'}
    (root/'SHA256SUMS.txt').write_text(''.join(digest+'  '+name+'\n' for name,digest in sorted(checks.items())),encoding='utf-8',newline='\n')
    output.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as archive:
        for name,path in files:archive.write(path,'station-update-wizard/'+name)
    with zipfile.ZipFile(output) as archive:
        if archive.testzip() is not None:raise ValueError('ZIP CRC verification failed')
        for name,digest in checks.items():
            if hashlib.sha256(archive.read('station-update-wizard/'+name)).hexdigest()!=digest:raise ValueError('ZIP hash mismatch: '+name)
    digest=hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_suffix(output.suffix+'.sha256').write_text(digest+'  '+output.name+'\n',encoding='utf-8')
    return {'files':len(files),'bytes':output.stat().st_size,'sha256':digest}

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('output',type=Path);args=parser.parse_args()
    print(json.dumps(package(Path(__file__).resolve().parent.parent,args.output)))

"""Standalone PyInstaller entry point; the source launcher remains run-wizard.cmd."""
import argparse,json,os,sys,urllib.request
from pathlib import Path

def internal(args):
    if args and args[0]=='-u':args=args[1:]
    if not args or args[0] not in ('--_root-server','--_phone-root'):return False
    mode=args.pop(0);parser=argparse.ArgumentParser();parser.add_argument('--session',required=True);options=parser.parse_args(args)
    if mode=='--_root-server':
        import root_server
        try:root_server.run(options.session)
        except Exception as error:root_server.record_failure(options.session,error);raise
    else:
        import phone_root
        from root_diagnostics import record_failure
        try:phone_root.run(options.session)
        except Exception as error:record_failure(options.session,error);raise
    return True

def existing(private,package):
    instance=private/'instance.json'
    if not instance.exists():return
    try:
        data=json.loads(instance.read_text(encoding='utf-8'));from lifecycle import endpoint
        url,token=endpoint(data);base='http://'+url.netloc
        try:
            request=urllib.request.Request(base+'/api/state',headers={'X-Wizard-Token':token})
            with urllib.request.urlopen(request,timeout=3) as response:state=json.load(response)
        except Exception:state={}
        if not state.get('version'):return
        version=json.loads((package/'manifest.json').read_text(encoding='utf-8')).get('version')
        if state['version']!=version:
            from lifecycle import restart_existing
            print('Обнаружен прежний сервер. Проверяю отсутствие операций и перезапускаю…',flush=True)
            try:restart_existing(data,package)
            except Exception as error:print(str(error),flush=True);raise SystemExit(2)
            return
        request=urllib.request.Request(base+'/api/login-url',headers={'X-Wizard-Token':token})
        with urllib.request.urlopen(request,timeout=3) as response:login=json.load(response)['url']
        from bootstrap import open_interface
        print('Найден работающий экземпляр мастера.',flush=True);open_interface(login);raise SystemExit(0)
    except SystemExit:raise
    except Exception:return

def main():
    if internal(sys.argv[1:]):return
    if not getattr(sys,'frozen',False):
        import bootstrap
        bootstrap.main();return
    private=Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'StationUpdateWizard'
    existing(private,Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parent)))
    import server
    server.main()

if __name__=='__main__':main()

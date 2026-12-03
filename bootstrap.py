"""Create an isolated application environment; no device operations here."""
import os,subprocess,sys,venv,json,urllib.request,urllib.parse,webbrowser,traceback
from pathlib import Path

def open_interface(url):
    print('\nОткройте мастер по ссылке:\n'+url,flush=True)
    try:
        if os.name=='nt':os.startfile(url)
        elif not webbrowser.open(url):print('Браузер не открылся автоматически. Скопируйте ссылку выше.',flush=True)
    except Exception:
        print('Не удалось открыть браузер автоматически. Скопируйте ссылку выше.',flush=True)

def main():
    print('Запуск мастера обновления Яндекс Станций…',flush=True)
    if sys.version_info<(3,11):raise SystemExit('Требуется Python 3.11 или новее.')
    package=Path(__file__).resolve().parent
    private=Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'StationUpdateWizard'
    instance=private/'instance.json'
    if instance.exists():
        try:
            url=json.loads(instance.read_text(encoding='utf-8'))['url'];parsed=urllib.parse.urlsplit(url)
            if parsed.scheme=='http' and parsed.hostname=='127.0.0.1':
                with urllib.request.urlopen(url,timeout=2) as response:html=response.read(65536).decode()
                if 'Мастер обновления' in html or 'content="Station Wizard"' in html:
                    token=urllib.parse.parse_qs(parsed.query).get('token',[''])[0]
                    request=urllib.request.Request('http://'+parsed.netloc+'/api/state',headers={'X-Wizard-Token':token})
                    try:
                        with urllib.request.urlopen(request,timeout=3) as response:state=json.load(response)
                    except Exception:state={}
                    version=json.loads((package/'manifest.json').read_text(encoding='utf-8')).get('version')
                    if state.get('version')!=version:
                        from lifecycle import restart_existing,RestartError
                        print('Обнаружен прежний сервер. Проверяю отсутствие операций и перезапускаю…',flush=True)
                        try:restart_existing(json.loads(instance.read_text(encoding='utf-8')),package)
                        except Exception as error:
                            print(str(error),flush=True);raise SystemExit(2)
                    else:print('Найден работающий экземпляр мастера.',flush=True);open_interface(url);return
        except Exception:pass
    folder=private/'venv'
    python=folder/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    if not python.exists():
        print('Создаю окружение Python. Первый запуск может занять несколько минут.',flush=True)
        venv.EnvBuilder(with_pip=True).create(folder)
    print('Проверяю зависимости…',flush=True)
    subprocess.run([str(python),'-m','pip','install','--disable-pip-version-check','-r',str(package/'requirements.txt')],check=True)
    print('Запускаю локальный сервер. Не закрывайте это окно во время операций.',flush=True)
    env=dict(os.environ,PYTHONIOENCODING='utf-8',PYTHONUTF8='1')
    subprocess.run([str(python),str(package/'server.py')],cwd=package,env=env,check=True)
if __name__=='__main__':
    try:main()
    except KeyboardInterrupt:print('\nЗапуск остановлен пользователем.')
    except Exception:
        private=Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'StationUpdateWizard'
        private.mkdir(parents=True,exist_ok=True);log=private/'launch-error.log'
        log.write_text(traceback.format_exc(),encoding='utf-8')
        print('\nНе удалось запустить мастер. Подробности ошибки: '+str(log),file=sys.stderr,flush=True)
        sys.exit(1)

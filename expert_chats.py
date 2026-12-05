"""Configure on-speaker chat selection without changing authorizations or restarting Bridge."""
import json,uuid
from core import Device,require,sha,save,Q
from applications import package_for

def settings(mode,title=''):
    require(mode in ['new','station','account','named'],'Выберите способ открытия чата.')
    require(isinstance(title,str),'Название чата должно быть текстом.')
    title=title.strip() if mode=='named' else ''
    require(mode!='named' or 0<len(title)<=512,'Укажите название чата длиной до 512 символов.')
    return {'mode':mode,**({'title':title} if title else {})}

def configure(app,host,mode,title=''):
    value=settings(mode,title);manifest=json.loads((package_for(app,host)/'manifest.json').read_text(encoding='utf-8'))
    require(manifest.get('expert_chat_revision')==1,'Сначала обновите Алису-Эксперт либо пересоберите выбранную сборку Bridge с поддержкой чатов.')
    folder=app.private/'application-backups'/uuid.uuid4().hex;folder.mkdir(parents=True)
    remote='/data/opt/alice-expert/chats-settings.json';temp=remote+'.wizard-'+folder.name
    with Device(app.coordinator.profiles[host]) as d:
        require(d.run('fw_printenv -n boot_to_recovery').strip()==b'0' and b'--updatesd' not in d.read(Q+'/launch.json'),'Сначала завершите обновление прошивки.')
        require(d.run('sha256sum /data/opt/quasar-bridge/app/bin/quasar-bridge').decode().split()[0]==manifest['binary_sha256'],'На колонке другая сборка Bridge. Сначала выполните обновление Эксперта.')
        before=d.run('if test -f '+remote+'; then cat '+remote+'; fi');(folder/'expert-chats.before.PRIVATE.json').write_bytes(before)
        save(folder/'expert-chats.new.PRIVATE.json',value);d.put(folder/'expert-chats.new.PRIVATE.json',temp)
        d.run('set -eu; test ! -L '+remote+'; chmod 600 '+temp+'; mv '+temp+' '+remote+'; sync')
        require(d.run('sha256sum '+remote).decode().split()[0]==sha(folder/'expert-chats.new.PRIVATE.json'),'Сохранение режима чатов не подтверждено.')
    return value

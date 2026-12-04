"""Research catalog; entries do not authorize firmware writes."""
SOURCE='https://github.com/Marker284/yandex-station-extended'
REVISION='9212b669a56feb98a0f73022b151fe442db46089'
MODELS=[
    {'name':'Станция Мини 2','ids':['YNDX-00020','YNDX-00021'],'status':'implemented','note':'Модельные адаптеры Root/OTA/SSH/Bridge реализованы; полный сброс и первичная установка через мастер ещё требуют аппаратного испытания.'},
    {'name':'Станция 2','ids':['YNDX-00051'],'status':'implemented','note':'Адаптер yandexmidi/UBIFS. Не путать с Миди и Android-платформой Макс.'},
    {'name':'Станция Мини 1','ids':['YNDX-0004'],'status':'research','note':'Зависимость от ревизии и заводской прошивки; в документации также отдельный USB-способ. Адаптера записи в мастере пока нет.'},
    {'name':'Станция Лайт 1','ids':['YNDX-00025'],'status':'research','note':'64-битное ядро при 32-битном userspace; возможность запуска статического ARM64 не доказывает совместимость OTA/Root.'},
    {'name':'Станция Миди','ids':[],'status':'research','note':'Другая разметка: eMMC/ext4. Нужен отдельный адаптер восстановления; проверки UBIFS неприменимы.'},
    {'name':'Станция Лайт 2 / Мини 3','ids':[],'status':'restricted','note':'На новых factory требуется отдельная модификация retail CA; прежний DNS-метод ограничен версиями.'},
    {'name':'Станция Мини 3 Про','ids':['YNDX-00652'],'status':'restricted','note':'В исходной документации частичная поддержка SSH для отдельных factory; универсальная запись не подтверждена.'},
    {'name':'Станция Макс / Макс с Zigbee','ids':['YNDX-0008','YNDX-00052'],'status':'research','note':'Android; открытый ADB не означает Root. Нужны собственные получение Root, автозапуск и адаптер OTA.'},
    {'name':'Станция 3 / Стрит / Хаб','ids':[],'status':'unverified','note':'Упоминаются в общем перечне исходного проекта; модельные шаги и совместимость мастера не подтверждены.'},
]
def public():
    from model_adapters import catalog
    return {'source':SOURCE,'revision':REVISION,'models':[{**m,'note':('Пользовательский цикл .369/Root/SSH/OTA/Bridge проверен на YNDX-00021; другие ревизии требуют испытания.' if m['name']=='Станция Мини 2' else m['note'])} for m in MODELS[:2]]+[{**m,'status':'experimental','note':'Эксперимент: '+m['note']} for m in catalog()]}

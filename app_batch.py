"""Bulk install/rebuild and remove for the station's programs checklist."""
from core import WizardError, require
from app_updates import NAMES

PROGRAMS = ['bridge', 'chatgpt', 'expert', 'amnezia', 'deepseek', 'gemini']
REMOVABLE = ['chatgpt', 'expert', 'amnezia', 'deepseek', 'gemini']
BRIDGE_DEPENDENT = ['chatgpt', 'expert', 'deepseek', 'gemini']
NEEDS_SETUP = {
    'chatgpt': 'требует входа — нажмите «Настроить…»',
    'expert': 'требует входа — нажмите «Настроить…»',
    'deepseek': 'нужен API-ключ или вход — нажмите «Настроить…»',
    'gemini': 'нужен API-ключ или вход — нажмите «Настроить…»',
    'amnezia': 'нужен VPN-конфиг — нажмите «Настроить VPN…»',
}


def installed_programs(app, host):
    info = app.coordinator.devices.get(host)
    if info is None:
        app.refresh([host])
        info = app.coordinator.devices.get(host, {})
    providers = {p.get('id'): p for p in info.get('programs', []) if isinstance(p, dict)}
    result = {key: bool(providers.get(key, {}).get('installed')) for key in ['chatgpt', 'expert', 'deepseek', 'gemini']}
    result['bridge'] = bool(info.get('bridge'))
    result['amnezia'] = any(p.get('id') == 'amnezia' for p in info.get('additional_programs', []) if isinstance(p, dict))
    return info, result


def _normalize(applications):
    require(isinstance(applications, list), 'Выберите программы.')
    require(all(isinstance(value, str) and value in PROGRAMS for value in applications), 'Неизвестная программа в списке.')
    selected = [name for name in PROGRAMS if name in applications]
    require(selected, 'Отметьте хотя бы одну программу.')
    return selected


def _summary(done, pending, failed, skipped=None):
    parts = []
    if done:
        parts.append('Готово: ' + ', '.join(done) + '.')
    if pending:
        parts.append('Требует настройки: ' + '; '.join(pending) + '.')
    if skipped:
        parts.append('Пропущено: ' + ', '.join(skipped) + '.')
    if failed:
        parts.append('Ошибки: ' + '; '.join(failed) + '.')
    return ' '.join(parts)


def run_batch(app, host, op, applications, confirmation=''):
    require(op in ['install', 'remove'], 'Неизвестное действие с программами.')
    require(bool(host) and host in app.coordinator.profiles, 'Сначала сохраните подключение к Станции.')
    selected = _normalize(applications)
    info, present = installed_programs(app, host)
    require(info.get('programs_verified') is True, 'Сначала сохраните и проверьте подключение к Станции.')
    if op == 'install':
        return _install(app, host, selected, present)
    require(confirmation == 'bulk', 'Подтвердите удаление выбранных программ.')
    return _remove(app, host, selected, present)


def _install(app, host, selected, present):
    from app_install import install_application
    from app_updates import update_application
    done, pending, failed = [], [], []
    need_bridge = 'bridge' in selected or any(name in BRIDGE_DEPENDENT for name in selected)
    bridge_ok = True
    if need_bridge:
        rebuilding = present['bridge']
        app.event('application', {'host': host, 'message': 'Quasar Bridge: ' + ('пересборка из комплекта мастера…' if rebuilding else 'установка из комплекта мастера…')})
        try:
            if rebuilding:
                update_application(app, host, 'bridge')
                done.append('Quasar Bridge (пересобран)')
            else:
                install_application(app, host, 'bridge', {})
                done.append('Quasar Bridge')
        except Exception as error:
            bridge_ok = False
            failed.append('Quasar Bridge: ' + str(error))
    for name in selected:
        if name == 'bridge':
            continue
        label = NAMES[name]
        if name in BRIDGE_DEPENDENT and not bridge_ok:
            failed.append(label + ': Quasar Bridge не установлен')
            continue
        if present.get(name):
            app.event('application', {'host': host, 'message': 'Обновление: ' + label + '…'})
            try:
                update_application(app, host, name)
                done.append(label)
            except Exception as error:
                failed.append(label + ': ' + str(error))
        else:
            pending.append(label + ' — ' + NEEDS_SETUP[name])
    summary = _summary(done, pending, failed)
    if failed and not done and not pending:
        raise WizardError(summary or 'Не удалось выполнить установку выбранных программ.')
    warning = ''
    if pending or failed:
        warning = summary
    if not summary:
        summary = 'Выбранные программы уже установлены.'
    return {'message': summary, 'warning': warning, 'done': done, 'pending': pending, 'failed': failed}


def _remove(app, host, selected, present):
    from removal import remove
    removable = [name for name in selected if name in REMOVABLE]
    require(removable, 'Quasar Bridge не удаляется этой операцией: отметьте программы для удаления.')
    removed, failed, skipped = [], [], []
    if 'bridge' in selected:
        skipped.append('Quasar Bridge (не удаляется)')
    for name in removable:
        label = NAMES[name]
        if not present.get(name):
            skipped.append(label + ' (не установлена)')
            continue
        app.event('application', {'host': host, 'message': 'Удаление: ' + label + '…'})
        try:
            remove(app, host, name, name)
            removed.append(label)
        except Exception as error:
            failed.append(label + ': ' + str(error))
    summary = _summary(removed, [], failed, skipped)
    if failed and not removed:
        raise WizardError(summary or 'Не удалось удалить выбранные программы.')
    warning = ''
    if failed or ('bridge' in selected):
        warning = summary
    if not summary:
        summary = 'Выбранные программы не установлены.'
    return {'message': summary, 'warning': warning, 'removed': removed, 'failed': failed, 'skipped': skipped}

# Компоненты Root-стенда

- Dropbear / dropbearkey — https://github.com/mkj/dropbear, лицензия DROPBEAR-LICENSE.
  ARM64-инструменты из проверенного маршрута первичной настройки; контрольные суммы в manifest.json.
- lite-kit — https://github.com/krevetkqqq/lite-kit, MIT, ревизия 65ae15297e393e45e98137433f2984883d6bcb84.
  Исходники загружаются при подготовке, SHA-256 ZIP закреплён в manifest.json. В комплект не входят прошивки.
- lite-kit-oauth.py — Yandex Station Extended, https://github.com/Marker284/yandex-station-extended,
  ревизия 1882bfd833f70feff36238feba7c86e0689af0b3. Загружается при подготовке Root, в ZIP не включён. Передаёт OAuth только выбранного устройства.
- Яндекс firmware и сертификаты принадлежат правообладателям. Root-маршрут экспериментальный,
  для собственного устройства и поддержанных ревизий; DNS/сброс выполняются владельцем.

Локальная интеграция: отдельный контроллер выбора цели, запрет OTA без явного разрешения
наблюдённой factory-версии, проверка образа, защищённый SSH по ключу и блокировка OTA.

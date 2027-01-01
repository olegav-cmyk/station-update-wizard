# Компоненты Root-стенда

- Dropbear / dropbearkey — https://github.com/mkj/dropbear, лицензия DROPBEAR-LICENSE.
  ARM64-инструменты из проверенного маршрута первичной настройки; контрольные суммы в manifest.json.
- Orion 64-bit SSH — Alpine Linux v3.24 main aarch64: dropbear 2026.95-r0, musl 1.2.6-r3,
  utmps-libs 0.1.3.3-r0, skalibs-libs 2.15.0.0-r0, zlib 1.4-r0. Установка в `/data/dropbear-pkg`
  с запуском через ld-musl loader и bind-mount `/etc/passwd`; версии, SHA-256 и лицензии — ORION-SSH-NOTICE.md.
  На живой Станции 3 установка 0.9.15 не проверялась; это отдельный экспериментальный комплект.
- lite-kit — https://github.com/krevetkqqq/lite-kit, MIT, ревизия 65ae15297e393e45e98137433f2984883d6bcb84.
  Исходники загружаются при подготовке, SHA-256 ZIP закреплён в manifest.json. В комплект не входят прошивки.
- lite-kit-oauth.py — Yandex Station Extended, https://github.com/Marker284/yandex-station-extended,
  ревизия 1882bfd833f70feff36238feba7c86e0689af0b3. Загружается при подготовке Root, в ZIP не включён. Передаёт OAuth только выбранного устройства.
- Прошивки `.369` загружаются из официальных OTA-пакетов на CDN/S3 Яндекса; ссылки, размер и SHA-256 закреплены в manifest.json.
  Дополнительные зеркала (`mirrors`) взяты из каталога lite-kit/yse-firmware; каждая загрузка сверяется с тем же размером и SHA-256.
- Яндекс firmware и сертификаты принадлежат правообладателям. Root-маршрут экспериментальный,
  для собственного устройства и поддержанных ревизий; DNS/сброс выполняются владельцем.

Локальная интеграция: отдельный контроллер выбора цели, запрет OTA без явного разрешения
наблюдённой factory-версии, проверка образа, защищённый SSH по ключу и блокировка OTA.

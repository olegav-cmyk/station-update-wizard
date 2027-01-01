# Сторонние компоненты

Собственный код мастера распространяется по MIT (LICENSE). Лицензия верхнего
уровня не заменяет лицензии включённых компонентов:

- Quasar Bridge и модификации интеграции: Apache-2.0. Исходный проект
  https://github.com/skrashevich/quasar-bridge . Полный патч, соответствующие
  исходники, лицензия и уведомления сохранены в `vendor/expert/`.
- Dropbear: лицензия Dropbear и включённых частей в `vendor/root/DROPBEAR-LICENSE`.
  Источники и контрольные суммы маршрута получения — `vendor/root/NOTICE.md`.
  Для экспериментального Orion 64-битного SSH добавлены неизменённые бинарники
  Alpine Linux v3.24 (dropbear 2026.95-r0, musl 1.2.6-r3, utmps-libs 0.1.3.3-r0,
  skalibs-libs 2.15.0.0-r0, zlib 1.4-r0); версии, SHA-256 APK и тексты лицензий —
  `vendor/root/ORION-SSH-NOTICE.md`.
- lite-kit: MIT, исходники скачиваются по закреплённому коммиту; в архив не входят
  прошивки Яндекса. `vendor/root/LITE-KIT-LICENSE`, `NOTICE.md`, `manifest.json`.
- AliceBridge backend v1.1 (4PDA, Xakep1993; основа lite-kit): MIT, `ota_format.py`
  адаптирован для проверки структуры ZIP/CPIO/SWUpdate/XZ; зеркала образов взяты из
  `firmware/catalog.json` lite-kit и архива `Marker284/yse-firmware` (размер и
  SHA-256 по-прежнему закреплены в `vendor/root/manifest.json`).
- AmneziaWG userspace proxy: лицензия WireGuard/AmneziaWG и зависимости MIT/BSD/
  Apache; полные тексты и закреплённые версии — `vendor/amnezia/LICENSE-*`,
  `NOTICE.md`, `manifest.json`. Это проверенная пользовательская сборка,
  а не обещание последнего официального релиза AmneziaWG.
- Акустический кодек Wi-Fi: Roboct424/ya-station-wifi-pairing, MIT;
  `vendor/wifi/LICENSE` и `NOTICE.md`.
- Изображения моделей: источники и права — `web/assets/SOURCES.md`.
- Протокол входа DeepSeek исследован по MIT-проекту
  https://github.com/deepseek-ai/deepseek-harness . Реализация в мастере собственная.
- Протокол Gemini Code Assist и опубликованные OAuth-идентификаторы installed app
  исследованы по https://github.com/google-gemini/gemini-cli (Google LLC,
  Apache-2.0). Используемые файлы: `oauth2.ts`, `setup.ts`, `server.ts`,
  `converter.ts`. Сохранён текст Apache-2.0 в `vendor/expert/UPSTREAM-LICENSE`.
  OAuth client secret установленного приложения опубликован upstream и не является
  персональным ключом владельца. Пользовательские refresh tokens в комплект не входят.

Зависимости Python устанавливаются отдельно по requirements.txt и сохраняют
свои лицензии. Торговые марки принадлежат владельцам. Мастер не является
официальным продуктом Яндекса, OpenAI, DeepSeek, Google или Amnezia.

- Протокол звуковой активации Яндекса и публичные идентификаторы приложений:
  https://github.com/gozaltech/alicectl/tree/e0b1438e63f407bc79992264d7d712f4cd3cb917
  (MIT). setup_account.py — собственная реализация протокола; пользовательские
  токены в комплект не входят.

- Алгоритмы новых моделей исследованы по yandex-station-extended, ревизия
  9212b669a56feb98a0f73022b151fe442db46089, Марк Писаренко (hackalice), CC BY 4.0.
  https://github.com/Marker284/yandex-station-extended ; в COMMUNITY_GUIDE.md
  приведены сокращённые адаптированные описания. Автоматика Python написана заново.
- Публичный корень AAA Certificate Services взят из закреплённого lite-kit,
  certs/root-aaa.pem. SHA-256 DER: d7a7a0fb5d7e2731d771e9484ebcdef71d5f0c3e0a2948782bc83ee0ea699ef4.
  В архиве нет приватного ключа этого корня. Применяется только к собственному CA
  целевой factory/retail после отдельного подтверждения.
- Пакет vendor/armv7 — Quasar Bridge 0.8.2 из тех же соответствующих исходников,
  с GOARCH=arm/GOARM=7. Лицензии, патч и corresponding-source.zip находятся в
  vendor/expert и в установочном архиве ARMv7. Скрипт сборки — tools/build_armv7.py.

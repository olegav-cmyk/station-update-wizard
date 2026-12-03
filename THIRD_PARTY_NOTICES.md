# Сторонние компоненты

Собственный код мастера распространяется по MIT (LICENSE). Лицензия верхнего
уровня не заменяет лицензии включённых компонентов:

- Quasar Bridge и модификации интеграции: Apache-2.0. Исходный проект
  https://github.com/skrashevich/quasar-bridge . Полный патч, соответствующие
  исходники, лицензия и уведомления сохранены в `vendor/expert/`.
- Dropbear: лицензия Dropbear и включённых частей в `vendor/root/DROPBEAR-LICENSE`.
  Источники и контрольные суммы маршрута получения — `vendor/root/NOTICE.md`.
- lite-kit: MIT, исходники скачиваются по закреплённому коммиту; в архив не входят
  прошивки Яндекса. `vendor/root/LITE-KIT-LICENSE`, `NOTICE.md`, `manifest.json`.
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

# Публикация на GitHub

Первичное размещение: приватный `olegav-cmyk/station-update-wizard`.
Открытие публичного доступа выполняется отдельным решением владельца.
Публикуйте только отдельный очищенный каталог этого проекта, а не общую рабочую
папку с колонками. Собственные резервные копии, config.json и PRIVATE-файлы
в репозиторий не входят. `.gitignore` дополняет проверенный список PUBLIC_FILES.json,
но не заменяет проверку содержимого перед первым commit.

Исходники и документация находятся в репозитории; готовые комплекты ZIP и их
`.sha256` прикладывайте к Releases. Версия 0.8.0 сохраняет отметку Pre-release:
реальная авторизация DeepSeek/Gemini и первичный Root других моделей ещё не проверены.
На YNDX-00021 первичный Root, OTA .369→.377 и установка помощников проверены ранее.
Экспериментальные модели 0.8.0 пока не имеют аппаратного подтверждения; инструкция
сообществу — NEW_MODELS_TESTING.md.
В описании релиза сохраните эти ограничения из NEW_ASSISTANTS.md/VERIFICATION.md.

Подготовленный локальный каталог использует ветку codex/public-release,
подключается к выбранному владельцем remote. Приватность репозитория проверяйте перед загрузкой. После создания
пустого репозитория в вашем аккаунте и проверки staged-файлов:

```powershell
git diff --cached --stat
git commit -m "Release Station Wizard 0.8.0"
git remote add origin https://github.com/YOUR_ACCOUNT/station-update-wizard.git
git push -u origin HEAD:main
git tag v0.8.0
git push origin v0.8.0
```

Замените YOUR_ACCOUNT на свой аккаунт. В Releases выберите тег v0.8.0 и прикрепите
готовый ZIP мастера и SHA-256. Пароли или токены не вставляйте в адрес remote.
В текущем комплекте есть бинарные компоненты; отдельный Bridge примерно26 МиБ,
поэтому загрузка всех файлов через браузерный Upload files неудобна: его лимит
25 МиБ на файл. Git CLI допускает файлы до100 МиБ. При дальнейших релизах бинарники
лучше выдавать через Releases, чтобы история репозитория не разрасталась.

Источники ограничений: [файлы GitHub](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github),
[Releases](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases).

Повторная упаковка из проверенного публичного дерева:

```powershell
python tools/package_release.py ../station-update-wizard-0.8.0.zip
```

Скрипт берёт только перечисленные файлы, обновляет SHA256SUMS, проверяет CRC и
хеши архива и записывает внешний `.sha256`. Изменения состава релиза требуют
явного обновления PUBLIC_FILES.json. Лицензии компонентов и соответствующие
исходники модифицированного Bridge сохраняйте в каждом выпуске.

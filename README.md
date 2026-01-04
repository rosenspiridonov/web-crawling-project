# Job Listings Tracker

Минимален уеб crawler за страници с обяви за работа. Уважава robots.txt, поддържа CLI и Flask UI, и записва резултати като JSON.

## Технологии
- Python 3
- requests
- BeautifulSoup4
- Flask

## Функционалност
- BFS crawl от seed URL + до N допълнителни страници от същия домейн
- Проверка на robots.txt и пропускане на забранени URL-и
- Извличане на: title, meta description, headings, links, text sample, word count, status_code, content_type, fetched_at
- Хевристично извличане на job обяви: title, company, location, date, link, short snippet
- JSON изход в `data/` + кратък console summary
- Ключова дума за броене на съвпадения
- Опция за игнориране на SSL грешки

## Setup
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Run (CLI)
```bash
python3 crawler.py https://example.com/jobs --max-pages 5 --keyword "python"
```

Пример с изходен файл и insecure режим:
```bash
python3 crawler.py https://example.com/jobs --max-pages 3 --output data/result.json --insecure --keyword "intern"
```

## Run (Flask UI)
```bash
python3 app.py
```

Отвори `http://127.0.0.1:5000` и използвай формата. JSON резултатите се записват в `data/`.

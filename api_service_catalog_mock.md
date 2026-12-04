# Каталог услуг (Mock) — API для frontend

Публичный моковый API каталога услуг (ТЗ §4.2.5 и §4.2.20). Позволяет собрать страницу каталога `/catalog`,
превью каталога на лендинге (6 карточек) и карточку бизнеса до запуска реальной БД-публикации и модерации.

Все эндпоинты публичные (авторизация не требуется). Все ошибки возвращаются в формате
`{"detail": "<текст на русском>"}`, поэтому существующий хелпер `api()` в `src/api.ts` автоматически превращает их
в `ApiError(status, detail)`. Показывайте `error.message` как есть.

> Все ответы содержат флаг `"is_mock": true` — по нему (до перехода на реальные данные) можно показывать пометку
> «Пример выдачи» (ТЗ §4.2.20.1).

---

## 1. Список категорий

`GET /api/market/categories`

Возвращает фиксированный список из 12 категорий в порядке показа по ТЗ §4.2.5.1.

**200**

```json
[
  { "slug": "beauty", "name": "Красота" },
  { "slug": "health", "name": "Медицина и здоровье" },
  { "slug": "sport", "name": "Спорт и фитнес" },
  { "slug": "auto", "name": "Авто" },
  { "slug": "repair", "name": "Ремонт и строительство" },
  { "slug": "education", "name": "Образование" },
  { "slug": "household", "name": "Бытовые услуги" },
  { "slug": "legal-finance", "name": "Юридические и финансовые услуги" },
  { "slug": "photo-video", "name": "Фото и видео" },
  { "slug": "leisure", "name": "Досуг" },
  { "slug": "pets", "name": "Животные" },
  { "slug": "other", "name": "Прочее" }
]
```

---

## 2. Список городов

`GET /api/market/cities`

Возвращает фиксированный список из 6 областных центров Беларуси (ТЗ §4.2.5.2).

**200**

```json
[
  { "slug": "minsk", "name": "Минск" },
  { "slug": "gomel", "name": "Гомель" },
  { "slug": "brest", "name": "Брест" },
  { "slug": "vitebsk", "name": "Витебск" },
  { "slug": "grodno", "name": "Гродно" },
  { "slug": "mogilev", "name": "Могилёв" }
]
```

---

## 3. Поиск и выдача каталога

`GET /api/market/search`

Используется как на странице `/catalog` (по умолчанию `limit=20`, кнопка «Показать ещё» запрашивает следующую
страницу), так и в блоке превью каталога на лендинге (`GET /api/market/search?limit=6`).

### Query-параметры

| Параметр   | Тип          | По умолчанию | Правило                                                                                   |
|------------|--------------|--------------|-------------------------------------------------------------------------------------------|
| `q`        | string       | —            | 0–100 символов. Поиск без учёта регистра по названию услуги, названию бизнеса, описанию и категории |
| `city`     | string       | —            | Слаг одного из 6 городов (`minsk`, `gomel`, `brest`, `vitebsk`, `grodno`, `mogilev`)       |
| `category` | string       | —            | Слаг одной из 12 категорий (`beauty`, `health`, `sport`, …)                               |
| `date`     | `YYYY-MM-DD` | —            | Дата в пределах 30 календарных дней от текущего дня (по `Europe/Minsk`). Исключает бизнесы, не работающие в этот день |
| `page`     | int          | `1`          | Номер страницы, от `1`                                                                    |
| `limit`    | int          | `20`         | Размер страницы, `1–20`. Для превью на лендинге передавайте `limit=6`                     |

### Сортировка выдачи (ТЗ §4.2.5.3, D40, D75)

1. Выделенные карточки (`is_promoted: true`) — первыми (при фильтре по `category` — выделенные в своей основной категории), по дате активации по возрастанию.
2. Бизнесы с рейтингом (`reviews_count >= 3`) — выше бизнесов без рейтинга (`reviews_count < 3`).
3. По `rating` по убыванию.
4. При равенстве — по `published_at` по убыванию.

### Ответ **200**

```json
{
  "items": [
    {
      "slug": "salon-len",
      "name": "Салон «Лён»",
      "city": { "slug": "minsk", "name": "Минск" },
      "address": "г. Минск, пр-т Независимости, 18",
      "description": "Стрижки, сложное окрашивание и уход за волосами в центре Минска. Работаем на профессиональной косметике, запись без предоплаты.",
      "cover_photo": "/landing/img/cat-hair.webp",
      "categories": [
        { "slug": "beauty", "name": "Красота" }
      ],
      "rating": 4.9,
      "reviews_count": 42,
      "min_price": "40.00",
      "services_preview": [
        { "id": 101, "title": "Женская стрижка", "duration_min": 60, "price": "55.00" },
        { "id": 102, "title": "Окрашивание в один тон", "duration_min": 120, "price": "130.00" },
        { "id": 103, "title": "Укладка на брашинг", "duration_min": 45, "price": "40.00" }
      ],
      "next_slot_at": "2026-12-05T08:30:00Z",
      "is_promoted": true,
      "is_mock": true
    }
  ],
  "total": 12,
  "page": 1,
  "limit": 6,
  "has_more": true,
  "date_filter_applied": true,
  "is_mock": true
}
```

### Поля ответа

| Поле                  | Тип               | Описание                                                                                      |
|-----------------------|-------------------|-----------------------------------------------------------------------------------------------|
| `items`               | array             | Карточки текущей страницы                                                                     |
| `total`               | int               | Всего найденных бизнесов по текущим фильтрам                                                  |
| `page`                | int               | Текущая страница                                                                              |
| `limit`               | int               | Размер страницы                                                                               |
| `has_more`            | bool              | Есть ли следующая страница (показывать кнопку «Показать ещё»)                                 |
| `date_filter_applied` | bool              | Применён ли фильтр по дате (в будущем при сбое Google станет `false` → показать предупреждение) |
| `is_mock`             | bool              | `true` для мокового каталога                                                                  |

### Поля карточки (`items[]`)

| Поле               | Тип                   | Описание                                                                                    |
|--------------------|-----------------------|---------------------------------------------------------------------------------------------|
| `slug`             | string                | Уникальный слаг бизнеса (ссылка на карточку `/b/:slug?src=catalog`)                         |
| `name`             | string                | Название бизнеса                                                                            |
| `city`             | `{ slug, name }`      | Город                                                                                       |
| `address`          | string                | Фактический адрес                                                                           |
| `description`      | string                | Описание бизнеса                                                                            |
| `cover_photo`      | string                | URL обложки (используются существующие ассеты из `public/landing/img/*.webp`)               |
| `categories`       | array                 | 1–3 категории (первая — основная)                                                           |
| `rating`           | float \| null         | Средний рейтинг с 1 знаком после запятой (форматировать как `4,9`). `null` при `< 3` отзывах — выводить бейдж «Новый» (ТЗ D32) |
| `reviews_count`    | int                   | Количество опубликованных отзывов                                                           |
| `min_price`        | decimal string (BYN)  | Минимальная цена услуги (форматировать `ru-RU`, например «от 40 BYN»)                       |
| `services_preview` | array                 | До 3 услуг для превью в карточке (`id`, `title`, `duration_min`, `price`)                   |
| `next_slot_at`     | ISO datetime (UTC) \| null | Ближайший свободный слот. Отображать в часовом поясе `Europe/Minsk`                    |
| `is_promoted`      | bool                  | Если `true`, показывать пометку «Реклама» (ТЗ D40)                                          |
| `is_mock`          | bool                  | `true`                                                                                      |

### Ошибки `GET /api/market/search`

| Status | `detail`                                        | Когда                                             |
|--------|-------------------------------------------------|---------------------------------------------------|
| 400    | «Неизвестный город»                             | `city` не входит в 6 областных центров            |
| 400    | «Неизвестная категория»                         | `category` не входит в 12 категорий               |
| 400    | «Дата должна быть в пределах 30 дней от сегодня»| `date` в прошлом или дальше чем на 30 дней вперёд |
| 422    | «Проверьте правильность заполнения полей»       | `page < 1`, `limit` вне `1..20`, `q` > 100 символов или неверный формат `date` |

---

## 4. Карточка бизнеса (Mock)

`GET /api/market/businesses/{slug}`

Возвращает полные моковые данные карточки бизнеса для предпросмотра страницы `/b/:slug`: все фотографии, полный список услуг и мастеров.

**200**

```json
{
  "slug": "salon-len",
  "name": "Салон «Лён»",
  "city": { "slug": "minsk", "name": "Минск" },
  "address": "г. Минск, пр-т Независимости, 18",
  "description": "Стрижки, сложное окрашивание и уход за волосами в центре Минска. Работаем на профессиональной косметике, запись без предоплаты.",
  "cover_photo": "/landing/img/cat-hair.webp",
  "photos": [
    "/landing/img/cat-hair.webp",
    "/landing/img/c-salon.webp"
  ],
  "categories": [
    { "slug": "beauty", "name": "Красота" }
  ],
  "rating": 4.9,
  "reviews_count": 42,
  "min_price": "40.00",
  "services": [
    { "id": 101, "title": "Женская стрижка", "duration_min": 60, "price": "55.00" },
    { "id": 102, "title": "Окрашивание в один тон", "duration_min": 120, "price": "130.00" },
    { "id": 103, "title": "Укладка на брашинг", "duration_min": 45, "price": "40.00" },
    { "id": 104, "title": "Восстанавливающий уход", "duration_min": 45, "price": "65.00" }
  ],
  "staff": [
    { "id": 1, "name": "Анна", "service_ids": [101, 102, 103] },
    { "id": 2, "name": "Мария", "service_ids": [101, 103, 104] }
  ],
  "next_slot_at": "2026-12-05T08:30:00Z",
  "is_promoted": true,
  "published_at": "2026-10-15T10:00:00Z",
  "is_mock": true
}
```

### Ошибки `GET /api/market/businesses/{slug}`

| Status | `detail`           | Когда                               |
|--------|--------------------|-------------------------------------|
| 404    | «Бизнес не найден» | Бизнес с таким `slug` не найден     |

---

## TypeScript типы и примеры вызовов (`src/api.ts`)

```ts
export type MarketCategory = { slug: string; name: string };
export type MarketCity = { slug: string; name: string };

export type MarketService = {
  id: number;
  title: string;
  duration_min: number;
  price: string;
};

export type MarketStaff = {
  id: number;
  name: string;
  service_ids: number[];
};

export type MarketBusinessCard = {
  slug: string;
  name: string;
  city: MarketCity;
  address: string;
  description: string;
  cover_photo: string;
  categories: MarketCategory[];
  rating: number | null;
  reviews_count: number;
  min_price: string;
  services_preview: MarketService[];
  next_slot_at: string | null;
  is_promoted: boolean;
  is_mock: boolean;
};

export type MarketBusinessDetail = Omit<MarketBusinessCard, "services_preview"> & {
  photos: string[];
  services: MarketService[];
  staff: MarketStaff[];
  published_at: string;
};

export type MarketSearchResponse = {
  items: MarketBusinessCard[];
  total: number;
  page: number;
  limit: number;
  has_more: boolean;
  date_filter_applied: boolean;
  is_mock: boolean;
};

export type MarketSearchParams = {
  q?: string;
  city?: string;
  category?: string;
  date?: string; // YYYY-MM-DD
  page?: number;
  limit?: number;
};

// Примеры использования:
const categories = await api<MarketCategory[]>("/market/categories");
const cities = await api<MarketCity[]>("/market/cities");

const params = new URLSearchParams({ city: "minsk", category: "beauty", limit: "6" });
const preview = await api<MarketSearchResponse>(`/market/search?${params}`);

const detail = await api<MarketBusinessDetail>("/market/businesses/salon-len");
```

---

## Замечания для frontend

- **Цены**: приходят как decimal string (`"55.00"`). Форматируйте через существующую утилиту в `ru-RU` (`55 BYN`, `1,5 BYN`).
- **Время**: `next_slot_at` и `published_at` приходят в UTC ISO-8601; конвертируйте в `Europe/Minsk` перед выводом.
- **Рейтинг**: если `rating === null` (0–2 отзыва), выводите бейдж **«Новый»** вместо звёзд/числа; если число — форматируйте с запятой (`4,9`).
- **Реклама**: при `is_promoted === true` показывайте бейдж **«Реклама»**.
- **Переход из каталога**: добавляйте `?src=catalog` к ссылке на `/b/:slug`, чтобы сохранить источник записи по ТЗ §4.2.7.1.
- **Совместимость**: контракт `/api/market/*` повторяет целевую схему ТЗ §4.2.5. Когда бэкенд переключится с моков на реальные таблицы БД, структура ответа сохранится (`is_mock` станет `false`).

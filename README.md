# TaskPilot

Vazifalarni oddiy tilda boshqarish uchun Telegram bot. Matn yoki ovozli xabar yozasiz —
*"Ertaga soat 10 da Alisherga hisobotni tayyorlash vazifasini ber, 1 soat oldin eslat"* —
bot vazifa yaratadi, mas'ul belgilaydi va eslatma qo'yadi.

- **Shaxsiy space** — har bir foydalanuvchida avtomatik ochiladi.
- **Jamoa spacelari** — taklif havolasi, rollar (owner / admin / member / viewer), Telegram guruhga bog'lash.
- **Eslatmalar** — oddiy xabar, ElevenLabs ovozli xabar, muhim vazifalar uchun Telegram qo'ng'iroq.
- **Agentsiz rejim** — `/new`, `/tasks`, `/space`, `/settings` buyruqlari OpenAI kalitisiz ham ishlaydi.

## Stack

Python 3.12+, aiogram 3, SQLAlchemy 2 (async) + Alembic, PostgreSQL, Redis, OpenAI (tool calling),
ElevenLabs (TTS/STT), PyrogramMod + py-tgcalls (qo'ng'iroqlar), Docker Compose.

## Tuzilma

```
app/
  bot/            routerlar, klaviaturalar, middleware'lar, FSM holatlari
  agent/          LLM client, tool sxemalari, orchestrator, system prompt
  services/       biznes-logika: tasks, spaces, permissions, reminders, vaqt
  db/             modellar, sessiya
  integrations/   STT, TTS, call provider
  scheduler/      eslatmalar, kechikkanlar, digest (alohida worker jarayoni)
  i18n/           uz, ru, en
userbot/          qo'ng'iroq servisi (PyrogramMod + py-tgcalls)
migrations/       Alembic
tests/
```

Handlerlar faqat servis funksiyalarini chaqiradi. Ruxsat tekshiruvi servis qatlamida (`app/services/permissions.py`),
agent tool'lari ham aynan shu servislar orqali ishlaydi.

## Ishga tushirish (Docker)

```bash
cp .env.example .env        # BOT_TOKEN va boshqa kalitlarni to'ldiring
docker compose up -d --build
```

Bu `postgres`, `redis`, `migrate` (alembic upgrade), `bot` va `worker` servislarini ko'taradi.
Qo'ng'iroq servisi alohida profilda: `docker compose --profile calls up -d userbot`.

## Lokal ishlab chiqish

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
docker compose up -d postgres redis
alembic upgrade head
python -m app              # bot
python -m app.scheduler    # eslatmalar worker'i (alohida terminalda)
pytest
ruff check . && ruff format --check .
```

Testlar standart holatda SQLite'da ishlaydi. Postgres'da tekshirish uchun:
`TEST_DATABASE_URL=postgresql+asyncpg://taskpilot:taskpilot@localhost:5455/taskpilot_test pytest`.

## Sozlamalar (.env)

| O'zgaruvchi | Tavsif |
|---|---|
| `BOT_TOKEN` | BotFather token (`TG_BOT_TOKEN` ham qabul qilinadi) |
| `ALLOWED_USERS` | Vergul bilan ajratilgan Telegram ID'lar. Bo'sh bo'lsa bot hamma uchun ochiq |
| `BOT_MODE` | `polling` yoki `webhook` (`WEBHOOK_URL`, `WEBHOOK_SECRET`, `WEBHOOK_PORT`) |
| `DATABASE_URL`, `REDIS_URL` | Ulanishlar |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | Agent uchun. Kalit bo'lmasa agent o'chadi, buyruqlar ishlayveradi |
| `STT_PROVIDER` | `auto` (ElevenLabs kaliti bo'lsa Scribe, bo'lmasa Whisper), `openai` yoki `elevenlabs` |
| `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID`, `ELEVENLABS_MODEL` | Ovozli eslatmalar va qo'ng'iroq audiosi (standart model `eleven_v3`) |
| `CALLS_ENABLED` | `true` bo'lsa qo'ng'iroq kanali yoqiladi |
| `USERBOT_API_ID`, `USERBOT_API_HASH` | my.telegram.org dan (`API_ID`/`API_HASH` ham qabul qilinadi) |
| `USERBOT_PHONE`, `USERBOT_SESSION`, `USERBOT_USERNAME` | Userbot akkaunti |
| `LLM_RATE_PER_MINUTE`, `TTS_RATE_PER_HOUR` | Foydalanuvchi bo'yicha limitlar |

## AI agent

Foydalanuvchi xabari GPT'ga tool'lar ro'yxati bilan yuboriladi: `create_task`, `list_tasks`, `update_task`,
`complete_task`, `delete_task`, `bulk_update`, `assign_task`, `add_reminder`, `list_members`, `list_spaces`,
`switch_space`, `summarize`.

- System promptda joriy vaqt, timezone, keyingi 7 kun sanalari, aktiv space va a'zolar beriladi — nisbiy
  vaqtlarni ("ertaga", "dushanba kuni") model shu asosda hisoblaydi.
- O'chirish va ko'plab vazifani o'zgartirish darhol bajarilmaydi: Redis'da 10 daqiqalik pending amal yaratiladi,
  foydalanuvchi inline tugma bilan tasdiqlaydi. Tugmani faqat so'rov egasi bosa oladi.
- Ism bir nechta a'zoga mos kelsa tool xato va variantlarni qaytaradi, agent aniqlashtiruvchi savol beradi.
- Sikl: ko'pi bilan 5 iteratsiya, umumiy timeout, har bir tool savepoint ichida bajariladi.
- Tarix: space bo'yicha oxirgi 10 xabar kontekstga olinadi, foydalanuvchi uchun 40 tadan eskisi o'chiriladi.
- LLM `LLMClient` protokoli orqali o'ralgan (`app/agent/llm.py`) — boshqa provayderga o'tish uchun bitta klass yetadi.

## Eslatmalar

Worker (`python -m app.scheduler`) har `SCHEDULER_INTERVAL` soniyada:

1. Muddati kelgan eslatmalarni `FOR UPDATE SKIP LOCKED` bilan oladi va `processing` statusiga o'tkazadi —
   bitta eslatma ikki marta yuborilmaydi. 10 daqiqadan ko'p `processing`da qolganlar qayta navbatga qo'yiladi.
2. Kanalni tanlaydi: `urgent` → qo'ng'iroq, `high` → ovoz (agar foydalanuvchi yoqqan bo'lsa), aks holda xabar.
   Kanal mavjud bo'lmasa pastroq kanalga tushadi (call → voice → message).
3. Jim soatlarda ovoz/qo'ng'iroq yuborilmaydi, xabar ovozsiz keladi (`urgent` uchun sozlamada istisno bor).
4. Kechikkan vazifalar haqida mas'ulga va (jamoa spaceda) yaratuvchiga bir marta xabar beradi.
5. Belgilangan vaqtda ertalabki digest yuboradi (bugungi va kechikkan vazifalar).

Takroriy vazifalar RRULE bilan saqlanadi. Vazifa bajarilganda keyingisi foydalanuvchi timezone'ida hisoblanib
(DST hisobga olinadi) avtomatik yaratiladi, eslatmalar ham ko'chiriladi.

TTS audio `cache/audio` papkasida matn xeshi bo'yicha saqlanadi va ffmpeg bilan OGG/Opus'ga o'giriladi.

## Qo'ng'iroqlar (userbot)

Telegram Bot API botlarga qo'ng'iroq qilishga ruxsat bermaydi, shuning uchun qo'ng'iroqni alohida
Telegram akkaunt (userbot) qiladi:

```
worker ──rpush──▶ calls:queue ──▶ userbot (PyrogramMod + py-tgcalls) ──rpush──▶ calls:results ──▶ worker
```

- Userbot ElevenLabs'da tayyorlangan audioni qo'ng'iroqda ijro etadi va natijani qaytaradi:
  `answered`, `no_answer`, `declined`, `failed`.
- Javob bo'lmasa `CALL_RETRY_MINUTES`dan keyin qayta uriniladi (jami `CALL_MAX_ATTEMPTS` marta),
  keyin oddiy xabar yuboriladi.
- `CALLS_ENABLED=false` bo'lsa tizim voice + message bilan ishlayveradi.

### Sozlash

1. Alohida Telegram akkaunt oching (asosiy akkauntingizni ishlatmang).
2. my.telegram.org dan `api_id` va `api_hash` oling, `.env`ga yozing, `USERBOT_PHONE`ni kiriting.
3. Sessiya yarating (SMS/Telegram kodi so'raladi):
   ```bash
   pip install -e ".[userbot]"
   python -m userbot.login
   ```
   Chiqqan satrni `.env`dagi `USERBOT_SESSION`ga qo'ying, `USERBOT_USERNAME`ga akkaunt username'ini yozing.
4. `CALLS_ENABLED=true` qilib `docker compose --profile calls up -d userbot`.
5. Foydalanuvchi botda `/settings → 📞 Qo'ng'iroq`ni yoqadi va userbot akkauntini kontaktga qo'shadi yoki
   unga bir marta yozadi. Aks holda Telegram maxfiylik sozlamalari sabab qo'ng'iroq o'tmaydi.

### Xavflar

- Userbot — oddiy foydalanuvchi akkaunti orqali avtomatlashtirish. Bu Telegram ToS'ning kulrang hududi:
  akkaunt cheklanishi yoki bloklanishi mumkin, ayniqsa ko'p notanish odamlarga qo'ng'iroq qilinsa.
- Sessiya satri akkauntga to'liq kirish beradi — uni hech kimga bermang, repoga qo'shmang.
- py-tgcalls Telegram ichki protokoliga bog'liq; Telegram yangilanganda vaqtincha ishlamay qolishi mumkin.

### Alternativa

`CallProvider` protokoli (`app/integrations/call_provider.py`) orqali boshqa provayder ulash mumkin —
masalan ElevenLabs Conversational AI + Twilio orqali oddiy telefon raqamga qo'ng'iroq. Buning uchun
`request_call` va `fetch_results` metodlarini amalga oshiruvchi klass yozib, `make_call_provider`da
tanlash kifoya; worker logikasi o'zgarmaydi.

## Qarorlar

- **Scheduler**: APScheduler/arq o'rniga DB'ni so'rovchi oddiy worker. Eslatmalar jadvalning o'zida turadi,
  shuning uchun restartda hech narsa yo'qolmaydi, alohida jobstore kerak emas. Bir vaqtda faqat bitta
  tick ishlashi uchun Redis lock ishlatiladi.
- **Kanal eskalatsiyasi** eslatma yaratilganda emas, yuborilayotganda hisoblanadi — foydalanuvchi sozlamalarni
  o'zgartirsa, eski eslatmalar ham yangi sozlamaga bo'ysunadi.
- **Mas'ul ko'rsatilmasa** vazifa yaratuvchining o'ziga biriktiriladi.
- **Eslatma vaqti** muddat o'zgarsa shuncha siljiydi; mas'ul o'zgarsa yangi mas'ulga o'tadi.
- **Taklif havolalari** 7 kun amal qiladi. Admin faqat member/viewer taklif qila oladi, admin taklifini faqat owner yaratadi.
- **Shaxsiy space**ni o'chirib, undan chiqib yoki taklif yaratib bo'lmaydi.
- **Vaqt formatlari** (`/new`): `18:30` (o'tib ketgan bo'lsa ertaga), `25.12 10:00`, `2026-12-25 10:00`.
  `18.30` vaqt sifatida o'qiladi; nuqtali yilsiz sana uchun `25/12` yozing.
- **Digest** o'z vaqtidan 3 soatdan ko'p kechiksa (masalan worker o'chiq bo'lgan) o'sha kun yuborilmaydi.
- **ALLOWED_USERS** bo'sh bo'lmasa, ro'yxatda yo'q odamlar botdan foydalana olmaydi (taklif havolasi bilan ham).
- **Ovoz modellari**: Whisper o'zbekcha nutqni yomon taniydi, Scribe esa aniq. Shuning uchun `auto` rejimda
  ElevenLabs kaliti bo'lsa STT Scribe orqali ishlaydi. TTS uchun `eleven_v3` tanlangan: `multilingual_v2`
  o'zbekcha matnni kirillchaga yaqin talaffuz qiladi.
- **Agent modeli**: standart `gpt-5.4-mini`. Real sinovda `gpt-4o-mini` hafta kunlarini adashtirdi va
  ikki xil "Aziz"dan birini o'zi tanlab oldi; `gpt-5.4-mini` aniqlik so'radi. `OPENAI_MODEL` bilan almashtirish mumkin.

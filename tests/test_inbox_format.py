"""Offline v1.1.0 golden fixtures from the versioned design review.

The 18 synthetic design scenarios are normalized to the single direct HH
source. Duplicates already confirmed upstream are represented once, as in the
canonical design renderer. No import or file dependency on design PR #2.
"""
import json
from unittest import TestCase
from hhru_bot.inbox_format import render


CASES = json.loads(r"""[
  {
    "id": "R01",
    "time": "13:15",
    "events": [
      {
        "event_id": "demo-1",
        "type": "rejection",
        "employer": "Компания А",
        "vacancy": "Python Developer",
        "time": "13:20",
        "sources": [
          "HH"
        ],
        "action": "Ответ не нужен."
      }
    ],
    "expected": "<b>❌ Отказ · 13:15</b>\n\n<b>Работодатель:</b> Компания А\n<b>Вакансия:</b> Python Developer\n<b>Причина:</b> Не указана.\n<b>Что требуется:</b> Ответ не нужен.\n<b>Источник:</b> HH"
  },
  {
    "id": "R02",
    "time": "13:20",
    "events": [
      {
        "event_id": "demo-2",
        "type": "vacancy_closed",
        "employer": "Компания Б",
        "vacancy": "Backend Developer",
        "time": "13:20",
        "sources": [
          "HH"
        ],
        "action": "Ответ не нужен.",
        "content": "Позиция закрыта.",
        "reason": "Позиция закрыта."
      }
    ],
    "expected": "<b>❌ Отказ · 13:20</b>\n\n<b>Работодатель:</b> Компания Б\n<b>Вакансия:</b> Backend Developer\n<b>Что изменилось:</b> Позиция закрыта.\n<b>Причина:</b> Позиция закрыта.\n<b>Что требуется:</b> Ответ не нужен.\n<b>Источник:</b> HH"
  },
  {
    "id": "R03",
    "time": "13:21",
    "events": [
      {
        "event_id": "demo-3",
        "type": "vacancy_archived",
        "employer": "Компания В",
        "vacancy": "Data Engineer",
        "time": "13:20",
        "sources": [
          "HH"
        ],
        "action": "Ответ не нужен.",
        "content": "Вакансия архивирована."
      }
    ],
    "expected": "<b>❌ Отказ · 13:21</b>\n\n<b>Работодатель:</b> Компания В\n<b>Вакансия:</b> Data Engineer\n<b>Что изменилось:</b> Вакансия архивирована.\n<b>Причина:</b> Не указана.\n<b>Что требуется:</b> Ответ не нужен.\n<b>Источник:</b> HH"
  },
  {
    "id": "R04",
    "time": "13:30",
    "events": [
      {
        "event_id": "demo-4",
        "type": "rejection",
        "employer": "Компания А",
        "vacancy": "Python Developer",
        "time": "13:10",
        "sources": [
          "HH"
        ],
        "action": "Ответ не нужен."
      },
      {
        "event_id": "demo-5",
        "type": "vacancy_closed",
        "employer": "Компания Б",
        "vacancy": "Backend Developer",
        "time": "13:21",
        "sources": [
          "HH"
        ],
        "action": "Ответ не нужен.",
        "reason": "Позиция закрыта."
      }
    ],
    "expected": "<b>2️⃣ ❌ Отказы · 13:30</b>\n\n<b>01 · 13:10</b>\n<b>Работодатель:</b> Компания А\n<b>Вакансия:</b> Python Developer\n<b>Причина:</b> Не указана.\n<b>Что требуется:</b> Ответ не нужен.\n<b>Источник:</b> HH\n\n<b>02 · 13:21</b>\n<b>Работодатель:</b> Компания Б\n<b>Вакансия:</b> Backend Developer\n<b>Причина:</b> Позиция закрыта.\n<b>Что требуется:</b> Ответ не нужен.\n<b>Источник:</b> HH"
  },
  {
    "id": "R05",
    "time": "13:30",
    "events": [
      {
        "event_id": "demo-6",
        "type": "rejection",
        "employer": "Компания Г",
        "vacancy": "Data Analyst",
        "time": "13:10",
        "sources": [
          "HH"
        ],
        "action": "Ответ не нужен."
      },
      {
        "event_id": "demo-7",
        "type": "rejection",
        "employer": "Компания Г",
        "vacancy": "ML Engineer",
        "time": "13:18",
        "sources": [
          "HH"
        ],
        "action": "Ответ не нужен."
      },
      {
        "event_id": "demo-8",
        "type": "rejection",
        "employer": "Компания Г",
        "vacancy": "Data Engineer",
        "time": "13:21",
        "sources": [
          "HH"
        ],
        "action": "Ответ не нужен."
      }
    ],
    "expected": "<b>3️⃣ ❌ Отказы · 13:30</b>\n\n<b>01 · 13:10</b>\n<b>Работодатель:</b> Компания Г\n<b>Вакансия:</b> Data Analyst\n<b>Причина:</b> Не указана.\n<b>Что требуется:</b> Ответ не нужен.\n<b>Источник:</b> HH\n\n<b>02 · 13:18</b>\n<b>Работодатель:</b> Компания Г\n<b>Вакансия:</b> ML Engineer\n<b>Причина:</b> Не указана.\n<b>Что требуется:</b> Ответ не нужен.\n<b>Источник:</b> HH\n\n<b>03 · 13:21</b>\n<b>Работодатель:</b> Компания Г\n<b>Вакансия:</b> Data Engineer\n<b>Причина:</b> Не указана.\n<b>Что требуется:</b> Ответ не нужен.\n<b>Источник:</b> HH"
  },
  {
    "id": "R06",
    "time": "14:25",
    "events": [
      {
        "event_id": "demo-9",
        "type": "rejection",
        "employer": "Компания Д",
        "vacancy": "ML Engineer",
        "time": "14:25",
        "sources": [
          "HH"
        ],
        "action": "Ответ не нужен.",
        "reason": "Выбрали другого кандидата."
      }
    ],
    "expected": "<b>❌ Отказ · 14:25</b>\n\n<b>Работодатель:</b> Компания Д\n<b>Вакансия:</b> ML Engineer\n<b>Причина:</b> Выбрали другого кандидата.\n<b>Что требуется:</b> Ответ не нужен.\n<b>Источник:</b> HH"
  },
  {
    "id": "M01",
    "time": "13:26",
    "events": [
      {
        "event_id": "demo-10",
        "type": "employer_question",
        "employer": "Компания Е",
        "vacancy": "QA Python Engineer",
        "time": "13:26",
        "sources": [
          "HH"
        ],
        "action": "Подтвердить зарплатные ожидания.",
        "content": "Уточняют, готовы ли вы на 80 000 ₽."
      }
    ],
    "expected": "<b>💬 Новое сообщение · 13:26</b>\n\n<b>Работодатель:</b> Компания Е\n<b>Вакансия:</b> QA Python Engineer\n<b>Что написали:</b> Уточняют, готовы ли вы на 80 000 ₽.\n<b>Что требуется:</b> Подтвердить зарплатные ожидания.\n<b>Источник:</b> HH"
  },
  {
    "id": "M02",
    "time": "13:28",
    "events": [
      {
        "event_id": "demo-11",
        "type": "recruiter_message",
        "employer": "Компания Ж",
        "vacancy": "Backend Developer",
        "time": "13:28",
        "sources": [
          "HH"
        ],
        "action": "Ответить при заинтересованности.",
        "content": "Уточнил, актуален ли поиск."
      }
    ],
    "expected": "<b>💬 Новое сообщение · 13:28</b>\n\n<b>Работодатель:</b> Компания Ж\n<b>Вакансия:</b> Backend Developer\n<b>Что написали:</b> Уточнил, актуален ли поиск.\n<b>Что требуется:</b> Ответить при заинтересованности.\n<b>Источник:</b> HH"
  },
  {
    "id": "M03",
    "time": "13:29",
    "events": [
      {
        "event_id": "demo-12",
        "type": "under_review",
        "employer": "Компания З",
        "vacancy": "Data Engineer",
        "time": "13:29",
        "sources": [
          "HH"
        ],
        "action": "Ожидать решения.",
        "content": "Резюме передано руководителю. Ответят, если опыт подойдёт."
      }
    ],
    "expected": "<b>💬 Новое сообщение · 13:29</b>\n\n<b>Работодатель:</b> Компания З\n<b>Вакансия:</b> Data Engineer\n<b>Что написали:</b> Резюме передано руководителю. Ответят, если опыт подойдёт.\n<b>Что требуется:</b> Ожидать решения.\n<b>Источник:</b> HH"
  },
  {
    "id": "M04",
    "time": "13:30",
    "events": [
      {
        "event_id": "demo-13",
        "type": "employer_question",
        "employer": "Компания Е",
        "vacancy": "QA Python Engineer",
        "time": "13:26",
        "sources": [
          "HH"
        ],
        "action": "Ответить.",
        "content": "Уточняют зарплату."
      },
      {
        "event_id": "demo-14",
        "type": "recruiter_message",
        "employer": "Компания Ж",
        "vacancy": "Backend Developer",
        "time": "13:28",
        "sources": [
          "HH"
        ],
        "action": "Ответить при интересе.",
        "content": "Уточнил, актуален ли поиск."
      }
    ],
    "expected": "<b>2️⃣ 💬 Новые сообщения · 13:30</b>\n\n<b>01 · 13:26</b>\n<b>Работодатель:</b> Компания Е\n<b>Вакансия:</b> QA Python Engineer\n<b>Что написали:</b> Уточняют зарплату.\n<b>Что требуется:</b> Ответить.\n<b>Источник:</b> HH\n\n<b>02 · 13:28</b>\n<b>Работодатель:</b> Компания Ж\n<b>Вакансия:</b> Backend Developer\n<b>Что написали:</b> Уточнил, актуален ли поиск.\n<b>Что требуется:</b> Ответить при интересе.\n<b>Источник:</b> HH"
  },
  {
    "id": "M05",
    "time": "13:30",
    "events": [
      {
        "event_id": "demo-15",
        "type": "employer_question",
        "employer": "Компания А",
        "vacancy": "Python Developer",
        "time": "13:15",
        "sources": [
          "HH"
        ],
        "action": "Ответить.",
        "content": "Просят кратко описать опыт."
      },
      {
        "event_id": "demo-16",
        "type": "recruiter_message",
        "employer": "Компания Б",
        "vacancy": "Data Engineer",
        "time": "13:21",
        "sources": [
          "HH"
        ],
        "action": "Ответить.",
        "content": "Уточняет доступность."
      },
      {
        "event_id": "demo-17",
        "type": "under_review",
        "employer": "Компания В",
        "vacancy": "QA Engineer",
        "time": "13:26",
        "sources": [
          "HH"
        ],
        "action": "Ожидать ответа.",
        "content": "Резюме на рассмотрении."
      }
    ],
    "expected": "<b>3️⃣ 💬 Новые сообщения · 13:30</b>\n\n<b>01 · 13:15</b>\n<b>Работодатель:</b> Компания А\n<b>Вакансия:</b> Python Developer\n<b>Что написали:</b> Просят кратко описать опыт.\n<b>Что требуется:</b> Ответить.\n<b>Источник:</b> HH\n\n<b>02 · 13:21</b>\n<b>Работодатель:</b> Компания Б\n<b>Вакансия:</b> Data Engineer\n<b>Что написали:</b> Уточняет доступность.\n<b>Что требуется:</b> Ответить.\n<b>Источник:</b> HH\n\n<b>03 · 13:26</b>\n<b>Работодатель:</b> Компания В\n<b>Вакансия:</b> QA Engineer\n<b>Что написали:</b> Резюме на рассмотрении.\n<b>Что требуется:</b> Ожидать ответа.\n<b>Источник:</b> HH"
  },
  {
    "id": "M06",
    "time": "17:00",
    "events": [
      {
        "event_id": "demo-18",
        "type": "employer_question",
        "employer": "Компания Н",
        "vacancy": "Тестовая вакансия 1",
        "time": "16:20",
        "sources": [
          "HH"
        ],
        "action": "Ответить.",
        "content": "Просят подтвердить заинтересованность."
      },
      {
        "event_id": "demo-19",
        "type": "employer_question",
        "employer": "Компания Н",
        "vacancy": "Тестовая вакансия 2",
        "time": "16:21",
        "sources": [
          "HH"
        ],
        "action": "Ответить.",
        "content": "Просят подтвердить заинтересованность."
      },
      {
        "event_id": "demo-20",
        "type": "employer_question",
        "employer": "Компания Н",
        "vacancy": "Тестовая вакансия 3",
        "time": "16:22",
        "sources": [
          "HH"
        ],
        "action": "Ответить.",
        "content": "Просят подтвердить заинтересованность."
      },
      {
        "event_id": "demo-21",
        "type": "employer_question",
        "employer": "Компания Н",
        "vacancy": "Тестовая вакансия 4",
        "time": "16:23",
        "sources": [
          "HH"
        ],
        "action": "Ответить.",
        "content": "Просят подтвердить заинтересованность."
      },
      {
        "event_id": "demo-22",
        "type": "employer_question",
        "employer": "Компания Н",
        "vacancy": "Тестовая вакансия 5",
        "time": "16:24",
        "sources": [
          "HH"
        ],
        "action": "Ответить.",
        "content": "Просят подтвердить заинтересованность."
      },
      {
        "event_id": "demo-23",
        "type": "employer_question",
        "employer": "Компания Н",
        "vacancy": "Тестовая вакансия 6",
        "time": "16:25",
        "sources": [
          "HH"
        ],
        "action": "Ответить.",
        "content": "Просят подтвердить заинтересованность."
      },
      {
        "event_id": "demo-24",
        "type": "employer_question",
        "employer": "Компания Н",
        "vacancy": "Тестовая вакансия 7",
        "time": "16:26",
        "sources": [
          "HH"
        ],
        "action": "Ответить.",
        "content": "Просят подтвердить заинтересованность."
      },
      {
        "event_id": "demo-25",
        "type": "employer_question",
        "employer": "Компания Н",
        "vacancy": "Тестовая вакансия 8",
        "time": "16:27",
        "sources": [
          "HH"
        ],
        "action": "Ответить.",
        "content": "Просят подтвердить заинтересованность."
      },
      {
        "event_id": "demo-26",
        "type": "employer_question",
        "employer": "Компания Н",
        "vacancy": "Тестовая вакансия 9",
        "time": "16:28",
        "sources": [
          "HH"
        ],
        "action": "Ответить.",
        "content": "Просят подтвердить заинтересованность."
      },
      {
        "event_id": "demo-27",
        "type": "employer_question",
        "employer": "Компания Н",
        "vacancy": "Тестовая вакансия 10",
        "time": "16:29",
        "sources": [
          "HH"
        ],
        "action": "Ответить.",
        "content": "Просят подтвердить заинтересованность."
      },
      {
        "event_id": "demo-28",
        "type": "employer_question",
        "employer": "Компания Н",
        "vacancy": "Тестовая вакансия 11",
        "time": "16:30",
        "sources": [
          "HH"
        ],
        "action": "Ответить.",
        "content": "Просят подтвердить заинтересованность."
      },
      {
        "event_id": "demo-29",
        "type": "employer_question",
        "employer": "Компания Н",
        "vacancy": "Тестовая вакансия 12",
        "time": "16:31",
        "sources": [
          "HH"
        ],
        "action": "Ответить.",
        "content": "Просят подтвердить заинтересованность."
      }
    ],
    "expected": "<b>1️⃣2️⃣ 💬 Новые сообщения · 17:00</b>\n\n<b>01 · 16:20</b>\n<b>Работодатель:</b> Компания Н\n<b>Вакансия:</b> Тестовая вакансия 1\n<b>Что написали:</b> Просят подтвердить заинтересованность.\n<b>Что требуется:</b> Ответить.\n<b>Источник:</b> HH\n\n<b>02 · 16:21</b>\n<b>Работодатель:</b> Компания Н\n<b>Вакансия:</b> Тестовая вакансия 2\n<b>Что написали:</b> Просят подтвердить заинтересованность.\n<b>Что требуется:</b> Ответить.\n<b>Источник:</b> HH\n\n<b>03 · 16:22</b>\n<b>Работодатель:</b> Компания Н\n<b>Вакансия:</b> Тестовая вакансия 3\n<b>Что написали:</b> Просят подтвердить заинтересованность.\n<b>Что требуется:</b> Ответить.\n<b>Источник:</b> HH\n\n<b>04 · 16:23</b>\n<b>Работодатель:</b> Компания Н\n<b>Вакансия:</b> Тестовая вакансия 4\n<b>Что написали:</b> Просят подтвердить заинтересованность.\n<b>Что требуется:</b> Ответить.\n<b>Источник:</b> HH\n\n<b>05 · 16:24</b>\n<b>Работодатель:</b> Компания Н\n<b>Вакансия:</b> Тестовая вакансия 5\n<b>Что написали:</b> Просят подтвердить заинтересованность.\n<b>Что требуется:</b> Ответить.\n<b>Источник:</b> HH\n\n<b>06 · 16:25</b>\n<b>Работодатель:</b> Компания Н\n<b>Вакансия:</b> Тестовая вакансия 6\n<b>Что написали:</b> Просят подтвердить заинтересованность.\n<b>Что требуется:</b> Ответить.\n<b>Источник:</b> HH\n\n<b>07 · 16:26</b>\n<b>Работодатель:</b> Компания Н\n<b>Вакансия:</b> Тестовая вакансия 7\n<b>Что написали:</b> Просят подтвердить заинтересованность.\n<b>Что требуется:</b> Ответить.\n<b>Источник:</b> HH\n\n<b>08 · 16:27</b>\n<b>Работодатель:</b> Компания Н\n<b>Вакансия:</b> Тестовая вакансия 8\n<b>Что написали:</b> Просят подтвердить заинтересованность.\n<b>Что требуется:</b> Ответить.\n<b>Источник:</b> HH\n\n<b>09 · 16:28</b>\n<b>Работодатель:</b> Компания Н\n<b>Вакансия:</b> Тестовая вакансия 9\n<b>Что написали:</b> Просят подтвердить заинтересованность.\n<b>Что требуется:</b> Ответить.\n<b>Источник:</b> HH\n\n<b>10 · 16:29</b>\n<b>Работодатель:</b> Компания Н\n<b>Вакансия:</b> Тестовая вакансия 10\n<b>Что написали:</b> Просят подтвердить заинтересованность.\n<b>Что требуется:</b> Ответить.\n<b>Источник:</b> HH\n\n<b>11 · 16:30</b>\n<b>Работодатель:</b> Компания Н\n<b>Вакансия:</b> Тестовая вакансия 11\n<b>Что написали:</b> Просят подтвердить заинтересованность.\n<b>Что требуется:</b> Ответить.\n<b>Источник:</b> HH\n\n<b>12 · 16:31</b>\n<b>Работодатель:</b> Компания Н\n<b>Вакансия:</b> Тестовая вакансия 12\n<b>Что написали:</b> Просят подтвердить заинтересованность.\n<b>Что требуется:</b> Ответить.\n<b>Источник:</b> HH"
  },
  {
    "id": "O01",
    "time": "15:10",
    "events": [
      {
        "event_id": "demo-30",
        "type": "invitation",
        "employer": "Компания И",
        "vacancy": "Python Developer",
        "time": "15:10",
        "sources": [
          "HH"
        ],
        "action": "Согласовать время.",
        "content": "Приглашают на HR-скрининг."
      }
    ],
    "expected": "<b>📅 Приглашение · 15:10</b>\n\n<b>Работодатель:</b> Компания И\n<b>Вакансия:</b> Python Developer\n<b>Что написали:</b> Приглашают на HR-скрининг.\n<b>Что требуется:</b> Согласовать время.\n<b>Источник:</b> HH"
  },
  {
    "id": "O02",
    "time": "15:20",
    "events": [
      {
        "event_id": "demo-31",
        "type": "test_assignment",
        "employer": "Компания К",
        "vacancy": "Backend Developer",
        "time": "15:20",
        "sources": [
          "HH"
        ],
        "action": "Ознакомиться и подтвердить срок.",
        "content": "Прислали задание.",
        "deadline": "31 декабря, 18:00"
      }
    ],
    "expected": "<b>📝 Тестовое задание · 15:20</b>\n\n<b>Работодатель:</b> Компания К\n<b>Вакансия:</b> Backend Developer\n<b>Что написали:</b> Прислали задание.\n<b>Срок:</b> 31 декабря, 18:00\n<b>Что требуется:</b> Ознакомиться и подтвердить срок.\n<b>Источник:</b> HH"
  },
  {
    "id": "O03",
    "time": "15:30",
    "events": [
      {
        "event_id": "demo-32",
        "type": "meeting_rescheduled",
        "employer": "Компания Л",
        "vacancy": "ML Engineer",
        "time": "15:30",
        "sources": [
          "HH"
        ],
        "action": "Подтвердить новое время.",
        "content": "Встречу перенесли на 30 декабря, 14:00."
      }
    ],
    "expected": "<b>🔄 Изменение встречи · 15:30</b>\n\n<b>Работодатель:</b> Компания Л\n<b>Вакансия:</b> ML Engineer\n<b>Что изменилось:</b> Встречу перенесли на 30 декабря, 14:00.\n<b>Что требуется:</b> Подтвердить новое время.\n<b>Источник:</b> HH"
  },
  {
    "id": "O04",
    "time": "15:40",
    "events": [
      {
        "event_id": "demo-33",
        "type": "job_offer",
        "employer": "Компания М",
        "vacancy": "Backend Developer",
        "time": "15:40",
        "sources": [
          "HH"
        ],
        "action": "Проверить условия перед решением.",
        "content": "Предлагают обсудить условия работы."
      }
    ],
    "expected": "<b>🤝 Предложение работы · 15:40</b>\n\n<b>Работодатель:</b> Компания М\n<b>Вакансия:</b> Backend Developer\n<b>Что написали:</b> Предлагают обсудить условия работы.\n<b>Что требуется:</b> Проверить условия перед решением.\n<b>Источник:</b> HH"
  },
  {
    "id": "O05",
    "time": "16:00",
    "events": [
      {
        "event_id": "demo-34",
        "type": "application_viewed",
        "employer": "Компания Н",
        "vacancy": "Data Analyst",
        "time": "16:00",
        "sources": [
          "HH"
        ],
        "action": "Ответ не нужен.",
        "content": "Работодатель просмотрел отклик."
      }
    ],
    "expected": "<b>👁️ Статус отклика · 16:00</b>\n\n<b>Работодатель:</b> Компания Н\n<b>Вакансия:</b> Data Analyst\n<b>Что изменилось:</b> Работодатель просмотрел отклик.\n<b>Что требуется:</b> Ответ не нужен.\n<b>Источник:</b> HH"
  },
  {
    "id": "O06",
    "time": "16:00",
    "events": [
      {
        "event_id": "demo-35",
        "type": "invitation",
        "employer": "Компания И",
        "vacancy": "Python Developer",
        "time": "15:10",
        "sources": [
          "HH"
        ],
        "action": "Согласовать время.",
        "content": "HR-скрининг."
      },
      {
        "event_id": "demo-36",
        "type": "invitation",
        "employer": "Компания О",
        "vacancy": "ML Engineer",
        "time": "15:55",
        "sources": [
          "HH"
        ],
        "action": "Согласовать время.",
        "content": "Технический этап."
      }
    ],
    "expected": "<b>2️⃣ 📅 Приглашения · 16:00</b>\n\n<b>01 · 15:10</b>\n<b>Работодатель:</b> Компания И\n<b>Вакансия:</b> Python Developer\n<b>Что написали:</b> HR-скрининг.\n<b>Что требуется:</b> Согласовать время.\n<b>Источник:</b> HH\n\n<b>02 · 15:55</b>\n<b>Работодатель:</b> Компания О\n<b>Вакансия:</b> ML Engineer\n<b>Что написали:</b> Технический этап.\n<b>Что требуется:</b> Согласовать время.\n<b>Источник:</b> HH"
  }
]""")


class FormatParity(TestCase):
    def test_all_18_golden_scenarios(self):
        self.assertEqual(len(CASES),18)
        for case in CASES:
            with self.subTest(case=case["id"]):
                rows=[]
                reviewed={}
                for event in case["events"]:
                    key=event["event_id"]
                    rows.append(dict(profile="synthetic",fingerprint=key,kind=event["type"],
                                     state="pending",company=event.get("employer"),
                                     vacancy=event.get("vacancy"),visible_time="unknown",
                                     excerpt="raw preview is not approved"))
                    reviewed[key]={key: value for key,value in (
                        ("summary",event.get("content")),("reason",event.get("reason")),
                        ("deadline",event.get("deadline")),("action",event.get("action")),
                        ("time",event.get("time"))) if value is not None}
                self.assertEqual(render(rows,case["time"],reviewed),case["expected"])

    def test_timezone_and_unknown_time(self):
        first=dict(profile="alpha",fingerprint="a",kind="status",state="pending",
                   company="Company & Co",vacancy='Job "test"',excerpt="raw",
                   visible_time="2001-02-03T10:24:00+00:00")
        second=dict(first,fingerprint="b",visible_time="unknown")
        body=render([first,second],"15:30",zone="Asia/Yekaterinburg")
        self.assertIn("<b>01 · 15:24</b>",body)
        self.assertIn("<b>02 · время не указано</b>",body)
        self.assertIn("Job &quot;test&quot;",body)
        self.assertNotIn("raw",body)

    def test_unknown_direction_kept_out(self):
        row=dict(profile="alpha",fingerprint="a",kind="unknown",state="pending",
                 company="Example",vacancy="Developer",excerpt="unknown",visible_time="unknown")
        with self.assertRaises(ValueError):
            render([row],"15:30")
        with self.assertRaises(ValueError):
            render([dict(row,kind="incoming")],"15:30")

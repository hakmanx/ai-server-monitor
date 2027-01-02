"""С-03. Воспроизведение правила заполнения тома на синтетических отсчётах."""

from datetime import datetime, timedelta, timezone
from typing import NamedTuple

VOLUME = "volume.demo"
RULE = "storage.capacity-v3"
PERIOD = 300
MAX_AGE = 420
OPEN_LEVEL = 90
OPEN_COUNT = 3
CLOSE_LEVEL = 85
CLOSE_COUNT = 2
REMINDER = 900
START = datetime(2027, 1, 1, 10, tzinfo=timezone.utc)

# Пропущенный интервал — отдельное наблюдение о качестве, а не нулевое значение.
SERIES = {
    "normal": (88, 91, 94, 92, 89, 84, 83),
    "gap_before": (88, 91, 94, None, 92, 91, 90, 89, 84, 83),
    "gap_after": (88, 91, 94, 92, 89, 84, None, 83, 82),
}


def initial():
    return {
        "series": None,
        "values": [],
        "high": 0,
        "low": 0,
        "gaps": [],
        "incidents": [],
    }


def _time(step):
    instant = START + timedelta(seconds=PERIOD * (step - 1))
    return instant.strftime("%H:%M")


def _active(state):
    incidents = state["incidents"]
    if incidents and incidents[-1]["closed"] is None:
        return incidents[-1]
    return None


def _sample(state, value, *, age=0):
    """Один интервал виртуальных часов. Порядок задаётся сценарием."""
    if type(age) is not int or age < 0:
        raise ValueError("Некорректный возраст показания.")
    if value is not None and (type(value) is not int or not 0 <= value <= 100):
        raise ValueError("Заполнение должно быть целым процентом от 0 до 100.")
    if age > MAX_AGE:
        value = None
    state["values"].append(value)
    step = len(state["values"])
    incident = _active(state)
    gaps = state["gaps"]
    gap_open = gaps and gaps[-1]["closed"] is None

    if value is None:
        state.update(high=0, low=0)
        if not gap_open:
            gaps.append({"opened": step, "closed": None})
    else:
        if gap_open:
            gaps[-1]["closed"] = step
        state["high"] = state["high"] + 1 if value >= OPEN_LEVEL else 0
        state["low"] = state["low"] + 1 if value < CLOSE_LEVEL else 0
        if not incident and state["high"] == OPEN_COUNT:
            state["incidents"].append({
                "opened": step, "ack": None, "closed": None, "messages": [step],
            })
        elif incident and state["low"] == CLOSE_COUNT:
            incident["closed"] = step

    # Сначала пересчитать условие. При закрытии в срок напоминание не нужно.
    if incident and incident["closed"] is None and incident["ack"] is None:
        if (step - incident["opened"]) * PERIOD == REMINDER:
            incident["messages"].append(step)


def _actions(state):
    if state["series"] is None:
        return [["start", "Проверить сейчас"], ["start_gap", "Серия с пропуском"]]
    result = []
    current = _active(state)
    step = len(state["values"])
    if current and current["ack"] is None:
        result.append(["ack", "Увидел"])
    if step < len(SERIES[state["series"]]):
        result.append(["next", "Следующий замер"])
    if state["series"] == "normal" and step == 6:
        result.append(["gap", "Пропустить замер"])
    return result


def apply(state: dict, action: str) -> None:
    if not isinstance(action, str) or action not in dict(_actions(state)):
        raise ValueError("Это действие недоступно для текущего замера.")
    if action in ("start", "start_gap"):
        state["series"] = "normal" if action == "start" else "gap_before"
        for value in SERIES[state["series"]][:4]:
            _sample(state, value)
    elif action == "ack":
        _active(state)["ack"] = len(state["values"])
    else:
        if action == "gap":
            state["series"] = "gap_after"
        _sample(state, SERIES[state["series"]][len(state["values"])])


def _status(state):
    values = state["values"]
    current = _active(state)
    if not values:
        return (
            "Заполнение тома",
            "Проверьте четыре замера с интервалом пять минут. Все значения воспроизводятся локально.",
        )
    if current:
        heading = "P2 · Принят в работу" if current["ack"] else "P2 · Открыт"
        if values[-1] is None:
            return heading, "Пропуск телеметрии. Серия восстановления прервана, тревога остаётся активной."
        if state["low"]:
            return heading, "Один замер ниже 85 %. Для закрытия нужен ещё один такой замер подряд."
        if state["high"] >= OPEN_COUNT:
            return heading, "Три замера подряд достигли 90 % или выше. Проверьте запас места на томе."
        return heading, "Заполнение упало ниже 90 %. Условие восстановления ещё не выполнено."
    if state["incidents"]:
        return "P2 · Закрыт", "Два замера подряд ниже 85 %. Закрыта только тревога заполнения тома."
    if values[-1] is None:
        return "Пропуск телеметрии", "Цепочка высоких значений прервана. Для P2 нужны три новых замера подряд от 90 %."
    return "Сбор телеметрии", f"После пропуска началась новая серия. Замеров от 90 % подряд — {state['high']} из {OPEN_COUNT}."


def view(state: dict) -> dict:
    heading, summary = _status(state)
    values = state["values"]
    step = len(values)
    evidence = [RULE, VOLUME, "smart-unavailable"]
    facts = []
    if step:
        # Выбор пропуска не переименовывает уже полученные замеры.
        for n, value in enumerate(values, 1):
            reading = "gap" if value is None else f"used-{value}"
            evidence.append(f"slot-{n}-{reading}")
        history = " → ".join("пропуск" if value is None else str(value) for value in values)
        missing = values.count(None)
        facts.extend([
            [f"Замер №{step} · {_time(step)} UTC", f"{VOLUME} · занято, % · {history}"],
            ["Проверки за серию", f"Выполнено {step - missing}, пропущено {missing + 1} (включая SMART), ошибок 0."],
        ])
    if state["incidents"]:
        event = state["incidents"][-1]
        marks = [f"Открыт в {_time(event['opened'])}"]
        if event["ack"]:
            marks.append(f"принят в {_time(event['ack'])}")
        if event["closed"]:
            marks.append(f"закрыт в {_time(event['closed'])}")
        facts.append(["Инцидент P2 · UTC", " → ".join(marks)])
        times = f"Сообщение в {_time(event['messages'][0])}"
        if len(event["messages"]) > 1:
            times += f", напоминание в {_time(event['messages'][1])}"
        facts.append([
            "Канал владельца · DEMO",
            f"{times} UTC. Имитатор принял данные без внешней отправки и подтверждения доставки.",
        ])
    if state["gaps"]:
        gap = state["gaps"][-1]
        result = f"Нет данных с {_time(gap['opened'])} UTC"
        if gap["closed"]:
            result += f", поступление восстановлено в {_time(gap['closed'])} UTC"
        facts.append(["Пробел наблюдения", result])
    facts.extend([
        ["Правило · версия 3", "P2 при трёх замерах подряд от 90 %. Закрытие при двух подряд ниже 85 %."],
        ["SMART · нет данных", "Контроллер не передаёт показатели диска. Состояние носителя неизвестно."],
        ["Предел проверки", "Причина заполнения неизвестна. Резервные копии и восстановление не проверялись."],
    ])
    return {
        "heading": heading,
        "summary": summary,
        "stats": [
            ["Заполнение", f"{values[-1]} %" if step and values[-1] is not None else "—"],
            ["Инциденты P2", str(len(state["incidents"]))],
            ["Интервалы", str(step)],
        ],
        "facts": facts,
        "actions": _actions(state),
        "evidence": evidence,
    }


# С-01 / С-02 / С-04. Values supplied by fixtures only, no system collectors.
BACKUP_LIMIT_H = 24
BACKUP_MAX_AGE = 3900


class StorageSample(NamedTuple):
    directory: bool | None = True
    mounted: bool | None = True
    actual_volume: str | None = VOLUME
    mount_age_s: int | None = 0
    array_volume: str | None = VOLUME
    degraded: bool | None = False
    array_age_s: int | None = 0
    backup_volume: str | None = VOLUME
    last_success_h: int | None = 8
    report_age_s: int | None = 0
    restore_ok: bool | None = None


SAMPLES = {
    "storage_detached": StorageSample(mounted=False, actual_volume="partition.demo"),
    "storage_pair": StorageSample(degraded=True, last_success_h=32),
    "storage_gap": StorageSample(mounted=None, actual_volume=None, degraded=None,
                                 last_success_h=8, report_age_s=BACKUP_MAX_AGE + 1),
    "storage_partial": StorageSample(last_success_h=32),
    "storage_ok": StorageSample(),
    "storage_restore_failed": StorageSample(restore_ok=False),
    "storage_restore_passed": StorageSample(restore_ok=True),
}


def fresh(seconds, limit=MAX_AGE):
    return type(seconds) is int and 0 <= seconds <= limit


def storage_checks(sample):
    checks = []

    def add(code, status, note):
        checks.append(dict(code=code, status=status, note=note))

    if not fresh(sample.mount_age_s):
        add("mount", "unknown", "Нет свежих данных о подключении.")
    elif sample.directory is False:
        add("mount", "risk", "Ожидаемый каталог отсутствует.")
    elif sample.directory is not True or type(sample.mounted) is not bool:
        add("mount", "unknown", "Нет данных о каталоге или подключении.")
    elif not sample.mounted or (sample.actual_volume and sample.actual_volume != VOLUME):
        add("mount", "risk", "Каталог остался, ожидаемый том отсутствует. "
            "Есть риск записи в другой раздел.")
    elif sample.actual_volume != VOLUME:
        add("mount", "unknown", "Не получен идентификатор тома.")
    else:
        add("mount", "ok", "Ожидаемый том подключён. Идентификатор совпадает.")

    if (not fresh(sample.array_age_s) or sample.array_volume != VOLUME
            or type(sample.degraded) is not bool):
        add("array", "unknown", "Нет свежих данных о массиве этого тома.")
    elif sample.degraded:
        add("array", "risk", "Массив деградировал. Избыточность снижена.")
    else:
        add("array", "ok", "Деградация массива не обнаружена.")

    hours = sample.last_success_h
    if (not fresh(sample.report_age_s, BACKUP_MAX_AGE) or sample.backup_volume != VOLUME
            or type(hours) is not int or hours < 0):
        add("backup", "unknown", "Нет свежих данных об успешной копии этого тома.")
    else:
        overdue = hours > BACKUP_LIMIT_H
        label = "Копия просрочена" if overdue else "Копия в пределах срока"
        add("backup", "risk" if overdue else "ok",
            f"{label}. Возраст {hours} ч при лимите {BACKUP_LIMIT_H} ч.")
    return checks


def storage_snapshot(sample, previous=None):
    """Single card per expected volume. A gap cannot clear a prior finding."""
    checks = storage_checks(sample)
    backup = checks[-1]
    prior_restore_risk = bool(previous and previous["volume"] == VOLUME
                              and previous.get("restore_risk"))
    restore_risk = prior_restore_risk
    if backup["status"] != "unknown" and sample.restore_ok is not None:
        restore_risk = sample.restore_ok is False
        backup["note"] += (" Контрольное восстановление провалено. Пригодность копии не подтверждена."
                           if restore_risk else " Контрольное восстановление прошло в DEMO.")
        if restore_risk:
            backup["status"] = "risk"
    elif prior_restore_risk:
        backup["status"] = "unknown"
        backup["note"] += " Риск восстановления открыт до успешной контрольной проверки."
    risks = [c["code"] for c in checks if c["status"] == "risk"]
    unknown = [c["code"] for c in checks if c["status"] == "unknown"]
    prior = previous["open"] if previous and previous["volume"] == VOLUME else []
    pending = [code for code in unknown if code in prior or (code == "backup" and restore_risk)]
    opened = risks + pending
    pair = {"array", "backup"}
    confirmed = pair <= set(risks)
    retained = pair <= set(opened) and previous and previous["priority"] == "P1"
    priority = "P1" if confirmed or retained else "P2" if opened else None
    return dict(volume=VOLUME, priority=priority, checks=checks, pending=pending, open=opened,
                restore_risk=restore_risk,
                actual=sample.actual_volume if fresh(sample.mount_age_s) else None,
                directory=sample.directory if fresh(sample.mount_age_s) else None)


def storage_audit(card):
    notes = [c["note"] for c in card["checks"] if c["status"] != "ok"]
    if card["pending"]:
        notes.append("Прежний риск остаётся открытым.")
    return "С-04 v1 · " + (card["priority"] or "Без приоритета") + " · " + (
        " ".join(notes) or "Три проверки пройдены.")


def observe_link(previous, received):
    """Advance the synthetic observer by one 60-second interval."""
    prior = previous or {"elapsed_s": 0, "missed": 0, "lost": False}
    missed = 0 if received else prior["missed"] + 1
    lost = missed >= 3
    event = None
    if lost and not prior["lost"]:
        event = "Связь с узлом потеряна. Причина не установлена."
    elif received and prior["lost"]:
        event = "Сигнал получен. Связь восстановлена."
    return dict(elapsed_s=prior["elapsed_s"] + 60, missed=missed, lost=lost, event=event)

"""Plage horaire pendant laquelle on garde le serveur Render éveillé.

Hors de cette plage, ni le workflow GitHub ni les écrans ouverts n'appellent
/health : le plan gratuit Render endort alors le service après ~15 min, ce qui
économise les heures gratuites du mois.

Réglage
-------
Valeur par défaut : DEFAULT_SCHEDULE ci-dessous. Pour la changer sans toucher
au code, définir KEEPALIVE_SCHEDULE :
  - côté GitHub : Settings → Secrets and variables → Actions → Variables ;
  - côté Render : Environment (pour les écrans ouverts).

Format : des blocs « jours heure_début-heure_fin » séparés par « ; ».
  jours  : lun mar mer jeu ven sam dim, en liste (lun,mer) ou en plage (lun-ven)
  heures : HH:MM, heure de Toronto ; 24:00 = minuit en fin de journée ;
           une fin plus tôt que le début déborde sur le lendemain (18:00-02:00).
Exemples :
  "lun-dim 09:00-24:00"
  "lun-ven 15:00-23:00; sam-dim 10:00-24:00"
Valeurs spéciales : "toujours" (24 h/24) et "jamais" (aucun ping).

Le ping démarre LEAD_MINUTES avant l'ouverture pour que le serveur soit déjà
réveillé (un démarrage à froid prend ~1 min).

En ligne de commande (utilisé par le workflow) : code de sortie 0 si on est
dans la plage, 1 sinon.
"""

from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]

DEFAULT_SCHEDULE = "lun-dim 09:00-24:00"
TIMEZONE = "America/Toronto"
LEAD_MINUTES = 15

_DAYS = {"lun": 0, "mar": 1, "mer": 2, "jeu": 3, "ven": 4, "sam": 5, "dim": 6}
_BLOCK_RE = re.compile(r"^\s*([a-zé,\-\s]+?)\s+(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$")


def _tz():
    if ZoneInfo is not None:
        try:
            return ZoneInfo(TIMEZONE)
        except Exception:  # base tz absente
            pass
    return timezone(timedelta(hours=-5))


def _parse_days(text: str) -> list[int]:
    days: list[int] = []
    for part in text.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            start, end = _DAYS[a[:3]], _DAYS[b[:3]]
            d = start
            while True:
                days.append(d)
                if d == end:
                    break
                d = (d + 1) % 7
        else:
            days.append(_DAYS[part[:3]])
    return days


def parse_schedule(text: str | None) -> list[tuple[int, int]] | None:
    """Liste d'intervalles en minutes depuis lundi 00:00 (semaine de 10080 min).

    None = toujours actif.
    """
    text = (text or "").strip().lower()
    if not text or text in {"toujours", "always", "24/7"}:
        return None
    if text in {"jamais", "never", "off"}:
        return []
    week = 7 * 24 * 60
    intervals: list[tuple[int, int]] = []
    for block in text.split(";"):
        if not block.strip():
            continue
        m = _BLOCK_RE.match(block)
        if not m:
            raise ValueError(f"Bloc horaire illisible : {block.strip()!r}")
        days = _parse_days(m.group(1))
        start = int(m.group(2)) * 60 + int(m.group(3))
        end = int(m.group(4)) * 60 + int(m.group(5))
        if not (0 <= start <= 24 * 60 and 0 <= end <= 24 * 60):
            raise ValueError(f"Heure hors limites : {block.strip()!r}")
        if end <= start:
            end += 24 * 60  # déborde sur le lendemain
        for d in days:
            s, e = d * 24 * 60 + start, d * 24 * 60 + end
            if e <= week:
                intervals.append((s, e))
            else:  # dimanche soir → lundi matin
                intervals.append((s, week))
                intervals.append((0, e - week))
    return intervals


def _load() -> list[tuple[int, int]] | None:
    raw = os.environ.get("KEEPALIVE_SCHEDULE") or DEFAULT_SCHEDULE
    try:
        return parse_schedule(raw)
    except (ValueError, KeyError) as exc:
        print(f"[keepalive] KEEPALIVE_SCHEDULE invalide ({exc}) : valeur par défaut utilisée.", file=sys.stderr)
        return parse_schedule(DEFAULT_SCHEDULE)


def _week_minute(now: datetime) -> float:
    local = now.astimezone(_tz())
    return local.weekday() * 24 * 60 + local.hour * 60 + local.minute + local.second / 60


def is_active(now: datetime | None = None, schedule: str | None = None, lead_minutes: int = LEAD_MINUTES) -> bool:
    intervals = parse_schedule(schedule) if schedule is not None else _load()
    if intervals is None:
        return True
    now = now or datetime.now(timezone.utc)
    week = 7 * 24 * 60
    m = _week_minute(now)
    for s, e in intervals:
        # Fenêtre élargie de lead_minutes avant l'ouverture (modulo la semaine).
        if (m - (s - lead_minutes)) % week < (e - s + lead_minutes):
            return True
    return False


def seconds_until_active(now: datetime | None = None, schedule: str | None = None, lead_minutes: int = LEAD_MINUTES) -> int:
    """0 si la plage est active, sinon secondes avant son prochain début."""
    now = now or datetime.now(timezone.utc)
    intervals = parse_schedule(schedule) if schedule is not None else _load()
    if intervals is None:
        return 0
    if not intervals:
        return 7 * 24 * 3600
    if is_active(now, schedule, lead_minutes):
        return 0
    week = 7 * 24 * 60
    m = _week_minute(now)
    wait = min(((s - lead_minutes) - m) % week for s, _ in intervals)
    return max(60, int(wait * 60))


if __name__ == "__main__":
    active = is_active()
    raw = os.environ.get("KEEPALIVE_SCHEDULE") or DEFAULT_SCHEDULE
    local = datetime.now(timezone.utc).astimezone(_tz()).strftime("%a %Y-%m-%d %H:%M")
    print(f"Plage « {raw} » ({TIMEZONE}), maintenant {local} : {'active' if active else 'hors plage'}.")
    sys.exit(0 if active else 1)

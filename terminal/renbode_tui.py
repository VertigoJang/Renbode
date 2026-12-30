#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Renbode in a terminal: the same globe, breaking reports, briefing, reports and conflicts.

It reads the files a Renbode server already publishes, so it needs nothing but Python 3.10+
and a terminal with 24-bit colour (Ghostty, kitty, WezTerm, foot, Alacritty, Windows Terminal).

    renbode_tui.py                              reads http://127.0.0.1:8787 (an ssh -L tunnel)
    renbode_tui.py --url https://example.org    another server
    renbode_tui.py --lang ko --voice            Korean, and read breaking reports aloud

Keys: arrows turn the globe, + and - zoom, 0 whole globe, 1 2 3 or Tab switch the tab,
j and k (or PgDn PgUp) move, Enter turns the globe to the selected item, o opens its link,
l next language, v voice on or off, a aircraft on or off, r slow rotation, q quit.

Spoken alerts use the first of spd-say, espeak-ng, espeak or say that is installed; without
one the terminal bell rings instead.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import queue
import select
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import zlib
from datetime import datetime, timezone
from pathlib import Path

VERSION = "0.2.0"
REFRESH_SECONDS = 30
ALERT_MAX_AGE = 6 * 3600
STALE_NEWS = 15 * 60
STALE_AIRCRAFT = 4 * 60
LANGS = ["en", "ko", "de", "ja", "fr", "zh", "ru", "es", "pt", "ar"]
LANG_NAMES = {"en": "English", "ko": "한국어", "de": "Deutsch", "ja": "日本語", "fr": "Français", "zh": "中文",
              "ru": "Русский", "es": "Español", "pt": "Português", "ar": "العربية"}

# Colours shared with the web app.
INK = (238, 241, 246)
DIM = (140, 150, 168)
AMBER = (255, 197, 107)
ALARM = (255, 90, 60)
WARN = (255, 178, 56)
CALM = (156, 199, 232)
RADAR = (143, 233, 255)
OK = (111, 220, 154)
PANEL = (11, 15, 24)
VOID = (3, 5, 10)
RANK_COLOUR = {"high": ALARM, "medium": WARN, "low": CALM}

TEXT = {
    "en": {"outlet_word": "outlets", "briefing": "Briefing", "reports": "Reports", "conflicts": "Conflicts", "breaking": "Breaking", "events": "Events",
           "aircraft": "Aircraft", "live": "Live", "offline": "No connection", "stale": "Out of date", "voice_on": "Voice on",
           "voice_off": "Voice off", "no_engine": "no speech program", "lost": "signal lost", "support": "Support",
           "outlets": "Reported by {n} outlets.", "new_briefing": "New briefing.", "none": "No reports yet.", "loading": "Loading…",
           "min": "{n} min ago", "hour": "{n} h ago", "day": "{n} d ago", "auto": "auto", "all": "All headlines",
           "help": "arrows turn  +/- zoom  0 globe  1 2 3 tab  j/k move  Enter go  o open  l language  v voice  a aircraft  r rotate  q quit"},
    "ko": {"outlet_word": "언론사", "briefing": "브리핑", "reports": "보도", "conflicts": "분쟁", "breaking": "속보", "events": "사건",
           "aircraft": "군용기", "live": "실시간", "offline": "연결 끊김", "stale": "갱신 지연", "voice_on": "음성 켜짐",
           "voice_off": "음성 꺼짐", "no_engine": "음성 프로그램 없음", "lost": "신호 끊김", "support": "뒷받침",
           "outlets": "{n}개 언론사 보도.", "new_briefing": "새 브리핑.", "none": "아직 보도가 없습니다.", "loading": "불러오는 중…",
           "min": "{n}분 전", "hour": "{n}시간 전", "day": "{n}일 전", "auto": "자동", "all": "전체 보도",
           "help": "화살표 회전  +/- 확대  0 전체  1 2 3 탭  j/k 이동  Enter 이동  o 열기  l 언어  v 음성  a 군용기  r 회전  q 종료"},
    "de": {"outlet_word": "Redaktionen", "briefing": "Briefing", "reports": "Meldungen", "conflicts": "Konflikte", "breaking": "Eilmeldung", "events": "Ereignisse",
           "aircraft": "Flugzeuge", "live": "Live", "offline": "Keine Verbindung", "stale": "Veraltet", "voice_on": "Stimme an",
           "voice_off": "Stimme aus", "no_engine": "kein Sprachprogramm", "lost": "Signal verloren", "support": "Beleglage",
           "outlets": "{n} Redaktionen berichten.", "new_briefing": "Neues Briefing.", "none": "Noch keine Meldungen.", "loading": "Wird geladen…",
           "min": "vor {n} Min.", "hour": "vor {n} Std.", "day": "vor {n} T.", "auto": "auto", "all": "Alle Meldungen",
           "help": "Pfeile drehen  +/- Zoom  0 Globus  1 2 3 Tab  j/k bewegen  Enter hin  o öffnen  l Sprache  v Stimme  a Flugzeuge  r Drehung  q Ende"},
    "ja": {"outlet_word": "社", "briefing": "ブリーフィング", "reports": "報道", "conflicts": "紛争", "breaking": "速報", "events": "事案",
           "aircraft": "軍用機", "live": "ライブ", "offline": "接続なし", "stale": "更新遅延", "voice_on": "音声オン",
           "voice_off": "音声オフ", "no_engine": "音声プログラムなし", "lost": "信号途絶", "support": "裏付け",
           "outlets": "{n}社が報道。", "new_briefing": "新しいブリーフィングです。", "none": "まだ報道はありません。", "loading": "読み込み中…",
           "min": "{n}分前", "hour": "{n}時間前", "day": "{n}日前", "auto": "自動", "all": "すべての報道",
           "help": "矢印 回転  +/- 拡大  0 全体  1 2 3 タブ  j/k 移動  Enter 移動  o 開く  l 言語  v 音声  a 軍用機  r 回転  q 終了"},
    "fr": {"outlet_word": "rédactions", "briefing": "Briefing", "reports": "Dépêches", "conflicts": "Conflits", "breaking": "Dernière minute", "events": "Événements",
           "aircraft": "Aéronefs", "live": "En direct", "offline": "Pas de connexion", "stale": "Données anciennes", "voice_on": "Voix activée",
           "voice_off": "Voix coupée", "no_engine": "aucun programme vocal", "lost": "signal perdu", "support": "Appui",
           "outlets": "Rapporté par {n} rédactions.", "new_briefing": "Nouveau briefing.", "none": "Aucune dépêche pour l'instant.", "loading": "Chargement…",
           "min": "il y a {n} min", "hour": "il y a {n} h", "day": "il y a {n} j", "auto": "auto", "all": "Tous les articles",
           "help": "flèches tourner  +/- zoom  0 globe  1 2 3 onglet  j/k bouger  Entrée aller  o ouvrir  l langue  v voix  a aéronefs  r rotation  q quitter"},
    "zh": {"outlet_word": "家媒体", "briefing": "简报", "reports": "报道", "conflicts": "冲突", "breaking": "突发", "events": "事件",
           "aircraft": "军机", "live": "实时", "offline": "无连接", "stale": "数据过期", "voice_on": "语音开",
           "voice_off": "语音关", "no_engine": "没有语音程序", "lost": "信号中断", "support": "佐证",
           "outlets": "{n}家媒体报道。", "new_briefing": "新简报。", "none": "暂无报道。", "loading": "加载中…",
           "min": "{n}分钟前", "hour": "{n}小时前", "day": "{n}天前", "auto": "自动", "all": "全部报道",
           "help": "方向键 旋转  +/- 缩放  0 全球  1 2 3 标签  j/k 移动  Enter 前往  o 打开  l 语言  v 语音  a 军机  r 旋转  q 退出"},
    "ru": {"outlet_word": "редакций", "briefing": "Сводка", "reports": "Сообщения", "conflicts": "Конфликты", "breaking": "Срочно", "events": "События",
           "aircraft": "Авиация", "live": "Эфир", "offline": "Нет связи", "stale": "Данные устарели", "voice_on": "Голос вкл.",
           "voice_off": "Голос выкл.", "no_engine": "нет программы речи", "lost": "сигнал потерян", "support": "Подтверждённость",
           "outlets": "Сообщают редакции: {n}.", "new_briefing": "Новая сводка.", "none": "Сообщений пока нет.", "loading": "Загрузка…",
           "min": "{n} мин назад", "hour": "{n} ч назад", "day": "{n} дн. назад", "auto": "авто", "all": "Все материалы",
           "help": "стрелки поворот  +/- масштаб  0 шар  1 2 3 вкладка  j/k движение  Enter перейти  o открыть  l язык  v голос  a авиация  r вращение  q выход"},
    "es": {"outlet_word": "medios", "briefing": "Resumen", "reports": "Informes", "conflicts": "Conflictos", "breaking": "Última hora", "events": "Sucesos",
           "aircraft": "Aeronaves", "live": "En vivo", "offline": "Sin conexión", "stale": "Datos antiguos", "voice_on": "Voz activada",
           "voice_off": "Voz apagada", "no_engine": "sin programa de voz", "lost": "señal perdida", "support": "Respaldo",
           "outlets": "Lo informan {n} medios.", "new_briefing": "Nuevo resumen.", "none": "Aún no hay informes.", "loading": "Cargando…",
           "min": "hace {n} min", "hour": "hace {n} h", "day": "hace {n} d", "auto": "auto", "all": "Todos los titulares",
           "help": "flechas girar  +/- zoom  0 globo  1 2 3 pestaña  j/k mover  Enter ir  o abrir  l idioma  v voz  a aeronaves  r rotación  q salir"},
    "pt": {"outlet_word": "veículos", "briefing": "Resumo", "reports": "Relatos", "conflicts": "Conflitos", "breaking": "Urgente", "events": "Eventos",
           "aircraft": "Aeronaves", "live": "Ao vivo", "offline": "Sem conexão", "stale": "Dados antigos", "voice_on": "Voz ligada",
           "voice_off": "Voz desligada", "no_engine": "sem programa de voz", "lost": "sinal perdido", "support": "Respaldo",
           "outlets": "Noticiado por {n} veículos.", "new_briefing": "Novo resumo.", "none": "Ainda não há relatos.", "loading": "Carregando…",
           "min": "há {n} min", "hour": "há {n} h", "day": "há {n} d", "auto": "auto", "all": "Todas as manchetes",
           "help": "setas girar  +/- zoom  0 globo  1 2 3 aba  j/k mover  Enter ir  o abrir  l idioma  v voz  a aeronaves  r rotação  q sair"},
    "ar": {"outlet_word": "وسائل إعلام", "briefing": "الموجز", "reports": "التقارير", "conflicts": "النزاعات", "breaking": "عاجل", "events": "الأحداث",
           "aircraft": "الطائرات", "live": "مباشر", "offline": "لا اتصال", "stale": "بيانات قديمة", "voice_on": "الصوت يعمل",
           "voice_off": "الصوت متوقف", "no_engine": "لا يوجد برنامج نطق", "lost": "انقطعت الإشارة", "support": "السند",
           "outlets": "أوردته {n} وسائل إعلام.", "new_briefing": "إحاطة جديدة.", "none": "لا توجد تقارير بعد.", "loading": "جارٍ التحميل…",
           "min": "قبل {n} د", "hour": "قبل {n} س", "day": "قبل {n} ي", "auto": "تلقائي", "all": "كل العناوين",
           "help": "arrows turn  +/- zoom  0 globe  1 2 3 tab  j/k move  Enter go  o open  l language  v voice  a aircraft  r rotate  q quit"},
}

RAD = math.pi / 180
# Night, as in the web app: sines of the sun's height where the dark veil starts and where it is full.
NIGHT_START = 0.052
NIGHT_SPAN = 0.052 + 0.309
VEIL = 0.8
VEIL_RGB = (3, 7, 18)
ARROWS = "↑↗→↘↓↙←↖"


# ---- text width ----------------------------------------------------------------------------------
def char_width(ch: str) -> int:
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def text_width(text: str) -> int:
    return sum(char_width(ch) for ch in text)


def clip(text: str, width: int) -> str:
    """The start of `text` that fits in `width` columns, with … when something was cut."""
    if text_width(text) <= width:
        return text
    out, used = [], 0
    for ch in text:
        w = char_width(ch)
        if used + w > width - 1:
            break
        out.append(ch)
        used += w
    return "".join(out) + "…"


def wrap(text: str, width: int) -> list[str]:
    """Breaks at spaces; a word longer than the line (or text without spaces) breaks anywhere."""
    width = max(4, width)
    lines: list[str] = []
    for paragraph in text.split("\n"):
        line, used = "", 0
        for word in paragraph.split(" "):
            w = text_width(word)
            if used and used + 1 + w <= width:
                line += " " + word
                used += 1 + w
                continue
            if used:
                lines.append(line)
                line, used = "", 0
            while text_width(word) > width:
                part, part_w = "", 0
                for ch in word:
                    cw = char_width(ch)
                    if part_w + cw > width:
                        break
                    part += ch
                    part_w += cw
                lines.append(part)
                word = word[len(part):]
            line, used = word, text_width(word)
        lines.append(line)
    return lines


# ---- screen --------------------------------------------------------------------------------------
class Screen:
    """A grid of cells that is written to the terminal row by row, only where it changed."""

    def __init__(self, width: int, height: int, truecolor: bool):
        self.width, self.height, self.truecolor = width, height, truecolor
        self.cells = [[(" ", INK, VOID, False)] * width for _ in range(height)]
        self.sent: list[str | None] = [None] * height

    def put(self, x: int, y: int, text: str, fg=INK, bg=VOID, bold=False, max_width: int | None = None) -> int:
        """Writes text at a column; returns the column after it. Text beyond the edge is dropped."""
        if not 0 <= y < self.height:
            return x
        limit = self.width if max_width is None else min(self.width, x + max_width)
        row = self.cells[y]
        for ch in text:
            w = char_width(ch)
            if w == 0:
                continue
            if x + w > limit:
                break
            if x >= 0:
                row[x] = (ch, fg, bg, bold)
                if w == 2:
                    row[x + 1] = ("", fg, bg, bold)
            x += w
        return x

    def fill(self, x: int, y: int, width: int, height: int, bg=VOID) -> None:
        for row in range(max(0, y), min(self.height, y + height)):
            for col in range(max(0, x), min(self.width, x + width)):
                self.cells[row][col] = (" ", INK, bg, False)

    def _colour(self, rgb, background: bool) -> str:
        if self.truecolor:
            return f"{48 if background else 38};2;{rgb[0]};{rgb[1]};{rgb[2]}"
        r, g, b = (min(5, round(v / 51)) for v in rgb)
        return f"{48 if background else 38};5;{16 + 36 * r + 6 * g + b}"

    def row_text(self, y: int) -> str:
        parts: list[str] = []
        last = None
        for ch, fg, bg, bold in self.cells[y]:
            if ch == "":
                continue
            style = (fg, bg, bold)
            if style != last:
                parts.append(f"\x1b[0;{'1;' if bold else ''}{self._colour(fg, False)};{self._colour(bg, True)}m")
                last = style
            parts.append(ch)
        return "".join(parts) + "\x1b[0m"

    def flush(self, out) -> None:
        chunks = []
        for y in range(self.height):
            text = self.row_text(y)
            if text != self.sent[y]:
                chunks.append(f"\x1b[{y + 1};1H{text}")
                self.sent[y] = text
        if chunks:
            out.write("".join(chunks))
            out.flush()


# ---- the Earth -----------------------------------------------------------------------------------
def subsolar(now: float) -> tuple[float, float]:
    """Latitude and longitude where the sun is overhead (degrees)."""
    d = (now - 946728000.0) / 86400.0  # days since 2000-01-01 12:00 UTC
    g = (357.529 + 0.98560028 * d) * RAD
    q = 280.459 + 0.98564736 * d
    lam = (q + 1.915 * math.sin(g) + 0.02 * math.sin(2 * g)) * RAD
    e = (23.439 - 0.00000036 * d) * RAD
    dec = math.asin(math.sin(e) * math.sin(lam))
    ra = math.atan2(math.cos(e) * math.sin(lam), math.cos(lam))
    gmst = (18.697374558 + 24.06570982441908 * d) % 24
    lon = (ra / RAD - gmst * 15 + 540) % 360 - 180
    return dec / RAD, lon


class Earth:
    """The day picture and night lights (R G B L per pixel, north up, 180°W at the left)."""

    def __init__(self, blob: bytes | None):
        self.width = self.height = 0
        self.data = b""
        if blob and blob[:4] == b"RBE1":
            self.width, self.height = struct.unpack("<HH", blob[4:8])
            self.data = zlib.decompress(blob[8:])
            if len(self.data) != self.width * self.height * 4:
                self.width = self.height = 0

    @property
    def loaded(self) -> bool:
        return self.width > 0


class Globe:
    """Draws the Earth as seen from space into rows of colours, two rows per text line."""

    def __init__(self, earth: Earth):
        self.earth = earth
        self.lon, self.lat, self.zoom = 38.0, 22.0, 1.0
        self.grid_key = None
        self.grid: list[tuple[float, float, float] | None] = []

    def radius(self, width: int, height: int) -> float:
        return self.zoom * 0.47 * min(width, height)

    def _grid(self, width: int, height: int) -> None:
        key = (width, height, self.zoom)
        if key == self.grid_key:
            return
        self.grid_key = key
        radius = self.radius(width, height)
        cx, cy = width / 2, height / 2
        grid = []
        for py in range(height):
            dy = (cy - (py + 0.5)) / radius
            for px in range(width):
                dx = (px + 0.5 - cx) / radius
                r2 = dx * dx + dy * dy
                grid.append((dx, dy, math.sqrt(1 - r2)) if r2 < 1 else (dx, dy, -r2))
        self.grid = grid

    def render(self, width: int, height: int, now: float) -> list[tuple[int, int, int]]:
        """Returns width*height colours, row by row."""
        self._grid(width, height)
        earth = self.earth
        tw, th, tex = earth.width, earth.height, earth.data
        sin_lat, cos_lat = math.sin(self.lat * RAD), math.cos(self.lat * RAD)
        sin_lon, cos_lon = math.sin(self.lon * RAD), math.cos(self.lon * RAD)
        sun_lat, sun_lon = subsolar(now)
        sx = math.cos(sun_lat * RAD) * math.sin(sun_lon * RAD)
        sy = math.sin(sun_lat * RAD)
        sz = math.cos(sun_lat * RAD) * math.cos(sun_lon * RAD)
        # The sun's direction in the view frame, for the glow around the lit edge.
        zr = sx * sin_lon + sz * cos_lon
        vx = sx * cos_lon - sz * sin_lon
        vy = sy * cos_lat - zr * sin_lat
        asin, atan2, pi = math.asin, math.atan2, math.pi
        out: list[tuple[int, int, int]] = []
        add = out.append
        index = 0
        for dx, dy, dz in self.grid:
            index += 1
            if dz < 0:  # space: a few fixed stars and the glow of the atmosphere
                r2 = -dz
                colour = VOID
                if r2 < 1.12:
                    edge = 1 / math.sqrt(r2)
                    lit = max(0.0, (dx * vx + dy * vy) * edge * 0.9 + 0.35)
                    glow = (1.12 - r2) / 0.12 * min(1.0, lit) * 0.55
                    colour = (int(3 + 70 * glow), int(5 + 130 * glow), int(10 + 235 * glow))
                elif (index * 2654435761) % 1000 < 5:
                    level = 26 + (index * 40503) % 70
                    colour = (level, level, min(255, level + 14))
                add(colour)
                continue
            y1 = dy * cos_lat + dz * sin_lat
            z1 = -dy * sin_lat + dz * cos_lat
            x = dx * cos_lon + z1 * sin_lon
            z = -dx * sin_lon + z1 * cos_lon
            height_sin = x * sx + y1 * sy + z * sz
            if tw:
                u = int((atan2(x, z) + pi) / (2 * pi) * tw) % tw
                v = min(th - 1, int((pi / 2 - asin(max(-1.0, min(1.0, y1)))) / pi * th))
                i = (v * tw + u) * 4
                r, g, b, light = tex[i], tex[i + 1], tex[i + 2], tex[i + 3]
            else:
                r, g, b, light = 18, 52, 96, 0
            if height_sin < NIGHT_START:
                n = min(1.0, (NIGHT_START - height_sin) / NIGHT_SPAN)
                n = n * n * (3 - 2 * n)
                veil = VEIL * n
                keep = 1 - veil
                r, g, b = r * keep + VEIL_RGB[0] * veil, g * keep + VEIL_RGB[1] * veil, b * keep + VEIL_RGB[2] * veil
                if light and n > 0.35:
                    glow = light / 255 * (n - 0.35) / 0.65
                    r, g, b = r + (255 - r) * glow, g + (208 - g) * glow, b + (138 - b) * glow
            # Haze towards the edge, stronger on the sunlit side.
            haze = (1 - dz) ** 3 * (0.5 if height_sin > 0 else 0.15)
            add((int(r + (150 - r) * haze), int(g + (190 - g) * haze), int(b + (255 - b) * haze)))
        return out

    def project(self, lon: float, lat: float, width: int, height: int) -> tuple[float, float] | None:
        """Pixel position of a place, or None when it is on the far side."""
        x = math.cos(lat * RAD) * math.sin(lon * RAD)
        y = math.sin(lat * RAD)
        z = math.cos(lat * RAD) * math.cos(lon * RAD)
        sin_lat, cos_lat = math.sin(self.lat * RAD), math.cos(self.lat * RAD)
        sin_lon, cos_lon = math.sin(self.lon * RAD), math.cos(self.lon * RAD)
        x1 = x * cos_lon - z * sin_lon
        z1 = x * sin_lon + z * cos_lon
        yv = y * cos_lat - z1 * sin_lat
        zv = y * sin_lat + z1 * cos_lat
        if zv < 0.06:
            return None
        radius = self.radius(width, height)
        return width / 2 + x1 * radius, height / 2 - yv * radius


def move_on(plane: dict, now: float, frozen: bool) -> tuple[float, float]:
    """Where an aircraft is now, moved on from its last report by its speed and heading."""
    lon, lat = plane["lon"], plane["lat"]
    speed, heading, stamp = plane.get("speed_kt"), plane.get("heading"), plane.get("position_time")
    if frozen or plane.get("on_ground") or not speed or heading is None or not stamp:
        return lon, lat
    try:
        dt = min(150.0, max(0.0, now - datetime.fromisoformat(stamp).timestamp()))
    except ValueError:
        return lon, lat
    dist = speed * dt / 3600 / 3440.065
    lat1, bearing = lat * RAD, heading * RAD
    lat2 = math.asin(math.sin(lat1) * math.cos(dist) + math.cos(lat1) * math.sin(dist) * math.cos(bearing))
    lon2 = lon * RAD + math.atan2(math.sin(bearing) * math.sin(dist) * math.cos(lat1), math.cos(dist) - math.sin(lat1) * math.sin(lat2))
    return (lon2 / RAD + 540) % 360 - 180, lat2 / RAD


# ---- data ----------------------------------------------------------------------------------------
class Source:
    """Reads the server's files from an http(s) address or from a folder."""

    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.remote = self.base.startswith(("http://", "https://"))

    def read(self, path: str, timeout: float = 8) -> bytes:
        if not self.remote:
            return (Path(self.base) / path).read_bytes()
        request = urllib.request.Request(f"{self.base}/{path}", headers={"User-Agent": f"renbode-tui/{VERSION}"})
        with urllib.request.urlopen(request, timeout=timeout) as reply:  # noqa: S310 (the address the user gave)
            return reply.read(8_000_000)

    def json(self, path: str, default=None):
        try:
            return json.loads(self.read(path))
        except (OSError, ValueError, urllib.error.URLError):
            if default is not None:
                return default
            raise

    def load_all(self) -> dict:
        return {
            "stories": self.json("data/stories.json"),
            "alerts": self.json("data/alerts.json", {"alerts": []}).get("alerts", []),
            "briefing": self.json("data/briefing.json", {}) or None,
            "conflicts": self.json("data/conflicts.json", {"conflicts": []}).get("conflicts", []),
            "aircraft": self.json("data/aircraft.json", {}) or None,
        }


def cache_dir() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "renbode"
    base.mkdir(parents=True, exist_ok=True)
    return base


def load_earth(source: Source) -> Earth:
    """The Earth picture comes from the server once and is kept in the cache folder."""
    cached = None
    try:
        cached = cache_dir() / "terminal-earth.bin"
        if cached.exists() and time.time() - cached.stat().st_mtime < 30 * 86400:
            earth = Earth(cached.read_bytes())
            if earth.loaded:
                return earth
    except OSError:
        cached = None
    try:
        blob = source.read("earth/terminal.bin", timeout=20)
    except (OSError, urllib.error.URLError):
        return Earth(None)
    earth = Earth(blob)
    if earth.loaded and cached is not None:
        try:
            cached.write_bytes(blob)
        except OSError:
            pass
    return earth


def parse_time(text: str | None) -> float:
    try:
        return datetime.fromisoformat(text).timestamp() if text else 0.0
    except ValueError:
        return 0.0


# ---- voice ---------------------------------------------------------------------------------------
ESPEAK_VOICE = {"zh": "cmn", "pt": "pt-br"}


class Voice:
    """Reads lines aloud one after another with whatever speech program is installed."""

    def __init__(self):
        self.engine = next((name for name in ("spd-say", "espeak-ng", "espeak", "say") if shutil.which(name)), None)
        self.jobs: queue.Queue[tuple[str, str]] = queue.Queue()
        self.on = False
        threading.Thread(target=self._work, daemon=True).start()

    def say(self, text: str, lang: str) -> None:
        if self.on and text.strip():
            self.jobs.put((text, lang))

    def _work(self) -> None:
        while True:
            text, lang = self.jobs.get()
            if not self.on:
                continue
            if self.engine == "spd-say":
                command = ["spd-say", "-w", "-l", lang, "--", text]
            elif self.engine in ("espeak-ng", "espeak"):
                command = [self.engine, "-v", ESPEAK_VOICE.get(lang, lang), "--", text]
            elif self.engine == "say":
                command = ["say", "--", text]
            else:
                continue
            try:
                subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90, check=False)
            except (OSError, subprocess.SubprocessError):
                pass


# ---- the app -------------------------------------------------------------------------------------
class App:
    def __init__(self, source: Source, lang: str, voice_on: bool, truecolor: bool):
        self.source = source
        self.lang = lang
        self.truecolor = truecolor
        self.data: dict | None = None
        self.error = False
        self.lock = threading.Lock()
        self.fresh = threading.Event()
        self.earth = Earth(None)
        self.globe = Globe(self.earth)
        self.voice = Voice()
        self.voice.on = voice_on
        self.tab = 0
        self.scroll = [0, 0, 0]
        self.pick = [0, 0, 0]          # selected story / conflict
        self.open_conflict: str | None = None
        self.show_planes = True
        self.rotate = False
        self.target: tuple[float, float] | None = None   # where the globe is turning to
        self.flash: tuple[str, float] | None = None       # country of the latest alert, until when
        self.bell = False
        self.first = True
        self.last_brief: str | None = None
        self.pending: dict[str, float] = {}
        self.heard = self._load_heard()
        self.globe_rows: list | None = None
        self.globe_key = None
        self.links: list[str] = []      # link of each selectable row in the current tab

    # -- words --
    def t(self, key: str) -> str:
        return TEXT.get(self.lang, TEXT["en"]).get(key) or TEXT["en"][key]

    def ago(self, stamp: str) -> str:
        seconds = max(0.0, time.time() - parse_time(stamp))
        if seconds < 5400:
            return self.t("min").format(n=max(1, round(seconds / 60)))
        if seconds < 129600:
            return self.t("hour").format(n=round(seconds / 3600))
        return self.t("day").format(n=round(seconds / 86400))

    def title(self, item: dict) -> tuple[str, bool]:
        text = None if self.lang == "en" else (item.get("titles") or {}).get(self.lang)
        return (text, True) if text else (item.get("title", ""), False)

    def country(self, code: str) -> str:
        names = ((self.data or {}).get("stories", {}).get("countries", {}).get(code) or {}).get("names", {})
        return names.get(self.lang) or names.get("en") or code

    # -- alerts --
    def _load_heard(self) -> set[str]:
        try:
            return set(json.loads((cache_dir() / "heard.json").read_text()))
        except (OSError, ValueError):
            return set()

    def _save_heard(self) -> None:
        try:
            (cache_dir() / "heard.json").write_text(json.dumps(sorted(self.heard)[-300:]))
        except OSError:
            pass

    def handle_news(self, data: dict) -> None:
        """New breaking reports: say them, ring, and turn the globe to where they happened."""
        now = time.time()
        fresh = [a for a in data["alerts"] if a["story_id"] not in self.heard and now - parse_time(a.get("time")) < ALERT_MAX_AGE]
        fresh.sort(key=lambda a: parse_time(a.get("time")))
        chosen = fresh[-2:] if self.first else fresh[-4:]
        for alert in chosen:
            text, translated = self.title(alert)
            if self.voice.on and self.lang != "en" and not translated:
                since = self.pending.setdefault(alert["story_id"], now)
                if now - since < 240:
                    continue  # the translation usually arrives a moment after the alert
            self.pending.pop(alert["story_id"], None)
            self.heard.add(alert["story_id"])
            if translated or self.lang == "en":
                tail = f" {self.t('outlets').format(n=alert['outlets'])}" if (alert.get("outlets") or 0) >= 2 else ""
                self.voice.say(f"{self.t('breaking')}. {text}.{tail}", self.lang)
            else:
                self.voice.say(self.t("breaking") + ".", self.lang)
                self.voice.say(alert["title"], "en")
            if not self.first or self.voice.on:
                self.bell = self.bell or not (self.voice.on and self.voice.engine)
                place = next((c for c in alert.get("countries") or [] if c in data["stories"].get("countries", {})), None)
                if place:
                    entry = data["stories"]["countries"][place]
                    self.target = (entry["lon"], entry["lat"])
                    self.flash = (place, now + 20)
        for alert in fresh:
            if alert not in chosen:
                self.heard.add(alert["story_id"])
        self._save_heard()
        brief = data.get("briefing")
        if brief and self.last_brief and brief.get("id") != self.last_brief:
            doc = brief["texts"].get(self.lang) or brief["texts"].get("en")
            if doc:
                self.voice.say(self.t("new_briefing"), self.lang)
                self.voice.say(doc.get("headline", ""), self.lang if self.lang in brief["texts"] else "en")
        if brief:
            self.last_brief = brief.get("id")
        self.first = False

    def poll(self) -> None:
        """Background thread: the Earth picture once, then the data every half minute."""
        self.earth = load_earth(self.source)
        self.globe.earth = self.earth
        self.fresh.set()
        while True:
            try:
                data = self.source.load_all()
                with self.lock:
                    self.data, self.error = data, False
                    self.handle_news(data)
            except (OSError, ValueError, KeyError, urllib.error.URLError):
                self.error = True
            self.fresh.set()
            time.sleep(REFRESH_SECONDS)

    # -- drawing --
    def draw_globe(self, screen: Screen, x0: int, y0: int, width: int, height: int, now: float) -> None:
        data = self.data
        key = (width, height, round(self.globe.lon, 2), round(self.globe.lat, 2), self.globe.zoom, int(now // 20), self.earth.loaded)
        if key != self.globe_key:
            self.globe_key = key
            self.globe_rows = self.globe.render(width, height * 2, now)
        pixels = self.globe_rows or []
        cells = screen.cells
        for row in range(height):
            top = row * 2 * width
            bottom = top + width
            line = cells[y0 + row]
            for col in range(width):
                line[x0 + col] = ("▀", pixels[top + col], pixels[bottom + col], False)
        if not data:
            return
        # Aircraft, moving between the server's updates.
        air = data.get("aircraft")
        frozen = bool(air) and now - parse_time(air.get("generated_at")) > STALE_AIRCRAFT
        if air and self.show_planes:
            for plane in air.get("aircraft", []):
                lon, lat = move_on(plane, now, frozen)
                here = self.globe.project(lon, lat, width, height * 2)
                if not here:
                    continue
                col, row = int(here[0]), int(here[1] // 2)
                if not (0 <= col < width and 0 <= row < height):
                    continue
                glyph = "·"
                heading = plane.get("heading")
                if heading is not None and not plane.get("on_ground"):
                    # Which way it points on the screen: project a point half a degree ahead of it.
                    ahead = self.globe.project(lon + math.sin(heading * RAD) * 0.5 / max(0.2, math.cos(lat * RAD)),
                                               lat + math.cos(heading * RAD) * 0.5, width, height * 2)
                    if ahead:
                        angle = math.degrees(math.atan2(ahead[0] - here[0], -(ahead[1] - here[1]))) % 360
                        glyph = ARROWS[int((angle + 22.5) // 45) % 8]
                colour = ALARM if plane.get("emergency") else (90, 110, 120) if frozen else RADAR
                line = cells[y0 + row]
                line[x0 + col] = (glyph, colour, line[x0 + col][2], True)
        # Countries in the news: a dot, the name and the number of reports.
        hot: dict[str, list] = {}
        order = {"low": 1, "medium": 2, "high": 3}
        for story in data["stories"]["stories"]:
            for code in story.get("countries", []):
                entry = hot.setdefault(code, [0, 0])
                entry[0] += story.get("report_count") or 1
                entry[1] = max(entry[1], order.get(story.get("priority"), 1))
        dots: list[tuple[int, int, str, int, tuple]] = []
        for code, (count, rank) in sorted(hot.items(), key=lambda pair: (-pair[1][1], -pair[1][0])):
            place = data["stories"].get("countries", {}).get(code)
            here = self.globe.project(place["lon"], place["lat"], width, height * 2) if place else None
            if not here:
                continue
            col, row = int(here[0]), int(here[1] // 2)
            if 0 <= col < width and 0 <= row < height:
                dots.append((col, row, code, count, (ALARM, WARN, CALM)[3 - rank]))
        for col, row, code, _count, colour in dots:
            flashing = self.flash and self.flash[0] == code and now < self.flash[1] and int(now * 2) % 2 == 0
            line = cells[y0 + row]
            line[x0 + col] = ("◉" if flashing else "●", colour, line[x0 + col][2], True)
        # Names go where they cover neither another name nor another dot.
        taken: list[tuple[int, int, int]] = []
        for col, row, code, count, colour in dots:
            name = f" {self.country(code)} "
            number = f"{count} "
            c0, c1 = col + 2, col + 2 + text_width(name) + text_width(number)
            if c1 > width or any(r == row and c0 < b and c1 > a for r, a, b in taken):
                continue
            if any(r == row and c0 <= c < c1 for c, r, *_ in dots):
                continue
            end = screen.put(x0 + c0, y0 + row, name, INK, (8, 11, 17), True)
            screen.put(end, y0 + row, number, colour, (8, 11, 17), True)
            taken.append((row, c0 - 1, c1 + 1))

    def panel_lines(self, width: int) -> tuple[list[list[tuple[str, tuple, bool]]], list[int]]:
        """The current tab as lines of (text, colour, bold) pieces, and which line each selectable item starts at."""
        lines: list[list[tuple[str, tuple, bool]]] = []
        starts: list[int] = []
        self.links = []
        data = self.data
        if not data:
            return [[(self.t("offline") if self.error else self.t("loading"), DIM, False)]], starts
        if self.tab == 0:
            brief = data.get("briefing")
            doc = (brief or {}).get("texts", {}).get(self.lang) or (brief or {}).get("texts", {}).get("en")
            if not doc:
                return [[(self.t("none"), DIM, False)]], starts
            lines.append([(self.ago(brief.get("generated_at", "")), DIM, False)])
            lines.append([])
            lines += [[(part, INK, True)] for part in wrap(doc.get("headline", ""), width)]
            names = {s["id"]: s for s in data["stories"]["stories"]}
            for section in doc.get("sections", []):
                lines.append([])
                if section.get("title"):
                    lines.append([(section["title"], AMBER, True)])
                lines += [[(part, (223, 228, 236), False)] for part in wrap(section.get("text", ""), width)]
                cited = [names[i]["sources"][0]["name"] for i in section.get("story_ids", []) if i in names and names[i].get("sources")]
                if cited:
                    lines += [[(part, DIM, False)] for part in wrap("  ".join(cited), width)]
        elif self.tab == 1:
            stories = data["stories"]["stories"]
            if not stories:
                return [[(self.t("none"), DIM, False)]], starts
            for n, story in enumerate(stories):
                chosen = n == self.pick[1]
                bar = ("▌", AMBER, True) if chosen else (" ", DIM, False)
                colour = RANK_COLOUR.get(story.get("priority"), CALM)
                starts.append(len(lines))
                self.links.append((story.get("sources") or [{}])[0].get("url", ""))
                head = [bar, ("● ", colour, True)]
                if story.get("priority") == "high":
                    head.append((self.t("breaking") + " ", ALARM, True))
                head.append((self.ago(story.get("updated", "")) + "  ", DIM, False))
                head.append((clip(", ".join(self.country(c) for c in story.get("countries", [])), max(4, width - 30)), DIM, False))
                lines.append(head)
                text, translated = self.title(story)
                lines += [[bar, (part, INK, True)] for part in wrap(text, width - 1)]
                if translated:
                    lines += [[bar, (part, DIM, False)] for part in wrap(story["title"], width - 1)]
                cred = story.get("credibility", {})
                score = int(cred.get("score", 0))
                filled = round(score / 10)
                level = {"high": OK, "medium": WARN}.get(cred.get("level"), CALM)
                lines.append([bar, (f"{self.t('support')} ", DIM, False), (f"{score:3d} ", level, True),
                              ("━" * filled, level, False), ("━" * (10 - filled), (50, 56, 68), False),
                              (f"  {len(story.get('sources', []))} {self.t('outlet_word')}  {story.get('report_count', 1)} {self.t('reports')}", DIM, False)])
                lines += [[bar, (part, (207, 214, 226), False)] for part in wrap("  ".join(s["name"] for s in story.get("sources", [])), width - 1)]
                if chosen and (story.get("report_count") or 0) > 1:
                    lines.append([bar, (f"{self.t('all')} {story['report_count']}", AMBER, False)])
                    for report in (story.get("reports") or [])[:12]:
                        lines += [[bar, (part, (190, 198, 210), False)] for part in wrap(f"· {report['title']} ({report['source']})", width - 1)]
                lines.append([])
        else:
            conflicts = data.get("conflicts", [])
            most = max([1] + [c.get("report_count") or c.get("story_count") or 0 for c in conflicts])
            stories = {s["id"]: s for s in data["stories"]["stories"]}
            for n, conflict in enumerate(conflicts):
                chosen = n == self.pick[2]
                bar = ("▌", AMBER, True) if chosen else (" ", DIM, False)
                count = conflict.get("report_count") or conflict.get("story_count") or 0
                name = (conflict.get("names") or {}).get(self.lang) or (conflict.get("names") or {}).get("en", "")
                tag = f" [{self.t('auto')}]" if conflict.get("status") == "auto" else ""
                starts.append(len(lines))
                self.links.append("")
                number = str(count)
                space = max(1, width - 1 - text_width(number) - 1)
                lines.append([bar, (clip(name + tag, space).ljust(1), AMBER if conflict["id"] == self.open_conflict else INK, True),
                              (" " * max(1, space - text_width(clip(name + tag, space))), DIM, False), (number, INK, True)])
                length = round((width - 2) * count / most) if count else 0
                lines.append([bar, ("━" * length, AMBER, False), ("━" * (width - 2 - length), (40, 46, 58), False)])
                if conflict["id"] == self.open_conflict:
                    for row in conflict.get("timeline", []):
                        text, _ = self.title(stories.get(row["story_id"], {"title": row.get("title", "")}))
                        colour = RANK_COLOUR.get(row.get("priority"), CALM)
                        lines.append([bar, ("● ", colour, True), (self.ago(row.get("time", "")), DIM, False)])
                        lines += [[bar, ("  " + part, INK, False)] for part in wrap(text, width - 3)]
                    if not conflict.get("timeline"):
                        lines.append([bar, (self.t("none"), DIM, False)])
                lines.append([])
        return lines, starts

    def draw(self, screen: Screen, now: float) -> None:
        width, height = screen.width, screen.height
        screen.fill(0, 0, width, height, VOID)
        data = self.data
        # Top line: name, state, clock; on the right voice and language.
        x = screen.put(1, 0, "●", AMBER, VOID, True)
        x = screen.put(x + 1, 0, "Renbode", INK, VOID, True)
        stale = bool(data) and now - parse_time(data["stories"].get("generated_at")) > STALE_NEWS
        cut = bool(data) and data["stories"].get("sources_reached") == 0 and (data["stories"].get("sources_total") or 0) > 0
        if self.error or not data:
            state, colour = (self.t("offline") if self.error else self.t("loading")), ALARM if self.error else DIM
        elif stale or cut:
            state, colour = self.t("stale"), ALARM
        else:
            state, colour = self.t("live"), OK
        x = screen.put(x + 2, 0, "● " + state, colour)
        screen.put(x + 2, 0, datetime.fromtimestamp(now, timezone.utc).strftime("%H:%M:%S UTC"), DIM)
        voice = self.t("voice_on") if self.voice.on else self.t("voice_off")
        if self.voice.on and not self.voice.engine:
            voice += f" ({self.t('no_engine')})"
        right = f"{voice}   {LANG_NAMES[self.lang]} "
        screen.put(width - text_width(right) - 1, 0, voice, AMBER if self.voice.on else DIM)
        screen.put(width - text_width(LANG_NAMES[self.lang]) - 2, 0, LANG_NAMES[self.lang], INK)
        # Breaking line.
        alerts = (data or {}).get("alerts", [])
        if alerts:
            alert = alerts[int(now // 7) % len(alerts)]
            text, _ = self.title(alert)
            label = f" {self.t('breaking')} "
            tail = f" {self.ago(alert.get('time', ''))}  {int(now // 7) % len(alerts) + 1}/{len(alerts)} "
            screen.fill(1, 1, width - 2, 1, (26, 14, 12))
            x = screen.put(1, 1, label, (27, 5, 0), ALARM, True)
            screen.put(x + 1, 1, clip(text, width - x - 3 - text_width(tail)), INK, (26, 14, 12), True)
            screen.put(width - 1 - text_width(tail), 1, tail, DIM, (26, 14, 12))
        body_top, body_bottom = 3, height - 2
        body_height = body_bottom - body_top
        if body_height < 6 or width < 40:
            screen.put(1, 3, "terminal too small", ALARM)
            return
        wide = width >= 100
        if wide:
            globe_w = min(width - 46, max(40, int(width * 0.56)))
            globe_h = body_height - 1
            panel_x, panel_y, panel_w, panel_h = globe_w + 2, body_top, width - globe_w - 3, body_height
        else:
            globe_w = width
            globe_h = max(6, int(body_height * 0.45))
            panel_x, panel_y, panel_w, panel_h = 1, body_top + globe_h + 1, width - 2, body_height - globe_h - 1
        self.draw_globe(screen, 0, body_top, globe_w, globe_h, now)
        # Numbers under the globe.
        if data:
            stories = data["stories"]["stories"]
            air = data.get("aircraft")
            lost = bool(air) and now - parse_time(air.get("generated_at")) > STALE_AIRCRAFT
            y = body_top + globe_h
            x = screen.put(1, y, f"{sum(1 for s in stories if s.get('priority') == 'high')} ", ALARM, VOID, True)
            x = screen.put(x, y, self.t("breaking"), DIM)
            x = screen.put(x + 3, y, f"{len(stories)} ", INK, VOID, True)
            x = screen.put(x, y, self.t("events"), DIM)
            x = screen.put(x + 3, y, f"{len(air.get('aircraft', [])) if air else '–'} ", WARN if lost else RADAR, VOID, True)
            screen.put(x, y, self.t("lost") if lost else self.t("aircraft"), WARN if lost else DIM)
        # Panel: tabs, then the scrolling text.
        screen.fill(panel_x - 1, panel_y, panel_w + 2, panel_h, PANEL)
        x = panel_x
        for n, name in enumerate(("briefing", "reports", "conflicts")):
            label = f"{n + 1} {self.t(name)}"
            screen.put(x, panel_y, label, AMBER if n == self.tab else DIM, PANEL, n == self.tab)
            if n == self.tab:
                screen.put(x, panel_y + 1, "━" * text_width(label), AMBER, PANEL)
            x += text_width(label) + 3
        lines, starts = self.panel_lines(panel_w)
        view = panel_h - 3
        if starts and self.tab in (1, 2):  # keep the selected item in view
            self.pick[self.tab] = max(0, min(self.pick[self.tab], len(starts) - 1))
            first = starts[self.pick[self.tab]]
            last = (starts[self.pick[self.tab] + 1] if self.pick[self.tab] + 1 < len(starts) else len(lines)) - 1
            if first < self.scroll[self.tab]:
                self.scroll[self.tab] = first
            elif last >= self.scroll[self.tab] + view:
                self.scroll[self.tab] = min(first, last - view + 1)
        self.scroll[self.tab] = max(0, min(self.scroll[self.tab], max(0, len(lines) - view)))
        for row in range(view):
            index = self.scroll[self.tab] + row
            if index >= len(lines):
                break
            x = panel_x
            for text, colour, bold in lines[index]:
                x = screen.put(x, panel_y + 2 + row, text, colour, PANEL, bold, max_width=panel_x + panel_w - x)
        if len(lines) > view:
            mark = f" {min(len(lines), self.scroll[self.tab] + view)}/{len(lines)} "
            screen.put(panel_x + panel_w - text_width(mark), panel_y, mark, DIM, PANEL)
        screen.put(1, height - 1, clip(self.t("help"), width - 2), (95, 104, 120))

    # -- keys --
    def key(self, name: str) -> bool:
        """Handles one key. Returns False to quit."""
        globe = self.globe
        step = 14 / globe.zoom
        if name in ("q", "\x03"):
            return False
        if name == "left":
            globe.lon, self.target = (globe.lon - step + 540) % 360 - 180, None
        elif name == "right":
            globe.lon, self.target = (globe.lon + step + 540) % 360 - 180, None
        elif name == "up":
            globe.lat, self.target = min(85.0, globe.lat + step * 0.7), None
        elif name == "down":
            globe.lat, self.target = max(-85.0, globe.lat - step * 0.7), None
        elif name in ("+", "="):
            globe.zoom = min(6.0, globe.zoom * 1.35)
        elif name in ("-", "_"):
            globe.zoom = max(0.6, globe.zoom / 1.35)
        elif name == "0":
            globe.zoom, self.target = 1.0, (globe.lon, 22.0)
        elif name in ("1", "2", "3"):
            self.tab = int(name) - 1
        elif name == "tab":
            self.tab = (self.tab + 1) % 3
        elif name in ("j", "pgdn"):
            if self.tab == 0:
                self.scroll[0] += 3 if name == "j" else 12
            else:
                self.pick[self.tab] += 1
        elif name in ("k", "pgup"):
            if self.tab == 0:
                self.scroll[0] = max(0, self.scroll[0] - (3 if name == "k" else 12))
            else:
                self.pick[self.tab] = max(0, self.pick[self.tab] - 1)
        elif name == "enter":
            self.go()
        elif name == "o":
            link = self.links[self.pick[self.tab]] if self.tab == 1 and self.pick[1] < len(self.links) else ""
            if link.startswith(("http://", "https://")):
                opener = shutil.which("xdg-open") or shutil.which("open")
                if opener:
                    subprocess.Popen([opener, link], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: S603
        elif name == "l":
            self.lang = LANGS[(LANGS.index(self.lang) + 1) % len(LANGS)]
        elif name == "v":
            self.voice.on = not self.voice.on
            if self.voice.on:
                self.voice.say(self.t("voice_on"), self.lang)
        elif name == "a":
            self.show_planes = not self.show_planes
        elif name == "r":
            self.rotate = not self.rotate
        self.globe_key = None
        return True

    def go(self) -> None:
        """Turns the globe to the selected story or conflict."""
        data = self.data
        if not data:
            return
        codes: list[str] = []
        if self.tab == 1 and data["stories"]["stories"]:
            codes = data["stories"]["stories"][min(self.pick[1], len(data["stories"]["stories"]) - 1)].get("countries", [])
        elif self.tab == 2 and data.get("conflicts"):
            conflict = data["conflicts"][min(self.pick[2], len(data["conflicts"]) - 1)]
            self.open_conflict = None if self.open_conflict == conflict["id"] else conflict["id"]
            codes = conflict.get("countries", [])
        place = next((data["stories"].get("countries", {}).get(c) for c in codes if c in data["stories"].get("countries", {})), None)
        if place:
            self.target = (place["lon"], place["lat"])
            self.globe.zoom = max(self.globe.zoom, 1.6)

    def animate(self, dt: float) -> bool:
        """Moves the globe towards its target or turns it slowly. Returns True when it moved."""
        globe = self.globe
        if self.target:
            lon, lat = self.target
            d_lon = (lon - globe.lon + 540) % 360 - 180
            d_lat = max(-70.0, min(70.0, lat)) - globe.lat
            if abs(d_lon) < 0.6 and abs(d_lat) < 0.6:
                globe.lon, globe.lat, self.target = lon, max(-70.0, min(70.0, lat)), None
            else:
                share = min(1.0, dt * 3.2)
                globe.lon = (globe.lon + d_lon * share + 540) % 360 - 180
                globe.lat += d_lat * share
            return True
        if self.rotate:
            globe.lon = (globe.lon + 4.0 * dt + 540) % 360 - 180
            return True
        return False


KEYS = {b"\x1b[A": "up", b"\x1b[B": "down", b"\x1b[C": "right", b"\x1b[D": "left", b"\x1bOA": "up", b"\x1bOB": "down",
        b"\x1bOC": "right", b"\x1bOD": "left", b"\x1b[5~": "pgup", b"\x1b[6~": "pgdn", b"\r": "enter", b"\n": "enter", b"\t": "tab"}


def read_keys(fd: int) -> list[str]:
    data = os.read(fd, 256)
    keys: list[str] = []
    while data:
        for sequence, name in KEYS.items():
            if data.startswith(sequence):
                keys.append(name)
                data = data[len(sequence):]
                break
        else:
            if data[:1] == b"\x1b":
                data = data[1:]  # an escape sequence we do not use: drop its first byte and go on
                while data and not (64 <= data[0] <= 126 and data[:1] != b"["):
                    data = data[1:]
                data = data[1:]
            else:
                try:
                    keys.append(data[:1].decode("ascii").lower() if data[0] < 128 else "")
                except UnicodeDecodeError:
                    pass
                data = data[1:]
    return keys


def run(app: App, once: tuple[int, int] | None) -> None:
    out = sys.stdout
    if once:
        app.earth = load_earth(app.source)
        app.globe.earth = app.earth
        try:
            app.data = app.source.load_all()
            app.handle_news(app.data)
        except (OSError, ValueError, KeyError, urllib.error.URLError):
            app.error = True
        if app.target:
            app.globe.lon, app.globe.lat, app.target = app.target[0], max(-70.0, min(70.0, app.target[1])), None
        screen = Screen(once[0], once[1], app.truecolor)
        app.draw(screen, time.time())
        out.write("\n".join(screen.row_text(y) for y in range(screen.height)) + "\n")
        return
    import termios
    import tty

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    resized = threading.Event()
    signal.signal(signal.SIGWINCH, lambda *_: resized.set())
    threading.Thread(target=app.poll, daemon=True).start()
    out.write("\x1b[?1049h\x1b[?25l\x1b[?7l")
    try:
        tty.setcbreak(fd)
        size = shutil.get_terminal_size()
        screen = Screen(size.columns, size.lines, app.truecolor)
        last = time.monotonic()
        drawn_second = -1
        while True:
            if resized.is_set():
                resized.clear()
                size = shutil.get_terminal_size()
                screen = Screen(size.columns, size.lines, app.truecolor)
                out.write("\x1b[2J")
                drawn_second = -1
            moving = bool(app.target) or app.rotate
            ready, _, _ = select.select([fd], [], [], 0.05 if moving else 0.25)
            dirty = False
            if ready:
                for name in read_keys(fd):
                    if name and not app.key(name):
                        return
                    dirty = True
            tick = time.monotonic()
            if app.animate(tick - last):
                dirty = True
            last = tick
            if app.fresh.is_set():
                app.fresh.clear()
                dirty = True
            now = time.time()
            if dirty or int(now) != drawn_second:
                drawn_second = int(now)
                with app.lock:
                    app.draw(screen, now)
                if app.bell:
                    app.bell = False
                    out.write("\a")
                screen.flush(out)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        out.write("\x1b[?7h\x1b[?25h\x1b[?1049l")
        out.flush()


def main() -> int:
    parser = argparse.ArgumentParser(description="Renbode in a terminal")
    parser.add_argument("--url", default=os.environ.get("RENBODE_URL", "http://127.0.0.1:8787"),
                        help="address of a Renbode server, or a folder that holds data/ and earth/ (default: %(default)s)")
    parser.add_argument("--lang", choices=LANGS, help="language (default: from the system, else English)")
    parser.add_argument("--voice", action="store_true", help="read breaking reports aloud")
    parser.add_argument("--colors", choices=["true", "256"], help="colour depth (default: from the terminal)")
    parser.add_argument("--once", metavar="COLSxROWS", help="draw one frame of that size to standard output and exit")
    args = parser.parse_args()
    lang = args.lang or (os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or "en")[:2].lower()
    if lang not in LANGS:
        lang = "en"
    terminal = os.environ.get("COLORTERM", "") + os.environ.get("TERM", "")
    truecolor = args.colors == "true" if args.colors else any(word in terminal for word in ("truecolor", "24bit", "ghostty", "kitty", "direct", "wezterm", "alacritty", "foot"))
    app = App(Source(args.url), lang, args.voice, truecolor)
    once = None
    if args.once:
        cols, rows = args.once.lower().split("x")
        once = (int(cols), int(rows))
    elif not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("renbode_tui: needs a terminal (or --once COLSxROWS)", file=sys.stderr)
        return 2
    try:
        run(app, once)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
